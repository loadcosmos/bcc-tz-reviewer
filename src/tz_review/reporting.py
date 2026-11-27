"""Markdown только из проверенных моделей; документ не становится активным HTML."""
from __future__ import annotations

import re
from collections import Counter

from tz_review.models import ReviewResult
from tz_review.diagnostics import PREFIX,read_diagnostics


def safe(text: object, *, table: bool = False) -> str:
    value = str(text).replace('<', '&lt;').replace('>', '&gt;').replace('\\', '\\\\')
    value = value.replace('`', '\\`')
    # Нейтрализуем Markdown-ссылки, картинки и GFM-автоссылки. Обычная пунктуация читаема.
    value = re.sub(r'!?(?=\[[^\]]*\](?:\(|\[))', lambda m: '\\!' if m.group() else '\\', value)
    value = re.sub(r'(?:https?|ftp|file)://[^\s<>`]+|mailto:[^\s<>`]+|www\.[^\s<>`]+|[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', lambda m: '`'+m.group()+'`', value)
    if table:
        value = value.replace('|', '\\|')
    return value.replace('\r', '').replace('\n', ' / ')


def cell(text: object) -> str:
    return safe(text, table=True)


def render_markdown(result: ReviewResult) -> str:
    p = result.passport
    diagnostics=read_diagnostics(p)
    active = [f for f in result.findings if f.status not in {'rejected', 'answered'}]
    labels = {'defect':'доказанный дефект', 'question':'вопрос заказчику', 'improvement':'улучшение', 'missing_context':'не хватает контекста',
              'high':'высокая', 'medium':'средняя', 'low':'низкая', 'complete':'полная', 'partial':'частичная', 'failed':'не выполнена'}
    by_id = {b.id:b for b in result.blocks}
    severity_order={'high':0,'medium':1,'low':2}
    kind_order={'contradiction':0,'inconsistency':0,'api_contract':1}
    def shown_severity(f):return 'medium' if f.status=='downgraded' and f.severity=='high' else f.severity
    def shown_title(f):
        if re.match(r'^(Нужно проверить|Проверить совместимость|Возможное противоречие|Требуется уточнение)',f.title,re.I):
            sentence=re.split(r'(?<=[.!?])\s+',f.scenario or f.rationale,maxsplit=1)[0].strip()
            if sentence:return sentence if len(sentence)<=220 else sentence[:220].rsplit(' ',1)[0]+'…'
        return f.title
    def order(f):
        positions=[next((i for i,b in enumerate(result.blocks) if b.id==e.block_id),len(result.blocks)) for e in f.evidence]
        return (f.status!='confirmed',severity_order[shown_severity(f)],kind_order.get(f.kind,2),min(positions,default=len(result.blocks)),f.id)
    main=sorted([f for f in active if f.category in {'defect','question'} and f.kind!='non_atomic' and (f.source!='lint' or f.kind=='injection')],key=order)
    improvements=[f for f in active if f.category=='improvement' or f.kind=='non_atomic' or f.source=='lint' and f.kind!='injection']
    missing=[f for f in active if f.category=='missing_context' and f not in improvements]
    rejected=[f for f in result.findings if f.status=='rejected']
    yn={'yes':'да','partial':'частично','no':'нет'}
    proven=[f for f in main if f.status=='confirmed' and f.category=='defect']
    defects=Counter(f.severity for f in proven)
    blocking=[q for q in result.questions if q.blocking and not q.answer]
    def anchor(identifier): return identifier.lower()
    lines = ['# Отчёт о статической проверке ТЗ', '', '## Коротко', '',
             f'Разработка: **{yn[result.verdict.development]}**. Тестирование/приёмка: **{yn[result.verdict.testing]}**. '+safe(result.verdict.summary),
             f'Доказанные дефекты: высоких {defects["high"]}, средних {defects["medium"]}, низких {defects["low"]}. Вопросы: блокирующих {len(blocking)}, остальных {sum(not q.blocking and not q.answer for q in result.questions)}.',
             f'Не доказано, уточнить: {sum(f.status=="downgraded" for f in active)}.',
             '',
             *[f'- [{safe(f.id)}](#{anchor(f.id)}): {safe(shown_title(f))}' for f in proven[:7]],
             '',
             'Блокирующие вопросы: '+(', '.join(f'[{q.id}](#{anchor(q.id)})' for q in blocking) or 'нет')+'.', '',
             '**Подготовлено ИИ-агентом. Решение принимает человек.**', '', '## Паспорт прогона', '',
             '| Поле | Значение |', '| --- | --- |']
    values = [('Документ',p.document),('SHA-256',p.sha256),('Время (Астана)',p.started_at+' — '+p.finished_at),
              ('Модель: фактическая / запрошенная',(p.model_version or 'нет ответа')+' / '+p.model_requested),
              ('Резервные модели',', '.join(p.fallbacks_used) or 'не использовались'),('Версия агента',p.agent_version),
              ('Статус',p.status),('Вызовы LLM',p.llm_calls),('Токены: вход / выход',f'{p.tokens_in} / {p.tokens_out}'),
              ('Длительность, с',f'{p.duration_s:.2f}'),('ID прогона',result.review_id)]
    lines += [f'| {k} | {cell(v)} |' for k,v in values]
    provenance=next((note for note in reversed(p.notes) if note.startswith('REPLAY (только вывод):')),None)
    if provenance:lines += ['',safe(provenance)]
    lines += ['', 'Полный журнал, режим критика, уровень размышлений, исправления и ограничения этапов — в JSON паспорта.', '', '## Контекст', '']
    sources = sorted({b.source for b in result.blocks if b.source != 'document'})
    lines += [f'- {safe(s)}' for s in sources] or ['Дополнительные файлы не переданы.']
    lines += ['', '## Нарезка требований', '', '| ID отчёта | ID документа | Формулировка | Блоки |', '| --- | --- | --- | --- |']
    by_id = {b.id:b for b in result.blocks}
    for r in result.requirements:
        lines.append(f'| {cell(r.id)} | {cell(r.doc_id or "нет")} | {cell(r.summary)} | {cell(", ".join(r.block_ids))} |')
        if not r.doc_id:
            for bid in r.block_ids:
                if bid in by_id:
                    lines += [f'| | | Цитата {cell(bid)}: {cell(by_id[bid].text)} | |']
    if diagnostics.get('passes'):
        lines += ['', '## Объём выполненной проверки', '', '| Проход | Статус | Проверено элементов | Кандидатов до критика |', '| --- | --- | --- | --- |']
        grouped={}
        for raw in diagnostics['passes']:
            label=raw.get('pass','')
            label=('A: '+label.split(':',1)[1]) if label.startswith('A') and ':' in label else label[0] if label else '?'
            row=grouped.setdefault(label,{'pass':label,'status':'complete','checked':0,'candidates':0})
            row['checked']+=raw.get('checked',0); row['candidates']+=raw.get('candidates',0)
            if raw.get('status')!='complete': row['status']='limited'
        for row in grouped.values():
            lines.append(f"| {cell(row.get('pass',''))} | {cell(row.get('status',''))} | {cell(row.get('checked','—'))} | {cell(row.get('candidates',0))} |")
        lines += ['', f"Всего кандидатов после объединения и проверки ссылок, до критика: {diagnostics.get('candidates_before_critic','—')}."]
    lines += ['', '## Проверка каждого требования', '']
    for r in result.requirements:
        related = [f.id for f in active if r.id in f.requirement_ids or set(r.block_ids) & {e.block_id for e in f.evidence}]
        status = ', '.join(related) if related else ('Замечаний не выявлено; это не доказательство полноты.' if p.status == 'complete' else 'Полная семантическая проверка не завершена.')
        lines += [f'- **{safe(r.id)}**: {safe(status)}']
    audit_by_id={row.get('requirement_id'):row for row in diagnostics.get('audits',[])}
    if audit_by_id:
        fields=[('verifiability','Проверить'),('bounds_units','Границы/единицы'),('failure','Сбои'),('trigger','Кто/когда'),('terms','Термины'),('atomicity','Атомарность')]
        lines += ['', 'Фиксированные проверки каждого требования:', '', '| ID | '+ ' | '.join(label for _,label in fields)+' |', '| --- | '+' | '.join('---' for _ in fields)+' |']
        for req in result.requirements:
            row=audit_by_id.get(req.id,{})
            values=[str(row.get(field,{}).get('status','unknown')) for field,_ in fields]
            lines.append('| '+cell(req.id)+' | '+' | '.join(cell(value) for value in values)+' |')
        lines += ['', '`ok` — проблема не выявлена; `issue` — кандидат замечания, решение критика см. ниже; `unknown` — данных или проверки недостаточно; `not_applicable` — вопрос неприменим.']
        lines += ['', 'Ответы, требующие уточнения (сами по себе не являются дефектами):', '', '| Требование | Проверка | Ответ | Фрагмент | Обоснование |','| --- | --- | --- | --- | --- |']
        for req in result.requirements:
            for field,label in fields:
                answer=audit_by_id.get(req.id,{}).get(field,{})
                if answer.get('status') not in {'issue','unknown'}:continue
                from tz_review.precision import short_fragment
                source=' '.join(by_id[bid].text for bid in req.block_ids if bid in by_id)
                fragment=answer.get('fragment') or short_fragment(source,answer.get('quote',''))
                lines.append(f'| {cell(req.doc_id or req.id)} | {cell(label)} | {cell(answer.get("status"))} | {cell(fragment or "не подтверждён")} | {cell(answer.get("explanation","не проверено"))} |')
    lines += ['', '## Проверка набора целиком', '']
    set_findings = [f.id for f in active if f.scope == 'set']
    lines += [safe(', '.join(set_findings)) if set_findings else ('Замечаний к набору не выявлено.' if p.status == 'complete' else 'Полная проверка набора не завершена.')]
    lines += ['', '## Замечания и доказательства', '']
    if not main:
        lines += ['Открытых доказанных дефектов и индивидуальных вопросов нет.']
    for f in main:
        lines += [f'<a id="{anchor(f.id)}"></a>']
        lines += [f'### {safe(f.id)}. {safe(shown_title(f))}', '',
                  f'Класс: {safe("не доказано, уточнить" if f.status=="downgraded" else labels[f.category])}. Вид: {safe(f.kind)}. Тяжесть: {safe(labels[shown_severity(f)])}. Источник: {safe(f.source)}. Статус: {safe(f.status)}.', '',
                  f'Свойство: {safe(f.property)}.', '',safe(f.rationale), '']
        if f.status=='downgraded':lines += ['**Не доказано.** Причина понижения: '+safe(f.critic_note or 'Основания недостаточны; требуется уточнение автора.'),'']
        if f.scenario:
            lines += [f'Сценарий конфликта: {safe(f.scenario)}', '']
        for evidence in f.evidence:
            block = by_id.get(evidence.block_id)
            if block:
                locator = f'страница {block.page}' if block.page else f'строка/элемент {block.line}'
                names=', '.join(r.doc_id or r.id for r in result.requirements if evidence.block_id in r.block_ids)
                quote=evidence.quote if evidence.quote and len(evidence.quote.split())<=12 and evidence.quote in block.text else ''
                lines += [f'**{safe(names or block.id)} — {safe(block.id)} — {safe(block.source)} — {safe(locator)}**', '', f'«{safe(quote)}»' if quote else 'Короткий фрагмент не сохранён; полный блок доступен в JSON.', '']
        if f.critic_note and f.status!='downgraded':
            lines += [f'Критик: {safe(f.critic_note)}', '']
    lines += ['', '## Вопросы автору', '']
    for q in sorted(result.questions, key=lambda q:(not q.blocking, q.id)):
        lines += [f'<a id="{anchor(q.id)}"></a>']
        lines += [f'### {safe(q.id)}. {"Блокирующий" if q.blocking else "Неблокирующий"}', '', safe(q.text), '',
                  *[f'- {safe(option)}' for option in q.options], '', f'Влияние: {safe(q.impact)}',
                  f'Места: {safe(", ".join(q.block_ids))}. Замечания: {safe(", ".join(q.finding_ids))}.',
                  f'Ответ человека: {safe(q.answer) if q.answer else "не получен"}', '']
    if not result.questions:
        lines += ['Вопросов нет.']
    lines += ['', '## Чек-лист ревью из документа', '', '| Пункт | Статус | Замечания | Заметка |', '| --- | --- | --- | --- |']
    for row in result.checklist:
        lines += [f'| {cell(row.item)} | {cell(row.status)} | {cell(", ".join(row.finding_ids))} | {cell(row.note)} |']
    if not result.checklist:
        lines += ['Чек-лист в документе не найден.']
    lines += ['', '## Сводка', '', f'Требований: {len(result.requirements)}. Активных замечаний: {len(active)}. Отклонено: {sum(f.status == "rejected" for f in result.findings)}. Закрыто ответом: {sum(f.status == "answered" for f in result.findings)}.', '']
    for attr in ('category','severity'):
        counts = Counter(getattr(f,attr) for f in active)
        lines += ['; '.join(f'{labels[key]}: {count}' for key,count in sorted(counts.items())) or '0']
    critical = [f.id for f in active if f.category == 'defect' and f.severity == 'high' and f.kind != 'injection']
    lines += ['', 'Критичные доказанные дефекты: ' + (', '.join(critical) or 'не выявлены') + '.', '', '## Вердикт', '', safe(result.verdict.summary), '',
              f'Разработка: {dict(yes="да",partial="частично",no="нет")[result.verdict.development]}. Тестирование/приёмка: {dict(yes="да",partial="частично",no="нет")[result.verdict.testing]}.', '',
              'Что исправить первым: ' + (safe(', '.join(result.verdict.fix_first)) or 'нет открытых пунктов') + '.', '', 'Правила, применённые кодом:', '',
              *[f'- {safe(rule)}' for rule in result.verdict.rules_applied], '', '## Ограничения проверки', '',
              '- Проверяется текст спецификации, а не работа системы, безопасность реализации или фактическое согласование с людьми.',
              '- Полное соответствие ISO/IEC/IEEE 29148 или IEEE 830 не заявляется. Свойства стандартов используются как рамка ревью.',
              '- Правила линтера — подсказки низкой тяжести, а не доказанные дефекты. Отсутствие замечаний не гарантирует полноту.',
              '- PDF требует текстовый слой; OCR не выполняется. Переносы строк, шрифты и объединённые ячейки могут искажать разбор.',
              '- Контекст учитывается только из явно переданной папки. Внешние ссылки не открываются; код и HTML документа не исполняются.',
              '- Ответ человека закрывает замечание только после повторной оценки моделью. Частичный или неуспешный прогон не разрешает начинать работы.', '']
    def compact(title,items,include_critic=False):
        lines.extend(['', '## '+title, '', '| ID | Место | Суть | Фрагмент'+(' и причина отклонения' if include_critic else '')+' |', '| --- | --- | --- | --- |'])
        if not items:
            lines.append('| — | — | Нет пунктов | — |')
        for f in sorted(items,key=order):
            places=[];fragments=[]
            for e in f.evidence:
                b=by_id.get(e.block_id)
                names=', '.join(r.doc_id or r.id for r in result.requirements if e.block_id in r.block_ids)
                places.append((names+' / ' if names else '')+e.block_id+(f' (с. {b.page})' if b and b.page else ''))
                if b and e.quote and e.quote in b.text and len(e.quote.split())<=12:fragments.append('«'+e.quote+'»')
            detail='; '.join(fragments) or 'Короткий фрагмент не сохранён; см. JSON.'
            if include_critic:detail+=' '+(f.critic_note or 'Причина не сохранена.')
            lines.append(f'| <a id="{anchor(f.id)}"></a>{cell(f.id)} | {cell("; ".join(places))} | {cell(f.title)} | {cell(detail)} |')
    compact('Улучшения',improvements)
    compact('Проверить по полному тексту',missing)
    compact('Отклонено критиком',rejected,True)
    lines += ['', 'Журнал критика и исходные ответы модели сохранены в JSON паспорта. Отклонённые замечания не учитываются в вердикте.', '']
    return '\n'.join(line.rstrip() for line in lines)
