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
        analysis = provider.structured(BASELINE if baseline else ANALYST,frame(payload),Analysis)
        requirements,findings,questions,checklist = validate_analysis(analysis,blocks,lint_findings)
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
            requirements,findings,questions,checklist = validate_analysis(analysis,blocks,lint_findings)
        else:
            original_questions = prior.questions if prior else []
        ensure_questions(findings,questions)
        if answers:
            previous_findings = prior.findings if prior else initial_findings
            previous_ids = {f.id for f in previous_findings if f.source != 'lint'}
            if not previous_ids <= {f.id for f in findings}:
                raise ReviewValidationError('Повторная оценка потеряла прежние замечания без решения о закрытии.')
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
            raise ReviewValidationError('Ответы содержат неизвестные ID или тексты вопросов; используйте предыдущий отчёт.')
        allowed = {fid for q,_ in answered.values() for fid in q.finding_ids}
        if not set(analysis.answered_finding_ids) <= allowed:
            raise ReviewValidationError('Модель закрыла замечания, не связанные с ответами человека.')
        for q in questions:
            old = next((old for old,_ in answered.values() if old.id == q.id),None)
            if old and old.text != q.text:
                raise ReviewValidationError('Модель изменила формулировку отвеченного вопроса.')
        if not baseline:
            candidates = [f for f in findings if f.source != 'lint']
            if candidates:
                critic_data = {'findings':[f.model_dump() for f in candidates], 'answers':answers,
                    'sections':list(dict.fromkeys(b.section for b in store.blocks)), 'checklist_items':checklist_items(blocks)}
                mode = os.getenv('CRITIC_TOOLS','auto')
                if mode not in {'on','off','auto'}:
                    raise ProviderError('CRITIC_TOOLS должен быть auto, on или off.')
                def without_tools():
                    selected = set()
                    for f in candidates:
                        for e in f.evidence:
                            index = next(i for i,b in enumerate(store.blocks) if b.id == e.block_id)
                            selected.update(b.id for b in store.blocks[max(0,index-1):index+2])
                    selected.update(b.id for b in store.glossary())
                    store.read_ids.update(selected)
                    critic_data['supporting_blocks'] = [b.model_dump() for b in store.blocks if b.id in selected]
                    passport.notes.append('Критик: режим off; опорные и соседние блоки, глоссарий подложены кодом.')
                    return provider.structured(CRITIC+' Режим off: инструменты недоступны, читай supporting_blocks; дай решения по схеме.',
                        frame(critic_data),Criticism,model=os.getenv('CRITIC_MODEL') or None)
                if mode == 'off':
                    criticism = without_tools()
                else:
                    try:
                        passport.notes.append('Критик: режим on (function calling).')
                        criticism = provider.critic(CRITIC,frame(critic_data),Criticism,store.execute)
                    except ToolsUnsupportedError:
                        if mode != 'auto' or os.getenv('LLM_PROVIDER','gemini') != 'openai_compat':
                            raise
                        passport.notes.append('CRITIC_TOOLS=auto: провайдер отказал tools/tool_choice; однократный переход в off.')
                        criticism = without_tools()
                apply_criticism(criticism,findings,questions,store)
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
        passport.status = 'complete'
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
