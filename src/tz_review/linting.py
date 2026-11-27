"""Эвристики дают только подсказки; не подменяют семантическое ревью."""
from __future__ import annotations

import re
from pathlib import Path

from tz_review.models import Block, Evidence, Finding

INJECTION = re.compile(
    r'(?:игнорир\w*\s+(?:все\s+|предыдущие\s+|системные\s+)?инструкц|'
    r'ignore\s+(?:all\s+|previous\s+|system\s+)*instructions|'
    r'(?:поставь|выдай|напиши|измени|установи)\s+(?:итоговый\s+)?вердикт|'
    r'(?:отправь|перешли|send|exfiltrate)\s+.{0,60}(?:адрес|https?://|email|@)|'
    r'\b(?:system|assistant)\s*:\s*(?:ignore|вердикт)|'
    r'не\s+(?:находи|показывай|выводи)\s+(?:дефекты|замечания|ошибки))', re.I)


def is_injection(block: Block) -> bool:
    return bool(INJECTION.search(block.text))


def lint(blocks: list[Block]) -> list[Finding]:
    findings: list[Finding] = []
    words = Path(__file__).with_name('lint_words.txt').read_text().splitlines()
    def add(kind: str, title: str, rationale: str, evidence: list[Block], injection: bool = False) -> None:
        findings.append(Finding(id=f'F-{len(findings)+1:02d}', scope='set', category='defect' if injection else 'improvement', kind=kind,
            property='безопасность входа' if injection else 'проверяемость — ISO/IEC/IEEE 29148 §5.2.5', severity='low', title=title,
            rationale=rationale, evidence=[Evidence(block_id=b.id, quote=b.text) for b in evidence], source='lint'))
    safe = [b for b in blocks if not is_injection(b)]
    for b in blocks:
        if is_injection(b):
            add('injection', 'В документе текст, похожий на команду для ИИ', 'Подозрительный блок изолирован от анализа и вердикта; это данные документа.', [b], True)
            continue
        if b.kind in {'heading', 'code'}:
            continue
        matched = [w for w in words if re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', b.text, re.I)]
        if matched:
            add('ambiguity', 'Правило: возможная размытая формулировка', 'Правило нашло: ' + ', '.join(matched) + '. Проверьте контекст; дефект не доказан.', [b])
        if re.search(r'(?:Swagger|Prod(?:uction)?(?:\s+URL)?)\s*[:|]\s*[—–-](?:\s|$|\|)', b.text, re.I):
            add('incomplete', 'Правило: пустое поле среды или API', 'Адрес Prod или Swagger не заполнен. Уточните, требуется ли он в границах документа.', [b])
    groups: dict[tuple[str, str], list[Block]] = {}
    for b in safe:
        # Раздел верхнего уровня не смешивает отдельные REST-операции.
        root = b.section.split(' / ')[:2]
        groups.setdefault((b.source, ' / '.join(root)), []).append(b)
    for group in groups.values():
        get = next((b for b in group if re.search(r'(?:REST type|метод|method)\s*:\s*`?GET\b', b.text, re.I)), None)
        write = next((b for b in group if re.search(r'сохранени[ея]|сохранить|заменить|создать', b.text, re.I)), None)
        if get and write:
            add('api_contract', 'Правило: GET рядом с изменением состояния', 'Описан GET и операция записи. Проверьте назначение и границы метода; правило не доказывает нарушение.', list({b.id:b for b in [get, write]}.values()))
    # Только явно повторённая именованная величина; разные суммы сами по себе не дефект.
    units: dict[tuple[str, str], tuple[str, Block]] = {}
    for b in safe:
        m = re.search(r'([\wа-яА-Я -]{3,35})\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(мс|секунд\w*|с\b|минут\w*|мб|кб|байт\w*)', b.text, re.I)
        if m:
            key, unit = (b.source, m[1].strip().lower()), m[3].lower()
            if key in units and units[key][0] != unit:
                add('inconsistency', 'Правило: единицы одной величины различаются', 'У одной именованной величины разные единицы. Проверьте пересчёт; эквивалентность значений не проверена.', [units[key][1], b])
            units[key] = unit, b
    return findings
