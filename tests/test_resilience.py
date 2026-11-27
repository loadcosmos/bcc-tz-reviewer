from types import SimpleNamespace as NS
from tz_review.models import Block,Question,Requirement
from tz_review.schemas import BinaryBatch
from tz_review.document import DocumentStore
from tz_review.candidates import requirement_candidates,contradiction_groups
from tz_review.auditing import audit_batch
from tz_review.validation import ensure_questions
from tests.test_pipeline import passport,analysis


def test_queued_request_obeys_retry_after_arriving_during_wait(monkeypatch):
    from tz_review.llm import Provider
    clock=[0.0]; starts=[]
    monkeypatch.setattr('tz_review.llm.time.monotonic',lambda:clock[0])
    p=Provider(passport()); p._next_start['model']=1
    def sleep(duration):
        clock[0]+=duration
        if clock[0]==1: p._pause_by_model['model']=9
    monkeypatch.setattr('tz_review.llm.time.sleep',sleep)
    p._usage=lambda response,model:None
    p._request(['model'],lambda model:starts.append(clock[0]) or NS())
    assert starts==[9]
    assert p.passport.llm_calls==1


def test_twelve_open_questions_keep_blocker_and_answer_history():
    from tz_review.validation import validate_analysis
    blocks=[Block(id='B002',section='Правила',kind='paragraph',text='REQ-1: выполнить быстро.')]
    _,findings,_,_=validate_analysis(analysis(),blocks,[])
    questions=[]
    for i in range(15):
        f=findings[0].model_copy(deep=True,update={'id':f'F-{i:02d}','title':f'Разный вопрос {i}','category':'question','severity':'high' if i==14 else 'low'})
        if i==0: many=[]
        many.append(f)
    questions.append(Question(id='Q-old',blocking=False,text='Предыдущий вопрос',options=['А','Б'],impact='Приёмка',block_ids=['B002'],finding_ids=['F-00'],answer='А'))
    ensure_questions(many,questions)
    assert len([q for q in questions if not q.answer])==12
    assert any(q.blocking and 'F-14' in q.finding_ids for q in questions)
    assert any(q.id=='Q-old' and q.answer=='А' for q in questions)
    ids=[q.id for q in questions]
    ensure_questions(many,questions)
    assert [q.id for q in questions]==ids


def test_document_author_is_context_but_http_method_is_requirement():
    blocks=[Block(id='B001',section='Общие параметры',kind='table_row',text='Поле: **Author** | Значение: Автор примера'),
        Block(id='B002',section='Общие параметры',kind='table_row',text='Поле: **REST type** | Значение: POST')]
    assert [r.block_ids for r in requirement_candidates(blocks)]==[['B002']]
    assert requirement_candidates(blocks[:1])==[]


def test_type_declaration_has_no_actor_or_failure_action():
    block=Block(id='B001',section='API / Параметры',kind='table_row',text='Имя: requestId | Тип: string | Обязательность: да | Описание: до 64 символов')
    store=DocumentStore([block]); reqs=[Requirement(id='R-01',summary=block.text,block_ids=[block.id])]
    provider=NS(structured=lambda *args:(_ for _ in ()).throw(AssertionError('декларация не запускает действие')))
    for field in ('failure','trigger'):
        result,rows,missing=audit_batch(provider,store,reqs,field)
        assert not result.findings and missing==0 and rows[0]['status']=='not_applicable'
        assert rows[0]['evaluated_by']=='code'


def test_common_column_headers_do_not_hide_numeric_conflict_or_quantifier_pair():
    blocks=[Block(id='B001',section='Требования',kind='paragraph',text='REQ-1. Температура камеры от 10 до 20 градусов.'),
        Block(id='B002',section='Критерии приёмки',kind='table_row',text='Условие: Температура камеры 25 градусов | Результат: принимается'),
        Block(id='B003',section='Журнал',kind='paragraph',text='Для каждого события записывается уведомление оператора.'),
        Block(id='B004',section='Журнал',kind='paragraph',text='Не более одного уведомления оператора в час для события.')]
    blocks += [Block(id=f'B{i:03d}',section='Критерии приёмки',kind='table_row',text=f'Условие: файл {i} | Действие: просмотр | Результат: отображён') for i in range(5,20)]
    pairs={frozenset(g['block_ids']) for g in contradiction_groups(blocks)}
    assert frozenset({'B001','B002'}) in pairs
    assert frozenset({'B003','B004'}) in pairs


def test_all_omitted_audit_items_are_not_a_successful_analysis():
    from tz_review.focused import focused_analysis
    block=Block(id='B001',section='Требования',kind='paragraph',text='REQ-1. Система должна сохранить запись.')
    p=passport(); provider=NS(structured=lambda *args,**kwargs:BinaryBatch(results=[]),passport=p)
    _,available=focused_analysis(provider,DocumentStore([block]),[],p)
    assert not available
    assert any(n.startswith('Невыполнены проходы:') for n in p.notes)


def test_document_requirement_ids_are_copied_only_from_the_actual_prefix():
    blocks=[Block(id='B001',section='Правила',kind='paragraph',text='- **REQ-12.** Система должна сохранить запись.'),
        Block(id='B002',section='Правила',kind='paragraph',text='Система должна журналировать ссылку на REQ-12.')]
    reqs=requirement_candidates(blocks)
    assert reqs[0].doc_id=='REQ-12'
    assert reqs[1].doc_id is None


def test_each_requirement_receives_its_own_relevant_definition_without_duplicate_summary():
    from tz_review.auditing import audit_payload
    blocks=[Block(id='B001',section='Правила',kind='paragraph',text='REQ-1. Для Сапфира проверить порог.'),
        Block(id='B002',section='Правила',kind='paragraph',text='REQ-2. Для Янтаря проверить порог.'),
        Block(id='C001',section='Глоссарий',kind='paragraph',source='glossary.yaml',text='Сапфир — уровень с порогом 10.'),
        Block(id='C002',section='Глоссарий',kind='paragraph',source='glossary.yaml',text='Янтарь — уровень с порогом 20.')]
    store=DocumentStore(blocks); reqs=requirement_candidates(blocks)
    data,size=audit_payload(store,reqs,'bounds_units')
    assert {b['id'] for b in data['supporting_blocks']}=={'C001','C002'}
    assert all('summary' not in r for r in data['requirements'])
    assert size<16000


def test_production_placeholder_is_not_required_at_explicit_development_stage():
    from tz_review.linting import lint
    stage=Block(id='B001',section='Стадия документа',kind='paragraph',text='Черновик для разработки')
    placeholders=[Block(id='B002',section='API',kind='table_row',text='Prod URL: —'),
        Block(id='B003',section='API',kind='table_row',text='Swagger: —')]
    assert len(lint(placeholders))==2
    findings=lint([stage,*placeholders])
    assert len(findings)==1 and findings[0].evidence[0].block_id=='B003'


def test_day_long_retry_after_fails_over_without_spending_run_budget(monkeypatch):
    from tz_review.llm import Provider
    class Quota(Exception):
        status_code=429
        response=NS(headers={'Retry-After':'86400'})
    p=Provider(passport());p._usage=lambda response,model:None;calls=[]
    monkeypatch.setattr('tz_review.llm.time.sleep',lambda duration:(_ for _ in ()).throw(AssertionError('не ждать суточную квоту')))
    def call(model):
        calls.append(model)
        if model=='quota': raise Quota()
        return NS()
    p._request(['quota','spare'],call)
    assert calls==['quota','spare']
    assert 'quota' in p._unavailable and p.passport.fallbacks_used==['spare']
    assert any('без ожидания' in n for n in p.passport.notes)


def test_already_queued_request_does_not_call_a_banned_model(monkeypatch):
    from tz_review.llm import Provider
    clock=[0.0];starts=[]
    monkeypatch.setattr('tz_review.llm.time.monotonic',lambda:clock[0])
    p=Provider(passport());p._usage=lambda response,model:None;p._next_start['quota']=1
    def sleep(duration):
        clock[0]+=duration;p._unavailable.add('quota');p._pause_by_model['quota']=86400
    monkeypatch.setattr('tz_review.llm.time.sleep',sleep)
    p._request(['quota','spare'],lambda model:starts.append(model) or NS())
    assert starts==['spare'] and p.passport.llm_calls==1


def test_cloud_batches_pack_actual_questions_after_code_na(monkeypatch):
    import json
    from tz_review.focused import focused_analysis
    from tz_review.schemas import BinaryResult
    monkeypatch.setenv('TZ_REVIEW_BATCH_SIZE','8')
    monkeypatch.setattr('tz_review.candidates.contradiction_groups',lambda blocks:[])
    blocks=[]
    for i in range(16):
        text=f'REQ-{i}. Система должна сохранить запись.' if i%4==0 else f'Имя: p{i} | Тип: string | Описание: строка до 64 символов'
        blocks.append(Block(id=f'B{i:03d}',section='Требования / Параметры',kind='paragraph' if i%4==0 else 'table_row',text=text))
    p=passport();calls=[]
    def structured(system,data,schema):
        payload=json.loads(data.splitlines()[1]);reqs=payload['requirements'];calls.append((payload['property'],len(reqs)))
        return BinaryBatch(results=[BinaryResult(requirement_id=r['id'],answer='yes',quote='строка',reason='Однозначно') for r in reqs])
    _,available=focused_analysis(NS(passport=p,structured=structured),DocumentStore(blocks),[],p)
    assert available and len(calls)==10
    assert all(count<=8 for _,count in calls)
    assert sorted((field,count) for field,count in calls if field in {'failure','trigger'})==[('failure',4),('trigger',4)]


def test_expired_critic_budget_is_not_misreported_as_missing_tool_support():
    import pytest,time
    from tz_review.llm import GeminiProvider,ProviderError,ToolsUnsupportedError
    p=GeminiProvider.__new__(GeminiProvider);p.passport=passport();p._ensure_state();p._deadline=time.monotonic()-1
    with pytest.raises(ProviderError,match='бюджет') as error:
        p.critic('Проверка','данные',BinaryBatch,lambda *args:None)
    assert not isinstance(error.value,ToolsUnsupportedError)
