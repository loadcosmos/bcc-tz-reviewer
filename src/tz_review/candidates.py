"""Детерминированный поиск связанных фрагментов; он предлагает группы, а не дефекты."""
from __future__ import annotations
from collections import Counter
import math
import re

from tz_review.models import Requirement

STOP=set('и или но это при если как для что все его она они когда после перед также только быть должен должна должны может можно нужно необходимо является который которые система систем пользователь клиента клиен клиент метод поле значени описани параметр ответ запрос пример строк integer string boolean parameter format description logic mandatory value result message content json http https bearer curl true false'.split())


def features(text):
    words=re.findall(r'[A-Za-zА-Яа-яЁё_][\w-]{2,}',text.casefold())
    tokens=set()
    for word in words:
        # Лёгкое объединение русских окончаний; имена API остаются дословными.
        token=word[:max(4,len(word)-2)] if re.search('[а-яё]',word) and len(word)>5 else word
        if token not in STOP and word not in STOP: tokens.add(token)
    numbers=set(re.findall(r'(?<!\w)\d+(?:[.,]\d+)?',re.sub(r'(?<=\d)\s+(?=\d)','',text)))
    units=set(re.findall(r'\b(?:мс|секунд\w*|минут\w*|час\w*|дн\w*|kzt|usd|eur|кб|мб|байт\w*)\b|[%₸]',text.casefold()))
    return tokens,numbers,units


def requirement_candidates(blocks):
    content=[b for b in blocks if b.source=='document' and b.kind!='heading' and 'ревью требований' not in b.section.casefold()]
    candidates=[]
    for b in content:
        section=b.section.rsplit(' / ',1)[-1]
        named=bool(re.search(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+',b.text))
        normative=bool(re.search(r'долж|обяза|запре|допуска|возвращ|сохраня|обрабатыва|созда|переда|хран|исключ|включ|провер|\bпри\s|\bесли\s',b.text,re.I))
        technical=bool(re.search(r'требован|критери|при[её]мк|логик|правил|ответ|статус|параметр|request|response|query|body',section,re.I))
        if named or normative or technical: candidates.append(b)
    if not candidates: candidates=content
    return [Requirement(id=f'R-{i:02d}',summary=b.text[:260],block_ids=[b.id]) for i,b in enumerate(candidates,1)]


def supporting_blocks(blocks,target_ids,limit=10):
    target=[b for b in blocks if b.id in target_ids]
    tokens=set().union(*(features(b.text)[0] for b in target)) if target else set()
    scored=[]
    positions={b.id:i for i,b in enumerate(blocks)}
    for b in blocks:
        if b.id in target_ids: continue
        overlap=tokens&features(b.text)[0]
        glossary=any(t in (b.section+' '+b.source).casefold() for t in ('глоссар','glossary','термин','словар'))
        neighbor=any(b.source==origin.source and abs(positions[b.id]-positions[origin.id])<=1 for origin in target)
        same_section=any(b.source==origin.source and b.section==origin.section for origin in target)
        if overlap or glossary or neighbor or same_section: scored.append((len(overlap)+10*glossary+3*neighbor+same_section,b))
    return [b for _,b in sorted(scored,key=lambda x:(-x[0],x[1].id))[:limit]]


def contradiction_groups(blocks,*,max_groups=12):
    eligible=[b for b in blocks if b.kind!='heading' and 'ревью требований' not in b.section.casefold()]
    data={b.id:features(b.text) for b in eligible}
    frequency=Counter(token for b in eligible for token in data[b.id][0])
    pairs=[]
    for i,left in enumerate(eligible):
        lt,ln,lu=data[left.id]
        for right in eligible[i+1:]:
            rt,rn,ru=data[right.id]
            common={t for t in lt&rt if frequency[t]<max(4,len(eligible)*.3)}
            if not common: continue
            cross=left.section!=right.section or left.source!=right.source
            acceptance=bool(re.search(r'при[её]мк|acceptance',left.section+' '+right.section,re.I))
            identifier=any(re.fullmatch(r'[a-z_]\w*',token) for token in common)
            if not cross and not (ln and rn) and not identifier: continue
            weight=sum(math.log(1+len(eligible)/frequency[t]) for t in common)
            score=weight+2*cross+3*acceptance+2*bool(ln and rn)+2*bool(lu and ru)+2*identifier
            if score>=5: pairs.append((score,left,right,sorted(common)))
    groups=[]; used_pairs=set(); covered=Counter()
    for score,left,right,anchors in sorted(pairs,key=lambda x:(-x[0],x[1].id,x[2].id)):
        pair=(left.id,right.id)
        if pair in used_pairs or covered[left.id]>=3 or covered[right.id]>=3: continue
        # Одна узкая проверка на пару: не растворяем конфликт в большом пакете текста.
        groups.append({'id':f'G-{len(groups)+1:02d}','block_ids':[left.id,right.id], 'anchors':anchors,'score':round(score,3),
            'question':'Можно ли выполнить эти утверждения одновременно при общих условиях? Если нет, укажи конкретный сценарий несовместимости.'})
        used_pairs.add(pair); covered.update(pair)
        if len(groups)>=max_groups: break
    return groups
