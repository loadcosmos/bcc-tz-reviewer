"""Два провайдера с общим учётом, ограниченными повторами и чтением документов."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
import os
import re
import time
from collections.abc import Callable
from typing import TypeVar,get_origin,get_args

from pydantic import BaseModel, ValidationError

from tz_review.models import Passport
from tz_review.prompts import frame

T = TypeVar('T', bound=BaseModel)
log = logging.getLogger('tz_review.llm')
TOOL_LIMIT = 15
TOOLS = [
    {'name':'get_block','description':'Прочитать блок ТЗ или контекста по ID.', 'parameters':{'type':'object','properties':{'id':{'type':'string'}},'required':['id']}},
    {'name':'search_document','description':'Поиск фразы по ТЗ и контексту.', 'parameters':{'type':'object','properties':{'query':{'type':'string'}},'required':['query']}},
    {'name':'list_section','description':'Все блоки раздела ТЗ или контекста.', 'parameters':{'type':'object','properties':{'path':{'type':'string'}},'required':['path']}},
    {'name':'get_glossary','description':'Прочитать глоссарий из документа и контекста.', 'parameters':{'type':'object','properties':{},'required':[]}},
]


class ProviderError(RuntimeError):
    """Безопасное сообщение, не включающее body запроса/ответа или секрет."""


class ToolsUnsupportedError(ProviderError):
    pass


def compact_schema(model: type[BaseModel], *, strict: bool = False) -> dict:
    def walk(value, property_map=False):
        if isinstance(value,dict):
            result = {k:walk(v,k in {'properties','$defs'}) for k,v in value.items() if property_map or k not in {'title','default'}}
            if strict and result.get('type') == 'object':
                result['additionalProperties'] = False
                result['required'] = list(result.get('properties',{}))
            return result
        if isinstance(value,list):
            return [walk(x) for x in value]
        return value
    return walk(model.model_json_schema())


class ModelUnavailable(ProviderError):
    pass


class ToolLimitError(ProviderError):
    pass


class Provider:
    def __init__(self, passport: Passport):
        self.passport = passport
        self._ensure_state()

    def _ensure_state(self):
        if hasattr(self,'_lock'):
            return
        self._lock = threading.RLock()
        self._local = threading.local()
        self._selected_models = {}
        self._unavailable = set()
        self._model_slots = {}
        self._inflight = {}
        self._condition = threading.Condition(self._lock)
        self._failures = {}
        self._tools_left = TOOL_LIMIT
        self._pause_until = 0.0
        try:
            elapsed = max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(self.passport.started_at)).total_seconds())
        except ValueError:
            elapsed = 0
        self._deadline = time.monotonic()+max(0,float(os.getenv('TZ_REVIEW_BUDGET_S','180'))-elapsed)
        self.call_timeout = float(os.getenv('LLM_TIMEOUT','45'))

    def remaining(self):
        self._ensure_state()
        return max(0,self._deadline-time.monotonic())

    def _timeout(self):
        return max(.1,min(getattr(self._local,'timeout',self.call_timeout),self.remaining()))

    def _consume_tool(self):
        self._ensure_state()
        with self._lock:
            if self._tools_left <= 0:
                return False
            self._tools_left -= 1
            return True

    def _request(self, models: list[str], call: Callable, *, request_timeout: float | None = None):
        self._ensure_state()
        models = list(dict.fromkeys(models))
        requested = models[0]
        with self._lock:
            selected = self._selected_models.get(requested)
        if selected in models:
            models = models[models.index(selected):]
        for model in models:
            with self._lock:
                if model in self._unavailable:
                    continue
                if model != requested and model not in self.passport.fallbacks_used:
                    self.passport.fallbacks_used.append(model)
            with self._lock:
                slot=self._model_slots.setdefault(model,threading.BoundedSemaphore(2))
            if not slot.acquire(timeout=self.remaining()):
                raise ProviderError('Исчерпан общий бюджет времени ожидания модели.')
            try:
                for retry in range(2):
                    if self.remaining() <= .1:
                        raise ProviderError('Исчерпан общий бюджет времени прогона; полная проверка не завершена.')
                    with self._lock:
                        if model in self._unavailable:
                            break
                        pause = max(0,self._pause_until-time.monotonic())
                    if pause:
                        time.sleep(min(pause,self.remaining()))
                    if self.remaining() <= .1:
                        raise ProviderError('Исчерпан общий бюджет времени прогона.')
                    self._local.timeout = min(request_timeout or self.call_timeout,self.remaining())
                    with self._condition:
                        while self._failures.get(model,0)+self._inflight.get(model,0)>=2 and model not in self._unavailable:
                            if self.remaining() <= .1: raise ProviderError('Исчерпан общий бюджет ожидания модели.')
                            self._condition.wait(timeout=self.remaining())
                        if model in self._unavailable: break
                        self._inflight[model]=self._inflight.get(model,0)+1
                        self.passport.llm_calls += 1
                    log.info('Модель %s: попытка %s',model,retry+1)
                    try:
                        response = call(model)
                        with self._lock:
                            self._usage(response,model)
                            self._selected_models[requested] = model
                        return response
                    except Exception as exc:
                        code = getattr(exc,'code',None) or getattr(exc,'status_code',None)
                        try:
                            code = int(code)
                        except (TypeError,ValueError):
                            code = None
                        if code in {400,422} and re.search(r'tools?|tool_choice|function.?calling',str(exc),re.I):
                            raise ToolsUnsupportedError('Провайдер не поддерживает tools/tool_choice.') from None
                        retryable = code in {404,429} or code is not None and 500 <= code <= 599 or type(exc).__name__ in {'ReadTimeout','ConnectTimeout','TimeoutException','APITimeoutError','ConnectError','APIConnectionError'}
                        with self._lock:
                            self.passport.notes.append(f'API: модель {model}, попытка {retry+1}, ошибка {code or type(exc).__name__}.')
                            self._failures[model] = self._failures.get(model,0)+1
                            if code == 404 or self._failures[model] >= 2:
                                self._unavailable.add(model)
                            if code == 429:
                                self._pause_until = max(self._pause_until,time.monotonic()+2)
                        if not retryable:
                            raise ProviderError(f'Вызов модели завершился ошибкой {code or type(exc).__name__}.') from None
                        if code != 404 and retry == 0 and self._failures[model] < 2:
                            time.sleep(min(1,self.remaining()))
                            continue
                        break
                    finally:
                        with self._condition:
                            self._inflight[model]-=1
                            self._condition.notify_all()
            finally:
                slot.release()
        raise ModelUnavailable('Заданные модели недоступны; на каждую не более двух неуспешных попыток за прогон.')

    def _parse(self,response: str | None,schema: type[T]) -> T:
        try:
            raw=json.loads(response or '')
            if not isinstance(raw,dict): raise ValueError()
        except (ValueError,TypeError):
            raise ProviderError('Модель не вернула объект JSON по схеме.') from None
        cleaned={}
        from pydantic import TypeAdapter
        for name,field in schema.model_fields.items():
            if name not in raw: continue
            value=raw[name]
            if get_origin(field.annotation) is list and isinstance(value,list):
                adapter=TypeAdapter(get_args(field.annotation)[0]); kept=[]
                for index,item in enumerate(value,1):
                    try: kept.append(adapter.validate_python(item))
                    except ValidationError:
                        self.passport.notes.append(f'Отброшен элемент {name} №{index}: не прошёл внутреннюю схему.')
                cleaned[name]=kept
            else: cleaned[name]=value
        try: return schema.model_validate(cleaned)
        except ValidationError:
            raise ProviderError('Этап не вернул пригодный ответ по JSON-схеме.') from None

    def _typed(self,models,call,schema,text):
        for attempt in range(2):
            response=self._request(models,call)
            try: return self._parse(text(response),schema)
            except ProviderError:
                if attempt: raise
                self.passport.notes.append('Ответ этапа не прошёл схему целиком; одна повторная попытка.')


class GeminiProvider(Provider):
    def __init__(self, passport: Passport):
        super().__init__(passport)
        from google import genai
        from google.genai import types
        key = os.getenv('GEMINI_API_KEY')
        if not key:
            raise ProviderError('Нет GEMINI_API_KEY. Добавьте ключ в .env или используйте --no-llm.')
        self.types = types
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=int(self.call_timeout*1000),retry_options=types.HttpRetryOptions(attempts=1)))
        explicit = os.getenv('GEMINI_MODEL','').strip()
        chain = ['gemini-4-hydrogen',*[m.strip() for m in os.getenv('GEMINI_FALLBACK_MODELS','gemini-3.8-flash,gemini-3.5-flash-lite').split(',') if m.strip()]]
        if explicit:
            self.model,self.fallbacks = explicit,[]
            passport.notes.append(f'GEMINI_MODEL задан явно: {explicit}; резервная цепочка отключена.')
        else:
            self.model,self.fallbacks = self._select_model(chain)

    def _select_model(self,chain):
        for index,model in enumerate(chain):
            try:
                self._request([model],lambda name:self.client.models.generate_content(model=name,contents='Ответь OK.',
                    config=self.types.GenerateContentConfig(http_options=self.types.HttpOptions(timeout=int(self._timeout()*1000)),
                        thinking_config=self.types.ThinkingConfig(thinking_level='minimal' if '3.5-flash-lite' in name else 'low'),max_output_tokens=32)),request_timeout=15)
                if index and model not in self.passport.fallbacks_used:
                    self.passport.fallbacks_used.append(model)
                self.passport.notes.append(f'Проба модели (до 15 с на попытку): выбрана {model}.')
                return model,chain[index+1:]
            except ModelUnavailable:
                self.passport.notes.append(f'Проба модели: {model} недоступна до конца прогона.')
        raise ModelUnavailable('Ни одна модель цепочки не прошла короткую пробу.')

    def _usage(self,response,model):
        p = self.passport
        p.model_version = getattr(response,'model_version',None) or p.model_version
        usage = getattr(response,'usage_metadata',None)
        if usage:
            p.tokens_in += getattr(usage,'prompt_token_count',0) or 0
            p.tokens_out += (getattr(usage,'candidates_token_count',0) or 0) + (getattr(usage,'thoughts_token_count',0) or 0)
        p.notes.append(f'API ответ: requested={model}; modelVersion={getattr(response,"model_version",None)}; response_id={getattr(response,"response_id",None)}.')

    def _config(self, model, **kwargs):
        level = 'minimal' if '3.5-flash-lite' in model else ('medium' if '3.8-flash' in model else 'high')
        return self.types.GenerateContentConfig(http_options=self.types.HttpOptions(timeout=int(self._timeout()*1000)),thinking_config=self.types.ThinkingConfig(thinking_level=level), **kwargs)

    def structured(self,system: str,data: str,schema: type[T],*,model: str | None=None) -> T:
        return self._typed([model or self.model,*self.fallbacks],lambda name:self.client.models.generate_content(model=name,contents=data,
            config=self._config(name,system_instruction=system,response_mime_type='application/json',response_json_schema=compact_schema(schema))),schema,lambda r:r.text)

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        self._ensure_state()
        t = self.types
        history = [t.Content(role='user',parts=[t.Part.from_text(text=data)])]
        model = os.getenv('CRITIC_MODEL') or self.model
        tools = t.Tool(function_declarations=[t.FunctionDeclaration(**tool) for tool in TOOLS])
        used = 0
        while used < TOOL_LIMIT and self.remaining() > .1 and self._tools_left > 0:
            response = self._request([model,*self.fallbacks], lambda name:self.client.models.generate_content(model=name,contents=history,
                config=self._config(name,system_instruction=system,tools=[tools],automatic_function_calling=t.AutomaticFunctionCallingConfig(disable=True),
                    tool_config=t.ToolConfig(function_calling_config=t.FunctionCallingConfig(mode='ANY' if used == 0 else 'AUTO')))))
            if not response.candidates or response.candidates[0].content is None:
                raise ProviderError('Критик не вернул content.')
            content = response.candidates[0].content
            # ВАЖНО: сохраняем исходный объект целиком, включая thought signatures.
            history.append(content)
            calls = [part.function_call for part in content.parts or [] if part.function_call]
            if not calls:
                break
            parts = []
            for call in calls:
                if used < TOOL_LIMIT and self._consume_tool():
                    used += 1
                    answer = execute(call.name,dict(call.args or {}))
                else:
                    answer = {'error':'Лимит 15 инструментов исчерпан; заверши анализ.'}
                parts.append(t.Part(function_response=t.FunctionResponse(name=call.name,id=call.id,response={'data':frame(answer)})))
            history.append(t.Content(role='user',parts=parts))
        if not used:
            raise ToolLimitError('Критик: общий лимит инструментов исчерпан.')
        self.passport.notes.append(f'Критик: {used} вызовов читающих инструментов (лимит {TOOL_LIMIT}).')
        history.append(t.Content(role='user',parts=[t.Part.from_text(text='Заверши ревью. Дай решение по каждому кандидату по JSON-схеме; инструменты больше недоступны.')]))
        response = self._request([model,*self.fallbacks],lambda name:self.client.models.generate_content(model=name,contents=history,
            config=self._config(name,system_instruction=system,response_mime_type='application/json',response_json_schema=compact_schema(schema))))
        return self._parse(response.text,schema)


class OpenAICompatProvider(Provider):
    def __init__(self, passport: Passport):
        super().__init__(passport)
        from openai import OpenAI
        self.model = os.getenv('OPENAI_MODEL','')
        if not os.getenv('OPENAI_API_KEY') or not os.getenv('OPENAI_BASE_URL') or not self.model:
            raise ProviderError('Для openai_compat нужны OPENAI_BASE_URL, OPENAI_API_KEY и OPENAI_MODEL.')
        self.client = OpenAI(api_key=os.environ['OPENAI_API_KEY'],base_url=os.environ['OPENAI_BASE_URL'],timeout=self.call_timeout,max_retries=0)

    def _usage(self,response,model):
        self.passport.model_version = response.model
        usage = response.usage
        if usage:
            self.passport.tokens_in += usage.prompt_tokens or 0
            self.passport.tokens_out += usage.completion_tokens or 0
        self.passport.notes.append(f'API ответ: requested={model}; modelVersion={response.model}; response_id={response.id}.')

    def _json(self,system,history,schema,model):
        return self._typed([model],lambda name:self.client.chat.completions.create(timeout=self._timeout(),model=name,messages=[{'role':'system','content':system},*history],
            response_format={'type':'json_schema','json_schema':{'name':schema.__name__,'schema':compact_schema(schema,strict=True),'strict':True}}),schema,lambda r:r.choices[0].message.content)

    def structured(self, system: str, data: str, schema: type[T], *, model: str | None = None) -> T:
        return self._json(system,[{'role':'user','content':data}],schema,model or self.model)

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        history = [{'role':'user','content':data}]
        model = os.getenv('CRITIC_MODEL') or self.model
        used = 0
        while used < TOOL_LIMIT and self.remaining() > .1 and self._tools_left > 0:
            response = self._request([model],lambda name:self.client.chat.completions.create(timeout=self._timeout(),model=name,messages=[{'role':'system','content':system},*history],
                tools=[{'type':'function','function':tool} for tool in TOOLS],tool_choice='required' if used == 0 else 'auto'))
            message = response.choices[0].message
            history.append(message.model_dump(exclude_none=True))
            if not message.tool_calls:
                break
            for call in message.tool_calls:
                if used < TOOL_LIMIT and self._consume_tool():
                    used += 1
                    try:
                        args = json.loads(call.function.arguments)
                    except (ValueError,TypeError):
                        args = None
                    answer = execute(call.function.name,args)
                else:
                    answer = {'error':'Лимит 15 инструментов исчерпан.'}
                history.append({'role':'tool','tool_call_id':call.id,'content':frame(answer)})
        if not used:
            raise ToolLimitError('Критик: общий лимит инструментов исчерпан.')
        self.passport.notes.append(f'Критик: {used} вызовов читающих инструментов (лимит {TOOL_LIMIT}).')
        history.append({'role':'user','content':'Заверши: решение по каждому замечанию по JSON-схеме.'})
        return self._json(system,history,schema,model)


def get_provider(passport: Passport) -> Provider:
    name = os.getenv('LLM_PROVIDER','gemini')
    try:
        if name == 'gemini':
            return GeminiProvider(passport)
        if name == 'openai_compat':
            return OpenAICompatProvider(passport)
        raise ProviderError('Неизвестный LLM_PROVIDER. Допустимы gemini и openai_compat.')
    except ValueError:
        raise ProviderError('Неверные настройки клиента модели или LLM_TIMEOUT.') from None
