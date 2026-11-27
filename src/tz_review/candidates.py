"""Детерминированный поиск связанных фрагментов; он предлагает группы, а не дефекты."""
from __future__ import annotations
from collections import Counter
from functools import lru_cache
import math
import re

from tz_review.models import Requirement

STOP=set('и или но это при если как для что все его она они когда после перед также только быть должен должна должны может можно нужно необходимо является который которые система систем пользователь клиента клиен клиент метод поле значени описани параметр ответ запрос пример строк integer string boolean parameter format description logic mandatory value result message content json http https bearer curl true false'.split())


@lru_cache(maxsize=4096)
def features(text):
    words=re.findall(r'[A-Za-zА-Яа-яЁё_][\w-]{2,}',text.casefold())
    tokens=set()
    for word in words:
        # Лёгкое объединение русских окончаний; имена API остаются дословными.
        token=word[:max(4,len(word)-2)] if re.search('[а-яё]',word) and len(word)>5 else word
        if token not in STOP and word not in STOP: tokens.add(token)
    numbers=set(re.findall(r'(?<!\w)\d+(?:[.,]\d+)?',re.sub(r'(?<=\d)\s+(?=\d)','',text)))
    units=set(re.findall(r'\b(?:мс|секунд\w*|минут\w*|час\w*|дн\w*|kzt|usd|eur|кб|мб|байт\w*)\b|[%₸]',text.casefold()))
    return frozenset(tokens),frozenset(numbers),frozenset(units)


def requirement_candidates(blocks):
    content=[b for b in blocks if b.source=='document' and b.kind!='heading' and 'ревью требований' not in b.section.casefold()]
    candidates=[]; metadata_ids=set()
    for b in content:
        if re.match(r'\s*(?:Поле|Field)\s*:',re.sub(r'[*`]', '', b.text),re.I) and re.search(r'\|\s*(?:Значение|Value)\s*:',b.text,re.I):
            metadata_ids.add(b.id); continue
        section=b.section.rsplit(' / ',1)[-1]
        named=bool(re.search(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+',b.text))
        normative=bool(re.search(r'долж|обяза|запре|допуска|возвращ|сохраня|обрабатыва|созда|переда|хран|исключ|включ|провер|\bпри\s|\bесли\s',b.text,re.I))
        technical=bool(re.search(r'требован|критери|при[её]мк|логик|правил|ответ(?:ы|а|ов|у|е|ом)?\b|статус|параметр|request|response|query|body',section,re.I))
        label=re.sub(r'[*_`]', '', b.text).strip()
        metadata=bool(re.match(r'(?:Поле:\s*)?(?:Author|Developer|Автор|Разработчик|Дата|Date|Версия документа|Стадия документа)\s*[:|]',label,re.I))
        if metadata: metadata_ids.add(b.id)
        if not metadata and (named or normative or technical): candidates.append(b)
    if not candidates: candidates=[b for b in content if b.id not in metadata_ids]
    result=[]
    for i,b in enumerate(candidates,1):
        label=re.sub(r'[*`]', '', b.text).lstrip('- ').strip()
        match=re.match(r'([А-ЯA-Z]{1,6}[-‑]\d+)(?=\W|$)',label)
        result.append(Requirement(id=f'R-{i:02d}',doc_id=match[1] if match else None,summary=b.text[:260],block_ids=[b.id]))
    return result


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
        if overlap or glossary or neighbor or same_section: scored.append((len(overlap)+(10 if overlap else 2)*glossary+3*neighbor+same_section,b))
    return [b for _,b in sorted(scored,key=lambda x:(-x[0],x[1].id))[:limit]]


def contradiction_groups(blocks,*,max_groups=12):
    eligible=[b for b in blocks if b.kind!='heading' and 'ревью требований' not in b.section.casefold()]
    def values(text):
        # Имена повторённых столбцов не являются общим бизнес-параметром.
        if ' | ' in text: text=re.sub(r'(?:^|\|)\s*[^:|]{1,80}:\s*',' ',text)
        return re.sub(r'(?<!\w)[А-ЯA-Z]{1,6}[-‑]\d+\.?', '', text)
    data={b.id:features(values(b.text)) for b in eligible}
    frequency=Counter(token for tokens,_,_ in data.values() for token in tokens)
    def weight(tokens): return sum(math.log(1+len(eligible)/frequency[t]) for t in tokens)
    def units(values): return {re.sub(r'^(секунд|минут|час|дн|байт).*',r'\1',u) for u in values}
    universal=r'\b(?:кажд\w*|вс[её]|любо\w*|всегда)\b'
    bounded=r'\b(?:не\s+(?:чаще|реже|более|менее)|только|кроме|исключ\w*)\b'
    buckets={key:[] for key in ('acceptance','interface','qualifiers','quantities','related')}
    for i,left in enumerate(eligible):
        lt,ln,lu=data[left.id]
        for right in eligible[i+1:]:
            rt,rn,ru=data[right.id]
            cross=left.section!=right.section or left.source!=right.source
            la=bool(re.search(r'при[её]мк|acceptance',left.section,re.I));ra=bool(re.search(r'при[её]мк|acceptance',right.section,re.I))
            measured=bool(units(lu)&units(ru))
            opposed=bool(re.search(universal,left.text,re.I) and re.search(bounded,right.text,re.I) or re.search(universal,right.text,re.I) and re.search(bounded,left.text,re.I))
            common={t for t in lt&rt if frequency[t]<max(4,len(eligible)*.3)}
            if opposed: common=lt&rt
            if not common: continue
            identifier=any('_' in token for token in common)
            if not cross and not (ln and rn) and not identifier and not opposed: continue
            similarity=weight(common)/math.sqrt(max(1,weight(lt)*weight(rt)))
            score=12*similarity+2*cross+2*bool(ln and rn)+2*measured+2*identifier+4*opposed
            if score<4: continue
            api=bool(re.search(r'\bAPI\b|request|response|query|body|интерфейс|параметр',left.section+' '+right.section,re.I))
            relation='acceptance' if la!=ra else 'interface' if cross and (api or identifier) else 'qualifiers' if opposed else 'quantities' if ln and rn else 'related'
            buckets[relation].append((score,left,right,sorted(common)))
    for bucket in buckets.values(): bucket.sort(key=lambda x:(-x[0],x[1].id,x[2].id))
    groups=[];covered=Counter()
    # Проверки разных связей чередуются, чтобы одна таблица не заняла весь лимит.
    while len(groups)<max_groups:
        added=False
        for relation,bucket in buckets.items():
            while bucket:
                score,left,right,anchors=bucket.pop(0)
                if covered[left.id]>=3 or covered[right.id]>=3: continue
                groups.append({'id':f'G-{len(groups)+1:02d}','block_ids':[left.id,right.id],'anchors':anchors,
                    'score':round(score,3),'relation':relation,'question':'Можно ли выполнить эти утверждения одновременно при общих условиях? Если нет, укажи конкретный сценарий несовместимости.'})
                covered.update((left.id,right.id));added=True;break
            if len(groups)>=max_groups:break
        if not added:break
    return groups
