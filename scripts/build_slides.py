#!/usr/bin/env python3
"""Скрипт сборки презентации (scripts/build_slides.py).

Подставляет значения из docs/presentation/numbers.json в заглушки {{...}}
в docs/presentation/template.html, конвертирует в docs/presentation/slides.pdf через
headless Chrome и рендерит PNG каждого слайда.

Правила:
- При draft=true на каждом слайде отображается заметная плашка «ЧЕРНОВИК».
- При draft=false сборка завершается ошибкой, если хоть одно значение содержит «—» или пустое,
  с указанием точных имён незаполненных полей.
"""
from __future__ import annotations

import argparse
import json
import html
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile

DEFAULT_SCRATCH_PNG = Path(tempfile.gettempdir()) / "bcc-slides-png"


def find_chrome() -> str:
    candidates = [
        "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
        "/Applications/Chromium.app/Contents/MacOS/Chromium",
        shutil.which("google-chrome"),
        shutil.which("chromium"),
        shutil.which("chrome"),
    ]
    for c in candidates:
        if c and Path(c).is_file() and os.access(c, os.X_OK):
            return str(c)
    raise FileNotFoundError("Google Chrome не найден для headless-рендеринга")


def build_slides(
    html_template_path: Path,
    numbers_path: Path,
    output_pdf_path: Path,
    png_dir: Path | None = None,
) -> tuple[Path, Path, list[Path]]:
    if not html_template_path.is_file():
        raise FileNotFoundError(f"Файл шаблона не найден: {html_template_path}")
    if not numbers_path.is_file():
        raise FileNotFoundError(f"Файл с числами не найден: {numbers_path}")

    # 1. Загрузка параметров
    numbers: dict[str, Any] = json.loads(numbers_path.read_text(encoding="utf-8"))
    raw_html = html_template_path.read_text(encoding="utf-8")

    is_draft = bool(numbers.get("draft", False))

    # 2. Проверка заполненности при draft=false
    if not is_draft:
        unfilled = [
            k for k, v in numbers.items()
            if k != "draft" and (v is None or str(v).strip() in {"—", "-", ""})
        ]
        if unfilled:
            raise ValueError(
                f"Сборка финальной презентации отклонена: draft=false, "
                f"но следующие поля не заполнены (содержат «—»): {', '.join(unfilled)}"
            )

    # 3. Подстановка значений заглушек {{key}}
    populated_html = raw_html
    for key, val in numbers.items():
        if key == "draft":
            continue
        placeholder = f"{{{{{key}}}}}"
        populated_html = populated_html.replace(placeholder, html.escape(str(val)))

    # 4. Если draft=true, внедряем плашку «ЧЕРНОВИК» на каждый слайд
    if is_draft:
        populated_html = re.sub(
            r'(<section class="slide[^"]*">)',
            r'\1\n  <div class="draft-badge">ЧЕРНОВИК</div>',
            populated_html,
        )

    # 5. Сохранение временного файла HTML для печати
    temp_dir = tempfile.mkdtemp(prefix="slides_build_")
    temp_html = Path(temp_dir) / "populated_slides.html"
    temp_html.write_text(populated_html, encoding="utf-8")

    chrome_user_data = Path(temp_dir) / "chrome_user_data"
    chrome_user_data.mkdir()

    output_pdf_path.parent.mkdir(parents=True, exist_ok=True)
    chrome_bin = find_chrome()

    # 6. Рендеринг PDF через headless Chrome
    cmd = [
        chrome_bin,
        "--headless=new",
        "--disable-gpu",
        "--no-first-run",
        "--no-pdf-header-footer",
        f"--user-data-dir={chrome_user_data.resolve()}",
        f"--print-to-pdf={output_pdf_path.resolve()}",
        f"file://{temp_html.resolve()}",
    ]

    try:
        res = subprocess.run(cmd, capture_output=True, text=True, check=True)
        if not output_pdf_path.is_file() or output_pdf_path.stat().st_size == 0:
            raise RuntimeError(f"Chrome не создал PDF: {res.stderr}")
    finally:
        shutil.rmtree(temp_dir, ignore_errors=True)

    # 7. Рендеринг PNG каждого слайда
    png_paths: list[Path] = []
    target_png_dir = png_dir or DEFAULT_SCRATCH_PNG
    target_png_dir.mkdir(parents=True, exist_ok=True)

    try:
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(output_pdf_path)
        for idx, page in enumerate(pdf):
            # Рендерим слайд с масштабом 2 (2560x1440) для высокой четкости
            image = page.render(scale=2).to_pil()
            slide_png = target_png_dir / f"slide-{idx + 1}.png"
            image.save(slide_png, "PNG")
            png_paths.append(slide_png)
    except Exception as exc:
        print(f"Предупреждение: рендеринг PNG через pypdfium2 не удался: {exc}", file=sys.stderr)

    output_html_path=output_pdf_path.with_suffix(".html")
    if output_html_path.resolve()!=html_template_path.resolve():output_html_path.write_text(populated_html,encoding="utf-8")
    return output_html_path, output_pdf_path, png_paths


def main() -> None:
    parser = argparse.ArgumentParser(description="Сборка слайдов презентации HTML -> PDF + PNG.")
    parser.add_argument(
        "--html",
        type=Path,
        default=Path("docs/presentation/template.html"),
        help="Путь к исходному шаблону слайдов HTML",
    )
    parser.add_argument(
        "--numbers",
        type=Path,
        default=Path("docs/presentation/numbers.json"),
        help="JSON со значениями заглушек",
    )
    parser.add_argument(
        "--output-pdf",
        type=Path,
        default=Path("docs/presentation/slides.pdf"),
        help="Путь к результирующему PDF",
    )
    parser.add_argument(
        "--png-dir",
        type=Path,
        default=DEFAULT_SCRATCH_PNG,
        help="Папка для сохранения PNG слайдов",
    )
    args = parser.parse_args()

    html_path, pdf_path, pngs = build_slides(
        html_template_path=args.html,
        numbers_path=args.numbers,
        output_pdf_path=args.output_pdf,
        png_dir=args.png_dir,
    )

    print("Сборка слайдов успешно завершена:")
    print(f"  HTML: {html_path.resolve()}")
    print(f"  PDF:  {pdf_path.resolve()} ({pdf_path.stat().st_size} байт)")
    print(f"  PNG ({len(pngs)} слайдов):")
    for p in pngs:
        print(f"    - {p.resolve()}")


if __name__ == "__main__":
    main()
