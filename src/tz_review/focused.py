"""Общие узкие проходы. Содержимое примеров и эталона здесь отсутствует."""
from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor,as_completed
from copy import deepcopy
import math
import os
import re

from tz_review.models import Requirement
from tz_review.llm import ProviderError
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


def merge_passes(outputs):
    """ID каждого вызова локальны: код строит глобальные ID и склеивает дубли."""
    reqs=[]; findings=[]; reqkeys={}; findingkeys={}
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
            mapped=[rmap[rid] for rid in f.requirement_ids if rid in rmap]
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
            else:
                f.id=f'F-{len(findings)+1:02d}'
                findings.append(f); findingkeys[key]=f
    return Analysis(requirements=reqs,findings=findings,questions=[],checklist=[])


def focused_analysis(provider,store,items,passport):
    contexts=[b.model_dump(exclude_none=True) for b in store.blocks if b.source!='document']
    full={'blocks':[b.model_dump(exclude_none=True) for b in store.blocks], 'glossary':[b.model_dump(exclude_none=True) for b in store.glossary()]}
    jobs=[]
    for index,chunk in enumerate(section_chunks(store.blocks),1):
        jobs.append((f'A{index}',FOCUS_A,{'blocks':[b.model_dump(exclude_none=True) for b in chunk],'context':contexts,'glossary':full['glossary']}))
    jobs.append(('B',FOCUS_B,full))
    if any(re.search(r'\bAPI\b|REST|Swagger|OpenAPI|\bGET\b|\bPOST\b|endpoint|Content-Type',b.text+' '+b.section,re.I) for b in store.blocks):
        jobs.append(('C',FOCUS_C,full))
    outputs={}; errors=[]
    with ThreadPoolExecutor(max_workers=parallelism()) as pool:
        futures={pool.submit(provider.structured,ANALYST+'\n'+instruction,frame(payload),Analysis):label for label,instruction,payload in jobs}
        for future in as_completed(futures):
            label=futures[future]
            try:
                outputs[label]=future.result()
                passport.notes.append(f'Узкий проход {label}: выполнен.')
            except ProviderError as exc:
                errors.append(label)
                passport.notes.append(f'Узкий проход {label}: не выполнен. {exc}')
    merged=merge_passes([outputs[label] for label,_,_ in jobs if label in outputs])
    from tz_review.validation import validate_analysis
    # До вопросов проверяем опорные места кандидатов; цитаты в D берутся из блоков кодом.
    reqs,checked,_,_=validate_analysis(merged,store.blocks,[],passport.notes)
    by_candidate={f.id:f for f in checked}
    merged.findings=[f for f in merged.findings if f.id in by_candidate]
    d_payload={**full,'requirements':[r.model_dump() for r in reqs], 'findings':[f.model_dump() for f in checked], 'checklist_items':items}
    try:
        d=provider.structured(ANALYST+'\n'+FOCUS_D,frame(d_payload),Analysis)
        seen=set()
        for q in d.questions:
            key=(re.sub(r'\W+',' ',q.text.casefold()).strip(),tuple(sorted(q.block_ids)))
            if key in seen: continue
            seen.add(key); q.id=f'Q-{len(merged.questions)+1:02d}'; merged.questions.append(q)
        merged.checklist=d.checklist
        passport.notes.append(f'Узкий проход D: {len(merged.questions)} вопросов; чек-лист оценён.')
    except ProviderError as exc:
        errors.append('D'); passport.notes.append(f'Узкий проход D: не выполнен. {exc}')
    passport.notes.append(f'Анализ: {len(jobs)+1} узких проходов, параллельно до {parallelism()}.')
    return merged,not errors
