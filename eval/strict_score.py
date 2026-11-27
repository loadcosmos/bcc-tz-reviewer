"""Строгое сопоставление: фокус замечания, а не совпадение всего блока."""
from __future__ import annotations
import argparse,json,re
from collections import Counter
from copy import deepcopy
from pathlib import Path
import score as soft

COMMON=set('и или но при для что как этот эта это тот все его её на в во от до по из за к с со об о а не ни же ли то только должен должна должны можно нужно необходимо требование требования поведение ошибка ошибки сбой сбои описан описано определён определено указан указано данные система системный пункт документ отсутствие отсутствует задать вопрос уточнить неопределённый отсутствовать определять указывать описывать имеет явный the a an is are of to in or and error failure behavior data system requirement specified defined described absent missing not'.split())
COMMON.update('несколько независимых независимые самостоятельных самостоятельные действий действия множество перечисляет перечисление обязательств атомарность nonatomic several independent multiple actions operations'.split())

def words(text):
    text=re.sub(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+\b',' ',text)
    result=set()
    for word in re.findall(r'[a-zа-яё][\w-]{2,}',text.casefold()):
        if re.match(r'требован|поведен|ошиб|сбо|описа|определ|указа|данн|систем|обработ|выполн|действ|самостоят|независ|атомар|нескольк|множеств',word):continue
        if word in COMMON:continue
        stem=word[:6] if re.search('[а-яё]',word) and len(word)>6 else word
        if stem not in {w[:6] for w in COMMON}:result.add(stem)
    return result

def compatible(g,f):
    if f.get('kind')=='non_atomic' and g.get('class')!='non_atomic':return False
    return f.get('kind')==g.get('class') or f.get('kind') in g.get('also_accept',[]) or 'question_to_customer' in g.get('also_accept',[]) and f.get('category')=='question'

def focus(f):
    return [e.get('quote','') for e in f.get('evidence',[]) if e.get('_fragment') and e.get('quote')]

def prepare(result):
    from tz_review.precision import short_fragment,focused_problem
    from tz_review.auditing import CHECKS
    data=deepcopy(result);blocks={b['id']:b for b in data.get('blocks',[])}
    diag={}
    for note in data.get('passport',{}).get('notes',[]):
        if note.startswith('TZ_REVIEW_DIAGNOSTICS='):
            try:diag=json.loads(note.split('=',1)[1])
            except ValueError:pass
    fragments=diag.get('fragments',{})
    audits={r.get('requirement_id'):r for r in diag.get('audits',[])}
    for f in data.get('findings',[]):
        f['_source_texts']=[blocks[e['block_id']]['text'] for e in f.get('evidence',[]) if e.get('block_id') in blocks]
        for e in f.get('evidence',[]):
            quote=e.get('quote','');block=blocks.get(e.get('block_id'),{});marked=any(x.get('block_id')==e.get('block_id') and x.get('text')==quote for x in fragments.get(f.get('id'),[]))
            e['_fragment']=bool(quote and len(quote.split())<=12 and quote in block.get('text','') and (quote!=block.get('text') or marked))
            if not e['_fragment']:
                for rid in f.get('requirement_ids',[]):
                    for field,(label,_,_) in CHECKS.items():
                        item=audits.get(rid,{}).get(field,{})
                        if not f.get('property','').startswith(label):continue
                        fragment=short_fragment(block.get('text',''),item.get('quote',''))
                        if focused_problem(field,fragment,item.get('explanation','')):
                            e['quote']=fragment;e['_fragment']=True;break
            if f.get('source')=='lint' and not e['_fragment']:
                candidates=re.findall(r'\b[A-Z][A-Z0-9_]{2,}\b',f.get('rationale',''))
                literal=next((value for value in candidates if value not in {'ISO','IEEE','HTTP','API'} and value in block.get('text','')),'')
                if literal:e['quote']=literal;e['_fragment']=True
                elif quote and len(quote.split())<=12:e['_fragment']=True
    return data

def semantic_match(g,f,*,check_class=True):
    if f.get('status') in {'rejected','answered'}:return False,'неактивное замечание'
    if check_class and not compatible(g,f):return False,'неподходящий класс'
    quotes=g.get('quotes',[]) or [g.get('quote','')]
    if quotes and any(quotes) and not any(soft.quotes_match(q,source) for q in quotes for source in f.get('_source_texts',[e.get('quote','') for e in f.get('evidence',[])])):
        return False,'опорное место относится к другому утверждению'
    spans=focus(f)
    if spans:
        for span in spans:
            for quote in quotes:
                if soft.quotes_match(quote,span) and (words(span) or re.fullmatch(r'[A-Z][A-Z0-9_]{2,}',span)):return True,'проверенный короткий фрагмент пересекается с цитатой'
                shared=words(span)&words(quote)
                if len(shared)>=2:return True,'пересечение значимых слов коротких цитат: '+', '.join(sorted(shared))
        return False,'короткий фрагмент не указывает на эту проблему'
    left=words(f.get('title','')+' '+f.get('rationale',''))
    right=words(' '.join(quotes)+' '+g.get('note',''))
    shared=left&right
    identifiers={w for w in shared if '_' in w or re.search(r'\d',w)}
    if len(shared)>=2 or identifiers:return True,'фрагмент не сохранён; значимые слова: '+', '.join(sorted(shared))
    return False,'нет фрагмента и достаточного смыслового пересечения; общие слова исключены'

def is_residual_match(f,residuals):
    return any(semantic_match({'quotes':[],'note':r.get('note','')},f,check_class=False)[0] for r in residuals)

def evaluate_run(gold,result_data,clean_data=None,injection_data=None):
    result=prepare(result_data);active=[f for f in result.get('findings',[]) if f.get('status') not in {'rejected','answered'} and f.get('kind')!='injection']
    matched={};used=set();decisions=[]
    for defect in gold.get('defects',[]):
        for f in active:
            yes,reason=semantic_match(defect,f)
            weak,_=soft.check_defect_match(defect,f)
            if yes or weak:decisions.append({'defect':defect,'finding':f,'strict':yes,'soft':weak,'reason':reason})
            if yes and defect['id'] not in matched and f['id'] not in used:
                matched[defect['id']]={'defect':defect,'finding':f};used.add(f['id'])
    residual=[f for f in active if f['id'] not in used and is_residual_match(f,gold.get('residual',[]))]
    traps=[]
    for trap in gold.get('traps',[]):
        for f in active:
            # Пояснение эталона объясняет отсутствие дефекта, а не его фокус.
            yes,reason=semantic_match({'quotes':[trap.get('quote','')]},f,check_class=False)
            if yes:traps.append({'trap_id':trap['id'],'finding_id':f['id'],'reason':reason})
    byclass={};byseverity={}
    for attr,target in [('class',byclass),('severity',byseverity)]:
        for d in gold.get('defects',[]):
            row=target.setdefault(d.get(attr,'other'),{'found':0,'total':0});row['total']+=1;row['found']+=d['id'] in matched
    weak=soft.evaluate_run(gold,result_data,clean_data,injection_data)
    out={**weak,'scoring':'strict-fragment-or-meaningful-words-v1','soft_recall':weak['recall'],'soft_precision':weak['precision'],'soft_found_count':weak['found_count'],'soft_trap_triggers':weak['trap_triggers'],
        'recall':len(matched)/len(gold.get('defects',[])) if gold.get('defects') else 1.0,'precision':(len(matched)+len(residual))/len(active) if active else 1.0,
        'found_count':len(matched),'total_eval_findings':len(active),'residual_count':len(residual),'matched_defects':matched,'recall_by_class':byclass,'recall_by_severity':byseverity,'trap_triggers':traps,'adjudication':decisions,
        'unmatched_findings':[f for f in active if f['id'] not in used and f not in residual],'defect_count':sum(f.get('category')=='defect' and f.get('kind')!='non_atomic' for f in active)}
    if clean_data:
        c=prepare(clean_data);fp=[f for f in c.get('findings',[]) if f.get('status') not in {'rejected','answered'} and f.get('kind')!='injection' and not is_residual_match(f,gold.get('residual',[]))]
        out['clean_eval']={'false_positives_all':len(fp),'false_positives_high_med':sum(f.get('severity') in {'high','medium'} for f in fp)}
    return out

def cell(value):return str(value).replace('|','\\|').replace('\n',' ')

def adjudicate(gold,result,score):
    lines=['# Лист сверки: автоматическое сопоставление','', 'Строгий счёт — проверка фрагмента либо значимых слов заголовка/обоснования; это не семантический судья. Перефразирование и другой язык могут дать пропуск. Итоговую сверку выполняет человек.','', '| Дефект | Цитаты и note эталона | Находка: вид, заголовок, обоснование | Фрагмент | Автоматический вердикт |','| --- | --- | --- | --- | --- |']
    for d in gold.get('defects',[]):
        rows=[r for r in score['adjudication'] if r['defect']['id']==d['id']]
        if not rows:lines.append(f'| {d["id"]} | {cell("; ".join(d.get("quotes",[]))+" / "+d.get("note",""))} | — | — | не найдено |')
        for row in rows:
            f=row['finding'];text=f'{f["id"]}, {f["kind"]}: {f["title"]}. {f["rationale"]}'
            lines.append(f'| {d["id"]} | {cell("; ".join(d.get("quotes",[]))+" / "+d.get("note",""))} | {cell(text)} | {cell("; ".join(focus(f)) or "не сохранён")} | {"да" if row["strict"] else "нет"}: {cell(row["reason"])}; мягко={row["soft"]} |')
    lines+=['','## Ловушки','', '| Ловушка | Цитата и причина | Мягкие находки | Строгие находки |','| --- | --- | --- | --- |']
    for t in gold.get('traps',[]):
        a=[x['finding_id'] for x in score['soft_trap_triggers'] if x['trap_id']==t['id']];b=[x['finding_id'] for x in score['trap_triggers'] if x['trap_id']==t['id']]
        lines.append(f'| {t["id"]} | {cell(t.get("quote","")+" / "+t.get("why_not_defect",""))} | {cell(", ".join(a))} | {cell(", ".join(b))} |')
    lines+=['','## Все активные находки','', '| ID | Вид / категория | Заголовок и обоснование | Фрагмент |','| --- | --- | --- | --- |']
    for f in prepare(result).get('findings',[]):
        if f.get('status') in {'rejected','answered'}:continue
        lines.append(f'| {f["id"]} | {f["kind"]} / {f["category"]} | {cell(f["title"]+". "+f["rationale"])} | {cell("; ".join(focus(f)) or "не сохранён")} |')
    return '\n'.join(lines)+'\n'

def openai_section(summary):
    import statistics
    lines=['', '## Финальные прогоны OpenAI', '', 'Модель gpt-6.2-sol, Responses API, reasoning low; Gemini остаётся путём по умолчанию. Standard: $2/M вход, $0,10/M кэш, $10/M выход ([официальная цена](https://developers.openai.com/api/docs/pricing)). Выход usage включает reasoning; второй раз он не прибавляется.', '', '| Прогон | Модель | Цена по usage, $ | Консервативный расход, $ |', '| --- | --- | --- | --- |']
    for folder in ['eval/openai-checks','eval/openai-runs','eval/openai-small','examples']:
        for path in sorted(Path(folder).glob('*.usage.json')):
            data=json.loads(path.read_text())
            lines.append(f'| {path.parent.name}/{path.name} | {data["model"]} | {data["usage_cost_usd"]:.6f} | {data["budget_consumed_usd"]:.6f} |')
    for group in ['agent','baseline']:
        rows=[]
        for row in summary:
            path=Path(row['run'])
            if path.parent.name!='openai-runs' or not path.stem.startswith(group+'-'):continue
            run=json.loads(path.read_text());p=run['passport'];d={}
            for note in p['notes']:
                if note.startswith('TZ_REVIEW_DIAGNOSTICS='):d=json.loads(note.split('=',1)[1])
            limited=any(n.startswith('Невыполнены проходы:') for n in p['notes']) or any(x.get('missing_items',0) for x in d.get('passes',[]))
            if p['status']!='complete' or limited:continue
            score=json.loads(path.with_suffix('.strict.score.json').read_text());rows.append((run,score))
        lines += ['', f'### {group}: {len(rows)} полных прогонов из 3 первоначально запланированных', '']
        if not rows:
            lines += ['Полных прогонов нет; средние не рассчитываются.'];continue
        for label,values in [('Строгий recall',[s['recall'] for _,s in rows]),('Строгая precision',[s['precision'] for _,s in rows]),('Время, с',[r['passport']['duration_s'] for r,_ in rows])]:
            lines.append(f'- {label}: среднее {statistics.mean(values):.6f}; min {min(values):.6f}; max {max(values):.6f}; σ популяции {statistics.pstdev(values):.6f}.')
        lines += ['', '| Класс эталона | Найдено / всего, сумма по прогонам | Recall | Precision находок этого вида |', '| --- | --- | --- | --- |']
        classes=sorted({key for _,score in rows for key in score['recall_by_class']})
        for kind in classes:
            found=sum(score['recall_by_class'].get(kind,{}).get('found',0) for _,score in rows)
            total=sum(score['recall_by_class'].get(kind,{}).get('total',0) for _,score in rows)
            predicted=0;true=0
            for run,score in rows:
                findings=[f for f in run['findings'] if f['status'] not in {'rejected','answered'} and f['kind']==kind]
                matched={pair['finding']['id'] for pair in score['matched_defects'].values() if pair['finding']['kind']==kind}
                predicted+=len(findings);true+=len(matched)
            precision=f'{true/predicted:.6f}' if predicted else '—'
            lines.append(f'| {kind} | {found}/{total} | {found/total:.6f} | {precision} |')
        lines += ['', 'Precision по виду = уникальные находки этого вида, сопоставленные дефектам / все активные находки этого вида; residual здесь не прибавляются. При допустимых альтернативных классах класс эталона и вид находки могут различаться.', '', '| Тяжесть эталона | Найдено / всего | Recall |', '| --- | --- | --- |']
        for severity in ['high','medium','low']:
            found=sum(s['recall_by_severity'].get(severity,{}).get('found',0) for _,s in rows);total=sum(s['recall_by_severity'].get(severity,{}).get('total',0) for _,s in rows)
            if total:lines.append(f'| {severity} | {found}/{total} | {found/total:.6f} |')
    lines+=['', 'Бюджет ограничил финальный замер: один полный agent, два полных baseline; ещё один agent и один baseline ограничены денежным резервированием и исключены из средних. Повторение ограниченных запусков и малая OpenAI-модель не выполнялись, чтобы сохранить резерв на отложенную проверку. Средние учитывают только завершённое полное покрытие; свежих clean/injection и сопоставления PDF/MD на этой сборке пока нет. Отложенный документ сюда не включается: его сверяет координатор отдельно.']
    heldout=Path('eval/heldout-summary.json')
    if heldout.exists():
        evidence=json.loads(heldout.read_text())
        lines += ['', '## Отложенная проверка координатора', '', 'До фиксации промптов и финального замера документ, эталон и находки исполнителю не передавались. После ручной сверки координатора набор опубликован в eval/holdout/; он не использован для изменения промптов. Код промптов заморожен на cf7415f.', '', '| Прогон | Статус | Ручная полнота | Автоматически строго | Ловушки вручную | Цена, $ |', '| --- | --- | --- | --- | --- | --- |']
        for run in evidence['runs']:
            lines.append(f'| {run["run"]} | {run["status"]} | {run["manual_found"]}/{run["gold_total"]} | {run["strict_found"] if run.get("strict_found") is not None else "—"}/{run["gold_total"]} | {run["manual_traps"]}/{run["trap_total"]} | {run["usage_cost_usd"]:.6f} |')
        lines += ['', 'В первом отложенном прогоне строгий счёт оказался ниже ручного (8/16 против 11/16): совпадающая по существу проблема иногда обозначена другим видом, например incomplete вместо api_contract. На этом прогоне автоматический счёт — консервативная оценка; итоговые числа для презентации берутся из ручной сверки. Сам лексический алгоритм не заменяет её.']
    return lines

def manual_results():
    return ['## Итоговые числа (ручная сверка)', '',
      'Модель **gpt-6.2-sol**, Responses API, reasoning low; анализ на сборке **cf7415f**. Сверял координатор независимо от сборщика: [лист сверки](holdout/adjudication-final.md). Дефект засчитан, если активная находка называет ту же проблему в том же месте; вид и раздел не важны. Частичное совпадение в итог не входит.', '',
      '| ТЗ и режим | Найдено | Ловушки | Полных прогонов | Время, с | Цена по usage, $ |',
      '| --- | --- | --- | --- | --- | --- |',
      '| card-freeze, агент | 10/17 (+2 частично) | 2/5 | 1 | 290,501 | 0,688412 |',
      '| card-freeze, обычный промпт | 6/17 в обоих | 1/5 в обоих | 2 | 49,016; 52,642 | 0,083718; 0,088400 |',
      '| autopay, агент | 11/16 в обоих | 1/5 в обоих | 2, критик ограничен ценой | 283,292; 280,249 | 0,646478; 0,598118 |',
      '| autopay, обычный промпт | 10/16 | 0/5 | 1 | 38,745 | 0,067000 |', '',
      'Исключения: card-freeze agent-1 ограничен лимитом цены — критик не завершён; первые три baseline autopay обрезаны лимитом $0,15 и не входят в итог. Аудит также нашёл ограничение card-freeze baseline-3: 4 вызова из 10, S5–S10 не выполнены; его ручной результат 6/17 сохранён, но это не полный прогон и в автоматические средние он не включён.', '',
      'Сильные стороны разные: агент лучше находит расплывчатые формулировки и непроверяемые требования; обычный промпт — противоречия между далёкими частями. Вместе они дают **14 из 16** на отложенном ТЗ. Следующий шаг — проход **«раздел целиком»** для сильных моделей.', '',
      'Автоматический строгий счёт ниже ручного на этих прогонах: card-freeze 9/17 против 10/17; autopay run-1 8/16 против 11/16. Причина — несовпадение вида при точном описании проблемы. Итоговые числа определяет ручная сверка; лексический scorer её не заменяет.', '',
      '## Ранние сборки и автоматическая диагностика', '',
      'Строки Lite и локальной 4B ниже — ранние сборки, автоматический строгий счёт; формальной итоговой ручной сверки для них не было. Предварительные устные оценки качества не являются числами для слайдов.', '']

def write_report(summary):
    from datetime import datetime
    from zoneinfo import ZoneInfo
    lines=['# Результаты проверки качества','',f'Обновлено: {datetime.now(ZoneInfo("Asia/Almaty")).isoformat(timespec="seconds")}.','',
      '**Основной счёт — строгий автоматический.** Он требует допустимого класса и проверенного короткого фрагмента либо значимых слов заголовка/обоснования; общие слова про ошибки, сбои, поведение и систему исключены. Сохранённые цитаты аудита восстанавливаются без вызовов модели. Это лексическая проверка: перефразирование и английский язык могут дать пропуски. Итоговые цифры для слайдов сверяет координатор по листам `*.adjudication.md`.','',
      'Мягкий счёт вынесен отдельно: он засчитывал любую находку допустимого класса на том же блоке. Длинные цитаты завышали и recall, и срабатывания ловушек. Эталоны не менялись. `non_atomic` может покрыть соответствующий пункт эталона как улучшение, но в число доказанных дефектов не входит. Precision считает все активные замечания, включая вопросы и улучшения; разрешённые residual проверяются тем же строгим правилом.','',
      '| Прогон и лист сверки | Статус / покрытие | Строго | Strict precision | Мягко (тот же блок) | Ловушки строго / мягко | Вызовы | Время, с |',
      '| --- | --- | --- | --- | --- | --- | --- | --- |']
    replays=[]
    for row in summary:
        path=Path(row['run']);run=json.loads(path.read_text());p=run['passport'];z={}
        for note in p['notes']:
            if note.startswith('TZ_REVIEW_DIAGNOSTICS='):
                try:z=json.loads(note.split('=',1)[1])
                except ValueError:pass
        limited=any(n.startswith('Невыполнены проходы:') for n in p['notes']) or any(x.get('missing_items',0) for x in z.get('passes',[]))
        status=p['status']+(' / ограничено' if limited else '')
        strict=f'{row["strict_found"]}/{row["total_gold"]}' if row.get('total_gold') else '—'
        precision=f'{row["strict_precision"]:.9f}' if row.get('strict_precision') is not None else '—'
        weak=f'{row["soft_found"]}/{row["total_gold"]}' if row.get('total_gold') else '—'
        traps=f'{row.get("strict_traps","—")} / {row.get("soft_traps","—")}'
        link=path.with_suffix('.adjudication.md').relative_to('eval').as_posix()
        lines.append(f'| [{path.parent.name}/{path.stem}]({link}) | {status} | {strict} | {precision} | {weak} | {traps} | {p["llm_calls"]} | {p["duration_s"]:.3f} |')
        if z.get('replay_counts'):replays.append((path,z,row))
    lines+=['','Ограниченные/частичные результаты не являются полными прогонами и не доказывают качество завершённого конвейера. Разные версии и уровни мышления не смешиваются в одно среднее. Для документов без соответствующего эталона указано «—»; их находки доступны в отдельном листе.','',
      '## Replay: было / стало','', '| Пересборка | Замечаний было / стало | Строгий recall до / после | Строгая precision до / после | Новых вызовов |','| --- | --- | --- | --- | --- |']
    indexed={r['run']:r for r in summary}
    for path,z,row in replays:
        old=indexed.get(z.get('replay_source'),{});counts=z['replay_counts']
        a=f'{old.get("strict_found","—")}/{old.get("total_gold","—")}';b=f'{row["strict_found"]}/{row["total_gold"]}'
        lines.append(f'| {path.name} | {counts["before"]} / {counts["after"]} | {a} / {b} | {old.get("strict_precision","—")} / {row["strict_precision"]} | 0 |')
    lines+=['','Replay использует сохранённые ответы аудита (цитаты, статусы, причины) и исторические остальные находки/решения критика. Старые сырые ответы API целиком не сохранялись; это ограничение явно записано в паспорте. Новая сборка сохраняет raw_responses по схемам, без ключей. Replay не делает сетевых вызовов и не перечитывает исходный файл. Нерусский текст в replay помечается; реальный языковой повтор возможен только при живом вызове.','',
      '## Надёжность, слабая модель и ограничения','',
      '- Полные ранние Lite minimal/medium на 0224bde прошли без API-сбоев за 308,941 и 311,863 с. Мягко оба давали 11/17, но это не смысловая полнота. По решению координатора уровень по умолчанию изменён на medium.',
      '- Слабая локальная модель 4B (`tz-review-qwen3-vl-4b`, Q4_K_M, контекст 16384, один поток): первый прогон ограничен часовым бюджетом (493 вызова, 3599,212 с, 224 исправленных ответа, 0 отброшенных); второй полный complete (499 вызовов, 3237,411 с, 267 исправленных ответов, 27 отброшенных ответов и 38 элементов). Auto действительно перешёл в off. Прогоны сделаны до фильтрации шума: 161 активное замечание во втором, строгий счёт 2/17, precision 0,0311; структура сохраняется, качество слабое.',
      '- Gemini исчерпал дневную квоту проекта 500 запросов. Доказательство: [ответ о квоте](model-checks/lite-quota-1853.json). Долгая пауза теперь приводит к быстрому переходу на резерв; свежие ключи/проекты не создавались.',
      '- Новые облачные прогоны, чистый документ/инъекции и PDF/MD оцениваются только после фактического завершения. Предыдущие ответы на другом коде не объявляются финальным замером. Отложенный документ не читался и запускается координатором.',
      '- Это один искусственный настроечный набор; обобщение на банковские ТЗ не доказано. Наличие точной цитаты само по себе не доказывает верность причины.','',
      '## Воспроизведение','', '```sh','uv run pytest -q','uv run python eval/strict_score.py --all','uv run tz-review --replay eval/lite-high/agent-1.json -o eval/replay/lite-high-agent-1.md','uv run tz-review --replay eval/matrix-r2-medium/agent-1.json -o eval/replay/matrix-r2-medium-agent-1.md','```','',
      'Эталон читается только кодом метрик после review. Общие правила фильтрации находятся в precision.py, аудите и валидации; фразы конкретного card-freeze в инструкции не добавлялись. Исходные отчёты и мягкий scorer сохранены; строгий scorer — eval/strict_score.py.','']
    lines += openai_section(summary)
    from value_report import value_section,why_section
    lines=lines[:4]+value_section()+why_section()+manual_results()+lines[4:]
    Path('eval/RESULTS.md').write_text('\n'.join(lines))

def main():
    parser=argparse.ArgumentParser();parser.add_argument('runs',nargs='*');parser.add_argument('--all',action='store_true');parser.add_argument('--gold',default='eval/data/card-freeze-gold.yaml');args=parser.parse_args()
    paths=[Path(p) for p in args.runs]
    if args.all:
        folders=['runs','initial-single','model-checks','lite-minimal','lite-high','matrix-r2-minimal','matrix-r2-medium','final-lite','local-4b','replay','openai-checks','openai-runs','openai-small']
        paths=[p for folder in folders for p in (Path('eval')/folder).glob('*.json') if not any(marker in p.name for marker in ('.score.','.analysis.','.strict.'))]
    gold=soft.load_gold(args.gold);summary=[]
    for path in paths:
        try:run=json.loads(path.read_text())
        except (OSError,ValueError):continue
        if not all(key in run for key in ('passport','findings','blocks')):continue
        name=Path(run['passport']['document']).name
        if args.all and not name.startswith('card-freeze-tz'):
            path.with_suffix('.adjudication.md').write_text('# Документ отличается от эталона: метрики не рассчитываются\n\n'+adjudicate({'defects':[],'traps':[]},run,{'adjudication':[],'soft_trap_triggers':[],'trap_triggers':[]}));summary.append({'run':str(path),'status':run['passport']['status'],'strict_found':None,'soft_found':None,'total_gold':None,'strict_precision':None});continue
        target=deepcopy(gold)
        if 'clean' in name or 'injection' in name:target['defects']=[]
        result=evaluate_run(target,run)
        path.with_suffix('.strict.score.json').write_text(json.dumps(result,ensure_ascii=False,indent=2)+'\n')
        path.with_suffix('.adjudication.md').write_text(adjudicate(target,run,result))
        summary.append({'run':str(path),'status':run['passport']['status'],'strict_found':result['found_count'],'total_gold':len(target['defects']),'strict_precision':result['precision'],'soft_found':result['soft_found_count'],'strict_traps':len(result['trap_triggers']),'soft_traps':len(result['soft_trap_triggers'])})
    Path('eval/strict-summary.json').write_text(json.dumps(summary,ensure_ascii=False,indent=2)+'\n');write_report(summary);print(json.dumps(summary,ensure_ascii=False,indent=2))
if __name__=='__main__':main()
