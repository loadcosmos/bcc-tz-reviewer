from __future__ import annotations

from tz_review.models import Finding, Question, Verdict


def make_verdict(status: str, findings: list[Finding], questions: list[Question]) -> Verdict:
    active = [f for f in findings if f.status not in {'rejected','answered'} and f.kind != 'injection' and f.source != 'lint']
    blocking = [q.id for q in questions if q.blocking and not q.answer]
    conflicts = [f.id for f in active if f.category == 'defect' and f.kind == 'contradiction' and f.severity == 'high']
    priority = blocking + conflicts + [f.id for f in sorted(active,key=lambda f:{'high':0,'medium':1,'low':2}[f.severity]) if f.id not in conflicts]
    if status != 'complete':
        return Verdict(development='no',testing='no',summary='Проверка не выполнена полностью. Решение о начале разработки и тестирования не выдано.',fix_first=priority,
            rules_applied=['Сбой или частичный прогон → проверка не выполнена; разрешение на начало работ не выдаётся.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])
    if blocking or conflicts:
        return Verdict(development='partial',testing='no',summary='Начинать можно только независимые части; приёмку не утверждать до закрытия: '+', '.join(blocking+conflicts)+'.',fix_first=priority,
            rules_applied=['Доказанное противоречие высокой тяжести или открытый блокирующий вопрос → только независимые части, приёмку не утверждать.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])
    return Verdict(development='yes',testing='yes',summary='Можно начинать разработку и тестирование в границах проверенного текста; решение принимает человек.',fix_first=priority,
        rules_applied=['Полный прогон без доказанного противоречия высокой тяжести и открытых блокирующих вопросов → можно начинать.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])


class ReviewValidationError(ValueError):
    pass


def validate_analysis(analysis, blocks, lint_findings, notes=None):
    """Плохой элемент не уничтожает пригодные элементы ответа модели."""
    import re
    import difflib
    from tz_review.linting import is_injection
    from tz_review.models import ChecklistRow,Evidence,Question
    from tz_review.parsing import checklist_items
    from tz_review.precision import short_fragment
    notes=notes if notes is not None else []
    by_id={b.id:b for b in blocks if b.text.strip() and not is_injection(b)}
    def refs(ids,label):
        valid=list(dict.fromkeys(bid for bid in ids if bid in by_id))
        if len(valid)!=len(ids): notes.append(f'Исправлен элемент {label}: неизвестные/пустые ссылки на блоки отброшены.')
        return valid
    reqs=[]; rids=set()
    for index,raw in enumerate(analysis.requirements,1):
        r=raw.model_copy(deep=True)
        r.block_ids=[bid for bid in refs(r.block_ids,'requirements') if by_id[bid].source=='document']
        if not r.id.strip() or not r.summary.strip() or not r.block_ids or r.id in rids:
            notes.append(f'Отброшен элемент requirements №{index}: нет опорного текста, ID или формулировки либо ID повторяется.'); continue
        if r.doc_id and not any(r.doc_id in by_id[bid].text for bid in r.block_ids):
            r.doc_id=None
            notes.append(f'Исправлен элемент requirements №{index}: выдуманный doc_id заменён на null.')
        elif not r.doc_id:
            matches={m.group(1) for bid in r.block_ids for m in re.finditer(r'(?<!\w)([А-ЯA-Z]{1,6}[-‑]\d+)\b',by_id[bid].text)}
            if len(matches)==1: r.doc_id=matches.pop()
        reqs.append(r); rids.add(r.id)
    findings=[]; aliases={}; keys={}; seen=set()
    for index,raw in enumerate(analysis.findings,1):
        f=raw.model_copy(deep=True); bids=refs(f.block_ids,'findings')
        if not bids or not f.id.strip() or f.id in seen or not f.title.strip() or not f.rationale.strip() or f.kind=='injection':
            notes.append(f'Отброшен элемент findings №{index}: нет проверяемого основания/уникального ID или служебный вид.'); continue
        seen.add(f.id)
        reqids=[rid for rid in f.requirement_ids if rid in rids]
        if len(reqids)!=len(f.requirement_ids): notes.append(f'Исправлен элемент findings №{index}: ссылки на требования восстановлены по блокам.')
        if not reqids: reqids=[r.id for r in reqs if set(r.block_ids)&set(bids)]
        scope=f.scope if f.scope!='requirement' or reqids else 'set'
        category,status=f.category,'confirmed'; rationale=f.rationale
        if f.kind=='contradiction':
            if len(bids)<2 or not (f.scenario or '').strip() or not (f.common_conditions or '').strip():
                category,status='question','downgraded'
                rationale+=' Код: нет двух опорных мест, общих условий или конкретного сценария; противоречие не доказано.'
            else: rationale+=' Общие условия: '+f.common_conditions
        item=Finding(id=f.id,scope=scope,requirement_ids=list(dict.fromkeys(reqids)),category=category,kind=f.kind,
            property=f.property.strip() or 'качество требования — ISO/IEC/IEEE 29148 §5.2.5',severity=f.severity,title=f.title,rationale=rationale,
            scenario=f.scenario,evidence=[Evidence(block_id=bid,quote=short_fragment(by_id[bid].text,f.fragments[bid]) if bid in f.fragments else by_id[bid].text) for bid in bids],
            source='context' if any(by_id[bid].source!='document' for bid in bids) else 'llm',status=status)
        key=(item.kind,tuple(sorted(bids)))
        if key in keys:
            target=keys[key]; aliases[item.id]=target.id
            target.requirement_ids=list(dict.fromkeys(target.requirement_ids+item.requirement_ids))
            if item.rationale not in target.rationale: target.rationale+=' '+item.rationale
            if {'low':0,'medium':1,'high':2}[item.severity]>{'low':0,'medium':1,'high':2}[target.severity]: target.severity=item.severity
            continue
        findings.append(item); keys[key]=item
    from tz_review.precision import normalize_improvements
    normalize_improvements(findings)
    findingids={f.id for f in findings}; questions=[]; qids=set()
    for index,raw in enumerate(analysis.questions,1):
        q=raw.model_copy(deep=True); bids=refs(q.block_ids,'questions')
        options=list(dict.fromkeys(option.strip() for option in q.options if option.strip()))[:3]
        if not bids or not q.text.strip() or not q.impact.strip() or len(options)<2:
            notes.append(f'Отброшен элемент questions №{index}: нет места, влияния или двух вариантов.'); continue
        fid=list(dict.fromkeys(aliases.get(x,x) for x in q.finding_ids if aliases.get(x,x) in findingids))
        if len(fid)!=len(q.finding_ids): notes.append(f'Исправлен элемент questions №{index}: неизвестные ссылки на замечания отброшены.')
        if not fid: fid=[f.id for f in findings if set(bids)&{e.block_id for e in f.evidence}]
        qid=q.id
        if not qid.strip() or qid in qids:
            number=1
            while f'Q-{number:02d}' in qids: number+=1
            qid=f'Q-{number:02d}'
        questions.append(Question(id=qid,blocking=q.blocking,text=q.text,options=options,impact=q.impact,block_ids=bids,finding_ids=fid)); qids.add(qid)
    expected=checklist_items(blocks); received={}
    def canon(text): return re.sub(r'[^\w]+',' ',text.casefold()).strip()
    expected_by_text={canon(item):item for item in expected}
    for row in analysis.checklist:
        row=row.model_copy(deep=True); key=canon(row.item)
        if key not in expected_by_text:
            matches=difflib.get_close_matches(key,list(expected_by_text),n=2,cutoff=.88)
            if len(matches)!=1:
                notes.append('Отброшен элемент checklist: нет соответствующей строки документа.'); continue
            key=matches[0]
        row.item=expected_by_text[key]
        valid={*findingids,*aliases}
        if not set(row.finding_ids)<=valid:
            row.finding_ids=[fid for fid in row.finding_ids if fid in valid]
            row.status,row.note='unknown','Ссылки строки не подтверждены кодом.'
        row.finding_ids=list(dict.fromkeys(aliases.get(fid,fid) for fid in row.finding_ids))
        if row.status=='issue' and not row.finding_ids: row.status,row.note='unknown','Недостаточно ссылок на подтверждающие замечания.'
        if row.item in received and received[row.item].model_dump()!=row.model_dump(): row.status,row.note='unknown','Модель дала несовместимые оценки строки.'
        received[row.item]=row
    checklist=[received.get(item) or ChecklistRow(item=item,status='unknown',note='Модель не оценила пункт.') for item in expected]
    for index,f in enumerate(lint_findings,1): f.id=f'L-{index:02d}'
    return reqs,findings+lint_findings,questions,checklist


def ensure_questions(findings,questions):
    """Пониженное противоречие должно остаться решением заказчика, а не исчезнуть."""
    import re
    from tz_review.models import Question
    for f in findings:
        if f.source == 'lint' or f.status in {'rejected','answered'}:
            continue
        if f.category == 'question' or f.kind == 'contradiction' and f.severity == 'high':
            related = [q for q in questions if f.id in q.finding_ids]
            if related:
                if f.severity == 'high':
                    for q in related:
                        q.blocking = True
                continue
            index = 1
            while f'Q-{index:02d}' in {q.id for q in questions}:
                index += 1
            questions.append(Question(id=f'Q-{index:02d}',blocking=f.severity == 'high',text=f'Как уточнить: {f.title}?',
                options=['Уточнить правило и критерий приёмки в ТЗ','Подтвердить исключение и явно описать его условия'],
                impact='Определяет согласованное правило реализации и ожидаемый результат приёмки.',
                block_ids=[e.block_id for e in f.evidence],finding_ids=[f.id]))
    # Историю ответов сохраняем; автору показываем до 12 открытых выборов.
    unique={}; history=[]
    for q in questions:
        if q.answer:
            history.append(q); continue
        key=re.sub(r'\W+',' ',q.text.casefold()).strip()
        if key in unique:
            other=unique[key]
            other.blocking=other.blocking or q.blocking
            other.finding_ids=list(dict.fromkeys(other.finding_ids+q.finding_ids))
            other.block_ids=list(dict.fromkeys(other.block_ids+q.block_ids))
        else: unique[key]=q
    severity={f.id:{'high':0,'medium':1,'low':2}[f.severity] for f in findings}
    ranked=sorted(unique.values(),key=lambda q:(not q.blocking,min((severity.get(fid,2) for fid in q.finding_ids),default=2),q.id))
    questions[:]=history+ranked[:12]


def apply_criticism(criticism,findings,questions,store,notes=None):
    notes=notes if notes is not None else []
    candidates={f.id:f for f in findings if f.source!='lint'}
    decisions={}
    for d in criticism.decisions:
        if d.finding_id not in candidates or d.finding_id in decisions:
            notes.append('Отброшен элемент критика: неизвестный или повторный ID замечания.'); continue
        decisions[d.finding_id]=d
    for fid,f in candidates.items():
        d=decisions.get(fid)
        valid=bool(d and d.note.strip() and d.block_ids and set(d.block_ids)<=store.read_ids and {e.block_id for e in f.evidence}<=store.read_ids)
        valid=valid and (d.decision!='keep' or d.reason=='supported')
        valid=valid and (d.decision!='reject' or d.reason in {'defined_elsewhere','out_of_scope','no_textual_basis','duplicate','no_conflict_scenario'})
        original={e.block_id for e in f.evidence}
        counters=set(d.counter_block_ids if d else [])|((set(d.block_ids)-original) if d else set())
        counters={bid for bid in counters if bid in store.by_id and bid in store.read_ids}
        if valid and d.decision=='reject' and d.reason=='defined_elsewhere' and not (counters-original): valid=False
        if valid and d.reason=='no_conflict_scenario' and not (d.counterexample_scenario or '').strip(): valid=False
        if valid and d.decision=='reject' and f.kind=='contradiction' and f.scenario and not counters: valid=False
        if valid and d.reason=='duplicate':
            target=candidates.get(d.duplicate_of)
            valid=bool(target and target.id!=fid and decisions.get(target.id) and decisions[target.id].decision!='reject')
        if not valid:
            f.status,f.category='downgraded','question'
            f.critic_note='Код: решение критика отсутствует или не подтверждено доступным текстом; оставлен вопрос.'
            notes.append('Исправлен элемент критика: неподтверждённое решение понижено до вопроса.'); continue
        if d.reason=='duplicate':
            target=candidates[d.duplicate_of]
            target.requirement_ids=list(dict.fromkeys(target.requirement_ids+f.requirement_ids))
            target.evidence=list({e.block_id:e for e in target.evidence+f.evidence}.values())
            if {'low':0,'medium':1,'high':2}[f.severity]>{'low':0,'medium':1,'high':2}[target.severity]: target.severity=f.severity
            for q in questions: q.finding_ids=list(dict.fromkeys(target.id if x==fid else x for x in q.finding_ids))
        from tz_review.models import Evidence
        f.evidence=list({e.block_id:e for e in f.evidence+[Evidence(block_id=bid,quote=store.by_id[bid].text) for bid in sorted(counters)]}.values())
        f.critic_note=f'{d.decision}/{d.reason}: {d.note}'
        if any(store.by_id[bid].source!='document' for bid in counters): f.source='context'
        if counters: f.critic_note+=' Опровергающие блоки: '+', '.join(sorted(counters))+'.'
        if d.counterexample_scenario: f.critic_note+=' Сценарий совместного выполнения: '+d.counterexample_scenario
        if d.decision=='reject': f.status='rejected'
        elif d.decision=='downgrade': f.status,f.category='downgraded','question'
    questions[:]=[q for q in questions if not q.finding_ids or any(candidates.get(fid) and candidates[fid].status!='rejected' for fid in q.finding_ids)]
    ensure_questions(findings,questions)
