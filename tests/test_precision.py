import json,sys
from pathlib import Path
from types import SimpleNamespace as NS
from tz_review.models import Block,Requirement
from tz_review.schemas import BinaryBatch,BinaryResult
from tz_review.document import DocumentStore
from tz_review.auditing import audit_batch
from tz_review.precision import short_fragment,summary_questions
from tests.test_pipeline import passport,analysis


def provider(answer,quote,reason,second_quote=''):
    return NS(passport=passport(),repair=lambda *a,**k:None,structured=lambda *a,**k:BinaryBatch(results=[BinaryResult(requirement_id='R-01',answer=answer,quote=quote,reason=reason,second_quote=second_quote)]))


def test_fragment_is_short_literal_source_and_can_repair_small_typo():
    source='Сервис должен быстро сохранять запись клиента.'
    got=short_fragment(source,'быстро сохранят запись')
    assert got in source and got and len(got.split())<=12
    assert short_fragment(source,'телепортация предметов невозможна')==''
    assert len(short_fragment(' '.join(['слово']*20),' '.join(['слово']*20)).split())==12


def test_generic_error_response_stays_in_table_and_becomes_one_group_question():
    block=Block(id='B001',section='Требования',kind='paragraph',text='REQ-1. Система должна сохранить запись.')
    req=Requirement(id='R-01',doc_id='REQ-1',summary=block.text,block_ids=[block.id]);store=DocumentStore([block])
    out,rows,_=audit_batch(provider('unknown','Система должна сохранить запись','Поведение при ошибке не описано.'),store,[req],'failure')
    assert not out.findings and rows[0]['status']=='unknown' and not rows[0]['promoted']
    req2=req.model_copy(update={'id':'R-02','doc_id':'REQ-2'});questions=[]
    summary_questions([{'requirement_id':r.id,'failure':rows[0]} for r in (req,req2)],[req,req2],questions,[],[block])
    assert len(questions)==1 and 'REQ-1' in questions[0].text and 'REQ-2' in questions[0].text


def test_vague_word_has_verified_fragment_and_is_a_finding():
    b=Block(id='B001',section='Требования',kind='paragraph',text='REQ-1. Сервис должен быстро сохранять запись.')
    req=Requirement(id='R-01',summary=b.text,block_ids=[b.id]);out,rows,_=audit_batch(provider('no','быстро','Не задан измеримый предел слова быстро.'),DocumentStore([b]),[req],'verifiability')
    assert len(out.findings)==1 and out.findings[0].fragments=={'B001':'быстро'}


def test_reference_to_other_requirement_is_pair_not_undefined_term():
    bs=[Block(id='B001',section='Требования',kind='paragraph',text='REQ-1. Для каждого события отправить сообщение.'),Block(id='B002',section='Требования',kind='paragraph',text='REQ-2. Отправлять сообщение не более одного раза в час.')]
    req=Requirement(id='R-01',doc_id='REQ-1',summary=bs[0].text,block_ids=['B001'])
    out,rows,_=audit_batch(provider('no','Для каждого события','Противоречит REQ-2 при тех же событиях.'),DocumentStore(bs),[req],'terms')
    assert out.findings[0].kind=='contradiction' and out.findings[0].block_ids==['B001','B002']


def test_non_atomic_is_improvement_never_a_defect():
    from tz_review.validation import validate_analysis
    a=analysis();a.findings[0].kind='non_atomic';a.findings[0].severity='high'
    _,fs,_,_=validate_analysis(a,[Block(id='B002',section='Правила',kind='paragraph',text='REQ-1: выполнить быстро.')],[])
    assert fs[0].category=='improvement' and fs[0].severity=='low'


def test_language_retry_once_and_raw_responses_are_retained():
    from tz_review.llm import Provider
    p=Provider(passport());calls=[]
    bodies=[{'results':[{'requirement_id':'R-01','answer':'no','quote':'быстро','reason':'Error behavior is absent.'}]},{'results':[{'requirement_id':'R-01','answer':'no','quote':'быстро','reason':'Не задан измеримый предел.'}]}]
    def request(models,call):
        calls.append(1);return NS(id=str(len(calls)),body=json.dumps(bodies[len(calls)-1]))
    p._request=request
    got=p._typed(['model'],lambda name:None,BinaryBatch,lambda response:response.body)
    assert len(calls)==2 and got.results[0].reason=='Не задан измеримый предел.'
    assert len(p._raw_records)==2 and any('повторная просьба' in n for n in p.passport.notes)


def test_replay_never_calls_provider_or_reads_original_document(tmp_path,monkeypatch):
    from tz_review.replay import replay_review
    from tz_review.api import review,save
    monkeypatch.setenv('TZ_REVIEW_OFFLINE','1')
    doc=tmp_path/'example.md';doc.write_text('# Пример\n\nREQ-1. Система должна быстро сохранять запись.')
    result=review(str(doc));save(result,str(tmp_path/'run.md'));doc.unlink()
    monkeypatch.setattr('tz_review.pipeline.get_provider',lambda *args:(_ for _ in ()).throw(AssertionError('без модели')))
    replay=replay_review(tmp_path/'run.json')
    assert replay.passport.llm_calls==0 and replay.passport.sha256==result.passport.sha256
    assert any('REPLAY' in n for n in replay.passport.notes)


def test_currency_cap_blocks_the_next_request_before_sending(monkeypatch):
    import pytest
    from tz_review.llm import Provider,ProviderError
    monkeypatch.setenv('OPENAI_PRICE_INPUT','2');monkeypatch.setenv('OPENAI_PRICE_OUTPUT','10');monkeypatch.setenv('TZ_REVIEW_MAX_COST_USD','0.001')
    p=Provider(passport())
    with pytest.raises(ProviderError,match='денежный бюджет'):
        p._request(['model'],lambda name:pytest.fail('запрос за бюджет не отправлять'))
    assert p.passport.llm_calls==0


def test_openai_cost_uses_cached_input_discount_and_completion_usage(monkeypatch):
    import pytest
    from tz_review.llm import OpenAICompatProvider
    monkeypatch.setenv('OPENAI_PRICE_INPUT','2');monkeypatch.setenv('OPENAI_PRICE_CACHED','0.1');monkeypatch.setenv('OPENAI_PRICE_OUTPUT','10')
    p=OpenAICompatProvider.__new__(OpenAICompatProvider);p.passport=passport();p._ensure_state()
    p._usage(NS(model='gpt-6.2-sol',id='response',service_tier='default',usage=NS(prompt_tokens=1000,completion_tokens=200,prompt_tokens_details=NS(cached_tokens=400))),'gpt-6.2-sol')
    assert p._usage_cost_usd==pytest.approx(.00324)
    assert p.passport.tokens_in==1000 and p.passport.tokens_out==200


def test_progress_logging_uses_filename_without_personal_path(tmp_path,monkeypatch,caplog):
    import logging
    from tz_review.api import review
    folder=tmp_path/'PERSONAL_PATH';folder.mkdir();doc=folder/'spec.md';doc.write_text('# Пример\n\nREQ-1. Выполнить быстро.')
    monkeypatch.setenv('TZ_REVIEW_OFFLINE','1')
    with caplog.at_level(logging.INFO,logger='tz_review'):review(str(doc))
    assert 'spec.md' in caplog.text and 'PERSONAL_PATH' not in caplog.text


def test_responses_critic_preserves_reasoning_items_and_accounts_usage(monkeypatch):
    from tz_review.llm import OpenAICompatProvider
    from tz_review.schemas import CriticReply
    monkeypatch.setenv('OPENAI_API_MODE','responses');monkeypatch.setenv('OPENAI_REASONING_EFFORT','low')
    p=OpenAICompatProvider.__new__(OpenAICompatProvider);p.passport=passport();p.model='model';p._ensure_state();calls=[]
    thought=NS(type='reasoning',encrypted_content='opaque');tool=NS(type='function_call',call_id='c1',name='get_block',arguments='{"id":"B001"}')
    usage=NS(input_tokens=10,output_tokens=5,input_tokens_details=NS(cached_tokens=0))
    replies=[NS(id='r1',model='model',usage=usage,output=[thought,tool]),NS(id='r2',model='model',usage=usage,output_text=json.dumps({'decision':'keep','reason':'supported','note':'Обоснование подтверждено текстом.','counter_block_ids':[],'counterexample_scenario':None,'duplicate_of':None}))]
    def create(**kwargs):calls.append(kwargs);return replies.pop(0)
    p.client=NS(responses=NS(create=create));executed=[]
    p.critic('Проверка','данные',CriticReply,lambda name,args:executed.append((name,args)) or {'ok':True})
    assert calls[1]['input'][1] is thought and calls[1]['input'][2] is tool
    assert executed==[('get_block',{'id':'B001'})] and p.passport.llm_calls==2
    assert p.passport.tokens_in==20 and p.passport.tokens_out==10
    assert calls[0]['store'] is False
