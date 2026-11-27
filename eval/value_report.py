"""Сверка ценности по сохранённым JSON; модель и сеть не используются."""
from collections import Counter
import json
from pathlib import Path

PATHS={
    'dev_agent':'eval/openai-runs/agent-2.json',
    'dev_baseline_1':'eval/openai-runs/baseline-1.json',
    'dev_baseline_2':'eval/openai-runs/baseline-2.json',
    'holdout_agent_1':'eval/holdout/runs/run-1/autopay-tz.report.json',
    'holdout_agent_2':'eval/holdout/runs/run-2/autopay-tz.report.json',
    'holdout_baseline':'eval/holdout/runs/baseline-4/autopay-tz.report.json',
}


def measurements():
    rows={}
    for name,path in PATHS.items():
        run=json.loads(Path(path).read_text());p=run['passport']
        diagnostics=next((json.loads(n.split('=',1)[1]) for n in p['notes'] if n.startswith('TZ_REVIEW_DIAGNOSTICS=')),{})
        statuses=Counter(f['status'] for f in run['findings'])
        candidates=[f for f in run['findings'] if f['source']!='lint']
        covered={d['finding_id'] for d in diagnostics.get('critic_decisions',[])}
        rows[name]={'source':path,'model':p['model_version'],'findings':len(run['findings']),
            'active':sum(f['status'] not in {'rejected','answered'} for f in run['findings']),
            'rejected':statuses['rejected'],'downgraded':statuses['downgraded'],
            'questions':len(run['questions']),'with_options':sum(len(q['options'])>=2 for q in run['questions']),
            'blocking':sum(q['blocking'] for q in run['questions']),'requirements':len(run['requirements']),
            'calls':p['llm_calls'],'seconds':p['duration_s'],'critic_checked':len(covered),
            'critic_candidates':len(candidates),'critic_unchecked':len({f['id'] for f in candidates}-covered),
            'price_skipped_batches':sum(n.startswith('Невыполнены проходы: критик.') and 'денежный бюджет' in n for n in p['notes'])}
    expected={
        'dev_agent':(72,12,7,43,78), 'dev_baseline_1':(35,2,2,43,10), 'dev_baseline_2':(38,2,2,43,10),
        'holdout_agent_1':(56,12,8,53,75), 'holdout_agent_2':(69,12,8,53,69), 'holdout_baseline':(26,2,2,53,8),
    }
    for name,values in expected.items():
        row=rows[name]
        assert tuple(row[k] for k in ('active','questions','blocking','requirements','calls'))==values,name
        assert row['questions']==row['with_options'] and row['model']=='gpt-6.2-sol',name
    assert (rows['dev_agent']['findings'],rows['dev_agent']['rejected'],rows['dev_agent']['downgraded'])==(80,8,17)
    assert [(rows[n]['critic_checked'],rows[n]['critic_candidates']) for n in ('dev_agent','holdout_agent_1','holdout_agent_2')]==[(76,76),(52,59),(32,70)]
    return rows


def value_section():
    r=measurements();a=r['dev_agent'];h1=r['holdout_agent_1'];h2=r['holdout_agent_2'];b1=r['dev_baseline_1'];b2=r['dev_baseline_2'];hb=r['holdout_baseline']
    return ['## Что агент даёт сверх обычного промпта','',
        'Модель gpt-6.2-sol, те же сохранённые прогоны. В ячейках до и после «/» — тестовое и скрытое ТЗ; найденные ошибки сверены вручную, остальные числа получены из JSON. Сверка: `uv run python eval/value_report.py`.','',
        '| | Агент | Обычный промпт |','| --- | --- | --- |',
        '| Найдено: тестовое ТЗ, 17 ошибок | 10 | 6 и 6 |',
        '| Найдено: скрытое ТЗ, 16 ошибок | 11 и 11 | 10 |',
        f'| Вопросов автору с вариантами ответа | {a["questions"]} ({a["blocking"]} блокирующих) / {h1["questions"]} ({h1["blocking"]}) в обоих | 2 / 2, все блокирующие |',
        f'| Второй взгляд критика | {a["critic_checked"]}/{a["critic_candidates"]} модельных кандидатов; из {a["findings"]} замечаний отклонено {a["rejected"]}, понижено {a["downgraded"]} / {h1["critic_checked"]}/{h1["critic_candidates"]} и {h2["critic_checked"]}/{h2["critic_candidates"]}, ограничен ценой | нет |',
        f'| Проверка требований | Шесть узких вопросов на каждое: {a["requirements"]} / {h1["requirements"]} требования | Один вопрос на фрагмент |',
        f'| Активных замечаний | {a["active"]} / {h1["active"]} и {h2["active"]} | {b1["active"]} и {b2["active"]} / {hb["active"]} |',
        f'| Вызовов модели и время | {a["calls"]}, ≈{round(a["seconds"]/10)*10} с / {h1["calls"]} и {h2["calls"]}, ≈280 с | {b1["calls"]}, ≈50 с / {hb["calls"]}, {hb["seconds"]:.0f} с |','',
        '- «Обычный промпт» работает внутри той же обвязки: разбор на блоки, цитату ставит код, вердикт и чек-лист считает код. Сравнивается способ спрашивать модель. В обычном чате эти результаты не проверяются кодом.',
        '- Цена агента — примерно в 8–9 раз больше вызовов и в 2–2,7 раза больше замечаний к прочтению; это нагрузка, а не число доказанных дефектов.',
        '- Сильные стороны разные: агент лучше ловит расплывчатые и непроверяемые формулировки (H05, H08, H11, H14), обычный промпт — далёкие связи и недостающие определения (H03, H04, H15). Вместе — 14 из 16.',
        '- Следующий шаг — объединить узкие вопросы и проход по разделу целиком.','']


def why_section():
    r=measurements();a=r['holdout_agent_1'];b=r['holdout_agent_2']
    return ['## Почему на скрытом ТЗ почти вровень','',
        '- На сильной модели один вопрос на фрагмент уже находит многое. Узкие проверки рассчитаны прежде всего на слабые модели; сопоставимого замера обычного промпта на слабой модели с финальной обвязкой ещё нет — он нужен к финалу.',
        '- Код отбирает пары по общим числам, полям и терминам. Такой отбор и небольшой контекст могут упустить далёкие связи: четыре из пяти пропусков касаются согласованности частей документа (H02, H03, H04, H16). Это не доказывает, что единственная причина — отбор пар.',
        '- Критик и проверки кода понижают часть верных кандидатов до «не доказано»; ручная сверка считает названную проблему, даже если её вид или категория отличаются.',
        '- Выборка мала: 16 ошибок и один полный прогон обычного промпта. По ней нельзя отделить разницу 11 и 10 от случайности модели.','',
        f'В run-1 и run-2 вердикт «Проверка не выполнена полностью» вызван ценовым лимитом: пропущены {a["price_skipped_batches"]} и {b["price_skipped_batches"]} пачек критика, без решения осталось {a["critic_unchecked"]} и {b["critic_unchecked"]} кандидатов. Аналитические проходы завершились, но критик — нет; старый status=complete расходится с вердиктом, а ручные 11/16 не меняются.','']


if __name__=='__main__':
    rows=measurements()
    print(json.dumps(rows,ensure_ascii=False,indent=2))
    Path('eval/value-stats.json').write_text(json.dumps(rows,ensure_ascii=False,indent=2)+'\n')
