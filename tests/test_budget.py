import logging
from types import SimpleNamespace as NS
from tz_review import api
from tz_review.diagnostics import read_diagnostics
from tz_review.llm import OpenAICompatProvider,BudgetExceededError
from tests.test_pipeline import FakeProvider,make_input
from tests.fixtures import fake_result


def test_price_blocked_baseline_is_partial_logs_and_counts_every_skipped_fragment(tmp_path,monkeypatch,caplog):
    monkeypatch.setenv('OPENAI_API_MODE','responses');monkeypatch.setenv('OPENAI_PRICE_INPUT','2');monkeypatch.setenv('OPENAI_PRICE_OUTPUT','10')
    monkeypatch.setenv('TZ_REVIEW_MAX_COST_USD','0.10');monkeypatch.setenv('TZ_REVIEW_PARALLELISM','1')
    monkeypatch.delenv('TZ_REVIEW_OFFLINE',raising=False)
    source=tmp_path/'spec.md';source.write_text('\n\n'.join(f'REQ-{i}. Сохранить запись.' for i in range(1,5)))
    monkeypatch.setattr('tz_review.narrow.chunks',lambda blocks,*args:[[b] for b in blocks])
    sent=[]
    def create(**kwargs):
        sent.append(kwargs)
        return NS(id='r1',model='paid-model',output_text='{"issues":[]}',output=[],usage=NS(input_tokens=1000,output_tokens=1800,input_tokens_details=NS(cached_tokens=0)))
    def provider(passport):
        p=OpenAICompatProvider.__new__(OpenAICompatProvider);p.passport=passport;p.model='paid-model';p.client=NS(responses=NS(create=create));p._ensure_state();return p
    monkeypatch.setattr('tz_review.pipeline.get_provider',provider)
    with caplog.at_level(logging.INFO,logger='tz_review'):result=api.review(str(source),baseline=True)
    assert len(sent)==1 and result.passport.llm_calls==1 and result.passport.status=='partial'
    d=read_diagnostics(result.passport)
    assert d['cost_skipped_calls']==3 and set(d['cost_skipped_stages'])=={'S2','S3','S4'}
    skipped=[x for x in d['passes'] if x.get('reason')=='cost_limit']
    assert len(skipped)==3 and all(x['checked']==0 and x['missing_items']==1 and x['status']=='skipped' for x in skipped)
    assert 'Проход S2: проверено 0; пропущено 1' in caplog.text
    assert 'статус partial' in caplog.text and result.verdict.development=='no'


def test_price_blocked_critic_is_partial_and_names_the_batch(tmp_path,monkeypatch,caplog):
    class CriticBlocked(FakeProvider):
        def critic(self,*args,**kwargs):raise BudgetExceededError('Достигнут денежный бюджет API; следующий вызов не выполнен.')
    monkeypatch.delenv('TZ_REVIEW_OFFLINE',raising=False)
    monkeypatch.setattr('tz_review.pipeline.get_provider',CriticBlocked)
    with caplog.at_level(logging.INFO,logger='tz_review'):result=api.review(str(make_input(tmp_path)))
    assert result.passport.status=='partial'
    d=read_diagnostics(result.passport)
    assert d['critic_skipped'] and d['critic_skipped'][0]['pass']=='K1'
    assert 'Критик K1: пропущено' in caplog.text and 'критик K1' in ' '.join(d['cost_skipped_stages'])


def test_old_saved_complete_with_price_skips_replays_as_partial_without_new_calls(tmp_path):
    from tz_review.replay import replay_review
    r=fake_result();r.passport.status='complete';r.passport.llm_calls=1
    r.passport.notes=['Проход S2 не выполнен после повторов: Достигнут денежный бюджет API; следующий вызов не выполнен.']
    path=tmp_path/'run.json';path.write_text(r.model_dump_json())
    replay=replay_review(path,presentation_only=True)
    assert replay.passport.status=='partial' and replay.passport.llm_calls==1
    assert replay.findings==r.findings
    assert read_diagnostics(replay.passport)['status_before_cost_correction']=='complete'


def test_business_text_about_a_monetary_budget_does_not_mark_run_partial():
    from tz_review.budget import apply_budget_status
    r=fake_result();r.passport.status='complete'
    r.passport.notes=['Критик: F-01 → keep/supported; денежный бюджет покупки не определён.']
    assert not apply_budget_status(r.passport) and r.passport.status=='complete'
