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


def test_pdf_normalization_is_contextual():
    from tz_review.parsing import normalize_pdf_text
    assert normalize_pdf_text('ĸарта, блоĸ; ĸat; ĸ; е\u0308') == 'карта, блок; ĸat; ĸ; ё'


def test_pdf_chrome_headers_are_removed_and_counted(tmp_path):
    # Двухстраничный PDF с повторяющимися краевыми строками, без Chromium/сети.
    objects = [
        b'<< /Type /Catalog /Pages 2 0 R >>',
        b'<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 7 0 R >> >> /Contents 4 0 R >>',
        b'',
        b'<< /Type /Page /Parent 2 0 R /MediaBox [0 0 595 842] /Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>',
        b'',
        b'<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>',
    ]
    for number,index in [(1,3),(2,5)]:
        data=(f'BT /F1 10 Tf 40 820 Td (Repeated header) Tj 0 -100 Td (Requirement {number}) Tj 0 -700 Td (file:///print.html {number}/2) Tj ET').encode()
        objects[index]=b'<< /Length '+str(len(data)).encode()+b' >>\nstream\n'+data+b'\nendstream'
    raw=b'%PDF-1.4\n'; offsets=[0]
    for i,obj in enumerate(objects,1):
        offsets.append(len(raw)); raw+=f'{i} 0 obj\n'.encode()+obj+b'\nendobj\n'
    start=len(raw)
    raw+=f'xref\n0 {len(objects)+1}\n0000000000 65535 f \n'.encode()
    raw+=b''.join(f'{offset:010d} 00000 n \n'.encode() for offset in offsets[1:])
    raw+=f'trailer << /Size {len(objects)+1} /Root 1 0 R >>\nstartxref\n{start}\n%%EOF'.encode()
    path=tmp_path/'headers.pdf'; path.write_bytes(raw)
    notes=[]
    blocks=parse_document(path,notes=notes)
    assert [b.text for b in blocks]==['Requirement 1','Requirement 2']
    assert any('удалено строк колонтитулов/номеров страниц: 4' in n for n in notes)


def test_rest_and_units_rules_are_low_severity_hints(tmp_path):
    path=tmp_path/'synthetic.md'
    path.write_text('# Endpoint\n| Field | Value |\n| --- | --- |\n| Method | GET |\n| Operation | Создать запись |\n\nТаймаут: 1 с\n\nТаймаут: 1000 мс\n')
    findings=lint(parse_document(path))
    assert any(f.kind=='api_contract' for f in findings)
    assert not any(f.kind=='inconsistency' for f in findings)
    assert all(f.severity=='low' and f.category=='improvement' for f in findings)
