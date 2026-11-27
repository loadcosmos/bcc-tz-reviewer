"""Разбор недоверенных документов без выполнения кода или внешних ссылок."""
from __future__ import annotations

import logging
import re
import statistics
import unicodedata
from collections import Counter
from pathlib import Path

from tz_review.models import Block


class ParseError(ValueError):
    pass


class _FontBBoxFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        return 'FontBBox' not in record.getMessage()


# Chrome PDF часто не содержит FontBBox. Остальные предупреждения сохраняются.
logging.getLogger('pdfminer.pdffont').addFilter(_FontBBoxFilter())


def table_text(headers: list[str], cells: list[str]) -> str:
    return ' | '.join(f'{h or f"Столбец {i + 1}"}: {c}' for i, (h, c) in enumerate(zip(headers, cells)))


def _cells(line: str) -> list[str]:
    return [x.strip() for x in re.split(r'(?<!\\)\|', line.strip().strip('|'))]


def parse_document(path: str | Path, *, source: str = 'document', start: int = 1, notes: list[str] | None = None) -> list[Block]:
    path = Path(path)
    if not path.is_file():
        raise ParseError('Входной файл не найден.')
    try:
        if path.suffix.lower() == '.pdf':
            blocks = _pdf(path, notes)
        elif path.suffix.lower() == '.docx':
            blocks = _docx(path)
        elif path.suffix.lower() in {'.md', '.markdown', '.txt', '.yaml', '.yml'}:
            blocks = _markdown(path.read_text(encoding='utf-8-sig'))
        else:
            raise ParseError('Поддерживаются Markdown, PDF, DOCX, TXT и YAML.')
    except ParseError:
        raise
    except Exception as exc:
        # Не раскрываем вход, содержимое исключения и локальные секреты.
        raise ParseError(f'Не удалось разобрать документ ({type(exc).__name__}).') from None
    if not blocks:
        raise ParseError('Документ пуст или не содержит текстового слоя. Для скана нужен OCR.')
    for index, block in enumerate(blocks, start):
        block.id, block.source = f'B{index:03d}', source
    return blocks


def _markdown(text: str) -> list[Block]:
    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    lines = text.splitlines()
    i = 0
    fence: str | None = None
    code: list[str] = []
    code_line = 0
    headers: list[str] | None = None
    def add(kind: str, value: str, line: int) -> None:
        if value.strip():
            blocks.append(Block(id='', section=' / '.join(h[1] for h in headings) or 'Документ', kind=kind, text=value, line=line))
    while i < len(lines):
        line, n = lines[i], i + 1
        stripped = line.strip()
        i += 1
        if fence:
            if stripped.startswith(fence):
                add('code', '\n'.join(code), code_line)
                fence, code = None, []
            else:
                code.append(line)
            continue
        m = re.match(r'^(`{3,}|~{3,})', stripped)
        if m:
            fence, code_line = m[1], n
            continue
        if not stripped or re.fullmatch(r'[-*_]{3,}', stripped):
            headers = None
            continue
        h = re.match(r'^(#{1,6})\s+(.+?)\s*#*$', stripped)
        if h:
            level, title = len(h[1]), h[2]
            headings = [(l, t) for l, t in headings if l < level] + [(level, title)]
            add('heading', title, n)
            headers = None
            continue
        if '|' in stripped:
            cells = _cells(line)
            if all(re.fullmatch(r':?-{3,}:?', c) for c in cells):
                continue
            if i < len(lines) and all(re.fullmatch(r':?-{3,}:?', c) for c in _cells(lines[i])):
                headers = cells
                continue
            if headers and len(cells) == len(headers):
                add('table_row', table_text(headers, cells), n)
                continue
        headers = None
        kind = 'list_item' if re.match(r'^(?:[-*+]\s+|\d+[.)]\s+)', stripped) else 'paragraph'
        paragraph = [line]
        if kind == 'paragraph':
            while i < len(lines) and lines[i].strip() and not re.match(r'^\s*(?:#|[-*+]\s|\d+[.)]\s|```|~~~|\|)', lines[i]):
                paragraph.append(lines[i])
                i += 1
        add(kind, '\n'.join(paragraph), n)
    if code:
        add('code', '\n'.join(code), code_line)
    return blocks


def _docx(path: Path) -> list[Block]:
    from docx import Document
    from docx.table import Table
    from docx.text.paragraph import Paragraph
    doc = Document(path)
    blocks: list[Block] = []
    headings: list[tuple[int, str]] = []
    for index, item in enumerate(doc.iter_inner_content(), 1):
        section = lambda: ' / '.join(t for _, t in headings) or 'Документ'
        if isinstance(item, Table):
            rows = [[c.text.strip() for c in row.cells] for row in item.rows]
            if not rows:
                continue
            for row in rows[1:]:
                blocks.append(Block(id='', section=section(), kind='table_row', text=table_text(rows[0], row), line=index))
        elif isinstance(item, Paragraph) and item.text.strip():
            value = item.text.strip()
            name = item.style.name if item.style else ''
            match = re.search(r'(?:Heading|Заголовок)\s*(\d+)', name, re.I)
            if match or name == 'Title':
                level = int(match[1]) if match else 1
                headings = [(l, t) for l, t in headings if l < level] + [(level, value)]
                kind = 'heading'
            else:
                kind = 'list_item' if 'List' in name or re.match(r'^(?:[-*•]|\d+[.)])\s', value) else 'paragraph'
            blocks.append(Block(id='', section=section(), kind=kind, text=value, line=index))
    return blocks


def normalize_pdf_text(text: str) -> str:
    text = unicodedata.normalize('NFC', text)
    return re.sub(r'(?<=[А-Яа-яЁё])ĸ|ĸ(?=[А-Яа-яЁё])|(?<=[А-Яа-яЁё] )ĸ|ĸ(?= [А-Яа-яЁё])', 'к', text)


def _pdf(path: Path, notes: list[str] | None = None) -> list[Block]:
    import pdfplumber
    blocks: list[Block] = []
    section = 'Документ'
    headings: list[tuple[float,str]] = []
    removed = 0
    with pdfplumber.open(path) as pdf:
        edge_lines = []
        for p in pdf.pages:
            candidates = [line for line in p.extract_text_lines(return_chars=False)
                if line['bottom'] < p.height * .055 or line['top'] > p.height * .945]
            edge_lines.append(candidates)
        def edge_key(text):
            return re.sub(r'\d+', '#', text.strip())
        counts = Counter(key for lines in edge_lines for key in {edge_key(line['text']) for line in lines})
        repeated = {key for key,count in counts.items() if count >= 2 and count > len(pdf.pages)/2}
        for page_number, page in enumerate(pdf.pages, 1):
            if not page.chars:
                raise ParseError(f'Страница {page_number} не содержит текстового слоя. Для скана нужен OCR.')
            tables = page.find_tables()
            items: list[tuple[float, str, str, float]] = []
            def outside_tables(obj: dict) -> bool:
                cx = (obj['x0'] + obj['x1']) / 2
                cy = (obj['top'] + obj['bottom']) / 2
                return not any(t.bbox[0] <= cx <= t.bbox[2] and t.bbox[1] <= cy <= t.bbox[3] for t in tables)
            text_page = page.filter(outside_tables)
            sizes = [float(c['size']) for c in page.chars if c.get('text', '').strip()]
            normal = statistics.median(sizes) if sizes else 10
            for line in text_page.extract_text_lines():
                value = normalize_pdf_text(line['text'].strip())
                edge = line['bottom'] < page.height * .055 or line['top'] > page.height * .945
                if edge and (edge_key(line['text']) in repeated or re.fullmatch(r'(?:Стр(?:аница)?\.?\s*)?\d+(?:\s*[/из]+\s*\d+)?', value, re.I)):
                    removed += 1
                    continue
                chars = line.get('chars', [])
                size = statistics.median([float(c['size']) for c in chars]) if chars else normal
                kind = 'heading' if size > normal * 1.12 else ('list_item' if re.match(r'^(?:[•*\-]|\d+[.)]|[А-ЯA-Z]{1,6}[-‑]\d+[.)]?)\s', value) else 'paragraph')
                items.append((line['top'], kind, value, size))
            for table in tables:
                rows = [[normalize_pdf_text((c or '').replace('\n', ' ').strip()) for c in row] for row in table.extract()]
                if not rows:
                    continue
                for i, row in enumerate(rows[1:]):
                    items.append((table.rows[i + 1].bbox[1], 'table_row', table_text(rows[0], row),normal))
            # Склеиваем переносы строки одного абзаца, сохраняя порядок и страницу.
            for _, kind, value, size in sorted(items, key=lambda x: x[0]):
                if not value:
                    continue
                if kind == 'heading':
                    while headings and headings[-1][0] <= size + .1:
                        headings.pop()
                    headings.append((size,value))
                    section = ' / '.join(t for _,t in headings)
                if kind == 'paragraph' and blocks and blocks[-1].kind in {'paragraph', 'list_item'} and blocks[-1].page == page_number and blocks[-1].section == section:
                    blocks[-1].text += '\n' + value
                else:
                    blocks.append(Block(id='', section=section, kind=kind, text=value, page=page_number))
    if notes is not None and removed:
        notes.append(f'PDF {path.name}: удалено строк колонтитулов/номеров страниц: {removed}; повтор в большинстве страниц или номер у края.')
    return blocks


def checklist_items(blocks: list[Block]) -> list[str]:
    items: list[str] = []
    for b in blocks:
        if b.source != 'document' or 'ревью требований' not in b.section.lower() or b.kind != 'table_row':
            continue
        first = b.text.split(' | ', 1)[0]
        item = first.split(': ', 1)[-1].strip()
        if item and item not in items:
            items.append(item)
    return items
