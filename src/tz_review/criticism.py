from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor,as_completed
import os
import logging
log=logging.getLogger('tz_review.critic')
from tz_review.document import DocumentStore
from tz_review.focused import parallelism,audit_batch_size
from tz_review.llm import ProviderError,ToolLimitError,ToolsUnsupportedError,BudgetExceededError
from tz_review.prompts import SECURITY,frame
from tz_review.schemas import Criticism,CriticReply,CriticDecision
from tz_review.validation import apply_criticism
from tz_review.diagnostics import write_diagnostics
from tz_review.candidates import supporting_blocks
from tz_review.narrow import groups_that_fit

CRITIC_SMALL=SECURITY+'''Есть ли КОНКРЕТНОЕ опровержение каждого замечания? keep/supported — основание выдерживает проверку.
Для reject/defined_elsewhere нужен counter_block_ids с ДРУГИМ блоком определения. Для
no_conflict_scenario нужен counterexample_scenario совместимости. Противоречие со сценарием
без опровергающего блока не отклоняй: keep или downgrade. При сомнении downgrade до вопроса.
Не отвергай за неполноту своего контекста. Никаких общих соображений вместо текста.
Ответ кратко по-русски. Для одного замечания ID подставит код; для нескольких сохрани finding_id.'''


def run_critics(provider,findings,questions,store,passport,answers):
    mode=os.getenv('CRITIC_TOOLS','auto')
    if mode not in {'on','off','auto'}: raise ProviderError('CRITIC_TOOLS должен быть auto, on или off.')
    def payload(batch):
        ids={e.block_id for f in batch for e in f.evidence}
        extra=supporting_blocks(store.blocks,ids,limit=2)
        return {'findings':[f.model_dump() for f in batch],'answers':answers,'primary_blocks':[store.by_id[bid].model_dump(exclude_none=True) for bid in sorted(ids)],'supporting_blocks':[b.model_dump(exclude_none=True) for b in extra]}
    batches=groups_that_fit(findings,audit_batch_size(),payload,CRITIC_SMALL,Criticism)
    def run(batch):
        local=DocumentStore(store.blocks); data=payload(batch)
        primary={e.block_id for f in batch for e in f.evidence}; selected=primary|{b['id'] for b in data['supporting_blocks']}
        local.read_ids.update(selected)
        schema=CriticReply if len(batch)==1 else Criticism
        def off(reason):
            passport.notes.append(f'Критик: режим off; {reason}; пачка {len(batch)}.')
            return provider.structured(CRITIC_SMALL,frame(data),schema,model=os.getenv('CRITIC_MODEL') or None)
        if mode=='off' or getattr(provider,'_tools_unavailable',False): reply=off('настройка или установленное отсутствие tools')
        else:
            try: reply=provider.critic(CRITIC_SMALL,frame(data),schema,local.execute)
            except ToolLimitError: reply=off('исчерпан общий лимит 15 чтений')
            except ToolsUnsupportedError:
                if mode!='auto' or os.getenv('LLM_PROVIDER','gemini')!='openai_compat': raise
                provider._tools_unavailable=True
                passport.notes.append('CRITIC_TOOLS=auto: провайдер отказал tools/tool_choice; однократный переход в off.')
                reply=off('отказ tools/tool_choice')
        if len(batch)==1:
            reply=Criticism(decisions=[CriticDecision(finding_id=batch[0].id,block_ids=sorted(primary|set(reply.counter_block_ids)),**reply.model_dump())])
        ids={f.id for f in batch}
        local_q=[q.model_copy(deep=True,update={'finding_ids':[fid for fid in q.finding_ids if fid in ids]}) for q in questions if set(q.finding_ids)&ids]
        checked=[f.model_copy(deep=True) for f in batch]
        apply_criticism(reply,checked,local_q,local)
        for d in reply.decisions:
            f=next((f for f in checked if f.id==d.finding_id),None)
            if f and f.critic_note and f.critic_note.startswith('Код:'):
                provider.repair('Исправлено решение критика: опровержение не подтверждено.')
                d.decision,d.reason='downgrade','no_textual_basis'; d.note='Опровержение не подтверждено кодом. '+d.note
                d.counter_block_ids=[]; d.block_ids=[e.block_id for e in f.evidence]
        return reply.decisions,local.read_ids
    decisions=[];skipped=[]
    log.info('Критик: %s кандидатов; пачек %s.',len(findings),len(batches))
    with ThreadPoolExecutor(max_workers=parallelism()) as pool:
        futures={pool.submit(run,batch):(index,batch) for index,batch in enumerate(batches,1)}
        for future in as_completed(futures):
            try:
                rows,ids=future.result(); decisions.extend(rows); store.read_ids.update(ids)
                log.info('Критик проверил пачку: решений %s.',len(rows))
            except ProviderError as exc:
                index,batch=futures[future];label=f'K{index}'
                passport.notes.append(f'Невыполнены проходы: критик {label}. '+str(exc))
                skipped.append({'pass':label,'finding_ids':[f.id for f in batch],'missing_items':len(batch),'reason':'cost_limit' if isinstance(exc,BudgetExceededError) else 'provider_error'})
                log.warning('Критик %s: пропущено %s замечаний; причина: %s.',label,len(batch),exc)
    write_diagnostics(passport,critic_decisions=[d.model_dump() for d in decisions],critic_batch_sizes=[len(batch) for batch in batches],critic_skipped=skipped)
    for d in decisions: passport.notes.append(f'Критик: {d.finding_id} → {d.decision}/{d.reason}; {d.note}')
    return Criticism(decisions=decisions)
