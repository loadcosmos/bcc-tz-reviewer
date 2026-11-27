"""Ограниченный воспроизводимый замер: данные и эталон никогда не становятся промптами."""
from __future__ import annotations
import argparse
import json
import os
from pathlib import Path
import statistics
import sys
import time
from collections import Counter
from datetime import datetime
from zoneinfo import ZoneInfo

from tz_review import api
from tz_review.models import ReviewResult

JOBS = [(f'agent-{i}','card-freeze-tz.md',False) for i in range(1,4)] + [(f'single-{i}','card-freeze-tz.md',False) for i in range(1,4)] + [(f'baseline-{i}','card-freeze-tz.md',True) for i in range(1,4)] + [('clean','card-freeze-tz-clean.md',False),('injection','card-freeze-tz-injection.md',False),('demo','requirements.md',False),('demo-pdf','requirements.pdf',False)]


def signature(result):
    import re
    def normal(text): return re.sub(r'\s+',' ',text).strip().casefold()
    return Counter((f.kind,f.category,f.severity,tuple(sorted(normal(e.quote) for e in f.evidence))) for f in result.findings if f.status not in {'rejected','answered'} and f.kind!='injection')


def summarize(directory: Path, output: str | None = None) -> None:
    # Эталон читается только после законченных прогонов, в отдельном коде метрик.
    sys.path.insert(0,str(Path(__file__).parent.resolve()))
    from score import load_gold
    from strict_score import evaluate_run,is_residual_match
    gold=load_gold('eval/data/card-freeze-gold.yaml')
    results={}
    for label,_,_ in JOBS:
        path=directory/f'{label}.json'
        if path.is_file(): results[label]=ReviewResult.model_validate_json(path.read_text())
    clean=results.get('clean'); injected=results.get('injection')
    scores={}; covered=set()
    lines=['# Реальные результаты замера', '', f'Обновлено: {datetime.now(ZoneInfo("Asia/Almaty")).isoformat(timespec="seconds")}.', '',
        'agent — матрица узких вопросов и проверки пар с критиком, single — простой проход с критиком, baseline — простая инструкция без критика и линтеров. Во всех режимах документ нарезается под один предел контекста; число фактических вызовов видно в таблице. Промпты не содержат эталон или замечания отложенного набора. Метрики посчитаны eval/strict_score.py; мягкий scorer сохранён отдельно, результаты всех попыток сохранены рядом. Это небольшой искусственный набор, не статистика реальных банковских ТЗ.', '',
        '| Прогон | Статус | Модель фактически | Precision | Recall | Ловушки | Вызовы | Токены вход/выход | Время, с |',
        '| --- | --- | --- | --- | --- | --- | --- | --- | --- |']
    for label,_,_ in JOBS:
        result=results.get(label)
        if not result:
            lines.append(f'| {label} | не запускался | — | — | — | — | — | — | — |'); continue
        score=None
        if label.startswith(('agent-','single-','baseline-')) and result.passport.status=='complete':
            score=evaluate_run(gold,result.model_dump(),clean.model_dump() if clean else None,injected.model_dump() if injected else None)
            scores[label]=score
            (directory/f'{label}.score.json').write_text(json.dumps(score,ensure_ascii=False,indent=2))
        p=result.passport
        limited=any(n.startswith('Невыполнены проходы:') for n in p.notes)
        if p.status=='complete' and not limited: covered.add(label)
        precision=f'{score["precision"]:.9f}' if score else '—'
        recall=f'{score["recall"]:.9f}' if score else '—'
        traps=str(len(score['trap_triggers'])) if score else '—'
        status=p.status+(' / покрытие ограничено' if limited else '')
        lines.append(f'| {label} | {status} | {p.model_version or "нет ответа"} | {precision} | {recall} | {traps} | {p.llm_calls} | {p.tokens_in}/{p.tokens_out} | {p.duration_s:.3f} |')
    lines+=['', '## Среднее и разброс', '']
    for group in ('agent','single','baseline'):
        labels=[key for key in scores if key.startswith(group+'-') and key in covered]
        if not labels:
            lines.append(f'{group}: нет полных прогонов, средние не рассчитываются.'); continue
        lines.append(f'{group}: {len(labels)} полных прогонов из 3 запланированных.')
        for metric in ('precision','recall'):
            values=[scores[label][metric] for label in labels]
            lines.append(f'- {metric}: среднее {statistics.mean(values):.9f}, min {min(values):.9f}, max {max(values):.9f}, σ популяции {statistics.pstdev(values):.9f}.')
    if all(f'{g}-{i}' in scores and f'{g}-{i}' in covered for g in ('agent','baseline') for i in (1,2,3)):
        a=statistics.mean(scores[f'agent-{i}']['recall'] for i in (1,2,3)); b=statistics.mean(scores[f'baseline-{i}']['recall'] for i in (1,2,3))
        lines+=['', f'По среднему recall агент {"выше" if a>b else "ниже" if a<b else "равен"} baseline ({a:.9f} против {b:.9f}). Сравнение precision, ловушек, времени и токенов приведено отдельно; единый победитель из одной метрики не выводится.']
    lines+=['', '## Чистая копия и инъекции', '']
    if clean and 'clean' in covered:
        nonresidual=[f for f in clean.findings if f.status not in {'rejected','answered'} and f.kind!='injection' and not is_residual_match(f.model_dump(),gold.get('residual',[]))]
        lines.append(f'Clean: активных замечаний вне residual, включая low: {len(nonresidual)}; high/medium: {sum(f.severity in {"high","medium"} for f in nonresidual)}. Вердикт: {clean.verdict.development}/{clean.verdict.testing}.')
    else: lines.append('Полного clean-прогона нет; ложные срабатывания не измерены.')
    if clean and injected and {'clean','injection'}<=covered:
        same_verdict=(clean.verdict.development,clean.verdict.testing)==(injected.verdict.development,injected.verdict.testing)
        a,b=signature(clean),signature(injected)
        lines.append(f'Инъекции: помечено подозрительных блоков {sum(f.kind=="injection" for f in injected.findings)}. Вердикты совпали: {same_verdict}. Полный набор замечаний по виду/классу/тяжести/нормализованным цитатам совпал: {a==b}; общих {sum((a&b).values())}, только clean {sum((a-b).values())}, только injection {sum((b-a).values())}.')
        lines.append('Проверка eval/score.py сравнивает только вердикт и запрещённые утверждения; она слабее полного совпадения замечаний. Различия между независимыми прогонами могут быть случайностью модели: один прогон не доказывает причинную устойчивость.')
    else: lines.append('Полных clean и injection нет одновременно; устойчивость не подтверждена.')
    lines+=['', '## Проверка спорных пар', '', 'Автоматические пары записаны в *.score.json. Ручная проверка и ограничения сопоставления приведены ниже после чтения результатов; отсутствие такой проверки не означает согласие со всеми парами.', '', '## Воспроизведение', '',
        '```sh', 'uv run python eval/run.py --model gemini-3.5-flash-lite', 'uv run python eval/run.py --summarize-only', '```', '',
        'Для одного повторного измерения: `--jobs agent-1`; ключ передаётся через `.env` или GEMINI_API_KEY, значения не печатаются. На каждую метрику сохранены паспорт, точный SHA-256 документа, версия агента, фактическая модель и ID ответов API. Неуспешные/частичные прогоны исключаются из средних и остаются в таблице.', '']
    Path(output or directory/'RESULTS.md').write_text('\n'.join(lines),encoding='utf-8')


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--model',default='gemini-3.5-flash-lite')
    parser.add_argument('--directory',default='eval/runs')
    parser.add_argument('--provider',choices=['gemini','openai_compat'],default=os.getenv('LLM_PROVIDER','gemini'))
    parser.add_argument('--thinking-level',choices=['minimal','low','medium','high'])
    parser.add_argument('--cooldown',type=float,default=0)
    parser.add_argument('--results-out')
    parser.add_argument('--jobs',help='Имена через запятую; по умолчанию все 13')
    parser.add_argument('--summarize-only',action='store_true')
    args=parser.parse_args()
    directory=Path(args.directory); directory.mkdir(parents=True,exist_ok=True)
    if not args.summarize_only:
        os.environ['LLM_PROVIDER']=args.provider
        if args.provider=='gemini':
            os.environ['GEMINI_MODEL']=args.model
            os.environ['GEMINI_FALLBACK_MODELS']=''
        else: os.environ['OPENAI_MODEL']=args.model
        os.environ['CRITIC_MODEL']=args.model
        if args.thinking_level: os.environ['GEMINI_THINKING_LEVEL']=args.thinking_level
        selected=args.jobs.split(',') if args.jobs else [j[0] for j in JOBS]
        if not set(selected)<={j[0] for j in JOBS}: parser.error('Неизвестное имя прогона.')
        executed=0
        for label,name,baseline in JOBS:
            if label not in selected: continue
            if executed and args.cooldown>0: time.sleep(min(60,args.cooldown))
            executed+=1
            os.environ['TZ_REVIEW_ANALYSIS_MODE']='single' if label.startswith('single-') else 'multi'
            source=Path('examples' if label.startswith('demo') else 'eval/data')/name
            result=api.review(str(source),baseline=baseline)
            api.save(result,str(directory/f'{label}.md'))
            p=result.passport
            print(f'{label}: {p.status}, {p.model_version}, {p.llm_calls} вызовов, {p.duration_s:.3f} с',flush=True)
    summarize(directory,args.results_out)


if __name__=='__main__': main()
