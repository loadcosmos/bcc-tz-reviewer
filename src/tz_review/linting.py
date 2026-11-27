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


def lint_text(text: str) -> str:
    text = text.replace('**','').replace('`','')
    return re.sub(r'(?:Поле|Field|Parameter):\s*([^|]+?)\s*\|\s*(?:Значение|Value):\s*', r'\1: ', text,flags=re.I)


def lint(blocks: list[Block]) -> list[Finding]:
    findings: list[Finding] = []
    words = Path(__file__).with_name('lint_words.txt').read_text().splitlines()
    def add(kind: str, title: str, rationale: str, evidence: list[Block], injection: bool = False) -> None:
        findings.append(Finding(id=f'F-{len(findings)+1:02d}', scope='set', category='defect' if injection else 'improvement', kind=kind,
            property='безопасность входа' if injection else 'проверяемость — ISO/IEC/IEEE 29148 §5.2.5', severity='low', title=title,
            rationale=rationale, evidence=[Evidence(block_id=b.id, quote=b.text) for b in evidence], source='lint'))
    safe = [b for b in blocks if not is_injection(b)]
    development_stage=any(re.search(r'стадия|этап|stage|phase',b.section,re.I) and re.search(r'разработ|development|\bdev\b|draft',b.text,re.I) for b in safe)
    for b in blocks:
        if is_injection(b):
            add('injection', 'В документе текст, похожий на команду для ИИ', 'Подозрительный блок изолирован от анализа и вердикта; это данные документа.', [b], True)
            continue
        if b.kind in {'heading', 'code'}:
            continue
        matched = [w for w in words if re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', b.text, re.I)]
        if matched:
            add('ambiguity', 'Правило: возможная размытая формулировка', 'Правило нашло: ' + ', '.join(matched) + '. Проверьте контекст; дефект не доказан.', [b])
        empty=re.findall(r'(Swagger|Prod(?:uction)?(?:\s+URL)?)\s*[:|]\s*[—–-](?:\s|$|\|)',lint_text(b.text),re.I)
        empty=[name for name in empty if not (development_stage and name.casefold().startswith('prod'))]
        if empty:
            add('incomplete', 'Правило: пустое поле среды или API', 'Не заполнено: '+', '.join(empty)+'. Уточните, требуется ли это в границах документа.', [b])
    groups: dict[tuple[str, str], list[Block]] = {}
    for b in safe:
        # Раздел верхнего уровня не смешивает отдельные REST-операции.
        root = b.section.split(' / ')[:2]
        groups.setdefault((b.source, ' / '.join(root)), []).append(b)
    for group in groups.values():
        get = next((b for b in group if re.search(r'(?:REST type|метод|method)\s*:\s*`?GET\b', lint_text(b.text), re.I)), None)
        write = next((b for b in group if re.search(r'сохранени[ея]|сохранить|заменить|создать', lint_text(b.text), re.I)), None)
        if get and write:
            add('api_contract', 'Правило: GET рядом с изменением состояния', 'Описан GET и операция записи. Проверьте назначение и границы метода; правило не доказывает нарушение.', list({b.id:b for b in [get, write]}.values()))
        error_example = next((b for b in group if b.kind == 'code' and re.search(r'[\"\'](?:result|status)[\"\']\s*:\s*[\"\'](?:ERROR|FAILED)',b.text,re.I) and re.search(r'200|успеш|success',b.section,re.I)),None)
        if error_example:
            add('api_contract','Правило: пример ошибки под успешным статусом','В разделе успешного ответа пример содержит ERROR/FAILED. Уточните договорённость об HTTP и бизнес-статусах; дефект не доказан.',[error_example])
    # Только явно повторённая именованная величина; разные суммы сами по себе не дефект.
    units: dict[tuple[str, str], tuple[str, float, Block]] = {}
    for b in safe:
        m = re.search(r'([\wа-яА-Я -]{3,35})\s*[:=]\s*(\d+(?:[.,]\d+)?)\s*(мс|секунд\w*|с\b|минут\w*|мб|кб|байт\w*)', b.text, re.I)
        if m:
            key, unit = (b.source, m[1].strip().lower()), m[3].lower()
            value=float(m[2].replace(',','.'))
            def factor(u):
                if u=='мс': return .001
                if u.startswith('минут'): return 60
                if u.startswith('мб'): return 1024*1024
                if u.startswith('кб'): return 1024
                return 1
            if key in units and units[key][0] != unit and abs(units[key][1]*factor(units[key][0])-value*factor(unit)) > .000001:
                add('inconsistency', 'Правило: единицы одной величины различаются', 'У одной именованной величины разные единицы. Проверьте пересчёт; значения после пересчёта не совпадают.', [units[key][2], b])
            units[key] = unit, value, b
    return findings
