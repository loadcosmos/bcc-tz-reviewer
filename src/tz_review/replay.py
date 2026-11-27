"""Повторная обработка сохранённых ответов аудита, без сети и чтения исходного ТЗ."""
from __future__ import annotations
import json,time
from pathlib import Path
from types import SimpleNamespace
from tz_review.models import ReviewResult
from tz_review.schemas import Analysis,BinaryBatch,BinaryResult
from tz_review.diagnostics import read_diagnostics,write_diagnostics
from tz_review.document import DocumentStore
from tz_review.auditing import CHECKS,audit_batch
from tz_review.validation import validate_analysis,ensure_questions,make_verdict
from tz_review.precision import short_fragment,normalize_improvements,summary_questions,non_russian


def replay_review(path,*,presentation_only=False):
    from tz_review.api import _now,_version
    from tz_review.candidates import requirement_candidates
    from tz_review.linting import lint
    from tz_review.narrow import code_checklist
    started=time.monotonic();original=ReviewResult.model_validate_json(Path(path).read_text());result=original.model_copy(deep=True)
    from tz_review.budget import apply_budget_status
    cost_limited=apply_budget_status(result.passport)
    if presentation_only:
        p=result.passport;version=_version()
        if cost_limited:result.verdict=make_verdict('partial',result.findings,result.questions)
        p.notes.append(f'REPLAY (только вывод): ответы модели получены на {original.passport.agent_version}, исходный прогон {original.review_id}; отчёт пересобран на {version} в {_now()}. Новых сетевых вызовов: 0, стоимость пересборки $0. Вызовы, токены, время и стоимость первичного анализа сохранены.')
        p.agent_version=version
        write_diagnostics(p,presentation_only=True,source_review_id=original.review_id,source_agent_version=original.passport.agent_version,render_version=version,rendered_at=_now(),render_llm_calls=0)
        result.review_id+='-render'
        return result
    old=read_diagnostics(result.passport);usage={k:getattr(original.passport,k) for k in ('llm_calls','tokens_in','tokens_out','duration_s','agent_version','model_version')}
    p=result.passport;p.started_at=_now();p.agent_version=_version();p.model_requested='replay: '+original.passport.model_requested;p.llm_calls=p.tokens_in=p.tokens_out=0
    p.notes=[n for n in p.notes if not n.startswith(('TZ_REVIEW_DIAGNOSTICS=','API ответ:','Проход ','Критик:','Размер малого запроса:'))]
    p.notes.append('REPLAY: сеть и исходный файл не читались; использованы сохранённые таблицы аудита и исторические решения. Не является новым прогоном модели.')
    p.notes.append('Исходный паспорт: '+json.dumps(usage,ensure_ascii=False))
    store=DocumentStore(result.blocks);eligible={bid for r in requirement_candidates(result.blocks) for bid in r.block_ids}
    reqs=[r for r in result.requirements if set(r.block_ids)&eligible]
    byreq={r.id:r for r in reqs};drafts=[];audits=[];counter=0
    for row in old.get('audits',[]):
        req=byreq.get(row.get('requirement_id'))
        if not req:continue
        new={'requirement_id':req.id,'role':'requirement'}
        for field in CHECKS:
            answer=row.get(field,{})
            if not answer or answer.get('not_checked'):new[field]=answer;continue
            status=answer.get('status','unknown');raw=BinaryResult(requirement_id=req.id,answer={'ok':'yes','issue':'no','unknown':'unknown','not_applicable':'not_applicable'}.get(status,'unknown'),quote=answer.get('quote',''),reason=answer.get('explanation',''),second_quote=answer.get('second_quote',''))
            provider=SimpleNamespace(passport=p,structured=lambda *args,raw=raw,**kwargs:BinaryBatch(results=[raw]),repair=lambda message,**kwargs:p.notes.append(message))
            analysis,rows,_=audit_batch(provider,store,[req],field)
            for item in rows:new[field]={k:v for k,v in item.items() if k not in {'requirement_id','field'}}
            for draft in analysis.findings:
                counter+=1;draft.id=f'FR-{counter:03d}';drafts.append(draft)
        audits.append(new)
    _,rebuilt,_,_=validate_analysis(Analysis(requirements=reqs,findings=drafts,questions=[],checklist=[]),result.blocks,[],p.notes)
    labels=tuple(value[0] for value in CHECKS.values())
    def is_audit(f):return bool(old.get('audits')) and f.source!='lint' and f.property.startswith(labels)
    prior={ (f.kind,tuple(sorted(e.block_id for e in f.evidence))):f for f in original.findings if is_audit(f)}
    findings=[f.model_copy(deep=True) for f in original.findings if f.source!='lint' and not is_audit(f)]
    for f in rebuilt:
        historical=prior.get((f.kind,tuple(sorted(e.block_id for e in f.evidence))))
        if historical:
            f.id=historical.id;f.status=historical.status;f.critic_note=historical.critic_note
            if historical.status=='downgraded':f.category='question'
        findings.append(f)
    fresh_lint=lint(result.blocks)
    for i,f in enumerate(fresh_lint,1):
        f.id=f'L-{i:02d}'
        for e in f.evidence:
            source=store.by_id[e.block_id].text;quote=''
            if f.kind=='ambiguity':
                words=Path(__file__).with_name('lint_words.txt').read_text().splitlines()
                quote=next((w for w in words if w.casefold() in source.casefold()),'')
            elif f.kind=='api_contract':
                import re
                match=re.search(r'GET|ERROR|FAILED',source);quote=match[0] if match else ''
            elif len(source.split())<=12:quote=source
            if quote:e.quote=short_fragment(source,quote)
        findings.append(f)
    normalize_improvements(findings);result.requirements=reqs;result.findings=findings
    existing={f.id for f in findings if f.status not in {'rejected','answered'} and f.category!='improvement'}
    result.questions=[q for q in result.questions if q.answer or not q.finding_ids or any(fid in existing for fid in q.finding_ids)]
    summary_questions(audits,reqs,result.questions,findings,result.blocks);ensure_questions(findings,result.questions)
    if non_russian({'findings':[{'title':f.title,'rationale':f.rationale} for f in findings]}):p.notes.append('Внимание: в исходных ответах есть нерусский текст; replay не вызывает модель для перевода.')
    result.checklist=code_checklist(result.blocks,findings,audits)
    limited=any(n.startswith('Невыполнены проходы:') for n in p.notes)
    result.verdict=make_verdict('partial' if limited else p.status,findings,result.questions)
    result.review_id+='-replay';p.finished_at=_now();p.duration_s=round(time.monotonic()-started,3)
    fragments={f.id:[{'block_id':e.block_id,'text':e.quote} for e in f.evidence if e.quote and len(e.quote.split())<=12 and e.quote in store.by_id[e.block_id].text] for f in findings}
    write_diagnostics(p,**{**old,'audits':audits,'fragments':fragments,'replay_source':str(path),'original_usage':usage,'raw_responses':old.get('raw_responses',[]),'replay_counts':{'before':len(original.findings),'after':len(findings)}})
    return result
