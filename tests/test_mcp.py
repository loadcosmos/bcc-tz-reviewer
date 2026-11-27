from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock

import pytest

from tests.fixtures import fake_result
from tz_review import api, mcp_server
from tz_review.mcp_server import (
    AnswerQuestionsSummary,
    FindingSummary,
    ReviewSummary,
    answer_questions,
    build_review_summary,
    get_block,
    get_findings,
    get_questions,
    get_report,
    load_run,
    review_tz,
    save_run,
    validate_input_path,
)
from tz_review.models import Block, Finding, Question, ReviewResult


@pytest.fixture
def sample_doc(tmp_path: Path) -> Path:
    doc = tmp_path / "sample_tz.md"
    doc.write_text("# Техническое задание\n\nТестовый текст ТЗ.", encoding="utf-8")
    return doc


@pytest.fixture
def mock_storage(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    storage = tmp_path / ".tz-review" / "runs"
    storage.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(mcp_server, "STORAGE_DIR", storage)
    return storage


def test_validate_input_path(sample_doc: Path, tmp_path: Path):
    # Корректный файл .md
    validated = validate_input_path(str(sample_doc))
    assert validated == sample_doc.resolve()

    # Несуществующий файл
    with pytest.raises(FileNotFoundError):
        validate_input_path(str(tmp_path / "non_existent.md"))

    # Недопустимое расширение
    bad_file = tmp_path / "script.py"
    bad_file.write_text("print('test')", encoding="utf-8")
    with pytest.raises(ValueError, match="Недопустимое расширение файла"):
        validate_input_path(str(bad_file))


def test_storage_save_and_load(mock_storage: Path):
    result = fake_result()
    file_path = save_run(result)
    assert file_path.exists()
    assert file_path.parent == mock_storage

    loaded = load_run(result.review_id)
    assert loaded.review_id == result.review_id
    assert len(loaded.findings) == len(result.findings)


def test_storage_path_traversal(mock_storage: Path):
    with pytest.raises(ValueError):
        mcp_server.get_storage_path("../../etc/passwd")


@pytest.mark.anyio
async def test_review_tz_tool(sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    sample_result = fake_result()
    sample_result.passport.document = str(sample_doc)
    monkeypatch.setattr(api, "review", lambda path, **kwargs: sample_result)

    summary = await review_tz(str(sample_doc), ask=False)

    assert isinstance(summary, ReviewSummary)
    assert summary.review_id == sample_result.review_id
    assert summary.status == "complete"
    assert summary.counts_by_severity["high"] >= 1
    assert len(summary.top_findings) <= 5
    assert len(summary.blocking_questions) == 1
    assert summary.blocking_questions[0].id == "Q-01"

    # Проверяем, что файл прогона сохранился
    saved = load_run(summary.review_id)
    assert saved.review_id == sample_result.review_id


def test_get_findings_and_filters(mock_storage: Path):
    res = fake_result()
    save_run(res)

    all_findings = get_findings(res.review_id)
    assert len(all_findings) == 2

    high_findings = get_findings(res.review_id, severity="high")
    assert len(high_findings) == 1
    assert high_findings[0].severity == "high"

    med_findings = get_findings(res.review_id, severity="medium")
    assert len(med_findings) == 1
    assert med_findings[0].severity == "medium"

    defect_findings = get_findings(res.review_id, category="defect")
    assert len(defect_findings) == 2

    question_findings = get_findings(res.review_id, category="question")
    assert len(question_findings) == 0


def test_get_questions(mock_storage: Path):
    res = fake_result()
    save_run(res)

    questions = get_questions(res.review_id)
    assert len(questions) == 2
    assert questions[0].id == "Q-01"
    assert questions[0].blocking is True
    assert questions[1].id == "Q-02"
    assert questions[1].blocking is False


def test_get_block(mock_storage: Path):
    res = fake_result()
    save_run(res)

    block = get_block(res.review_id, "B002")
    assert isinstance(block, Block)
    assert block.id == "B002"
    assert "мгновенно" in block.text

    with pytest.raises(KeyError, match="не найден"):
        get_block(res.review_id, "B999")


def test_answer_questions(sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    res1 = fake_result()
    res1.passport.document = str(sample_doc)
    save_run(res1)

    # Моделируем обновленный результат после ответа
    res2 = fake_result()
    res2.review_id = "rev-20261127-002"
    res2.passport.document = str(sample_doc)
    res2.questions[0].answer = "До 500 мс"
    res2.findings = [res2.findings[1]]  # F-01 устранено
    res2.verdict.development = "yes"

    monkeypatch.setattr(api, "review", lambda path, **kwargs: res2)

    ans_summary = answer_questions(res1.review_id, {"Q-01": "До 500 мс"})
    assert isinstance(ans_summary, AnswerQuestionsSummary)
    assert ans_summary.review_id == "rev-20261127-002"
    assert ans_summary.previous_review_id == res1.review_id
    assert "Q-01" in ans_summary.what_changed.resolved_questions
    assert "F-01" in ans_summary.what_changed.resolved_findings
    assert ans_summary.what_changed.new_verdict.development == "yes"


def test_get_report(mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    res = fake_result()
    save_run(res)

    # Проверка вызова api.render_markdown при наличии
    monkeypatch.setattr(api, "render_markdown", lambda r: "# Кастомный отчет\nВсе отлично")
    report = get_report(res.review_id)
    assert "# Кастомный отчет" in report

    # Проверка резервного генератора при NotImplementedError
    def raise_not_implemented(_):
        raise NotImplementedError("в разработке")

    monkeypatch.setattr(api, "render_markdown", raise_not_implemented)
    fallback_report = get_report(res.review_id)
    assert f"# Отчет проверки ТЗ: {res.passport.document}" in fallback_report
    assert "Паспорт прогона" in fallback_report
    assert "F-01" in fallback_report


@pytest.mark.anyio
async def test_review_tz_elicitation(sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    res1 = fake_result()
    res1.passport.document = str(sample_doc)

    res2 = fake_result()
    res2.review_id = "rev-20261127-elicit-v2"
    res2.passport.document = str(sample_doc)
    res2.questions[0].answer = "До 500 мс"

    def mock_review(path, **kwargs):
        if "answers" in kwargs and kwargs["answers"]:
            return res2
        return res1

    monkeypatch.setattr(api, "review", mock_review)

    # Мок контекста с поддержкой elicitation
    ctx = MagicMock()
    ctx.client_capabilities.elicitation = {}
    elicit_res = MagicMock()
    elicit_res.action = "accept"
    elicit_res.data = MagicMock(answer="1")  # выберет вариант 1: "До 500 мс"
    ctx.elicit = AsyncMock(return_value=elicit_res)

    summary = await review_tz(str(sample_doc), ask=True, ctx=ctx)
    assert summary.review_id == "rev-20261127-elicit-v2"
    assert ctx.elicit.await_count == 1


def test_prompt_registered():
    prompt_fn = mcp_server.review_tz_prompt
    text = prompt_fn()
    assert "Инструкция по проведению проверки" in text
    assert "review_tz" in text
    assert "answer_questions" in text
