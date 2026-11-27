from __future__ import annotations

import hashlib
import os
import re
import subprocess
import time
import logging
from datetime import datetime
from pathlib import Path
from uuid import uuid4
from zoneinfo import ZoneInfo

from dotenv import load_dotenv

from tz_review.linting import is_injection, lint
from tz_review.models import Block, ChecklistRow, Passport, Requirement, ReviewResult, Verdict
from tz_review.parsing import ParseError, checklist_items, parse_document
from tz_review.reporting import render_markdown


def _now() -> str:
    return datetime.now(ZoneInfo('Asia/Almaty')).isoformat(timespec='seconds')


def _version() -> str:
    try:
        return subprocess.check_output(['git','describe','--always','--dirty'], cwd=Path(__file__).parent, stderr=subprocess.DEVNULL, text=True, timeout=3).strip()
    except (OSError, subprocess.SubprocessError):
        from tz_review import __version__
        return __version__


def provisional_requirements(blocks: list[Block]) -> list[Requirement]:
    result = []
    for b in blocks:
        if b.source != 'document' or b.kind in {'heading', 'code'} or is_injection(b) or 'ревью требований' in b.section.lower():
            continue
        m = re.search(r'(?<!\w)([А-ЯA-Z]{1,6}[-‑]\d+)\b', b.text)
        result.append(Requirement(id=f'R-{len(result)+1:02d}', doc_id=m[1] if m else None, summary=b.text[:240], block_ids=[b.id]))
    return result


def review(path: str, *, context_dir: str | None = None, answers: dict[str,str] | None = None, baseline: bool = False) -> ReviewResult:
    load_dotenv(Path.cwd() / '.env', override=False)
    started, clock = _now(), time.monotonic()
    passport = Passport(document=str(path), sha256='', started_at=started, finished_at=started,
        model_requested=os.getenv('OPENAI_MODEL','') if os.getenv('LLM_PROVIDER') == 'openai_compat' else (os.getenv('GEMINI_MODEL') or 'auto: gemini-4-hydrogen → gemini-3.8-flash → gemini-3.5-flash-lite'),
        agent_version=_version(), status='failed')
    blocks: list[Block] = []
    findings, questions, requirements, checklist = [], [], [], []
    try:
        logging.getLogger('tz_review.api').info('Разбор документа %s.',Path(path).name)
        passport.sha256 = hashlib.sha256(Path(path).read_bytes()).hexdigest()
        blocks = parse_document(path, notes=passport.notes)
        logging.getLogger('tz_review.api').info('Разбор завершён: %s блоков.',len(blocks))
        if context_dir:
            context = Path(context_dir)
            if not context.is_dir():
                raise ParseError('Папка контекста не найдена.')
            for file in sorted(context.rglob('*')):
                if file.is_file() and not file.is_symlink() and file.suffix.lower() in {'.md','.markdown','.pdf','.docx','.txt','.yaml','.yml'}:
                    blocks += parse_document(file, source=file.relative_to(context).as_posix(), start=len(blocks)+1, notes=passport.notes)
        findings = lint(blocks) if not baseline else [f for f in lint(blocks) if f.kind == 'injection']
        requirements = provisional_requirements(blocks)
        checklist = [ChecklistRow(item=item,status='unknown',note='Семантическая проверка не выполнена.') for item in checklist_items(blocks)]
        passport.status = 'partial'
        passport.notes.append('Нарезка без LLM предварительная: один содержательный блок — кандидат в требование.')
        if os.getenv('TZ_REVIEW_OFFLINE') == '1':
            passport.notes.append('Режим без LLM: только разбор и правила. Семантика и критик не запускались.')
        else:
            from tz_review.pipeline import analyze
            from tz_review.state import read_prior
            prior = None
            if answers:
                try:
                    prior = read_prior(passport.sha256,blocks)
                except (OSError,ValueError):
                    passport.notes.append('Предыдущий сохранённый отчёт повреждён; используйте тексты вопросов вместо Q-ID.')
                    if any(re.fullmatch(r'Q-\d+',key) for key in answers):
                        raise ParseError('Нельзя связать Q-ID с вопросами из предыдущего отчёта.')
            requirements, findings, questions, checklist = analyze(blocks, findings, passport, answers or {}, baseline, prior)
    except (ParseError, OSError) as exc:
        passport.status = 'failed'
        passport.notes.append(str(exc) if isinstance(exc, ParseError) else 'Не удалось прочитать входной файл.')
    from tz_review.validation import make_verdict
    verdict_status='partial' if any(n.startswith('Невыполнены проходы:') for n in passport.notes) else passport.status
    verdict = make_verdict(verdict_status, findings, questions)
    passport.finished_at, passport.duration_s = _now(), round(time.monotonic()-clock,3)
    result = ReviewResult(review_id='rev-'+uuid4().hex[:12], passport=passport, blocks=blocks, requirements=requirements,
        findings=findings, questions=questions, checklist=checklist, verdict=verdict)
    from tz_review.state import remember
    try:
        remember(result)
    except OSError:
        passport.notes.append('Не удалось сохранить локальную связку ID вопросов; для --answers используйте текст вопроса.')
    return result



def save(result: ReviewResult, out_md: str) -> None:
    """Пишет отчёт .md и рядом .json (ReviewResult целиком)."""
    target = Path(out_md)
    if target.suffix.lower() not in {'.md','.markdown'}:
        raise ValueError('Путь отчёта должен оканчиваться на .md или .markdown.')
    if Path(result.passport.document).resolve() in {target.resolve(),target.with_suffix('.json').resolve()}:
        raise ValueError('Отчёт не может перезаписывать исходный документ.')
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(render_markdown(result), encoding='utf-8')
    target.with_suffix('.json').write_text(result.model_dump_json(indent=2), encoding='utf-8')

    from tz_review.state import remember
    remember(result)
