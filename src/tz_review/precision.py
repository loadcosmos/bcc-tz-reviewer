"""Проверяемые короткие фрагменты и отделение аудита от замечаний."""
from __future__ import annotations
import difflib,re,unicodedata
from pathlib import Path

GENERIC=set('система систем данные поведение ошибка ошибки сбой сбои обработка обработки выполнение выполнения действие действия определено определён указано указан описано описан отсутствует отсутствуют не нет при для или необходимо требование требования недостаточно контекст контекста error failure behavior handling system data missing specified defined described absent is are not the of and'.split())

def meaningful(text):
    text=re.sub(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+\b',' ',text)
    return {w[:6] if len(w)>6 and re.search('[а-яё]',w) else w for w in re.findall(r'[\w_]{3,}',text.casefold()) if w not in GENERIC}

def short_fragment(source,quote):
    """Возвращает только настоящую подстроку источника, максимум 12 слов."""
    quote=unicodedata.normalize('NFC',quote or '').strip().strip('«»"')
    if not quote:return ''
    quote=' '.join(quote.split()[:12])
    if quote in source:return quote
    tokens=list(re.finditer(r'\S+',source));n=min(12,max(1,len(quote.split())));best=('',0.)
    for size in {max(1,n-1),n,min(12,n+1)}:
        for i in range(max(0,len(tokens)-size+1)):
            value=source[tokens[i].start():tokens[i+size-1].end()]
            ratio=difflib.SequenceMatcher(None,quote.casefold(),value.casefold()).ratio()
            if ratio>best[1]:best=(value,ratio)
    return best[0] if best[1]>=.80 and meaningful(best[0])&meaningful(quote) else ''

def russian(text):
    text=re.sub(r'`[^`]*`','',text)
    letters=re.findall(r'[A-Za-zА-Яа-яЁё]',text)
    return len(letters)<12 or sum(bool(re.match('[А-Яа-яЁё]',c)) for c in letters)/len(letters)>=.35

def non_russian(model):
    data=model.model_dump() if hasattr(model,'model_dump') else model
    bad=[]
    def walk(value,key=''):
        if isinstance(value,dict):
            for k,v in value.items():walk(v,k)
        elif isinstance(value,list):
            for v in value:walk(v,key)
        elif key in {'title','rationale','reason','note','text','impact','options','explanation'} and isinstance(value,str) and value not in {'defined_elsewhere','out_of_scope','no_textual_basis','no_conflict_scenario','duplicate','supported'} and not russian(value):bad.append(key)
    walk(data);return sorted(set(bad))

def focused_problem(field,fragment,reason):
    if not fragment:return False
    vague=re.search(r'быстр\w*|мгновенн\w*|удобн\w*|интуитив\w*|своевременн\w*|соответствующ\w*|оптимальн\w*|при необходимости|и т\.\s*д\.',fragment,re.I)
    specific=meaningful(fragment)&meaningful(reason)
    if field=='failure':
        return bool(re.search(r'если|при\b|тайм.?аут|timeout|недоступ|отказ|ошиб|[45]\d\d|\berror\b',fragment,re.I) and (specific or re.search(r'[45]\d\d|timeout|тайм.?аут',fragment,re.I)))
    if field=='trigger':return bool(vague or len(specific)>=2 or specific and re.search(r'пользовател|клиент|оператор|владел|админ|держател|сервис',fragment,re.I))
    if field=='atomicity':return True
    if field=='terms':return bool(meaningful(fragment) and (specific or len(fragment.split())<=3))
    return bool(vague or specific or re.search(r'\d|\b\w+_\w+\b',fragment))

def pair_reference(store,req,reason):
    if not re.search(r'противореч|несогласован|contradict|inconsisten',reason,re.I):return []
    from tz_review.candidates import requirement_candidates
    refs=set(re.findall(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+\b|\bB\d{3,}\b',reason))
    targets=[]
    for r in requirement_candidates(store.blocks):
        if r.id!=req.id and (r.doc_id in refs or r.id in refs):targets.extend(r.block_ids)
    targets.extend(bid for bid in refs if bid in store.by_id)
    return list(dict.fromkeys([bid for bid in targets if bid not in req.block_ids]))

def normalize_improvements(findings):
    for f in findings:
        if f.kind=='non_atomic':f.category,f.severity='improvement','low'

def summary_questions(audits,requirements,questions,findings,blocks):
    from tz_review.models import Question
    byreq={r.id:r for r in requirements};bids={b.id for b in blocks};groups={};linked={f.id for f in findings}
    questions[:]=[q for q in questions if not q.finding_ids or any(fid in linked for fid in q.finding_ids)]
    for row in audits:
        req=byreq.get(row.get('requirement_id'))
        if not req:continue
        for field,item in row.items():
            if not isinstance(item,dict) or item.get('status') not in {'issue','unknown'} or item.get('not_checked') or item.get('promoted') or field=='atomicity':continue
            groups.setdefault(field,[]).append(req)
    titles={'failure':'не задано необходимое поведение при сбое','verifiability':'недостаточно объективных критериев проверки','bounds_units':'нужно уточнить границы и единицы','trigger':'нужно уточнить инициатора и условия запуска','terms':'нужны определения существенных терминов'}
    for field,reqs in groups.items():
        reqs=list({r.id:r for r in reqs}.values());places=', '.join(r.doc_id or r.id for r in reqs)
        text=f'Для {places} {titles.get(field,"нужно уточнение")}: опишите или подтвердите общее правило.'
        if any(q.text==text for q in questions):continue
        number=1
        while f'Q-{number:02d}' in {q.id for q in questions}:number+=1
        questions.append(Question(id=f'Q-{number:02d}',blocking=False,text=text,
            options=['Задать одно общее правило для перечисленных требований','Описать отдельные условия для каждого требования','Дать ссылку на действующее правило во внешнем контракте'],
            impact='Определяет согласованные сценарии реализации и проверки перечисленных требований.',block_ids=list(dict.fromkeys(bid for r in reqs for bid in r.block_ids if bid in bids)),finding_ids=[]))
