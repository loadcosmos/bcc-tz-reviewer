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
