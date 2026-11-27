from concurrent.futures import ThreadPoolExecutor
import time
from types import SimpleNamespace as NS
import pytest

from tz_review.focused import merge_passes,section_chunks
from tz_review.models import Block
from tz_review.llm import GeminiProvider,ModelUnavailable,ProviderError
from tests.test_pipeline import analysis,passport
from tests.test_providers import APIError,response


def test_focus_merge_maps_local_ids_and_deduplicates_by_blocks_and_kind():
    first=analysis()
    second=analysis()
    second.findings[0].title='Другой заголовок той же проблемы'
    second.findings[0].rationale='Независимое обоснование'
    merged=merge_passes([first,second])
    assert len(merged.requirements)==1
    assert len(merged.findings)==1
    assert merged.findings[0].requirement_ids==['R-01']
    assert 'Независимое обоснование' in merged.findings[0].rationale


def test_section_partition_keeps_all_blocks_once():
    blocks=[Block(id=f'B{i:03d}',section=f'ТЗ / Раздел {i//3}',kind='paragraph',text='Требование. '*400) for i in range(12)]
    chunks=section_chunks(blocks)
    assert len(chunks)>1
    assert [b.id for chunk in chunks for b in chunk]==[b.id for b in blocks]


def test_auto_probe_skips_two_unavailable_models(monkeypatch):
    from google import genai
    monkeypatch.setenv('GEMINI_API_KEY','test')
    monkeypatch.delenv('GEMINI_MODEL',raising=False)
    monkeypatch.delenv('GEMINI_FALLBACK_MODELS',raising=False)
    monkeypatch.setattr('tz_review.llm.time.sleep',lambda duration:None)
    calls=[]
    def generate(**kwargs):
        calls.append(kwargs)
        if kwargs['model']=='gemini-4-hydrogen': raise APIError(503)
        if kwargs['model']=='gemini-3.8-flash': raise APIError(429)
        return response('OK')
    monkeypatch.setattr(genai,'Client',lambda **kwargs:NS(models=NS(generate_content=generate)))
    provider=GeminiProvider(passport())
    assert provider.model=='gemini-3.5-flash-lite'
    assert [c['model'] for c in calls]==['gemini-4-hydrogen']*2+['gemini-3.8-flash']*2+['gemini-3.5-flash-lite']
    assert all(c['config'].http_options.timeout<=15000 for c in calls)
    assert provider.passport.fallbacks_used==['gemini-3.5-flash-lite']


def test_explicit_model_is_hard_choice_without_probes(monkeypatch):
    from google import genai
    monkeypatch.setenv('GEMINI_API_KEY','test'); monkeypatch.setenv('GEMINI_MODEL','chosen-model')
    monkeypatch.setattr(genai,'Client',lambda **kwargs:NS())
    provider=GeminiProvider(passport())
    assert provider.model=='chosen-model' and provider.fallbacks==[]
    assert provider.passport.llm_calls==0


def test_expired_budget_never_sends_another_request():
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p._ensure_state(); p._deadline=time.monotonic()-1
    with pytest.raises(ProviderError,match='бюджет'):
        p._request(['model'],lambda model:pytest.fail('network must not run'))
    assert p.passport.llm_calls==0


def test_parallel_requests_do_not_retry_a_failed_model_more_than_twice(monkeypatch):
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p._ensure_state()
    monkeypatch.setattr('tz_review.llm.time.sleep',lambda duration:None)
    def bad(model): raise APIError(503)
    def request():
        with pytest.raises(ModelUnavailable): p._request(['bad'],bad)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _:request(),range(3)))
    assert p.passport.llm_calls==2


def test_inflight_failures_reserve_retry_budget(monkeypatch):
    import threading
    p=GeminiProvider.__new__(GeminiProvider); p.passport=passport(); p._ensure_state()
    barrier=threading.Barrier(2)
    lock=threading.Lock(); calls=[]
    monkeypatch.setattr('tz_review.llm.time.sleep',lambda duration:None)
    def bad(model):
        with lock:
            calls.append(model); number=len(calls)
        if number<=2: barrier.wait(timeout=2)
        raise APIError(503)
    def request():
        with pytest.raises(ModelUnavailable): p._request(['bad'],bad)
    with ThreadPoolExecutor(max_workers=3) as pool:
        list(pool.map(lambda _:request(),range(3)))
    assert calls==['bad','bad']


def test_code_finds_range_against_acceptance_without_hardcoded_domain():
    from tz_review.candidates import contradiction_groups
    blocks=[Block(id='B001',section='Условия',kind='paragraph',text='Температура камеры от 10 до 20 градусов.'),
        Block(id='B002',section='Критерии приёмки',kind='paragraph',text='Температура камеры 25 градусов должна приниматься.'),
        Block(id='B003',section='Другое',kind='paragraph',text='Файл журнала сохраняется в UTF-8.')]
    groups=contradiction_groups(blocks)
    assert any(set(g['block_ids'])=={'B001','B002'} for g in groups)


def test_critic_defined_elsewhere_needs_a_different_existing_block():
    from tests.test_pipeline import analysis
    from tz_review.validation import validate_analysis,apply_criticism
    from tz_review.document import DocumentStore
    from tz_review.schemas import Criticism
    blocks=[Block(id='B002',section='Условия',kind='paragraph',text='REQ-1: обрабатывать быстро.'),Block(id='B003',section='Определения',kind='paragraph',text='Быстро означает не более двух секунд.')]
    _,findings,questions,_=validate_analysis(analysis(),blocks,[])
    store=DocumentStore(blocks); store.read_ids.update({'B002','B003'})
    decision={'finding_id':'F-01','decision':'reject','reason':'defined_elsewhere','note':'Определение найдено','block_ids':['B002']}
    apply_criticism(Criticism.model_validate({'decisions':[decision]}),findings,questions,store)
    assert findings[0].status=='downgraded'
    decision['counter_block_ids']=['B003']
    apply_criticism(Criticism.model_validate({'decisions':[decision]}),findings,questions,store)
    assert findings[0].status=='rejected'
    assert any(e.block_id=='B003' for e in findings[0].evidence)


def test_retry_delay_reads_google_details_and_http_header():
    from tz_review.llm import retry_after_seconds
    error=NS(details={'error':{'details':[{'@type':'type.googleapis.com/google.rpc.RetryInfo','retryDelay':'12.5s'}]}},response=NS(headers={'Retry-After':'8'}))
    assert retry_after_seconds(error)==12.5


def test_contradiction_with_scenario_is_not_rejected_without_counter_block():
    from tz_review.validation import validate_analysis,apply_criticism
    from tz_review.document import DocumentStore
    from tz_review.schemas import Criticism
    blocks=[Block(id='B002',section='Правила',kind='paragraph',text='REQ-1: температура 10 градусов.'),Block(id='B003',section='Приёмка',kind='paragraph',text='Температура 20 градусов обязательна в тех же условиях.')]
    a=analysis(contradiction=True); a.findings[0].block_ids=['B002','B003']; a.findings[0].scenario='В одной камере требуется одновременно 10 и 20 градусов.'; a.findings[0].common_conditions='Одна камера в один момент.'
    _,findings,questions,_=validate_analysis(a,blocks,[])
    store=DocumentStore(blocks); store.read_ids.update({'B002','B003'})
    decision={'finding_id':'F-01','decision':'reject','reason':'no_conflict_scenario','note':'Можно выполнить совместно','block_ids':['B002','B003'],'counterexample_scenario':'В разных камерах разные температуры.'}
    apply_criticism(Criticism.model_validate({'decisions':[decision]}),findings,questions,store)
    assert findings[0].status!='rejected'
