"""Общие узкие проходы. Содержимое примеров и эталона здесь отсутствует."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor,as_completed
from copy import deepcopy
import math
import os
import re
import logging
log=logging.getLogger('tz_review.analysis')

from tz_review.models import Requirement
from tz_review.llm import ProviderError,BudgetExceededError
from tz_review.prompts import ANALYST, frame
from tz_review.schemas import Analysis

FOCUS_A = '''Проход A: проверь только каждый нормативный пункт переданных разделов:
неоднозначность, проверяемость, атомарность, полноту условий, границ, единиц, ошибок и ролей.
Не выводи межраздельные противоречия без недостающего глобального контекста. Покрой нарезкой
все нормативные блоки, включая таблицы и пункты без ID. checklist и questions оставь пустыми:
они заполняются отдельным проходом. Не называй отсутствие сведений доказанным дефектом,
если есть вероятность определения в другом разделе: используй missing_context или question.'''
FOCUS_B = '''Проход B: проверь весь документ и контекст только на межраздельные противоречия,
несогласованность, термины без определения и разные названия одной сущности. Ищи определения
во ВСЕХ частях. Для каждого противоречия обязательны два опорных блока, общие условия и
достижимый сценарий несовместимости. Не считай разные условия или единицы противоречием
без доказательства. checklist и questions оставь пустыми для отдельного прохода.'''
FOCUS_C = '''Проход C: проверь API-контракт в связке с остальными частями спецификации:
метод и смысл операции, HTTP-статусы и бизнес-ошибки, поля/типы/обязательность, примеры
против описания, идемпотентность, авторизацию и ссылки между частями. Разделяй доказанное
несоответствие текста, допустимый выбор дизайна и нехватку контекста. Не выдумывай
корпоративные требования. checklist и questions оставь пустыми для отдельного прохода.'''
FOCUS_D = '''Проход D: на входе весь документ и уже проверенные кодом кандидаты замечаний.
Сформулируй уточняющие вопросы без дублей, сначала блокирующие. Для нетривиального
документа ориентир 5–12 содержательных вопросов, но не выдумывай вопросы ради количества:
если оснований меньше, верни меньше или ноль. У каждого 2–3 варианта, impact и ссылки
на block_ids и известные finding_ids. Не спрашивай то, что определено в другом разделе.
Заполни каждую строку checklist_items, статусы и ссылки на существующие finding_ids.
requirements и findings верни пустыми: текущие кандидаты уже объединены кодом.
Не изменяй ID переданных кандидатов; выдай вопросы, а не ответь за владельца документа.'''


def parallelism() -> int:
    try:
        return max(1,min(3,int(os.getenv('TZ_REVIEW_PARALLELISM','3'))))
    except ValueError:
        return 3


def section_chunks(blocks):
    main=[b for b in blocks if b.source=='document']
    target=max(8000,math.ceil(sum(len(b.text) for b in main)/6))
    chunks=[]; current=[]; size=0; section=None
    for b in main:
        key=' / '.join(b.section.split(' / ')[:2])
        if current and (size+len(b.text)>target or key!=section and size>target*.5):
            chunks.append(current); current=[]; size=0
        current.append(b); size+=len(b.text); section=key
    if current: chunks.append(current)
    return chunks


def merge_passes(outputs,base_requirements=None):
    """ID каждого вызова локальны: код строит глобальные ID и склеивает дубли."""
    reqs=[r.model_copy(deep=True) for r in (base_requirements or [])]; findings=[]; reqkeys={tuple(sorted(r.block_ids)):r for r in reqs}; findingkeys={}
    for out in outputs:
        rmap={}
        for req in out.requirements:
            key=tuple(sorted(req.block_ids))
            if key not in reqkeys:
                item=req.model_copy(deep=True,update={'id':f'R-{len(reqs)+1:02d}'})
                reqs.append(item); reqkeys[key]=item
            rmap[req.id]=reqkeys[key].id
        for raw in out.findings:
            f=raw.model_copy(deep=True)
            global_ids={r.id for r in reqs}
            mapped=[rmap.get(rid,rid) for rid in f.requirement_ids if rid in rmap or rid in global_ids]
            if not mapped:
                mapped=[r.id for r in reqs if set(r.block_ids)&set(f.block_ids)]
            f.requirement_ids=list(dict.fromkeys(mapped))
            if f.scope=='requirement' and not f.requirement_ids: f.scope='set'
            key=(f.kind,tuple(sorted(f.block_ids)))
            if key in findingkeys:
                target=findingkeys[key]
                target.requirement_ids=list(dict.fromkeys(target.requirement_ids+f.requirement_ids))
                if f.rationale not in target.rationale: target.rationale+=' Дополнительный проход: '+f.rationale
                if {'low':0,'medium':1,'high':2}[f.severity]>{'low':0,'medium':1,'high':2}[target.severity]: target.severity=f.severity
                if f.category=='defect': target.category='defect'
                if not target.scenario: target.scenario=f.scenario
                if not target.common_conditions: target.common_conditions=f.common_conditions
                target.fragments.update({bid:quote for bid,quote in f.fragments.items() if quote})
            else:
                f.id=f'F-{len(findings)+1:02d}'
                findings.append(f); findingkeys[key]=f
    return Analysis(requirements=reqs,findings=findings,questions=[],checklist=[])


def audit_batch_size():
    explicit=os.getenv('TZ_REVIEW_BATCH_SIZE','').strip()
    if explicit:
        try: return max(1,min(8,int(explicit)))
        except ValueError: return 1
    model=os.getenv('OPENAI_MODEL','')
    weak=os.getenv('LLM_PROVIDER')=='openai_compat' and ('localhost:11434' in os.getenv('OPENAI_BASE_URL','') or re.search(r'(?i)(?:^|[-_:])[1-6]b(?:$|[-_:])',model))
    return 1 if weak else 8


def focused_analysis(provider,store,items,passport,*,simple=False,baseline=False):
    from tz_review.auditing import audit_batch,pair_batch,audit_batches,audit_partition,CHECKS
    from tz_review.candidates import requirement_candidates,contradiction_groups
    from tz_review.diagnostics import write_diagnostics
    from tz_review.validation import validate_analysis
    from tz_review.narrow import fragment_review,chunks,ask_question,ask_questions,code_checklist
    registry=requirement_candidates(store.blocks); groups=[] if simple else contradiction_groups(store.blocks)
    log.info('Нарезка: %s требований; связанных пар %s.',len(registry),len(groups))
    jobs=[]; coded=[]; code_stats=[]
    if simple:
        for i,chunk in enumerate(chunks([b for b in store.blocks if b.source=='document']),1): jobs.append((f'S{i}','simple',chunk))
    else:
        # Один пункт и фиксированный список проверок: слабой модели не нужно держать весь ТЗ.
        size=audit_batch_size()
        for field in CHECKS:
            active,rows=audit_partition(store,registry,field); coded.extend(rows)
            if rows: code_stats.append({'pass':f'A-code:{field}','status':'complete','candidates':0,'checked':len(rows),'missing_items':0,'evaluated_by':'code'})
            for i,batch in enumerate(audit_batches(store,active,size,field=field),1):
                jobs.append((f'A{i}:{field}','audit',(batch,field)))
        for i,group in enumerate(groups,1): jobs.append((f'G{i}','pairs',[group]))
        api_blocks=[b for b in store.blocks if re.search(r'\bAPI\b|REST|request|response|query',b.section,re.I) or re.search(r'REST type|HTTP method|Content.Type|Response type|Request URL',b.text,re.I)]
        for i,chunk in enumerate(chunks(api_blocks,1800),1): jobs.append((f'C{i}','api',chunk))
    outputs={}; errors=[]; audits=coded; pairs=[]; stats=code_stats; audited=[]
    def run(kind,data):
        if kind=='audit': return audit_batch(provider,store,data[0],data[1])
        if kind=='pairs':
            result,rows=pair_batch(provider,store,data); return result,rows,0
        return fragment_review(provider,store,data,baseline=baseline or kind=='simple'),[],0
    with ThreadPoolExecutor(max_workers=parallelism()) as pool:
        futures={pool.submit(run,kind,data):(label,kind,data) for label,kind,data in jobs}
        for future in as_completed(futures):
            label,kind,data=futures[future]
            try:
                result,rows,missing=future.result(); outputs[label]=result
                if kind=='audit': audits.extend(rows); audited.extend(result.requirements)
                if kind=='pairs': pairs.extend(rows)
                checked_count=len(rows)-missing if kind in {'audit','pairs'} else len(data)
                stats.append({'pass':label,'status':'complete','candidates':len(result.findings),'checked':checked_count,'missing_items':missing})
                if missing:
                    errors.append(label+':items')
                    passport.notes.append(f'Проход {label}: ответ не покрыл {missing} пунктов; они не считаются проверенными.')
                passport.notes.append(f'Проход {label}: кандидатов до критика {len(result.findings)}, оценено {checked_count}, пропущено {missing}.')
                log.info('Проход %s: проверено %s; кандидатов %s; пропущено %s.',label,checked_count,len(result.findings),missing)
            except ProviderError as exc:
                count=len(data[0]) if kind=='audit' else len(data)
                budget=isinstance(exc,BudgetExceededError)
                errors.append(label); stats.append({'pass':label,'status':'skipped' if budget else 'failed','candidates':0,'checked':0,'missing_items':count,'skipped_calls':1,'reason':'cost_limit' if budget else 'provider_error'})
                passport.notes.append(f'Проход {label} не выполнен после повторов: {exc}')
                log.warning('Проход %s: проверено 0; пропущено %s; причина: %s.',label,count,exc)
                if kind=='audit':
                    audited.extend(data[0])
                    audits.extend({'requirement_id':req.id,'field':data[1],'status':'unknown','not_checked':True} for req in data[0])
    assembled={}
    for row in audits:
        entry=assembled.setdefault(row['requirement_id'],{'requirement_id':row['requirement_id'],'role':'requirement'})
        entry[row['field']]={key:value for key,value in row.items() if key not in {'field','requirement_id'}}
    audits=list(assembled.values())
    if simple: audited=registry
    order={r.id:i for i,r in enumerate(registry)}
    audited=sorted({r.id:r for r in audited}.values(),key=lambda r:order[r.id])
    merged=merge_passes([outputs[label] for label,_,_ in jobs if label in outputs],audited)
    reqs,checked,_,_=validate_analysis(merged,store.blocks,[],passport.notes)
    merged.requirements=reqs; valid={f.id for f in checked}; merged.findings=[f for f in merged.findings if f.id in valid]
    if not baseline:
        selected=sorted(checked,key=lambda f:({'high':0,'medium':1,'low':2}[f.severity],f.id))[:12]
        try: merged.questions=ask_questions(provider,store,selected)
        except ProviderError as exc:
            errors.append('D'); passport.notes.append(f'Проход D не выполнен после повторов: {exc}')
            log.warning('Проход D: пропущено уточнение; причина: %s.',exc)
        log.info('Уточнение: сформулировано вопросов %s.',len(merged.questions))
    merged.checklist=code_checklist(store.blocks,checked,audits)
    stats.append({'pass':'D','status':'limited' if 'D' in errors else 'complete','candidates':0,'questions':len(merged.questions)})
    passport.notes.append(f'Размер пачки требований: {audit_batch_size()}; локально слабая модель — один пункт.')
    write_diagnostics(passport,batch_size=audit_batch_size(),actual_batch_sizes=[len(data[0]) for _,kind,data in jobs if kind=='audit'],passes=stats,audits=audits,groups=groups,pair_assessments=pairs,candidates_before_critic=len(checked),analysis_mode='simple' if simple else 'fixed-matrix')
    if errors: passport.notes.append('Невыполнены проходы: '+', '.join(errors)+'. Покрытие проверки ограничено.')
    passport.notes.append(f'Анализ: {len(jobs)} малых проверок, параллельно до {parallelism()}.')
    usable=[p for p in stats if p['pass']!='D' and p.get('evaluated_by')!='code' and p['status']=='complete' and (not p['pass'].startswith('A') or p.get('checked',0)>0)]
    return merged,bool(usable)
