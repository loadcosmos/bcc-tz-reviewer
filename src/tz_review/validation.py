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


def validate_analysis(analysis, blocks, lint_findings):
    """Ссылочная целостность и цитаты определяются кодом, не доверием к LLM."""
    import re
    from tz_review.linting import is_injection
    from tz_review.models import ChecklistRow, Evidence, Question
    from tz_review.parsing import checklist_items
    by_id = {b.id:b for b in blocks if not is_injection(b)}
    def references(ids, universe, label, required=True):
        if (required and not ids) or len(ids) != len(set(ids)) or not set(ids) <= set(universe):
            raise ReviewValidationError(f'Неверные ссылки: {label}.')
    reqs, drafts = analysis.requirements, analysis.findings
    if len({r.id for r in reqs}) != len(reqs) or len({f.id for f in drafts}) != len(drafts):
        raise ReviewValidationError('Повторяющиеся ID требований или замечаний.')
    for r in reqs:
        references(r.block_ids,by_id,'требование')
        if not r.id.strip() or not r.summary.strip() or any(by_id[x].source != 'document' for x in r.block_ids):
            raise ReviewValidationError('Неверная нарезка требований.')
        if not r.doc_id:
            # Идентификатор документа извлекается из исходного блока, не выдумывается.
            matches = {m.group(1) for bid in r.block_ids for m in re.finditer(r'(?<!\w)([А-ЯA-Z]{1,6}[-‑]\d+)\b',by_id[bid].text)}
            if len(matches) == 1:
                r.doc_id = matches.pop()
        if r.doc_id and not any(r.doc_id in by_id[x].text for x in r.block_ids):
            raise ReviewValidationError('ID документа не найден в тексте.')
    reqids = {r.id for r in reqs}
    findings = []
    aliases: dict[str,str] = {}
    keys = {}
    for f in drafts:
        references(f.block_ids,by_id,'замечание')
        references(f.requirement_ids,reqids,'требования замечания',required=f.scope == 'requirement')
        if f.kind == 'injection' or not f.id.strip() or not f.title.strip() or not f.rationale.strip() or not f.property.strip():
            raise ReviewValidationError('Замечание не имеет обоснования либо содержит служебный вид.')
        key = (f.kind,f.category,f.scope,tuple(sorted(f.block_ids)),f.title.strip().casefold())
        if key in keys:
            aliases[f.id] = keys[key].id
            target = keys[key]
            target.requirement_ids = sorted(set(target.requirement_ids+f.requirement_ids))
            if {'low':0,'medium':1,'high':2}[f.severity] > {'low':0,'medium':1,'high':2}[target.severity]:
                target.severity = f.severity
            continue
        category, status = f.category, 'confirmed'
        rationale = f.rationale
        if f.kind == 'contradiction':
            # Нужны два текстовых основания, сценарий и явно общие условия.
            if len(set(f.block_ids)) < 2 or not (f.scenario or '').strip() or not (f.common_conditions or '').strip():
                category, status = 'question','downgraded'
                rationale += ' Код: общие условия/сценарий или два опорных места не заданы; противоречие не доказано.'
            else:
                rationale += ' Общие условия: '+f.common_conditions
        item = Finding(id=f.id,scope=f.scope,requirement_ids=f.requirement_ids,category=category,kind=f.kind,
            property=f.property,severity=f.severity,title=f.title,rationale=rationale,scenario=f.scenario,
            evidence=[Evidence(block_id=bid,quote=by_id[bid].text) for bid in f.block_ids],
            source='context' if any(by_id[bid].source != 'document' for bid in f.block_ids) else 'llm',status=status)
        findings.append(item)
        keys[key] = item
    findingids = {f.id for f in findings}
    questions = []
    for q in analysis.questions:
        references(q.block_ids,by_id,'вопрос')
        ids = list(dict.fromkeys(aliases.get(fid,fid) for fid in q.finding_ids))
        references(ids,findingids,'замечания вопроса',required=False)
        if not q.id.strip() or not q.text.strip() or not q.impact.strip() or len(q.options) not in {2,3} or len(set(q.options)) != len(q.options) or not all(x.strip() for x in q.options):
            raise ReviewValidationError('Вопрос должен иметь 2–3 варианта и влияние на реализацию.')
        questions.append(Question(**q.model_dump(exclude={'finding_ids'}),finding_ids=ids))
    if len({q.id for q in questions}) != len(questions):
        raise ReviewValidationError('Повторяющиеся ID вопросов.')
    expected = checklist_items(blocks)
    received = {}
    for row in analysis.checklist:
        if row.item not in expected or row.item in received:
            raise ReviewValidationError('Строка чек-листа не существует или повторяется.')
        references(row.finding_ids,{*findingids,*aliases},'чек-лист',required=False)
        row.finding_ids = list(dict.fromkeys(aliases.get(fid,fid) for fid in row.finding_ids))
        if row.status == 'issue' and not row.finding_ids:
            row.status, row.note = 'unknown','Недостаточно ссылок на подтверждающие замечания.'
        received[row.item] = row
    checklist = [received.get(item) or ChecklistRow(item=item,status='unknown',note='Модель не оценила пункт.') for item in expected]
    # ID линтера никогда не подменяют ID аналитика.
    for index, f in enumerate(lint_findings,1):
        f.id = f'L-{index:02d}'
    return reqs,findings+lint_findings,questions,checklist


def ensure_questions(findings,questions):
    """Пониженное противоречие должно остаться решением заказчика, а не исчезнуть."""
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


def apply_criticism(criticism,findings,questions,store):
    candidates = {f.id:f for f in findings if f.source != 'lint'}
    decisions = {d.finding_id:d for d in criticism.decisions}
    if len(decisions) != len(criticism.decisions) or set(decisions) != set(candidates):
        raise ReviewValidationError('Критик не оценил каждое замечание ровно один раз.')
    for fid,d in decisions.items():
        f = candidates[fid]
        if not d.note.strip() or not d.block_ids or not set(d.block_ids) <= store.read_ids:
            raise ReviewValidationError('Критик ссылается на непрочитанные места или не дал основания.')
        if not set(e.block_id for e in f.evidence) <= store.read_ids:
            raise ReviewValidationError('Критик не прочитал все опорные места замечания.')
        if d.decision == 'keep' and d.reason != 'supported':
            raise ReviewValidationError('Решение критика не соответствует коду причины.')
        if d.decision == 'reject' and d.reason not in {'defined_elsewhere','out_of_scope','no_textual_basis','duplicate'}:
            raise ReviewValidationError('Отклонение критика не имеет допустимой причины.')
        if d.reason == 'duplicate':
            target = candidates.get(d.duplicate_of)
            if not target or target.id == fid or decisions[target.id].decision == 'reject':
                raise ReviewValidationError('Некорректная ссылка на дубликат.')
            target.requirement_ids = sorted(set(target.requirement_ids+f.requirement_ids))
            if {'low':0,'medium':1,'high':2}[f.severity] > {'low':0,'medium':1,'high':2}[target.severity]:
                target.severity = f.severity
            target.evidence = list({e.block_id:e for e in target.evidence+f.evidence}.values())
            for q in questions:
                q.finding_ids = list(dict.fromkeys(target.id if x == fid else x for x in q.finding_ids))
        f.critic_note = f'{d.decision}/{d.reason}: {d.note}'
        if d.decision == 'reject':
            f.status = 'rejected'
        elif d.decision == 'downgrade':
            f.status, f.category = 'downgraded','question'
    questions[:] = [q for q in questions if not q.finding_ids or any(candidates[fid].status != 'rejected' for fid in q.finding_ids)]
    ensure_questions(findings,questions)
