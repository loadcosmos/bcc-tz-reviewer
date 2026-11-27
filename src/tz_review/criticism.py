from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor,as_completed
import os

from tz_review.document import DocumentStore
from tz_review.focused import parallelism
from tz_review.llm import ProviderError,ToolLimitError,ToolsUnsupportedError
from tz_review.prompts import CRITIC,frame
from tz_review.schemas import Criticism
from tz_review.validation import ReviewValidationError,apply_criticism


def run_critics(provider,findings,questions,store,passport,answers):
    mode=os.getenv('CRITIC_TOOLS','auto')
    if mode not in {'on','off','auto'}:
        raise ProviderError('CRITIC_TOOLS должен быть auto, on или off.')
    batches=[findings[i:i+6] for i in range(0,len(findings),6)]
    def run(batch,index):
        local=DocumentStore(store.blocks)
        selected=set()
        for f in batch:
            for evidence in f.evidence:
                at=next(i for i,b in enumerate(local.blocks) if b.id==evidence.block_id)
                selected.update(b.id for b in local.blocks[max(0,at-1):at+2])
        selected.update(b.id for b in local.glossary())
        # Эти блоки действительно переданы в промпте: повторно читать ту же цитату
        # инструментом не требуется. Поиск других разделов остаётся агентным шагом.
        local.read_ids.update(selected)
        data={'findings':[f.model_dump() for f in batch], 'answers':answers,
            'sections':list(dict.fromkeys(b.section for b in local.blocks)),
            'supporting_blocks':[b.model_dump(exclude_none=True) for b in local.blocks if b.id in selected]}
        def off(reason):
            passport.notes.append(f'Критик, пачка {index}: режим off; {reason}; опорные и соседние блоки, глоссарий подложены кодом.')
            return provider.structured(CRITIC+' Режим off: инструменты недоступны, читай supporting_blocks; решения по схеме.',frame(data),Criticism,model=os.getenv('CRITIC_MODEL') or None)
        if mode=='off':
            result=off('явная настройка')
        else:
            try:
                passport.notes.append(f'Критик, пачка {index}: режим on (function calling).')
                result=provider.critic(CRITIC,frame(data),Criticism,local.execute)
            except ToolLimitError:
                result=off('исчерпан общий лимит 15 читающих инструментов')
            except ToolsUnsupportedError:
                if mode!='auto' or os.getenv('LLM_PROVIDER','gemini')!='openai_compat': raise
                passport.notes.append('CRITIC_TOOLS=auto: провайдер отказал tools/tool_choice; однократный переход в off.')
                result=off('отказ tools/tool_choice')
        ids={f.id for f in batch}
        local_questions=[q.model_copy(deep=True,update={'finding_ids':[fid for fid in q.finding_ids if fid in ids]}) for q in questions if set(q.finding_ids)&ids]
        apply_criticism(result,[f.model_copy(deep=True) for f in batch],local_questions,local)
        return result,local.read_ids
    decisions=[]
    with ThreadPoolExecutor(max_workers=parallelism()) as pool:
        futures=[pool.submit(run,batch,index) for index,batch in enumerate(batches,1)]
        for future in as_completed(futures):
            criticism,read_ids=future.result()
            decisions.extend(criticism.decisions); store.read_ids.update(read_ids)
    passport.notes.append(f'Критик: {len(batches)} пачек, общий предел 15 вызовов инструментов.')
    return Criticism(decisions=decisions)
