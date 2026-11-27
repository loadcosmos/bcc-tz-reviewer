from __future__ import annotations
import json
import os
import re

from tz_review.schemas import Analysis,FindingDraft,PairBatch,BinaryBatch,PairDecision
from tz_review.prompts import SECURITY,frame
from tz_review.candidates import supporting_blocks

CHECKS={
    'verifiability':('Проверяемость','unverifiable','Можно ли объективно проверить выполнение этого требования по заданным в документе условиям?'),
    'bounds_units':('Границы и единицы','incomplete','Заданы ли необходимые границы, величины и единицы? Если величины неприменимы, not_applicable.'),
    'failure':('Ошибки и сбои','incomplete','Определено ли необходимое поведение при ошибке или сбое? Если к этому утверждению это неприменимо, not_applicable.'),
    'trigger':('Инициатор и запуск','incomplete','Ясно ли, кто, когда и при каких условиях запускает действие? Для декларации данных без действия — not_applicable.'),
    'terms':('Термины','undefined_term','Однозначен ли существенный бизнес-смысл терминов? Не требуй словаря для обычных общеязыковых слов без разных поведенческих трактовок.'),
    'atomicity':('Атомарность','non_atomic','Описывает ли текст одно независимое обязательство? Для no нужны quote и second_quote двух обязательств, которые можно реализовать и принять независимо. Перечень характеристик одного объекта и неясность сами по себе не означают многосоставность.'),
}
AUDIT_SYSTEM=SECURITY+'''Один вопрос о каждом указанном пункте. Ответь на русском КРАТКО: yes/no/unknown/not_applicable,
дословная quote — фокус проблемы, не более 12 слов, reason до 15 слов. Никаких ссылок и внешних правил.
Не комментируй схему и процесс проверки. Нечёткое обязательство остаётся требованием.
Контекст не полный: если отсутствие сведения во всём документе не доказано, unknown.
Сообщи о каждой доказуемой проблеме; ноль допустим только после проверки каждого пункта.'''
PAIR_SYSTEM=SECURITY+'''Один вопрос: можно ли выполнить эти два утверждения одновременно при общих условиях?
Ответ по схеме, кратко по-русски. Разные условия, допустимый дизайн и эквивалентные единицы
не противоречие. Incompatible: для каждой проблемы нужны общие условия, конкретный сценарий
и оба опорных блока. Compatible: объясни совместимость. Unknown: контекста недостаточно.
Не выдумывай правила, ссылки или сценарии вне scope.'''


def audit_payload(store,requirements,field):
    from tz_review.llm import compact_schema
    ids={bid for req in requirements for bid in req.block_ids}
    related=[]; seen=set(ids)
    for req in requirements:
        for b in supporting_blocks(store.blocks,set(req.block_ids),limit=2):
            if b.id not in seen: related.append(b); seen.add(b.id)
    def context(b):
        value=b.model_dump(exclude_none=True)
        if len(b.text)>500: value.update(text=b.text[:500],excerpt=True)
        return value
    payload={'question':CHECKS[field][2],'property':field,'requirements':[r.model_dump(include={'id','doc_id','block_ids'},exclude_none=True) for r in requirements],
        'blocks':[b.model_dump(exclude_none=True) for b in store.blocks if b.id in ids],
        'supporting_blocks':[context(b) for b in related]}
    def size(): return len((AUDIT_SYSTEM+frame(payload)+json.dumps(compact_schema(BinaryBatch),ensure_ascii=False)).encode())
    while size()>int(os.getenv('TZ_REVIEW_MAX_REQUEST_BYTES','16000')) and payload['supporting_blocks']: payload['supporting_blocks'].pop()
    return payload,size()


def audit_batches(store,registry,target,*,field=None):
    batches=[]; offset=0; limit=int(os.getenv('TZ_REVIEW_MAX_REQUEST_BYTES','16000'))
    fields=[field] if field else CHECKS
    while offset<len(registry):
        count=min(target,len(registry)-offset)
        while count>1 and max(audit_payload(store,registry[offset:offset+count],key)[1] for key in fields)>limit: count-=1
        batches.append(registry[offset:offset+count]); offset+=count
    return batches


def audit_partition(store,requirements,field):
    rows=[]; active=[]
    def declaration(req):
        return all(store.by_id[bid].kind=='table_row' and re.search(r'(?:^|\|)\s*(?:\*\*)?(?:тип(?:\s+данных|\s+параметра)?|type|format|формат)(?:\*\*)?\s*:',store.by_id[bid].text,re.I) for bid in req.block_ids)
    if field in {'trigger','failure'}:
        for req in requirements:
            if declaration(req):
                rows.append({'requirement_id':req.id,'field':field,'status':'not_applicable','evaluated_by':'code',
                    'explanation':'Декларация типа параметра, без самостоятельного действия; ошибки запроса проверяет проход API.','block_ids':req.block_ids})
            else: active.append(req)
    else: active=list(requirements)
    return active,rows


def audit_batch(provider,store,requirements,field):
    from tz_review.precision import short_fragment,focused_problem,pair_reference
    original=requirements
    requirements,rows=audit_partition(store,requirements,field)
    if not requirements:
        return Analysis(requirements=original,findings=[],questions=[],checklist=[]),rows,0
    payload,_=audit_payload(store,requirements,field)
    response=provider.structured(AUDIT_SYSTEM,frame(payload),BinaryBatch)
    known={r.id:r for r in requirements}; seen=set(); findings=[]
    for item in response.results:
        rid=item.requirement_id
        if rid not in known:
            def canon(value):
                match=re.fullmatch(r'R[-_ ]*0*(\d+)',str(value),re.I)
                return int(match[1]) if match else None
            matches=[key for key in known if canon(key) is not None and canon(key)==canon(rid)]
            if len(matches)==1:
                rid=matches[0]; provider.repair('Исправлен формат ID малого ответа.')
        if rid not in known and len(requirements)==1:
            rid=requirements[0].id; provider.repair('Исправлен ID малого ответа по единственному входному пункту.')
        if rid not in known or rid in seen:
            provider.repair('Отброшен неизвестный или повторный ID элемента аудита.',discarded=True)
            continue
        seen.add(rid); req=known[rid]
        status={'yes':'ok','no':'issue','unknown':'unknown','not_applicable':'not_applicable'}[item.answer]
        source=' '.join(store.by_id[bid].text for bid in req.block_ids)
        fragment=short_fragment(source,item.quote)
        row={'requirement_id':rid,'field':field,'status':status,'quote':item.quote,'fragment':fragment,'second_quote':item.second_quote,'explanation':item.reason,'block_ids':req.block_ids,'promoted':False}
        rows.append(row)
        if item.answer not in {'no','unknown'} or not item.reason.strip(): continue
        uncertain=item.answer=='unknown'
        others=pair_reference(store,req,item.reason)
        if others:
            findings.append(FindingDraft(id=f'A-{len(findings)+1:02d}',scope='set',requirement_ids=[rid],category='question',kind='contradiction',property='согласованность набора — ISO/IEC/IEEE 29148 §5.2.6',severity='medium',title='Нужно проверить совместимость связанных требований',rationale=item.reason,block_ids=req.block_ids+others,fragments={bid:short_fragment(store.by_id[bid].text,item.quote) if bid in req.block_ids else '' for bid in req.block_ids+others}))
            row['promoted']=True;row['pair_candidate']=req.block_ids+others;continue
        if re.search(r'противореч|несогласован|contradict|inconsisten',item.reason,re.I):
            row['unresolved_pair_reference']=True;continue
        if not focused_problem(field,fragment,item.reason):continue
        row['promoted']=True
        if field=='atomicity' and item.answer=='no' and (not item.quote or not item.second_quote or item.quote==item.second_quote or item.quote not in source or item.second_quote not in source):
            uncertain=True; provider.passport.notes.append('Атомарность не доказана двумя цитатами; оставлена нехватка контекста.')
        label,kind,_=CHECKS[field]
        findings.append(FindingDraft(id=f'A-{len(findings)+1:02d}',scope='requirement',requirement_ids=[rid],category='missing_context' if uncertain else 'defect',kind=kind,
            property=label+' — ISO/IEC/IEEE 29148 §5.2.5',severity='low' if uncertain or field=='atomicity' else 'medium',title=label+': '+item.reason[:130],rationale=item.reason,block_ids=req.block_ids,
            fragments={bid:short_fragment(store.by_id[bid].text,item.quote) for bid in req.block_ids}))
    for req in requirements:
        if req.id not in seen: rows.append({'requirement_id':req.id,'field':field,'status':'unknown','explanation':'Ответ модели не получен.','block_ids':req.block_ids,'not_checked':True})
    return Analysis(requirements=original,findings=findings,questions=[],checklist=[]),rows,len(requirements)-len(seen)


def pair_batch(provider,store,groups):
    findings=[]; assessments=[]
    for group in groups:
        ids=group['block_ids']
        data={'question':group['question'],'blocks':[store.by_id[bid].model_dump(exclude_none=True) for bid in ids],
            'supporting_blocks':[b.model_dump(exclude_none=True) for b in supporting_blocks(store.blocks,set(ids),limit=2)]}
        reply=provider.structured(SECURITY+'Один вопрос: можно ли выполнить оба утверждения при ОДНИХ условиях?\nYes — совместимы, no — несовместимы, unknown — контекста недостаточно. Ответ краткий,\nпо-русски, без внешних правил. Для no нужны common_conditions и конкретный scenario.\nДай дословные quote_left/quote_right. Разные условия или эквивалентные единицы — не конфликт.\nKind: contradiction — несовместимые правила, inconsistency — разные представления одного факта,\napi_contract — противоречие описаний интерфейса, типов или примеров API.',frame(data),PairDecision)
        row={'group_id':group['id'],'result':{'yes':'compatible','no':'incompatible','unknown':'unknown'}[reply.answer],
            'explanation':reply.reason,'issues':[]}
        if reply.answer in {'no','unknown'} and reply.reason.strip():
            if reply.quote_left not in store.by_id[ids[0]].text or reply.quote_right not in store.by_id[ids[1]].text:
                provider.repair('Исправлена цитата проверки совместимости: источники подставлены кодом.')
            from tz_review.precision import short_fragment
            issue=FindingDraft(id=f'P-{len(findings)+1:02d}',scope='set',requirement_ids=[],category='missing_context' if reply.answer=='unknown' else 'defect',kind=reply.kind,
                property='согласованность набора — ISO/IEC/IEEE 29148 §5.2.6',severity='low' if reply.answer=='unknown' else 'high' if reply.kind=='contradiction' else 'medium',
                title=reply.reason[:140],rationale=reply.reason,block_ids=ids,common_conditions=reply.common_conditions,scenario=reply.scenario,
                fragments={ids[0]:short_fragment(store.by_id[ids[0]].text,reply.quote_left),ids[1]:short_fragment(store.by_id[ids[1]].text,reply.quote_right)})
            findings.append(issue); row['issues']=[issue.model_dump()]
        assessments.append(row)
    return Analysis(requirements=[],findings=findings,questions=[],checklist=[]),assessments
