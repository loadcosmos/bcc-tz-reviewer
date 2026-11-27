from __future__ import annotations

import os

from tz_review.document import DocumentStore
from tz_review.llm import ProviderError, ToolsUnsupportedError, get_provider
from tz_review.models import ReviewResult
from tz_review.prompts import ANALYST, BASELINE, CRITIC, frame
from tz_review.schemas import Analysis, Criticism
from tz_review.validation import ReviewValidationError, apply_criticism, ensure_questions, validate_analysis


def analyze(blocks,lint_findings,passport,answers,baseline,prior: ReviewResult | None = None):
    from tz_review.api import provisional_requirements
    from tz_review.models import ChecklistRow
    from tz_review.parsing import checklist_items
    store = DocumentStore(blocks)
    requirements = provisional_requirements(blocks)
    findings,questions = lint_findings,[]
    checklist = [ChecklistRow(item=i,status='unknown',note='Семантическая проверка не завершена.') for i in checklist_items(blocks)]
    payload = {'blocks':[b.model_dump() for b in store.blocks], 'glossary':[b.model_dump() for b in store.glossary()], 'checklist_items':checklist_items(blocks)}
    try:
        provider = get_provider(passport)
        if prior and answers:
            payload['prior_review'] = prior.model_dump(include={'requirements','findings','questions','checklist','verdict'})
            payload['prior_review']['findings'] = [f.model_dump() for f in prior.findings if f.source != 'lint']
            payload['answers'] = answers
        complete=True
        if not baseline and not answers and os.getenv('TZ_REVIEW_ANALYSIS_MODE','multi')!='single':
            from tz_review.focused import focused_analysis
            analysis,complete=focused_analysis(provider,store,checklist_items(blocks),passport)
        else:
            analysis = provider.structured(BASELINE if baseline else ANALYST,frame(payload),Analysis)
            passport.notes.append('Аналитик: один широкий проход.')
        requirements,findings,questions,checklist = validate_analysis(analysis,blocks,lint_findings,passport.notes)
        if not requirements:
            raise ReviewValidationError('Аналитик не выделил требований; покрытие проверки не подтверждено.')
        ensure_questions(findings,questions)
        # Без предыдущего сохранённого отчёта сначала получаем формулировки, затем повторно
        # анализируем с ответами: один Q-ID без самого вопроса не является контекстом.
        if answers and not prior:
            payload['prior_review'] = {'requirements':[r.model_dump() for r in requirements], 'findings':[f.model_dump() for f in findings if f.source != 'lint'], 'questions':[q.model_dump() for q in questions]}
            payload['answers'] = answers
            original_questions = list(questions)
            initial_findings = list(findings)
            analysis = provider.structured(BASELINE if baseline else ANALYST,frame(payload),Analysis)
            requirements,findings,questions,checklist = validate_analysis(analysis,blocks,lint_findings,passport.notes)
        else:
            original_questions = prior.questions if prior else []
        ensure_questions(findings,questions)
        if answers:
            previous_findings = prior.findings if prior else initial_findings
            previous_ids = {f.id for f in previous_findings if f.source != 'lint'}
            if not previous_ids <= {f.id for f in findings}:
                findings.extend(f.model_copy(deep=True) for f in previous_findings if f.source!='lint' and f.id not in {item.id for item in findings})
                passport.notes.append('Восстановлены пропущенные прежние замечания для повторной проверки критиком.')
            for old in original_questions:
                if old.id not in {q.id for q in questions}:
                    questions.append(old.model_copy(update={'answer':None}))
        answered = {}
        for q in original_questions:
            value = answers.get(q.text,answers.get(q.id))
            if value and value.strip():
                answered[q.id] = (q,value)
        unknown = set(answers)-{key for q,_ in answered.values() for key in (q.id,q.text)}
        if unknown:
            passport.notes.append('Неизвестные ID или тексты ответов не учтены; используйте вопросы предыдущего отчёта.')
        allowed = {fid for q,_ in answered.values() for fid in q.finding_ids}
        if not set(analysis.answered_finding_ids) <= allowed:
            analysis.answered_finding_ids=[fid for fid in analysis.answered_finding_ids if fid in allowed]
            passport.notes.append('Необоснованное закрытие замечаний отклонено кодом.')
        for q in questions:
            old = next((old for old,_ in answered.values() if old.id == q.id),None)
            if old and old.text != q.text:
                q.text=old.text
                passport.notes.append('Восстановлена формулировка отвеченного вопроса из предыдущего отчёта.')
        if not baseline:
            candidates = [f for f in findings if f.source != 'lint']
            if candidates:
                from tz_review.criticism import run_critics
                criticism=run_critics(provider,candidates,questions,store,passport,answers)
                apply_criticism(criticism,findings,questions,store,passport.notes)
            else:
                passport.notes.append('Кандидатов замечаний нет: критик не вызывался.')
        for fid in analysis.answered_finding_ids:
            item = next((f for f in findings if f.id == fid),None)
            if item and item.status != 'rejected':
                item.status = 'answered'
        for q,answer in answered.values():
            current = next((item for item in questions if item.id == q.id),None)
            if not current:
                current = q.model_copy(deep=True)
                questions.append(current)
            current.answer = answer
            # Полученный, но не устраняющий дефект ответ не снимает блокировку вердикта:
            # создаём отдельный открытый вопрос с теми же доказательствами.
            unresolved = [f for f in findings if f.id in q.finding_ids and f.status not in {'answered','rejected'}]
            if unresolved:
                index=1
                while f'Q-{index:02d}' in {item.id for item in questions}:
                    index+=1
                questions.append(q.model_copy(update={'id':f'Q-{index:02d}','answer':None,'text':'Ответ не закрыл вопрос: '+q.text}))
        active = {f.id for f in findings if f.status not in {'answered','rejected'}}
        for row in checklist:
            row.finding_ids = [fid for fid in row.finding_ids if fid in active]
            if row.status == 'issue' and not row.finding_ids:
                row.status,row.note='unknown','Связанные замечания закрыты или отклонены; пункт требует подтверждения.'
        passport.status = 'complete' if complete else 'partial'
        passport.notes = [n for n in passport.notes if not n.startswith('Нарезка без LLM')]
        if answers:
            passport.notes.append('Повторный прогон с ответами человека; закрыто замечаний: '+str(sum(f.status=='answered' for f in findings))+'.')
            if prior:
                passport.notes.append('Вердикт предыдущего отчёта: '+prior.verdict.summary)
        if baseline:
            passport.notes.append('Baseline: один промпт, без линтеров и критика (с ответами требуется повторная оценка).')
    except (ProviderError,ReviewValidationError) as exc:
        passport.status = 'partial' if passport.llm_calls else 'failed'
        passport.notes.append(str(exc))
    return requirements,findings,questions,checklist
