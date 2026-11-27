from tests.fixtures import fake_result
from tz_review.reporting import render_markdown, safe


def test_short_summary_first_and_details_exclude_rejected_and_context():
    result=fake_result();base=result.findings[0]
    result.findings=[
        base.model_copy(update={'id':'F-01','category':'defect','kind':'ambiguity','severity':'low','title':'Слабая находка'}),
        base.model_copy(update={'id':'F-02','category':'missing_context','title':'Нужен полный текст'}),
        base.model_copy(update={'id':'F-03','category':'defect','status':'rejected','title':'Отклонённая находка','critic_note':'Определено в B002.'}),
        base.model_copy(update={'id':'F-04','category':'improvement','kind':'non_atomic','title':'Разделить пункт'}),
        base.model_copy(update={'id':'F-05','category':'defect','kind':'api_contract','severity':'high','title':'Сильная находка'}),
    ]
    result.passport.notes=['Критик: 1 чтений через Responses API.','Критик: F-03 → reject']
    text=render_markdown(result)
    assert text.split('## ')[1].startswith('Коротко')
    summary=text.split('## Коротко',1)[1].split('## Паспорт',1)[0]
    assert len(summary.strip().splitlines())<=15 and '[F-05](#f-05)' in summary
    main=text.split('## Замечания и доказательства',1)[1].split('## Вопросы автору',1)[0]
    assert 'F-02' not in main and 'F-03' not in main and 'F-04' not in main
    assert main.index('F-05')<main.index('F-01') and 'rejected' not in main
    assert '## Проверить по полному тексту' in text and 'Определено в B002.' in text
    passport=text.split('## Паспорт прогона',1)[1].split('Полный журнал',1)[0]
    assert len(passport.strip().splitlines())<=13
    assert '1 чтений' not in text


def test_ampersand_readable_and_html_still_inert():
    assert safe('a&b: c+d')=='a&b: c+d'
    assert safe('<script>&</script>')=='&lt;script&gt;&&lt;/script&gt;'


def test_only_confirmed_defects_are_proven_and_downgrades_follow_confirmed():
    result=fake_result();base=result.findings[0]
    result.findings=[base.model_copy(update={'id':'F-01','category':'defect','status':'confirmed','severity':'low','title':'Подтверждённый дефект'}),base.model_copy(update={'id':'F-02','category':'question','status':'downgraded','severity':'high','title':'Нужно проверить совместимость связанных требований','rationale':'При повторном запросе поведение отличается.','critic_note':'Противоречие не доказано.'}),base.model_copy(update={'id':'F-03','category':'defect','status':'rejected','severity':'high'})]
    text=render_markdown(result);summary=text.split('## Коротко')[1].split('## Паспорт')[0]
    assert '[F-01]' in summary and '[F-02]' not in summary and '[F-03]' not in summary
    assert 'Доказанные дефекты: высоких 0, средних 0, низких 1.' in summary
    assert 'Не доказано, уточнить: 1.' in summary
    main=text.split('## Замечания и доказательства')[1].split('## Вопросы автору')[0]
    assert main.index('### F-01')<main.index('### F-02')
    downgraded=main.split('### F-02')[1]
    assert 'Тяжесть: средняя' in downgraded and 'Противоречие не доказано.' in downgraded
    assert 'Нужно проверить совместимость' not in downgraded


def test_presentation_replay_preserves_every_finding_and_original_cost(tmp_path,monkeypatch):
    from tz_review.replay import replay_review
    from tz_review.diagnostics import read_diagnostics
    result=fake_result();result.passport.llm_calls=17;result.passport.agent_version='cf7415f'
    path=tmp_path/'run.json';path.write_text(result.model_dump_json())
    monkeypatch.setattr('tz_review.pipeline.get_provider',lambda *a:(_ for _ in ()).throw(AssertionError('Без сети')))
    monkeypatch.setattr('tz_review.api._version',lambda:'render-commit')
    replay=replay_review(path,presentation_only=True)
    assert replay.findings==result.findings and replay.questions==result.questions and replay.verdict==result.verdict
    assert replay.blocks==result.blocks and replay.requirements==result.requirements and replay.checklist==result.checklist
    assert replay.passport.llm_calls==17 and replay.passport.agent_version=='render-commit'
    d=read_diagnostics(replay.passport)
    assert d['source_agent_version']=='cf7415f' and d['render_llm_calls']==0
    passport_md=render_markdown(replay).split('## Паспорт прогона',1)[1].split('## Контекст',1)[0]
    assert 'ответы модели получены на cf7415f' in passport_md
    assert 'отчёт пересобран на render-commit' in passport_md and 'Новых сетевых вызовов: 0' in passport_md
