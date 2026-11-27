from types import SimpleNamespace as NS

import pytest
from google.genai import types

from tz_review.llm import GeminiProvider, OpenAICompatProvider, ToolsUnsupportedError
from tz_review.schemas import Criticism
from tests.test_pipeline import passport,analysis


class APIError(Exception):
    def __init__(self,code,message='failed'):
        super().__init__(message); self.code=code


def response(text='{}',content=None):
    return NS(text=text,model_version='actual-version',response_id='response-123',usage_metadata=NS(prompt_token_count=10,candidates_token_count=5,thoughts_token_count=2),candidates=[NS(content=content)])


def test_503_retries_then_falls_back_and_counts(monkeypatch):
    provider=GeminiProvider.__new__(GeminiProvider)
    provider.passport=passport()
    sleeps=[]; calls=[]
    monkeypatch.setattr('tz_review.llm.time.sleep',sleeps.append)
    def call(model):
        calls.append(model)
        if model=='primary': raise APIError(503)
        return response()
    provider._request(['primary','fallback'],call)
    assert calls==['primary']*2+['fallback']
    assert sleeps==[1]
    assert provider.passport.fallbacks_used==['fallback']
    assert provider.passport.llm_calls==3
    assert provider.passport.tokens_in==10
    assert provider.passport.tokens_out==7
    assert provider.passport.model_version=='actual-version'
    assert any('response-123' in n for n in provider.passport.notes)


def test_404_immediately_falls_back(monkeypatch):
    provider=GeminiProvider.__new__(GeminiProvider); provider.passport=passport()
    def call(model):
        if model=='missing': raise APIError(404)
        return response()
    provider._request(['missing','fallback'],call)
    assert provider.passport.llm_calls==2


def test_gemini_critic_preserves_content_signatures_and_call_id(monkeypatch):
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p.types=types; p.model='primary'; p.fallbacks=[]
    signed=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name='get_block',args={'id':'B001'},id='call-a'),thought_signature=b'opaque-signature')])
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        if len(calls)==1: return response(content=signed)
        if len(calls)==2: return response(content=types.Content(role='model',parts=[types.Part.from_text(text='Готово')]))
        return response(text='{"decisions":[]}')
    p.client=NS(models=NS(generate_content=generate))
    monkeypatch.delenv('CRITIC_MODEL',raising=False)
    result=p.critic('system','data',Criticism,lambda name,args:{'blocks':[]})
    assert result.decisions==[]
    assert any(c is signed for c in calls[1]['contents'])
    fr=[part.function_response for content in calls[1]['contents'] for part in content.parts if part.function_response][0]
    assert fr.id=='call-a'
    config=calls[-1]['config'].model_dump(exclude_none=True)
    assert 'temperature' not in config and 'top_p' not in config and 'top_k' not in config
    assert config['response_mime_type']=='application/json'


def test_openai_structured_interface_uses_json_schema(monkeypatch):
    p=OpenAICompatProvider.__new__(OpenAICompatProvider); p.passport=passport(); p.model='bank-model'
    calls=[]
    out=NS(model='bank-v1',id='bank-123',usage=NS(prompt_tokens=3,completion_tokens=4),choices=[NS(message=NS(content=analysis().model_dump_json()))])
    def create(**kwargs): calls.append(kwargs); return out
    p.client=NS(chat=NS(completions=NS(create=create)))
    from tz_review.schemas import Analysis
    p.structured('system','data',Analysis)
    assert calls[0]['response_format']['type']=='json_schema'
    assert p.passport.model_version=='bank-v1'
    assert p.passport.llm_calls==1


def test_tool_unsupported_is_classified_without_exposing_error_body():
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport()
    def call(model): raise APIError(400,'tool_choice not supported; SECRET-EXAMPLE')
    with pytest.raises(ToolsUnsupportedError) as exc:
        p._request(['primary'],call)
    assert 'SECRET' not in str(exc.value)
    assert 'SECRET' not in str(p.passport.notes)


def test_compact_schema_keeps_fields_named_title():
    from tz_review.schemas import Analysis
    from tz_review.llm import compact_schema
    schema=compact_schema(Analysis)
    assert 'title' in schema['$defs']['FindingDraft']['properties']
    def verify(node):
        if isinstance(node,dict):
            if node.get('type')=='object':
                assert set(node.get('required',[])) <= set(node.get('properties',{}))
            for v in node.values(): verify(v)
        elif isinstance(node,list):
            for v in node: verify(v)
    verify(schema)


def test_critic_never_executes_more_than_15_tools(monkeypatch):
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p.types=types; p.model='primary'; p.fallbacks=[]
    content=types.Content(role='model',parts=[types.Part(function_call=types.FunctionCall(name='get_block',args={'id':'B001'},id=f'c{i}'),thought_signature=b'opaque') for i in range(20)])
    count=0
    def generate(**kwargs):
        nonlocal count
        count+=1
        return response(content=content) if count==1 else response('{"decisions":[]}')
    p.client=NS(models=NS(generate_content=generate))
    executed=[]
    p.critic('sys','data',Criticism,lambda n,a:executed.append(n) or {})
    assert 0<len(executed)<=15


def test_fallback_is_retained_for_later_turns(monkeypatch):
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport()
    monkeypatch.setattr('tz_review.llm.time.sleep',lambda seconds:None)
    calls=[]
    def call(model):
        calls.append(model)
        if model=='primary': raise APIError(503)
        return response()
    p._request(['primary','working'],call)
    p._request(['primary','working'],call)
    assert calls==['primary']*2+['working','working']
    assert p.passport.fallbacks_used==['working']


def test_one_invalid_json_item_does_not_discard_valid_items():
    from tz_review.schemas import Analysis
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p._ensure_state()
    value=analysis().model_dump()
    bad=dict(value['findings'][0]); bad['severity']='not-valid'
    value['findings'].append(bad)
    import json
    parsed=p._parse(json.dumps(value),Analysis)
    assert len(parsed.findings)==1
    assert any('findings №2' in note for note in p.passport.notes)


def test_openai_without_structured_output_repairs_text_json():
    from tz_review.schemas import BinaryBatch
    p=OpenAICompatProvider.__new__(OpenAICompatProvider); p.passport=passport(); p.model='bank'
    calls=[]
    out=NS(model='bank',id='reply-2',usage=NS(prompt_tokens=40,completion_tokens=20),choices=[NS(message=NS(content="```json\n[{'id':'R-01','answer':'да','quote':'текст','reason':'проверяемо'}]\n```"))])
    def create(**kwargs):
        calls.append(kwargs)
        if len(calls)==1: raise APIError(400,'response_format json_schema not supported')
        return out
    p.client=NS(chat=NS(completions=NS(create=create)))
    result=p.structured('system','data',BinaryBatch)
    assert result.results[0].answer=='yes'
    assert 'response_format' in calls[0] and 'response_format' not in calls[1]
    assert p._repaired_ids=={'reply-2'}


def test_429_keeps_serial_mode_and_honors_retry_delay(monkeypatch):
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport()
    calls=[]; sleeps=[]
    monkeypatch.setattr('tz_review.llm.time.sleep',sleeps.append)
    def call(model):
        calls.append(model)
        if len(calls)==1:
            error=APIError(429); error.details={'error':{'details':[{'retryDelay':'7s'}]}}
            raise error
        return response()
    p._request(['gemini-3.5-flash-lite'],call)
    assert p._serialized is True
    assert any(duration>6.8 for duration in sleeps)
    assert len(calls)==2
