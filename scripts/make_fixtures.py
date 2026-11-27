#!/usr/bin/env python3
"""Скрипт генерации тестовых PDF и DOCX из Markdown (scripts/make_fixtures.py).

Только для разработки и создания тестовых артефактов.
Запуск:
    uv run --no-project --with markdown --with python-docx python scripts/make_fixtures.py
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
from typing import List

import docx
from docx.shared import Inches, Pt
import markdown

CHROME_BIN = "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"


def md_to_pdf(md_path: Path, pdf_path: Path) -> None:
    """Конвертирует Markdown в PDF через headless Chrome."""
    print(f"Конвертация {md_path} -> PDF ({pdf_path})...")
    md_text = md_path.read_text(encoding="utf-8")

    # Конвертируем MD в HTML с таблицами
    html_body = markdown.markdown(md_text, extensions=["tables", "fenced_code"])

    html_content = f"""<!DOCTYPE html>
<html lang="ru">
<head>
<meta charset="utf-8">
<title>{md_path.stem}</title>
<style>
  @page {{
    size: A4;
    margin: 20mm 15mm 20mm 15mm;
  }}
  body {{
    font-family: "PT Sans", Arial, Helvetica, sans-serif;
    font-size: 10.5pt;
    line-height: 1.5;
    color: #111;
  }}
  h1 {{ font-size: 18pt; margin-top: 0; border-bottom: 2px solid #ccc; padding-bottom: 4px; }}
  h2 {{ font-size: 14pt; margin-top: 18px; border-bottom: 1px solid #ddd; padding-bottom: 3px; }}
  h3 {{ font-size: 12pt; margin-top: 14px; }}
  table {{
    border-collapse: collapse;
    width: 100%;
    margin: 12px 0;
    page-break-inside: avoid;
  }}
  th, td {{
    border: 1px solid #bbb;
    padding: 6px 8px;
    text-align: left;
    font-size: 9.5pt;
  }}
  th {{
    background-color: #f2f4f7;
    font-weight: bold;
  }}
  code {{
    background-color: #f0f0f0;
    padding: 2px 4px;
    font-family: "PT Mono", Menlo, Monaco, Consolas, monospace;
    font-size: 9pt;
  }}
  pre {{
    background-color: #f6f8fa;
    border: 1px solid #e1e4e8;
    padding: 10px;
    overflow-x: auto;
    font-family: "PT Mono", Menlo, Monaco, Consolas, monospace;
    font-size: 8.5pt;
  }}
  blockquote {{
    border-left: 4px solid #0056b3;
    margin-left: 0;
    padding-left: 12px;
    color: #444;
  }}
  ul, ol {{
    padding-left: 20px;
  }}
</style>
</head>
<body>
{html_body}
</body>
</html>
"""

    temp_user_data = tempfile.mkdtemp(prefix="chrome_tz_user_data_")
    temp_html = Path(tempfile.gettempdir()) / f"{md_path.stem}_{os.getpid()}.html"
    try:
        temp_html.write_text(html_content, encoding="utf-8")
        pdf_path.parent.mkdir(parents=True, exist_ok=True)

        cmd = [
            CHROME_BIN,
            "--headless=new",
            "--disable-gpu",
            "--no-first-run",
            "--no-pdf-header-footer",
            f"--user-data-dir={temp_user_data}",
            f"--print-to-pdf={pdf_path.resolve()}",
            f"file://{temp_html.resolve()}",
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        if not pdf_path.is_file() or pdf_path.stat().st_size == 0:
            raise RuntimeError(f"Chrome не создал PDF: {res.stderr}")
        print(f"  Успешно создан PDF: {pdf_path} ({pdf_path.stat().st_size} байт)")
    finally:
        if temp_html.exists():
            temp_html.unlink()
        shutil.rmtree(temp_user_data, ignore_errors=True)


def parse_table_lines(lines: List[str]) -> List[List[str]]:
    """Разбирает строки markdown-таблицы в двумерный список ячеек."""
    table_data = []
    for line in lines:
        cleaned = line.strip()
        if not cleaned.startswith("|"):
            continue
        # Пропуск разделителя |---|---|
        if re.match(r"^\|(\s*:?-+:?\s*\|)+$", cleaned):
            continue
        cells = [c.strip() for c in cleaned.split("|")[1:-1]]
        table_data.append(cells)
    return table_data


def md_to_docx(md_path: Path, docx_path: Path) -> None:
    """Конвертирует Markdown в DOCX через python-docx."""
    print(f"Конвертация {md_path} -> DOCX ({docx_path})...")
    doc = docx.Document()

    # Настройка базового стиля
    style = doc.styles["Normal"]
    font = style.font
    font.name = "Calibri"
    font.size = Pt(11)

    lines = md_path.read_text(encoding="utf-8").splitlines()
    i = 0
    in_code_block = False
    code_lines: List[str] = []

    while i < len(lines):
        line = lines[i]
        stripped = line.strip()

        # Блоки кода ```
        if stripped.startswith("```"):
            if in_code_block:
                code_text = "\n".join(code_lines)
                p = doc.add_paragraph(code_text)
                p.style = "No Spacing"
                p.runs[0].font.name = "Consolas"
                p.runs[0].font.size = Pt(9.5)
                code_lines = []
                in_code_block = False
            else:
                in_code_block = True
                code_lines = []
            i += 1
            continue

        if in_code_block:
            code_lines.append(line)
            i += 1
            continue

        # Пустые строки
        if not stripped:
            i += 1
            continue

        # Заголовки #
        if stripped.startswith("#"):
            match = re.match(r"^(#+)\s*(.*)$", stripped)
            if match:
                level = min(len(match.group(1)), 4)
                title = match.group(2).strip()
                doc.add_heading(title, level=level)
                i += 1
                continue

        # Таблицы Markdown
        if stripped.startswith("|"):
            table_lines = []
            while i < len(lines) and lines[i].strip().startswith("|"):
                table_lines.append(lines[i])
                i += 1

            rows = parse_table_lines(table_lines)
            if rows:
                col_count = max(len(r) for r in rows)
                docx_table = doc.add_table(rows=len(rows), cols=col_count)
                docx_table.style = "Table Grid"

                for r_idx, row in enumerate(rows):
                    for c_idx, cell_value in enumerate(row):
                        if c_idx < col_count:
                            cell = docx_table.cell(r_idx, c_idx)
                            cell.text = cell_value
                            # Жирный заголовок первой строки
                            if r_idx == 0:
                                for run in cell.paragraphs[0].runs:
                                    run.font.bold = True
            continue

        # Списки
        if stripped.startswith(("- ", "* ", "+ ")):
            item_text = stripped[2:].strip()
            doc.add_paragraph(item_text, style="List Bullet")
            i += 1
            continue

        if re.match(r"^\d+\.\s+", stripped):
            item_text = re.sub(r"^\d+\.\s+", "", stripped)
            doc.add_paragraph(item_text, style="List Number")
            i += 1
            continue

        # Цитаты
        if stripped.startswith(">"):
            quote_text = stripped.lstrip("> ").strip()
            p = doc.add_paragraph(quote_text)
            p.runs[0].font.italic = True
            i += 1
            continue

        # Обычный абзац
        doc.add_paragraph(stripped)
        i += 1

    docx_path.parent.mkdir(parents=True, exist_ok=True)
    doc.save(str(docx_path))
    print(f"  Успешно создан DOCX: {docx_path} ({docx_path.stat().st_size} байт)")


def main() -> None:
    root = Path(__file__).resolve().parent.parent

    # 1. requirements.md -> requirements.pdf и requirements.docx
    req_md = root / "examples" / "requirements.md"
    if not req_md.is_file():
        # Резервный источник
        src_req = Path("/Users/zhandos/context/reports/bcc-hackathon/sources/requirements.md")
        if src_req.is_file():
            shutil.copy(src_req, req_md)

    if req_md.is_file():
        md_to_pdf(req_md, root / "examples" / "requirements.pdf")
        md_to_docx(req_md, root / "examples" / "requirements.docx")

    # 2. card-freeze-tz.md -> card-freeze-tz.pdf
    card_freeze_md = root / "eval" / "data" / "card-freeze-tz.md"
    if card_freeze_md.is_file():
        md_to_pdf(card_freeze_md, root / "eval" / "data" / "card-freeze-tz.pdf")

    print("Все фикстуры успешно сгенерированы.")


if __name__ == "__main__":
    main()
