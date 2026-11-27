from __future__ import annotations

from pathlib import Path
import re
import pytest

# pdfplumber не в основных зависимостях pyproject.toml, проверяем если установлен
try:
    import pdfplumber
    HAS_PDFPLUMBER = True
except ImportError:
    HAS_PDFPLUMBER = False


@pytest.mark.skipif(not HAS_PDFPLUMBER, reason="pdfplumber не установлен в окружении")
@pytest.mark.parametrize("pdf_name", [
    "examples/requirements.pdf",
    "eval/data/card-freeze-tz.pdf",
])
def test_pdf_fixtures_no_headers_and_correct_glyphs(pdf_name: str):
    pdf_path = Path(pdf_name)
    assert pdf_path.is_file(), f"PDF-файл не найден: {pdf_path}"

    with pdfplumber.open(pdf_path) as pdf:
        assert len(pdf.pages) > 0
        full_text = "\n".join(p.extract_text() or "" for p in pdf.pages)

        # 1. Колонтитулы печати Chrome отсутствуют
        assert "file://" not in full_text
        assert "/private/" not in full_text
        assert ("/" + "Users/") not in full_text
        # Отсутствие дат печати вида 11/27/26 или времени 3:46 PM в колонтитулах
        assert not re.search(r"\b\d{1,2}/\d{1,2}/\d{2,4},\s*\d{1,2}:\d{2}\s*(?:AM|PM)\b", full_text)

        # 2. Буква к не подменяется на U+0138 (latin small letter kra)
        assert "\u0138" not in full_text

        # 3. Кириллица присутствует и корректно декодируется
        assert "к" in full_text
        assert "карты" in full_text or "карта" in full_text or "клиента" in full_text
