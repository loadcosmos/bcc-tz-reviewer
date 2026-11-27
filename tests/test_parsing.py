from pathlib import Path

import pytest

from tz_review.parsing import ParseError, checklist_items, parse_document
from tz_review.linting import lint


@pytest.mark.parametrize('extension', ['md','pdf','docx'])
def test_demo_documents(extension, caplog):
    blocks = parse_document(Path('examples') / f'requirements.{extension}')
    assert len(blocks) > 50
    assert len(checklist_items(blocks)) == 14
    assert len({b.id for b in blocks}) == len(blocks)
    assert all(b.page for b in blocks) if extension == 'pdf' else all(b.line for b in blocks)
    assert any(b.kind == 'table_row' and 'Parameter:' in b.text for b in blocks)
    assert not any('FontBBox' in record.message for record in caplog.records)


def test_markdown_sections_and_table_headers(tmp_path):
    path = tmp_path/'input.md'
    path.write_text('# A\n## B\n| Поле | Значение |\n| --- | --- |\n| R-1 | До 2 секунд |\n\n- Быстро\n')
    blocks = parse_document(path)
    assert blocks[2].section == 'A / B'
    assert blocks[2].text == 'Поле: R-1 | Значение: До 2 секунд'
    assert blocks[2].line == 5
    assert lint(blocks)[0].source == 'lint'
    assert lint(blocks)[0].category == 'improvement'


def test_invalid_and_empty(tmp_path):
    path = tmp_path/'empty.md'
    path.touch()
    with pytest.raises(ParseError,match='пуст'):
        parse_document(path)
    with pytest.raises(ParseError,match='не найден'):
        parse_document(tmp_path/'absent.pdf')


def test_scan_is_rejected(tmp_path):
    from PIL import Image
    path = tmp_path/'scan.pdf'
    Image.new('RGB',(100,100),'white').save(path)
    with pytest.raises(ParseError,match='текстового слоя'):
        parse_document(path)
