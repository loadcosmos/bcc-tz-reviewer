from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sys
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
    res1.passport.sha256 = hashlib.sha256(sample_doc.read_bytes()).hexdigest()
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


def test_answer_questions_preserves_context_dir_and_merges_answers(
    sample_doc: Path, tmp_path: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch
):
    ctx_dir = tmp_path / "extra_context"
    ctx_dir.mkdir()

    res1 = fake_result()
    res1.passport.document = str(sample_doc)
    res1.passport.sha256 = hashlib.sha256(sample_doc.read_bytes()).hexdigest()
    # Сохраняем исходный прогон с context_dir и первоначальными ответами
    save_run(res1, context_dir=str(ctx_dir.resolve()), answers={"Q-00": "старый", "Q-01": "исходный"})

    called_kwargs: dict[str, Any] = {}

    def mock_review(path: str, **kwargs: Any) -> ReviewResult:
        called_kwargs.update(kwargs)
        res_new = fake_result()
        res_new.review_id = "rev-answered-merge"
        res_new.passport.document = path
        return res_new

    monkeypatch.setattr(api, "review", mock_review)

    ans_summary = answer_questions(res1.review_id, {"Q-01": "новый", "Q-02": "дополнительный"})
    assert ans_summary.review_id == "rev-answered-merge"
    assert called_kwargs.get("context_dir") == str(ctx_dir.resolve())
    assert called_kwargs.get("answers") == {
        "Q-00": "старый",
        "Q-01": "новый",
        "Q-02": "дополнительный",
    }


def test_answer_questions_missing_file_raises_error(
    tmp_path: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch
):
    non_existent = tmp_path / "deleted.md"
    res1 = fake_result()
    res1.passport.document = str(non_existent)
    save_run(res1)

    with pytest.raises(FileNotFoundError, match="Файл ТЗ не найден"):
        answer_questions(res1.review_id, {"Q-01": "ответ"})


def test_answer_questions_changed_sha256_adds_note(
    sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch
):
    res1 = fake_result()
    res1.passport.document = str(sample_doc)
    res1.passport.sha256 = "0000000000000000000000000000000000000000000000000000000000000000"
    save_run(res1)

    def mock_review(path: str, **kwargs: Any) -> ReviewResult:
        r = fake_result()
        r.review_id = "rev-changed-doc"
        r.passport.document = path
        return r

    monkeypatch.setattr(api, "review", mock_review)

    ans_summary = answer_questions(res1.review_id, {"Q-01": "ответ"})
    assert ans_summary.review_id == "rev-changed-doc"
    assert "документ изменился после первого прогона" in ans_summary.what_changed.changes_summary
    loaded = load_run("rev-changed-doc")
    assert "документ изменился после первого прогона" in loaded.passport.notes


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


@pytest.mark.anyio
async def test_review_tz_async_wait_false(sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    sample_res = fake_result()
    sample_res.passport.document = str(sample_doc)

    def slow_review(path, **kwargs):
        import time
        time.sleep(0.2)
        return sample_res

    monkeypatch.setattr(api, "review", slow_review)

    # 1. Запуск с wait=False немедленно возвращает status='running'
    summary = await review_tz(str(sample_doc), wait=False)
    assert summary.status == "running"
    run_id = summary.review_id

    # 2. Пока проверка идет, инструменты отдают {'status': 'running'}
    assert get_findings(run_id) == {"status": "running"}
    assert get_questions(run_id) == {"status": "running"}
    assert get_report(run_id) == {"status": "running"}
    assert get_block(run_id, "B001") == {"status": "running"}

    # 3. Ждем завершения фоновой задачи
    import time
    for _ in range(20):
        time.sleep(0.05)
        status, _ = mcp_server.get_run_status(run_id)
        if status != "running":
            break

    # 4. Проверка завершена, отдаются готовые результаты
    findings = get_findings(run_id)
    assert isinstance(findings, list) and len(findings) == 2
    questions = get_questions(run_id)
    assert isinstance(questions, list) and len(questions) == 2
    report = get_report(run_id)
    assert isinstance(report, str) and "Паспорт прогона" in report


@pytest.mark.anyio
async def test_review_tz_progress_reporter(sample_doc: Path, mock_storage: Path, monkeypatch: pytest.MonkeyPatch):
    sample_res = fake_result()
    sample_res.passport.document = str(sample_doc)
    monkeypatch.setattr(api, "review", lambda p, **kwargs: sample_res)

    ctx = MagicMock()
    ctx.report_progress = AsyncMock()

    summary = await review_tz(str(sample_doc), wait=True, ctx=ctx)
    assert summary.status == "complete"


def test_http_auth_and_routes(sample_doc: Path):
    from starlette.testclient import TestClient

    valid_token = "s" * 32
    app = mcp_server.create_http_app(token=valid_token, host="127.0.0.1")

    with TestClient(app, base_url="http://127.0.0.1:8765") as client:
        # Без авторизации -> 401
        r_no_auth = client.post("/mcp", json={})
        assert r_no_auth.status_code == 401

        # С неверным ключом -> 401
        r_bad_auth = client.post(
            "/mcp",
            json={},
            headers={"Authorization": "Bearer wrong_token_value_with_min_length_32_characters"},
        )
        assert r_bad_auth.status_code == 401

        # С верным ключом -> 200 (JSON-RPC initialize)
        init_payload = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "test-client", "version": "1.0"},
            },
        }
        r_ok = client.post(
            "/mcp",
            json=init_payload,
            headers={"Authorization": f"Bearer {valid_token}"},
        )
        assert r_ok.status_code == 200


def test_http_docs_dir_jail(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    allowed_dir = tmp_path / "allowed_docs"
    allowed_dir.mkdir(parents=True)
    outside_dir = tmp_path / "secret_docs"
    outside_dir.mkdir(parents=True)

    good_file = allowed_dir / "tz.md"
    good_file.write_text("# ТЗ", encoding="utf-8")
    bad_file = outside_dir / "secret.md"
    bad_file.write_text("# Секрет", encoding="utf-8")

    monkeypatch.setenv("TZ_REVIEW_DOCS_DIR", str(allowed_dir))

    # Файл внутри разрешенного каталога -> проходит валидацию
    assert validate_input_path(str(good_file)) == good_file.resolve()

    # Файл вне разрешенного каталога -> PermissionError без раскрытия путей
    with pytest.raises(PermissionError, match="Доступ запрещен: путь находится вне разрешенного каталога документов"):
        validate_input_path(str(bad_file))


def test_http_cli_startup_validation(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture):
    # Тест запуска без токена
    monkeypatch.delenv("TZ_REVIEW_MCP_TOKEN", raising=False)
    monkeypatch.setattr(sys, "argv", ["tz-review-mcp", "--http"])

    with pytest.raises(SystemExit) as exc_info:
        mcp_server.main()
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "требуется переменная окружения TZ_REVIEW_MCP_TOKEN" in captured.err

    # Тест запуска с коротким токеном (< 32 символов)
    monkeypatch.setenv("TZ_REVIEW_MCP_TOKEN", "short_token")
    with pytest.raises(SystemExit) as exc_info:
        mcp_server.main()
    assert exc_info.value.code == 1
    captured = capsys.readouterr()
    assert "длиной не менее 32 символов" in captured.err

