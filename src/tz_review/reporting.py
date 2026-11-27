"""Markdown только из проверенных моделей; документ не становится активным HTML."""
from __future__ import annotations

import html
import re
from collections import Counter

from tz_review.models import ReviewResult
from tz_review.diagnostics import PREFIX,read_diagnostics


def safe(text: object, *, table: bool = False) -> str:
    value = html.escape(str(text), quote=False).replace('\\', '\\\\')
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
    lines = ['# Отчёт о статической проверке ТЗ', '', '**Подготовлено ИИ-агентом. Решение принимает человек.**', '', '## Паспорт прогона', '',
             '| Поле | Значение |', '| --- | --- |']
    values = [('Документ',p.document),('SHA-256',p.sha256),('Начало (Астана)',p.started_at),('Окончание (Астана)',p.finished_at),
              ('Запрошенная модель',p.model_requested),('Фактическая modelVersion',p.model_version or 'нет ответа модели'),
              ('Резервные модели',', '.join(p.fallbacks_used) or 'не использовались'),('Версия агента',p.agent_version),
              ('Статус',p.status),('Вызовов LLM (включая неуспешные)',p.llm_calls),('Входных токенов',p.tokens_in),
              ('Выходных токенов (включая thinking, если доступны)',p.tokens_out),('Длительность, с',f'{p.duration_s:.2f}'),('ID прогона',result.review_id)]
    lines += [f'| {k} | {cell(v)} |' for k,v in values]
    api_notes=[note for note in p.notes if note.startswith('API ответ:')]
    visible=[note for note in p.notes if not note.startswith((PREFIX,'API ответ:','Размер малого запроса:','Проход A','Проход G','Проход C','Исправлена цитата'))]
    if api_notes: visible += [api_notes[0]]+([api_notes[-1]] if len(api_notes)>1 else [])
    if len(api_notes)>2: visible.append('Полный список response_id, размеров запросов и исправлений — в JSON паспорта.')
    lines += ['', *[f'- {safe(n)}' for n in visible], '', '## Контекст', '']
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
    if not result.findings:
        lines += ['Замечаний нет.']
    improvements=False
    for f in sorted(result.findings,key=lambda f:f.category=='improvement'):
        if f.category=='improvement' and not improvements:
            lines+=['','## Улучшения',''];improvements=True
        lines += [f'### {safe(f.id)}. {safe(f.title)}', '',
                  f'Класс: {safe(labels[f.category])}. Вид: {safe(f.kind)}. Тяжесть: {safe(labels[f.severity])}. Источник: {safe(f.source)}. Статус: {safe(f.status)}.', '',
                  f'Свойство: {safe(f.property)}.', '',safe(f.rationale), '']
        if f.scenario:
            lines += [f'Сценарий конфликта: {safe(f.scenario)}', '']
        for evidence in f.evidence:
            block = by_id.get(evidence.block_id)
            if block:
                locator = f'страница {block.page}' if block.page else f'строка/элемент {block.line}'
                names=', '.join(r.doc_id or r.id for r in result.requirements if evidence.block_id in r.block_ids)
                quote=evidence.quote if evidence.quote and len(evidence.quote.split())<=12 and evidence.quote in block.text else ''
                lines += [f'**{safe(names or block.id)} — {safe(block.id)} — {safe(block.source)} — {safe(locator)}**', '', f'«{safe(quote)}»' if quote else 'Короткий фрагмент не сохранён; полный блок доступен в JSON.', '']
        if f.critic_note:
            lines += [f'Критик: {safe(f.critic_note)}', '']
    lines += ['', '## Вопросы автору', '']
    for q in sorted(result.questions, key=lambda q:(not q.blocking, q.id)):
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
    return '\n'.join(lines)
