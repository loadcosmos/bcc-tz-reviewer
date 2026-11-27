"""Два провайдера с общим учётом, ограниченными повторами и чтением документов."""
from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timezone
from email.utils import parsedate_to_datetime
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


class BudgetExceededError(ProviderError):
    pass


class StructuredOutputUnsupported(ProviderError):
    pass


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


def retry_after_seconds(exc) -> float:
    values=[]
    response=getattr(exc,'response',None)
    header=response.headers.get('Retry-After') if response is not None and hasattr(response,'headers') else None
    if header:
        try: values.append(float(header))
        except ValueError:
            try: values.append((parsedate_to_datetime(header)-datetime.now(timezone.utc)).total_seconds())
            except (ValueError,TypeError): pass
    def walk(value):
        if isinstance(value,dict):
            for key,item in value.items():
                if key in {'retryDelay','retry_delay'}:
                    try:
                        values.append(float(item.rstrip('s')) if isinstance(item,str) else float(item.get('seconds',0))+float(item.get('nanos',0))/1e9)
                    except (ValueError,TypeError,AttributeError): pass
                elif isinstance(item,(dict,list)): walk(item)
        elif isinstance(value,list):
            for item in value: walk(item)
    walk(getattr(exc,'details',{}))
    return max([0,*values])


class CallFailure(ProviderError):
    def __init__(self,code,name,retryable,retry_after):
        super().__init__(f'Ошибка API {code or name}.')
        self.code,self.retryable,self.retry_after=code,retryable,retry_after


class Provider:
    def __init__(self,passport: Passport):
        self.passport=passport
        self._ensure_state()

    def _ensure_state(self):
        if hasattr(self,'_lock'): return
        self._lock=threading.RLock(); self._condition=threading.Condition(self._lock)
        self._local=threading.local(); self._selected_models={}; self._unavailable=set(); self._failures={}; self._inflight={}
        self._raw_records=[]
        self._cost_usd=0.;self._usage_cost_usd=0.;self._cost_reserved=0.;self._openai_usage=[];self._cost_skipped_calls=0
        self._cost_cap=float(os.getenv('TZ_REVIEW_MAX_COST_USD','inf'))
        self._tools_left=TOOL_LIMIT; self._pause_by_model={}; self._next_start={}; self._serialized=False; self._settings_seen=set(); self._repaired_ids=set(); self._discarded_ids=set(); self._repair_events=0; self._discard_events=0
        self._lite_interval=max(0,float(os.getenv('TZ_REVIEW_LITE_INTERVAL_S','4.2')))
        try: elapsed=max(0,(datetime.now(timezone.utc)-datetime.fromisoformat(self.passport.started_at)).total_seconds())
        except ValueError: elapsed=0
        self._deadline=time.monotonic()+max(0,float(os.getenv('TZ_REVIEW_BUDGET_S','300'))-elapsed)
        self.call_timeout=float(os.getenv('LLM_TIMEOUT','45'))

    def remaining(self):
        self._ensure_state()
        return max(0,self._deadline-time.monotonic())

    def _timeout(self):
        return max(.1,min(getattr(self._local,'timeout',self.call_timeout),self.remaining()))

    def _consume_tool(self):
        self._ensure_state()
        with self._lock:
            if self._tools_left<=0: return False
            self._tools_left-=1
            return True

    def _invoke(self,model,call,retry,request_timeout):
        price_in=float(os.getenv('OPENAI_PRICE_INPUT','0'));price_out=float(os.getenv('OPENAI_PRICE_OUTPUT','0'))
        reserve=((int(os.getenv('TZ_REVIEW_MAX_REQUEST_BYTES','16000'))+8192)*price_in+int(os.getenv('OPENAI_MAX_COMPLETION_TOKENS','4096'))*price_out)/1e6
        with self._condition:
            while ((self._serialized and sum(self._inflight.values())>0) or self._failures.get(model,0)+self._inflight.get(model,0)>=2) and model not in self._unavailable:
                if self.remaining()<=.1: raise ProviderError('Исчерпан общий бюджет ожидания модели.')
                self._condition.wait(timeout=self.remaining())
            if model in self._unavailable: raise ModelUnavailable('Модель уже исключена до конца прогона.')
            if self._cost_usd+self._cost_reserved+reserve>self._cost_cap:
                self._cost_skipped_calls+=1
                self.passport.notes.append(f'Ценовой лимит: вызов модели {model} пропущен до отправки.')
                log.warning('Ценовой лимит: вызов модели %s пропущен до отправки.',model)
                raise BudgetExceededError('Достигнут денежный бюджет API; следующий вызов не выполнен.')
            self._cost_reserved+=reserve
            self._inflight[model]=self._inflight.get(model,0)+1
            interval=self._lite_interval if 'flash-lite' in model else 0
            ready=max(time.monotonic(),self._pause_by_model.get(model,0),self._next_start.get(model,0))
            self._next_start[model]=ready+interval
        try:
            # Пока запрос ждал своей очереди, другой мог получить Retry-After.
            # Уже зарезервированное место тоже обязано соблюдать новую паузу.
            while True:
                delay=max(0,ready-time.monotonic())
                if delay: time.sleep(min(delay,self.remaining()))
                with self._lock:
                    if model in self._unavailable: raise ModelUnavailable('Модель исключена, пока запрос ожидал очереди.')
                    updated=max(ready,self._pause_by_model.get(model,0))
                if updated<=ready: break
                ready=updated
            if self.remaining()<=.1: raise ProviderError('Исчерпан общий бюджет времени прогона.')
            self._local.timeout=min(request_timeout or self.call_timeout,self.remaining())
            self._local.model=model
            with self._lock: self.passport.llm_calls+=1
            log.info('Модель %s: попытка %s',model,retry+1)
            try: response=call(model)
            except ProviderError: raise
            except Exception as exc:
                with self._lock:self._cost_usd+=reserve
                code=getattr(exc,'code',None) or getattr(exc,'status_code',None)
                try: code=int(code)
                except (TypeError,ValueError): code=None
                retryable=code in {404,429} or code is not None and 500<=code<=599 or type(exc).__name__ in {'ReadTimeout','ConnectTimeout','TimeoutException','APITimeoutError','ConnectError','APIConnectionError'}
                hint=retry_after_seconds(exc)
                with self._condition:
                    self.passport.notes.append(f'API: модель {model}, попытка {retry+1}, ошибка {code or type(exc).__name__}.')
                    if code in {400,422} and re.search(r'tools?|tool_choice|function.?calling',str(exc),re.I):
                        raise ToolsUnsupportedError('Провайдер не поддерживает tools/tool_choice.') from None
                    if code in {400,422} and re.search(r'response_format|json_schema|structured.?output',str(exc),re.I):
                        raise StructuredOutputUnsupported('Провайдер не поддерживает structured output.') from None
                    self._failures[model]=self._failures.get(model,0)+1
                    if code==404 or self._failures[model]>=2: self._unavailable.add(model)
                    if code==429:
                        if hint>=self.remaining():
                            self._unavailable.add(model)
                            self.passport.notes.append(f'429: Retry-After/RetryInfo {hint:.3f} с превышает оставшийся бюджет; модель исключена без ожидания.')
                        if not self._serialized: self.passport.notes.append('После первого 429: до конца прогона только один вызов одновременно.')
                        self._serialized=True
                        self._lite_interval=min(10,max(2,self._lite_interval*2))
                        pause=max(5,hint)
                        self._pause_by_model[model]=max(self._pause_by_model.get(model,0),time.monotonic()+pause)
                        self.passport.notes.append(f'429: пауза модели {pause:.3f} с с учётом Retry-After/RetryInfo; интервал Lite {self._lite_interval:.3f} с.')
                raise CallFailure(code,type(exc).__name__,retryable,hint) from None
            with self._lock:
                self._usage(response,model); self._selected_models[model]=model; self._failures[model]=0
            return response
        finally:
            with self._condition:
                self._cost_reserved-=reserve
                self._inflight[model]-=1; self._condition.notify_all()

    def _request(self,models: list[str],call: Callable,*,request_timeout: float | None=None):
        self._ensure_state(); models=list(dict.fromkeys(models)); requested=models[0]
        with self._lock: selected=self._selected_models.get(requested)
        if selected in models: models=models[models.index(selected):]
        for model in models:
            with self._lock:
                if model in self._unavailable: continue
                if model!=requested and model not in self.passport.fallbacks_used: self.passport.fallbacks_used.append(model)
            for retry in range(2):
                if self.remaining()<=.1: raise ProviderError('Исчерпан общий бюджет времени прогона.')
                try:
                    response=self._invoke(model,call,retry,request_timeout)
                    with self._lock: self._selected_models[requested]=model
                    return response
                except ModelUnavailable: break
                except CallFailure as exc:
                    if not exc.retryable: raise ProviderError(str(exc)) from None
                    if exc.code==404 or retry==1 or request_timeout and exc.code==429 and exc.retry_after>request_timeout:
                        with self._lock: self._unavailable.add(model)
                        break
                    with self._lock:
                        if model in self._unavailable: break
                    if exc.code!=429: time.sleep(min(1,self.remaining()))
        raise ModelUnavailable('Заданные модели недоступны после двух последовательных неудачных попыток.')

    def repair(self,message,*,discarded=False):
        self._ensure_state()
        rid=getattr(self._local,'last_response_id',None)
        with self._lock:
            if discarded:
                self._discard_events+=1
                if rid: self._discarded_ids.add(rid)
            else:
                self._repair_events+=1
                if rid: self._repaired_ids.add(rid)
            self.passport.notes.append(message+(f' response_id={rid}' if rid else ''))

    def _parse(self,response: str | None,schema: type[T]) -> T:
        repaired=False
        try: raw=json.loads(response or '')
        except (ValueError,TypeError):
            from json_repair import repair_json
            try: raw=repair_json(response or '',return_objects=True); repaired=True
            except Exception: raise ProviderError('Этап не вернул пригодный JSON.') from None
        lists=[name for name,field in schema.model_fields.items() if get_origin(field.annotation) is list]
        if isinstance(raw,list) and len(schema.model_fields)==1 and len(lists)==1:
            raw={lists[0]:raw}; repaired=True
        if isinstance(raw,dict) and len(schema.model_fields)==1 and len(lists)==1 and lists[0] not in raw:
            raw={lists[0]:[raw]}; repaired=True
        if not isinstance(raw,dict): raise ProviderError('Модель не вернула объект JSON по схеме.')
        def normalize(value):
            nonlocal repaired
            if isinstance(value,list): return [normalize(x) for x in value]
            if not isinstance(value,dict): return value
            value={k:normalize(v) for k,v in value.items()}
            if schema.__name__=='BinaryBatch' and 'answer' in value:
                original=value['answer']; canonical=str(original).casefold().strip()
                aliases={'да':'yes','нет':'no','true':'yes','false':'no','неизвестно':'unknown','неприменимо':'not_applicable'}
                if canonical in aliases: value['answer']=aliases[canonical]; repaired=True
                if 'requirement_id' not in value and 'id' in value: value['requirement_id']=value.pop('id'); repaired=True
            if 'status' in value:
                status=str(value['status']).casefold().strip()
                aliases={'да':'ok','yes':'ok','true':'ok','нет':'issue','no':'issue','false':'issue','неизвестно':'unknown','неприменимо':'not_applicable'}
                if status in aliases: value['status']=aliases[status]; repaired=True
            if isinstance(value.get('severity'),str) and value['severity']!=value['severity'].lower(): value['severity']=value['severity'].lower(); repaired=True
            return value
        raw=normalize(raw)
        if repaired: self.repair('JSON ответа восстановлен: ограждение/синтаксис/форма/значения приведены к схеме.')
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
                        self.repair(f'Отброшен элемент {name} №{index}: не прошёл внутреннюю схему.',discarded=True)
                if value and not kept: raise ProviderError('Все элементы ответа не прошли схему.')
                if not kept and schema.__name__ in {'AuditBatch','PairBatch','BinaryBatch'}: raise ProviderError('Этап не оценил ни одного переданного элемента.')
                cleaned[name]=kept
            else: cleaned[name]=value
        try: return schema.model_validate(cleaned)
        except ValidationError:
            raise ProviderError('Этап не вернул пригодный ответ по JSON-схеме.') from None

    def _input(self,system,data,schema):
        if getattr(self._local,'repair_attempt',0):
            try:
                payload=json.loads(data.split('\n',1)[1].rsplit('\n',1)[0])
                for key in ('supporting_blocks','context','glossary','sections'):
                    if key in payload: payload.pop(key)
                data=frame(payload)
            except (ValueError,IndexError): pass
        self._local.last_input=data
        if getattr(self._local,'language_retry',False): data='Ответь только по-русски во всех пояснениях. Сохрани ID, код и дословные цитаты.\n'+data
        size=len((system+data+json.dumps(compact_schema(schema),ensure_ascii=False)).encode())
        self.passport.notes.append(f'Размер малого запроса: {size} байт UTF-8 (со схемой).')
        if size>int(os.getenv('TZ_REVIEW_MAX_REQUEST_BYTES','16000')):
            raise ProviderError('Фрагмент превышает предел малого запроса; требуется более мелкая нарезка.')
        return data

    def _typed(self,models,call,schema,text):
        self._ensure_state()
        from tz_review.precision import non_russian
        self._local.language_retry=False
        def parse(response):
            raw=text(response)
            with self._lock:
                self._raw_records.append({'schema':schema.__name__,'input':getattr(self._local,'last_input',''),'raw':raw,'model':getattr(self._local,'model',None),'response_id':getattr(response,'response_id',None) or getattr(response,'id',None)})
            return self._parse(raw,schema)
        for attempt in range(2):
            self._local.repair_attempt=attempt
            response=self._request(models,call)
            self._local.last_response_id=getattr(response,'response_id',None) or getattr(response,'id',None)
            try:
                parsed=parse(response)
                if non_russian(parsed):
                    self.passport.notes.append('Язык ответа модели не русский; одна короткая повторная просьба.')
                    self._local.language_retry=True;self._local.repair_attempt=1
                    try:
                        again=self._request(models,call)
                        self._local.last_response_id=getattr(again,'response_id',None) or getattr(again,'id',None)
                        parsed=parse(again)
                    except ProviderError:
                        self.passport.notes.append('Повтор на русском не дал пригодного ответа; сохранён первоначальный ответ с пометкой.')
                    finally:self._local.language_retry=False
                    if non_russian(parsed):self.passport.notes.append('Внимание: часть текста модели не на русском языке; требуется проверка человеком.')
                self._local.repair_attempt=0
                return parsed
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
            self._max_input_tokens=max(getattr(self,'_max_input_tokens',0),getattr(usage,'prompt_token_count',0) or 0)
            p.tokens_out += (getattr(usage,'candidates_token_count',0) or 0) + (getattr(usage,'thoughts_token_count',0) or 0)
        p.notes.append(f'API ответ: requested={model}; modelVersion={getattr(response,"model_version",None)}; response_id={getattr(response,"response_id",None)}.')

    def _config(self,model,**kwargs):
        self._ensure_state()
        level=os.getenv('GEMINI_THINKING_LEVEL','').strip() or ('medium' if 'flash' in model else 'high')
        supported={'minimal','low','medium','high'} if 'flash-lite' in model else {'low','medium','high'} if '3.8-flash' in model else {'low','medium','high','xhigh'}
        if level not in supported: raise ProviderError('Уровень мышления несовместим с выбранной моделью.')
        with self._lock:
            if (model,level) not in self._settings_seen:
                self._settings_seen.add((model,level)); self.passport.notes.append(f'Мышление: {model} — {level}.')
        return self.types.GenerateContentConfig(http_options=self.types.HttpOptions(timeout=int(self._timeout()*1000)),thinking_config=self.types.ThinkingConfig(thinking_level=level),**kwargs)

    def structured(self,system: str,data: str,schema: type[T],*,model: str | None=None) -> T:
        return self._typed([model or self.model,*self.fallbacks],lambda name:self.client.models.generate_content(model=name,contents=self._input(system,data,schema),
            config=self._config(name,system_instruction=system,response_mime_type='application/json',response_json_schema=compact_schema(schema))),schema,lambda r:r.text)

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        self._ensure_state()
        if self.remaining()<=.1: raise ProviderError('Исчерпан общий бюджет времени прогона; критик не запускался.')
        t = self.types
        data=self._input(system,data,schema)
        history = [t.Content(role='user',parts=[t.Part.from_text(text=data)])]
        model = os.getenv('CRITIC_MODEL') or self.model
        tools = t.Tool(function_declarations=[t.FunctionDeclaration(**tool) for tool in TOOLS])
        used = 0
        while used < 1 and self.remaining() > .1 and self._tools_left > 0:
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
                if used < 1 and self._consume_tool():
                    used += 1
                    answer = execute(call.name,dict(call.args or {}))
                else:
                    answer = {'error':'Лимит чтений этого замечания исчерпан; заверши анализ.'}
                parts.append(t.Part(function_response=t.FunctionResponse(name=call.name,id=call.id,response={'data':frame(answer)})))
            history.append(t.Content(role='user',parts=parts))
        if not used:
            if self.remaining()<=.1: raise ProviderError('Исчерпан общий бюджет времени прогона; критик не завершён.')
            if self._tools_left<=0: raise ToolLimitError('Критик: общий лимит инструментов исчерпан.')
            raise ToolsUnsupportedError('Модель не использовала читающие инструменты при обязательном tool_choice.')
        self.passport.notes.append(f'Критик: {used} вызовов читающих инструментов (лимит {TOOL_LIMIT}).')
        history.append(t.Content(role='user',parts=[t.Part.from_text(text='Заверши ревью. Дай решение по каждому кандидату по JSON-схеме; инструменты больше недоступны.')]))
        return self._typed([model,*self.fallbacks],lambda name:self.client.models.generate_content(model=name,contents=history,
            config=self._config(name,system_instruction=system,response_mime_type='application/json',response_json_schema=compact_schema(schema))),schema,lambda r:r.text)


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
            incoming=getattr(usage,'prompt_tokens',getattr(usage,'input_tokens',0)) or 0
            outgoing=getattr(usage,'completion_tokens',getattr(usage,'output_tokens',0)) or 0
            self.passport.tokens_in += incoming
            self._max_input_tokens=max(getattr(self,'_max_input_tokens',0),incoming)
            self.passport.tokens_out += outgoing
            cached=getattr(getattr(usage,'prompt_tokens_details',getattr(usage,'input_tokens_details',None)),'cached_tokens',0) or 0
            price_in=float(os.getenv('OPENAI_PRICE_INPUT','0'));price_cached=float(os.getenv('OPENAI_PRICE_CACHED',str(price_in)));price_out=float(os.getenv('OPENAI_PRICE_OUTPUT','0'))
            cost=((incoming-cached)*price_in+cached*price_cached+outgoing*price_out)/1e6
            self._usage_cost_usd+=cost;self._cost_usd+=cost
            self._openai_usage.append({'response_id':response.id,'model':response.model,'input':incoming,'cached_input':cached,'output_including_reasoning':outgoing,'cost_usd':cost,'service_tier':getattr(response,'service_tier',None),'usage':usage.model_dump() if hasattr(usage,'model_dump') else None})
        self.passport.notes.append(f'API ответ: requested={model}; modelVersion={response.model}; response_id={response.id}.')

    def _json(self,system,history,schema,model):
        def call(name):
            messages=[]
            for message in history:
                if message.get('role')=='user' and isinstance(message.get('content'),str):
                    messages.append({**message,'content':self._input(system,message['content'],schema)})
                else: messages.append(message)
            options={}
            if 'localhost:11434' in str(getattr(self.client,'base_url','')):
                options['max_tokens']=1024 if schema.__name__ in {'PairBatch','SmallReview'} else 512
            else:options.update(self._remote_options())
            effective_system=system
            if getattr(self,'_no_structured',False):
                effective_system+=' Ответь только JSON по схеме: '+json.dumps(compact_schema(schema),ensure_ascii=False)
            else: options['response_format']={'type':'json_schema','json_schema':{'name':schema.__name__,'schema':compact_schema(schema,strict=True),'strict':True}}
            return self.client.chat.completions.create(timeout=self._timeout(),model=name,messages=[{'role':'system','content':effective_system},*messages],**options)
        try: return self._typed([model],call,schema,lambda r:r.choices[0].message.content)
        except StructuredOutputUnsupported:
            self._no_structured=True
            self.passport.notes.append('Structured output не поддерживается: JSON из текста с поэлементной проверкой и ремонтом.')
            return self._typed([model],call,schema,lambda r:r.choices[0].message.content)

    def structured(self, system: str, data: str, schema: type[T], *, model: str | None = None) -> T:
        if os.getenv('OPENAI_API_MODE')=='responses':return self._responses_json(system,[{'role':'user','content':data}],schema,model or self.model)
        return self._json(system,[{'role':'user','content':data}],schema,model or self.model)

    def _remote_options(self,*,tools=False):
        values={}
        if os.getenv('OPENAI_MAX_COMPLETION_TOKENS'):values['max_completion_tokens']=int(os.environ['OPENAI_MAX_COMPLETION_TOKENS'])
        if os.getenv('OPENAI_REASONING_EFFORT'):values['reasoning_effort']=os.environ['OPENAI_REASONING_EFFORT']
        if tools and os.getenv('OPENAI_TOOL_REASONING_EFFORT'):values['reasoning_effort']=os.environ['OPENAI_TOOL_REASONING_EFFORT']
        if os.getenv('OPENAI_SERVICE_TIER'):values['service_tier']=os.environ['OPENAI_SERVICE_TIER']
        return values

    def critic(self, system: str, data: str, schema: type[T], execute: Callable) -> T:
        if os.getenv('OPENAI_API_MODE')=='responses':return self._responses_critic(system,data,schema,execute)
        self._ensure_state()
        data=self._input(system,data,schema)
        history = [{'role':'user','content':data}]
        model = os.getenv('CRITIC_MODEL') or self.model
        used = 0
        while used < 1 and self.remaining() > .1 and self._tools_left > 0:
            response = self._request([model],lambda name:self.client.chat.completions.create(timeout=self._timeout(),model=name,messages=[{'role':'system','content':system},*history],
                tools=[{'type':'function','function':tool} for tool in TOOLS],tool_choice='required' if used == 0 else 'auto',**self._remote_options(tools=True)))
            message = response.choices[0].message
            history.append(message.model_dump(exclude_none=True))
            if not message.tool_calls:
                break
            for call in message.tool_calls:
                if used < 1 and self._consume_tool():
                    used += 1
                    try:
                        args = json.loads(call.function.arguments)
                    except (ValueError,TypeError):
                        args = None
                    answer = execute(call.function.name,args)
                else:
                    answer = {'error':'Лимит чтений этого замечания исчерпан.'}
                history.append({'role':'tool','tool_call_id':call.id,'content':frame(answer)})
        if not used:
            if self._tools_left<=0: raise ToolLimitError('Критик: общий лимит инструментов исчерпан.')
            raise ToolsUnsupportedError('Модель не использовала читающие инструменты при обязательном tool_choice.')
        self.passport.notes.append(f'Критик: {used} вызовов читающих инструментов (лимит {TOOL_LIMIT}).')
        history.append({'role':'user','content':'Заверши: решение по каждому замечанию по JSON-схеме.'})
        return self._json(system,history,schema,model)


    def _responses_options(self):
        options={'store':False,'include':['reasoning.encrypted_content']}
        if os.getenv('OPENAI_MAX_COMPLETION_TOKENS'):options['max_output_tokens']=int(os.environ['OPENAI_MAX_COMPLETION_TOKENS'])
        if os.getenv('OPENAI_REASONING_EFFORT'):options['reasoning']={'effort':os.environ['OPENAI_REASONING_EFFORT']}
        if os.getenv('OPENAI_SERVICE_TIER'):options['service_tier']=os.environ['OPENAI_SERVICE_TIER']
        return options

    def _responses_json(self,system,history,schema,model):
        def call(name):
            messages=[{**m,'content':self._input(system,m['content'],schema)} if isinstance(m,dict) and m.get('role')=='user' and isinstance(m.get('content'),str) else m for m in history]
            return self.client.responses.create(model=name,input=messages,instructions=system,timeout=self._timeout(),text={'format':{'type':'json_schema','name':schema.__name__,'schema':compact_schema(schema,strict=True),'strict':True}},**self._responses_options())
        return self._typed([model],call,schema,lambda r:r.output_text)

    def _responses_critic(self,system,data,schema,execute):
        self._ensure_state()
        history=[{'role':'user','content':self._input(system,data,schema)}];model=os.getenv('CRITIC_MODEL') or self.model
        tools=[{'type':'function',**tool,'parameters':{**tool['parameters'],'additionalProperties':False},'strict':True} for tool in TOOLS]
        if self._tools_left<=0:raise ToolLimitError('Общий лимит инструментов исчерпан.')
        response=self._request([model],lambda name:self.client.responses.create(model=name,input=history,instructions=system,timeout=self._timeout(),tools=tools,tool_choice='required',**self._responses_options()))
        history.extend(response.output);calls=[item for item in response.output if item.type=='function_call'];used=0
        for call in calls:
            if used<1 and self._consume_tool():
                used+=1
                try:args=json.loads(call.arguments)
                except ValueError:args=None
                answer=execute(call.name,args)
            else:answer={'error':'Лимит чтений исчерпан.'}
            history.append({'type':'function_call_output','call_id':call.call_id,'output':frame(answer)})
        if not used:
            if self._tools_left<=0:raise ToolLimitError('Общий лимит инструментов исчерпан.')
            raise ToolsUnsupportedError('Модель не использовала читающие инструменты.')
        self.passport.notes.append(f'Критик: число чтений через Responses API — {used}.')
        history.append({'role':'user','content':'Заверши проверку: структурированное решение по каждому кандидату, без новых инструментов.'})
        return self._responses_json(system,history,schema,model)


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
