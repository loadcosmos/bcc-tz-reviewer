"""Два провайдера с общим учётом, ограниченными повторами и чтением документов."""
from __future__ import annotations

import json
import logging
import os
import re
import time
from collections.abc import Callable
from typing import TypeVar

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


class Provider:
    def __init__(self, passport: Passport):
        self.passport = passport

    def _request(self, models: list[str], call: Callable):
        models = list(dict.fromkeys(models))
        requested = models[0]
        self._selected_models = getattr(self,'_selected_models',{})
        selected = self._selected_models.get(requested)
        if selected in models:
            models = models[models.index(selected):]
        for index, model in enumerate(models):
            if model != requested and model not in self.passport.fallbacks_used:
                self.passport.fallbacks_used.append(model)
            for retry in range(4):
                self.passport.llm_calls += 1
                log.info('Модель %s: попытка %s',model,retry+1)
                try:
                    response = call(model)
                    self._usage(response,model)
                    self._selected_models[requested] = model
                    return response
                except Exception as exc:
                    code = getattr(exc,'code',None) or getattr(exc,'status_code',None)
                    try:
                        code = int(code)
                    except (TypeError,ValueError):
                        code = None
                    if code in {400,422} and re.search(r'tools?|tool_choice|function.?calling', str(exc),re.I):
                        raise ToolsUnsupportedError('Провайдер не поддерживает tools/tool_choice.') from None
                    retryable = code == 429 or code is not None and 500 <= code <= 599 or type(exc).__name__ in {'ReadTimeout','ConnectTimeout','TimeoutException','APITimeoutError','ConnectError','APIConnectionError'}
                    self.passport.notes.append(f'API: модель {model}, попытка {retry+1}, ошибка {code or type(exc).__name__}.')
                    if retryable and retry < 3:
                        time.sleep(2**retry)
                        continue
                    if code == 404 or retryable:
                        break
                    raise ProviderError(f'Вызов модели завершился ошибкой {code or type(exc).__name__}.') from None
        raise ProviderError('Все заданные модели недоступны после ограниченных повторов.')

    @staticmethod
    def _parse(response: str | None, schema: type[T]) -> T:
        try:
            return schema.model_validate_json(response or '')
        except ValidationError:
            raise ProviderError('Модель вернула ответ, не прошедший JSON-схему.') from None


class GeminiProvider(Provider):
    def __init__(self, passport: Passport):
        super().__init__(passport)
        from google import genai
        from google.genai import types
        key = os.getenv('GEMINI_API_KEY')
        if not key:
            raise ProviderError('Нет GEMINI_API_KEY. Добавьте ключ в .env или используйте --no-llm.')
        self.types = types
        self.client = genai.Client(api_key=key, http_options=types.HttpOptions(timeout=int(float(os.getenv('LLM_TIMEOUT','90'))*1000),retry_options=types.HttpRetryOptions(attempts=1)))
        self.model = os.getenv('GEMINI_MODEL','gemini-4-hydrogen')
        self.fallbacks = [m.strip() for m in os.getenv('GEMINI_FALLBACK_MODELS','gemini-3.8-flash,gemini-3.5-flash-lite').split(',') if m.strip()]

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
        return self.types.GenerateContentConfig(thinking_config=self.types.ThinkingConfig(thinking_level=level), **kwargs)

    def structured(self, system: str, data: str, schema: type[T], *, model: str | None = None) -> T:
        response = self._request([model or self.model,*self.fallbacks],lambda model:self.client.models.generate_content(model=model,contents=data,
            config=self._config(model,system_instruction=system,response_mime_type='application/json',response_json_schema=compact_schema(schema))))
        return self._parse(response.text,schema)

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        t = self.types
        history = [t.Content(role='user',parts=[t.Part.from_text(text=data)])]
        model = os.getenv('CRITIC_MODEL') or self.model
        tools = t.Tool(function_declarations=[t.FunctionDeclaration(**tool) for tool in TOOLS])
        used = 0
        while used < TOOL_LIMIT:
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
                if used < TOOL_LIMIT:
                    used += 1
                    answer = execute(call.name,dict(call.args or {}))
                else:
                    answer = {'error':'Лимит 15 инструментов исчерпан; заверши анализ.'}
                parts.append(t.Part(function_response=t.FunctionResponse(name=call.name,id=call.id,response={'data':frame(answer)})))
            history.append(t.Content(role='user',parts=parts))
        if not used:
            raise ProviderError('Критик не использовал ни одного читающего инструмента.')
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
        self.client = OpenAI(api_key=os.environ['OPENAI_API_KEY'],base_url=os.environ['OPENAI_BASE_URL'],timeout=float(os.getenv('LLM_TIMEOUT','90')),max_retries=0)

    def _usage(self,response,model):
        self.passport.model_version = response.model
        usage = response.usage
        if usage:
            self.passport.tokens_in += usage.prompt_tokens or 0
            self.passport.tokens_out += usage.completion_tokens or 0
        self.passport.notes.append(f'API ответ: requested={model}; modelVersion={response.model}; response_id={response.id}.')

    def _json(self,system,history,schema,model):
        response = self._request([model],lambda name:self.client.chat.completions.create(model=name,messages=[{'role':'system','content':system},*history],
            response_format={'type':'json_schema','json_schema':{'name':schema.__name__,'schema':compact_schema(schema,strict=True),'strict':True}}))
        return self._parse(response.choices[0].message.content,schema)

    def structured(self, system: str, data: str, schema: type[T], *, model: str | None = None) -> T:
        return self._json(system,[{'role':'user','content':data}],schema,model or self.model)

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        history = [{'role':'user','content':data}]
        model = os.getenv('CRITIC_MODEL') or self.model
        used = 0
        while used < TOOL_LIMIT:
            response = self._request([model],lambda name:self.client.chat.completions.create(model=name,messages=[{'role':'system','content':system},*history],
                tools=[{'type':'function','function':tool} for tool in TOOLS],tool_choice='required' if used == 0 else 'auto'))
            message = response.choices[0].message
            history.append(message.model_dump(exclude_none=True))
            if not message.tool_calls:
                break
            for call in message.tool_calls:
                if used < TOOL_LIMIT:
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
            raise ProviderError('Критик не использовал читающие инструменты.')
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
