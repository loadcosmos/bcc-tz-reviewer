"""Последний сохранённый отчёт связывает Q-ID с текстом при повторе --answers."""
from __future__ import annotations
import hashlib
import json
import os
import tempfile
from pathlib import Path
from tz_review.models import ReviewResult


def state_path(sha: str,blocks) -> Path:
    context = [b.model_dump() for b in blocks if b.source != 'document']
    digest = hashlib.sha256(json.dumps(context,ensure_ascii=False,sort_keys=True).encode()).hexdigest()[:16]
    return Path(os.getenv('TZ_REVIEW_STATE_DIR','.tz-review')) / f'{sha}-{digest}.json'


def read_prior(sha,blocks) -> ReviewResult | None:
    path = state_path(sha,blocks)
    if not path.exists():
        return None
    result = ReviewResult.model_validate_json(path.read_text(encoding='utf-8'))
    if result.passport.sha256 != sha:
        raise ValueError('Хеш предыдущего отчёта не совпадает.')
    return result


def remember(result: ReviewResult) -> None:
    if not result.passport.sha256 or result.passport.status != 'complete':
        return
    path = state_path(result.passport.sha256,result.blocks)
    path.parent.mkdir(parents=True,exist_ok=True)
    temporary = None
    try:
        with tempfile.NamedTemporaryFile(mode='w',encoding='utf-8',dir=path.parent,prefix='.write-',delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(result.model_dump_json())
        temporary.replace(path)
    finally:
        if temporary and temporary.exists():
            temporary.unlink()
