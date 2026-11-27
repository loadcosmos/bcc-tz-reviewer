from __future__ import annotations
import os
import logging
from types import SimpleNamespace

from tz_review.document import DocumentStore
from tz_review.llm import ProviderError,get_provider
from tz_review.models import ChecklistRow,Question
from tz_review.validation import validate_analysis,ensure_questions,apply_criticism
from tz_review.parsing import checklist_items
from tz_review.diagnostics import write_diagnostics
log=logging.getLogger('tz_review.pipeline')


def analyze(blocks,lint_findings,passport,answers,baseline,prior=None):
    from tz_review.api import provisional_requirements
    from tz_review.focused import focused_analysis
    from tz_review.narrow import resolve_answers,code_checklist
    store=DocumentStore(blocks)
    for index,f in enumerate(lint_findings,1): f.id=f'L-{index:02d}'
    requirements=provisional_requirements(blocks); findings=lint_findings; questions=[]
    checklist=[ChecklistRow(item=item,status='unknown',note='Проверка ещё не выполнена.') for item in checklist_items(blocks)]
    analysis_available=False; answered=set()
    try:
        provider=get_provider(passport)
        if answers and prior:
            requirements,findings,questions,answered=resolve_answers(provider,store,prior,answers,passport)
            findings+=lint_findings; analysis_available=True
            passport.notes.append('Повторная оценка связанных замечаний по ответам автора; остальные основания сохранены.')
        else:
            simple=baseline or os.getenv('TZ_REVIEW_ANALYSIS_MODE','multi')=='single'
            analysis,analysis_available=focused_analysis(provider,store,checklist_items(blocks),passport,simple=simple,baseline=baseline)
            requirements,findings,questions,checklist=validate_analysis(analysis,blocks,lint_findings,passport.notes)
            if not requirements:
                requirements=provisional_requirements(blocks)
                passport.notes.append('Невыполнены проходы: выделение нормативных требований; нарезка предварительная.')
            ensure_questions(findings,questions)
            if answers:
                # Один Q-ID без предыдущего отчёта не подтверждает, какой вопрос имел в виду автор.
                usable={key:value for key,value in answers.items() if not key.startswith('Q-')}
                if usable:
                    previous=SimpleNamespace(requirements=requirements,findings=findings,questions=questions)
                    requirements,findings,questions,answered=resolve_answers(provider,store,previous,usable,passport)
                    findings+=lint_findings
                if set(answers)-set(usable): passport.notes.append('Ответы по Q-ID не учтены: нет сохранённого отчёта. Используйте текст вопроса.')
        if not baseline:
            candidates=[f for f in findings if f.source!='lint']
            if candidates:
                from tz_review.criticism import run_critics
                criticism=run_critics(provider,candidates,questions,store,passport,answers)
                apply_criticism(criticism,findings,questions,store,passport.notes)
            for fid in answered:
                f=next((f for f in findings if f.id==fid),None)
                if f and f.status!='rejected': f.status='answered'
            for q in list(questions):
                if not q.answer: continue
                unresolved=[f for f in findings if f.source!='lint' and f.id in q.finding_ids and f.status not in {'answered','rejected'}]
                if unresolved:
                    number=1
                    while f'Q-{number:02d}' in {item.id for item in questions}: number+=1
                    questions.append(q.model_copy(update={'id':f'Q-{number:02d}','answer':None,'text':'Ответ не закрыл вопрос: '+q.text}))
            ensure_questions(findings,questions)
            write_diagnostics(passport,critic_applied=[{'id':f.id,'status':f.status,'category':f.category,'reason':f.critic_note} for f in findings if f.source!='lint'])
            covered={fid for q in questions if not q.answer for fid in q.finding_ids}
            remaining=sum(f.category in {'question','missing_context'} and f.source!='lint' and f.status not in {'rejected','answered'} and f.id not in covered for f in findings)
            if remaining: passport.notes.append(f'В уточнении выбраны до 12 приоритетных вопросов; ещё {remaining} оснований см. в замечаниях отчёта.')
        checklist=code_checklist(blocks,findings,[])
        from tz_review.precision import normalize_improvements,summary_questions
        from tz_review.diagnostics import read_diagnostics
        normalize_improvements(findings)
        substantive={f.id for f in findings if f.category!='improvement'}
        questions[:]=[q for q in questions if q.answer or not q.finding_ids or any(fid in substantive for fid in q.finding_ids)]
        summary_questions(read_diagnostics(passport).get('audits',[]),requirements,questions,findings,blocks)
        ensure_questions(findings,questions)
        write_diagnostics(passport,fragments={f.id:[{'block_id':e.block_id,'text':e.quote} for e in f.evidence if e.quote and len(e.quote.split())<=12 and any(b.id==e.block_id and e.quote in b.text for b in blocks)] for f in findings},raw_responses=getattr(provider,'_raw_records',[]))
        passport.status='complete' if analysis_available else 'partial'
        passport.notes=[note for note in passport.notes if not note.startswith('Нарезка без LLM')]
        write_diagnostics(passport,max_input_tokens=getattr(provider,'_max_input_tokens',0),thinking=os.getenv('GEMINI_THINKING_LEVEL','default'),repaired_responses=len(getattr(provider,'_repaired_ids',[])),discarded_responses=len(getattr(provider,'_discarded_ids',[])),repair_events=getattr(provider,'_repair_events',0),discarded_elements=getattr(provider,'_discard_events',0))
        write_diagnostics(passport,openai_usage=getattr(provider,'_openai_usage',[]),usage_cost_usd=getattr(provider,'_usage_cost_usd',0),budget_consumed_usd=getattr(provider,'_cost_usd',0))
        if answers:
            passport.notes.append(f'Повтор с ответами: закрыто {sum(f.status=="answered" for f in findings)} замечаний.')
            if prior: passport.notes.append('Вердикт предыдущего отчёта: '+prior.verdict.summary)
        if baseline: passport.notes.append('Baseline: один простой проход по фрагментам под пределом контекста, без матрицы/групп/критика.')
    except ProviderError as exc:
        passport.status='complete' if analysis_available else 'partial' if passport.llm_calls else 'failed'
        passport.notes.append('Невыполнены проходы: '+str(exc))
    finally:
        if 'provider' in locals():write_diagnostics(passport,raw_responses=getattr(provider,'_raw_records',[]),openai_usage=getattr(provider,'_openai_usage',[]),usage_cost_usd=getattr(provider,'_usage_cost_usd',0),budget_consumed_usd=getattr(provider,'_cost_usd',0),cost_skipped_calls=getattr(provider,'_cost_skipped_calls',0))
    from tz_review.budget import apply_budget_status
    apply_budget_status(passport)
    log.info('Проверка завершена: статус %s; замечаний %s; вопросов %s.',passport.status,len(findings),len(questions))
    return requirements,findings,questions,checklist
