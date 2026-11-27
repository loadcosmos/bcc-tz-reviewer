from __future__ import annotations

from tz_review.models import ReviewResult


def review(
    path: str,
    *,
    context_dir: str | None = None,
    answers: dict[str, str] | None = None,
    baseline: bool = False,
) -> ReviewResult:
    raise NotImplementedError("ядро в разработке")


def render_markdown(result: ReviewResult) -> str:
    raise NotImplementedError("ядро в разработке")


def save(result: ReviewResult, out_md: str) -> None:
    """Пишет отчёт .md и рядом .json (ReviewResult целиком)."""
    raise NotImplementedError("ядро в разработке")
