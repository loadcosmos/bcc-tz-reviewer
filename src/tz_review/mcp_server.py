"""MCP-сервер для статической проверки ТЗ (FastMCP / MCPServer).

Предоставляет инструменты анализа, фильтрации замечаний, ответов на вопросы
и получения Markdown-отчетов для агентов (Claude Code, Codex, Cursor и др.).
Поддерживает stdio и Streamable HTTP с Bearer-авторизацией.
"""
from __future__ import annotations

import argparse
import asyncio
import hashlib
import hmac
import json
import logging
import os
from pathlib import Path
import re
import sys
import threading
import time
from typing import Any, Literal
import uuid

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field
from starlette.middleware.base import BaseHTTPMiddleware
from starlette.responses import PlainTextResponse

from tz_review import api
from tz_review.models import (
    Block,
    Category,
    Finding,
    Question,
    ReviewResult,
    Severity,
    Verdict,
)

logger = logging.getLogger("tz_review.mcp_server")

# Разрешенные расширения для проверки ТЗ
ALLOWED_EXTENSIONS = {".md", ".pdf", ".docx"}

# Директория для хранения результатов прогонов
STORAGE_DIR = Path(".tz-review/runs")

server = MCPServer(
    name="tz-review",
    version="0.1.0",
    instructions="Сервер статической проверки требований и технических заданий (BCC-HUB x MNU)",
)


class FindingSummary(BaseModel):
    """Краткая информация о замечании."""
    id: str
    title: str
    severity: Severity
    category: Category


class ReviewSummary(BaseModel):
    """Краткая сводка результатов проверки ТЗ."""
    review_id: str
    status: Literal["complete", "partial", "failed", "running"]
    verdict: Verdict | None = None
    counts_by_category: dict[str, int] = Field(default_factory=dict)
    counts_by_severity: dict[str, int] = Field(default_factory=dict)
    top_findings: list[FindingSummary] = Field(
        default_factory=list,
        description="До 5 главных замечаний (наивысшая тяжесть)",
    )
    blocking_questions: list[Question] = Field(
        default_factory=list,
        description="Блокирующие вопросы автору документа",
    )
    summary_message: str = ""


class WhatChanged(BaseModel):
    """Детализация изменений между версиями проверки."""
    previous_verdict: Verdict
    new_verdict: Verdict
    resolved_questions: list[str] = Field(default_factory=list)
    resolved_findings: list[str] = Field(default_factory=list)
    new_findings: list[str] = Field(default_factory=list)
    changes_summary: str


class AnswerQuestionsSummary(BaseModel):
    """Результат повторного анализа после ответов на вопросы."""
    review_id: str
    previous_review_id: str
    summary: ReviewSummary
    what_changed: WhatChanged


class QuestionAnswerInput(BaseModel):
    """Модель ответа на вопрос при уточнении через elicitation."""
    answer: str = Field(description="Выбранный вариант или пользовательский ответ")


def get_allowed_docs_dir() -> Path | None:
    """Возвращает каталог разрешенных документов для сетевого HTTP-режима."""
    val = os.environ.get("TZ_REVIEW_DOCS_DIR")
    if val:
        return Path(val).expanduser().resolve()
    return None


def validate_input_path(path_str: str) -> Path:
    """Проверяет безопасность и расширение входного файла."""
    path = Path(path_str).expanduser().resolve()
    if path.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Недопустимое расширение файла '{path.name}'. "
            f"Разрешены только: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )

    # Ограничение по каталогу для сетевого HTTP-режима
    docs_dir = get_allowed_docs_dir()
    if docs_dir:
        try:
            path.relative_to(docs_dir)
        except ValueError:
            raise PermissionError("Доступ запрещен: путь находится вне разрешенного каталога документов")

    if not path.is_file():
        raise FileNotFoundError(f"Файл ТЗ не найден: {path}")
    return path


def validate_context_dir(dir_str: str | None) -> Path | None:
    """Проверяет существование директории дополнительного контекста."""
    if not dir_str:
        return None
    path = Path(dir_str).expanduser().resolve()
    if not path.is_dir():
        raise NotADirectoryError(f"Каталог контекста не найден: {path}")
    return path


def get_storage_path(review_id: str) -> Path:
    """Возвращает безопасный путь к файлу результатов прогона."""
    if not review_id or "/" in review_id or "\\" in review_id or ".." in review_id:
        raise ValueError("Некорректный идентификатор review_id")
    clean_id = re.sub(r"[^a-zA-Z0-9_\-]", "_", review_id)
    if not clean_id or clean_id.startswith("."):
        raise ValueError("Некорректный идентификатор review_id")
    target = (STORAGE_DIR / f"{clean_id}.json").resolve()
    base = STORAGE_DIR.resolve()
    try:
        target.relative_to(base)
    except ValueError:
        raise ValueError("Попытка выхода за пределы хранилища .tz-review/runs/")
    return target


def save_run(
    result: ReviewResult,
    context_dir: str | None = None,
    answers: dict[str, str] | None = None,
) -> Path:
    """Сохраняет ReviewResult в .tz-review/runs/<review_id>.json."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    target = get_storage_path(result.review_id)
    data = result.model_dump(mode="json")
    if context_dir is not None:
        data["context_dir"] = context_dir
    if answers is not None:
        data["answers"] = answers
    target.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
    return target


def load_run_raw(review_id: str) -> dict[str, Any]:
    """Возвращает сырой JSON-словарь прогона из .tz-review/runs/<review_id>.json."""
    target = get_storage_path(review_id)
    if not target.is_file():
        raise FileNotFoundError(
            f"Результаты прогона review_id='{review_id}' не найдены в {STORAGE_DIR}"
        )
    return json.loads(target.read_text(encoding="utf-8"))


def get_run_status(review_id: str) -> tuple[str, dict[str, Any] | ReviewResult]:
    """Проверяет состояние прогона: running либо готовый ReviewResult."""
    target = get_storage_path(review_id)
    if not target.is_file():
        raise FileNotFoundError(
            f"Результаты прогона review_id='{review_id}' не найдены в {STORAGE_DIR}"
        )
    data = json.loads(target.read_text(encoding="utf-8"))
    if data.get("status") == "running":
        return "running", data
    return data.get("status", "complete"), ReviewResult.model_validate(data)


def load_run(review_id: str) -> ReviewResult:
    """Загружает готовый ReviewResult из .tz-review/runs/<review_id>.json."""
    status, run_data = get_run_status(review_id)
    if status == "running":
        raise RuntimeError(f"Проверка review_id='{review_id}' еще выполняется (status: running)")
    raw = load_run_raw(review_id)
    setattr(run_data, "_context_dir", raw.get("context_dir"))
    setattr(run_data, "_answers", raw.get("answers", {}))
    return run_data  # type: ignore[return-value]


def build_review_summary(result: ReviewResult) -> ReviewSummary:
    """Формирует компактную структурированную сводку по ReviewResult."""
    counts_by_cat: dict[str, int] = {
        "defect": 0,
        "question": 0,
        "improvement": 0,
        "missing_context": 0,
    }
    counts_by_sev: dict[str, int] = {
        "high": 0,
        "medium": 0,
        "low": 0,
    }

    for f in result.findings:
        if f.status != "rejected":
            counts_by_cat[f.category] = counts_by_cat.get(f.category, 0) + 1
            counts_by_sev[f.severity] = counts_by_sev.get(f.severity, 0) + 1

    # Сортировка замечаний: сначала high, затем medium, затем low
    sev_order = {"high": 0, "medium": 1, "low": 2}
    sorted_findings = sorted(
        [f for f in result.findings if f.status != "rejected"],
        key=lambda f: sev_order.get(f.severity, 3),
    )

    top_findings = [
        FindingSummary(
            id=f.id,
            title=f.title,
            severity=f.severity,
            category=f.category,
        )
        for f in sorted_findings[:5]
    ]

    blocking_questions = [q for q in result.questions if q.blocking]

    summary_msg = (
        f"Проверка завершена. Статус: {result.passport.status}. "
        f"Вердикт разработки: {result.verdict.development}, тестирования: {result.verdict.testing}. "
        f"Всего замечаний: {len(sorted_findings)}, блокирующих вопросов: {len(blocking_questions)}."
    )

    return ReviewSummary(
        review_id=result.review_id,
        status=result.passport.status,
        verdict=result.verdict,
        counts_by_category=counts_by_cat,
        counts_by_severity=counts_by_sev,
        top_findings=top_findings,
        blocking_questions=blocking_questions,
        summary_message=summary_msg,
    )


@server.tool(
    name="review_tz",
    description=(
        "Запустить статическую проверку технического задания (.md, .pdf, .docx). "
        "При wait=False сразу возвращает статус running, выполняя анализ в фоне. "
        "При wait=True транслирует прогресс проверки каждые 10 секунд."
    ),
)
async def review_tz(
    path: str,
    context_dir: str | None = None,
    ask: bool = False,
    wait: bool = True,
    ctx: Context | None = None,
) -> ReviewSummary:
    valid_path = validate_input_path(path)
    valid_context_dir = validate_context_dir(context_dir)

    if not wait:
        # Асинхронный фоновый запуск
        review_id = f"rev-{int(time.time())}-{uuid.uuid4().hex[:6]}"
        STORAGE_DIR.mkdir(parents=True, exist_ok=True)
        running_marker = {
            "review_id": review_id,
            "status": "running",
            "document": str(valid_path),
        }
        get_storage_path(review_id).write_text(
            json.dumps(running_marker, ensure_ascii=False), encoding="utf-8"
        )

        def bg_task():
            try:
                res = api.review(
                    str(valid_path),
                    context_dir=str(valid_context_dir.resolve()) if valid_context_dir else None,
                )
                res.review_id = review_id
                res.passport.document = str(valid_path.resolve())
                if not res.passport.sha256 and valid_path.is_file():
                    res.passport.sha256 = hashlib.sha256(valid_path.read_bytes()).hexdigest()
                save_run(
                    res,
                    context_dir=str(valid_context_dir.resolve()) if valid_context_dir else None,
                    answers=None,
                )
            except Exception as e:
                failed_marker = {
                    "review_id": review_id,
                    "status": "failed",
                    "error": str(e),
                }
                get_storage_path(review_id).write_text(
                    json.dumps(failed_marker, ensure_ascii=False), encoding="utf-8"
                )

        threading.Thread(target=bg_task, daemon=True).start()

        return ReviewSummary(
            review_id=review_id,
            status="running",
            summary_message="Проверка ТЗ запущена в фоновом режиме",
        )

    # Синхронный режим с периодической отправкой прогресса каждые 10 секунд
    stop_event = asyncio.Event()

    async def progress_ticker():
        elapsed = 0
        while not stop_event.is_set():
            try:
                await asyncio.wait_for(stop_event.wait(), timeout=10.0)
                break
            except asyncio.TimeoutError:
                elapsed += 10
                if ctx and hasattr(ctx, "report_progress"):
                    try:
                        await ctx.report_progress(
                            progress=float(elapsed),
                            message=f"Идет проверка ТЗ... ({elapsed} сек)",
                        )
                    except Exception:
                        pass

    ticker_task = asyncio.create_task(progress_ticker())

    try:
        result = await asyncio.to_thread(
            api.review,
            str(valid_path),
            context_dir=str(valid_context_dir) if valid_context_dir else None,
        )
    finally:
        stop_event.set()
        ticker_task.cancel()
        try:
            await ticker_task
        except asyncio.CancelledError:
            pass

    result.passport.document = str(valid_path.resolve())
    if not result.passport.sha256 and valid_path.is_file():
        result.passport.sha256 = hashlib.sha256(valid_path.read_bytes()).hexdigest()
    save_run(
        result,
        context_dir=str(valid_context_dir.resolve()) if valid_context_dir else None,
        answers=None,
    )

    # Проверка поддержки elicitation клиентом
    can_elicit = False
    if ctx and hasattr(ctx, "client_capabilities") and ctx.client_capabilities:
        if getattr(ctx.client_capabilities, "elicitation", None) is not None:
            can_elicit = True

    if ask and can_elicit and ctx:
        blocking = [q for q in result.questions if q.blocking and not q.answer]
        answers: dict[str, str] = {}
        for q in blocking:
            options_text = "\n".join(
                f"  {idx + 1}. {opt}" for idx, opt in enumerate(q.options)
            )
            msg = (
                f"Блокирующий вопрос к ТЗ ({q.id}):\n{q.text}\n\n"
                f"Влияние: {q.impact}\n\n"
                f"Варианты:\n{options_text}\n\n"
                "Введите номер варианта, текст ответа или собственное уточнение:"
            )
            try:
                elicit_res = await ctx.elicit(message=msg, schema=QuestionAnswerInput)
                if getattr(elicit_res, "action", "") == "accept" and elicit_res.data:
                    raw_ans = elicit_res.data.answer.strip()
                    if raw_ans.isdigit():
                        idx = int(raw_ans) - 1
                        if 0 <= idx < len(q.options):
                            raw_ans = q.options[idx]
                    answers[q.id] = raw_ans
            except Exception:
                break

        if answers:
            result = api.review(
                str(valid_path),
                context_dir=str(valid_context_dir.resolve()) if valid_context_dir else None,
                answers=answers,
            )
            result.passport.document = str(valid_path.resolve())
            if not result.passport.sha256 and valid_path.is_file():
                result.passport.sha256 = hashlib.sha256(valid_path.read_bytes()).hexdigest()
            save_run(
                result,
                context_dir=str(valid_context_dir.resolve()) if valid_context_dir else None,
                answers=answers,
            )

    return build_review_summary(result)


@server.tool(
    name="get_findings",
    description=(
        "Получить подробный список замечаний по review_id с возможностью фильтрации "
        "по уровню критичности (severity: high, medium, low) и категории (category: defect, question, improvement, missing_context). "
        "Если анализ еще выполняется, возвращает {'status': 'running'}."
    ),
)
def get_findings(
    review_id: str,
    severity: Severity | None = None,
    category: Category | None = None,
) -> list[Finding] | dict[str, str]:
    status, run_data = get_run_status(review_id)
    if status == "running":
        return {"status": "running"}

    result: ReviewResult = run_data  # type: ignore[assignment]
    findings = result.findings

    if severity:
        findings = [f for f in findings if f.severity.lower() == severity.lower()]
    if category:
        findings = [f for f in findings if f.category.lower() == category.lower()]

    return findings


@server.tool(
    name="get_questions",
    description=(
        "Получить список уточняющих вопросов к автору ТЗ по review_id. "
        "Если анализ еще выполняется, возвращает {'status': 'running'}."
    ),
)
def get_questions(review_id: str) -> list[Question] | dict[str, str]:
    status, run_data = get_run_status(review_id)
    if status == "running":
        return {"status": "running"}

    result: ReviewResult = run_data  # type: ignore[assignment]
    return result.questions


@server.tool(
    name="answer_questions",
    description=(
        "Передать ответы на уточняющие вопросы и перезапустить проверку ТЗ. "
        "Возвращает сводку v2 и список произошедших изменений (какие вопросы сняты, что изменилось в вердикте)."
    ),
)
def answer_questions(review_id: str, answers: dict[str, str]) -> AnswerQuestionsSummary:
    prev_result = load_run(review_id)
    raw_meta = load_run_raw(review_id)

    # Путь к исходному документу и валидация существования (поиск в текущей папке убран)
    doc_path = raw_meta.get("document") or prev_result.passport.document
    valid_path = validate_input_path(doc_path)

    # Проверка изменения sha256 документа
    current_sha256 = hashlib.sha256(valid_path.read_bytes()).hexdigest()
    prev_sha256 = prev_result.passport.sha256 or raw_meta.get("sha256")
    doc_changed = bool(prev_sha256 and current_sha256 != prev_sha256)

    # Восстановление прежнего context_dir
    prev_context_dir = raw_meta.get("context_dir") or getattr(prev_result, "_context_dir", None)
    if prev_context_dir:
        valid_context_dir = validate_context_dir(prev_context_dir)
        ctx_dir_str = str(valid_context_dir.resolve()) if valid_context_dir else None
    else:
        ctx_dir_str = None

    # Объединение прежних ответов с новыми (новые берутся при совпадении)
    stored_answers = dict(raw_meta.get("answers") or getattr(prev_result, "_answers", {}))
    for q in prev_result.questions:
        if q.answer and q.id not in stored_answers:
            stored_answers[q.id] = q.answer
    all_answers = {**stored_answers, **answers}

    # Повторный вызов проверки с сохранением context_dir и всех ответов
    new_result = api.review(str(valid_path), context_dir=ctx_dir_str, answers=all_answers)

    # Актуализация паспорта
    new_result.passport.document = str(valid_path.resolve())
    new_result.passport.sha256 = current_sha256

    if doc_changed:
        change_note = "документ изменился после первого прогона"
        if change_note not in new_result.passport.notes:
            new_result.passport.notes.append(change_note)

    save_run(new_result, context_dir=ctx_dir_str, answers=all_answers)

    # Анализ изменений
    prev_q_ids = {q.id for q in prev_result.questions if not q.answer}
    new_q_ids = {q.id for q in new_result.questions if not q.answer}
    resolved_questions = sorted(list(prev_q_ids - new_q_ids | set(answers.keys())))

    prev_findings_ids = {f.id for f in prev_result.findings if f.status == "confirmed"}
    new_findings_ids = {f.id for f in new_result.findings if f.status == "confirmed"}
    resolved_findings = sorted(list(prev_findings_ids - new_findings_ids))
    new_findings = sorted(list(new_findings_ids - prev_findings_ids))

    changes_summary = (
        f"Учтено ответов: {len(all_answers)}. Снято вопросов: {len(resolved_questions)}. "
        f"Закрыто замечаний: {len(resolved_findings)}. Новых замечаний: {len(new_findings)}. "
        f"Вердикт разработки: {prev_result.verdict.development} -> {new_result.verdict.development}."
    )
    if doc_changed:
        changes_summary += " Внимание: документ изменился после первого прогона."

    what_changed = WhatChanged(
        previous_verdict=prev_result.verdict,
        new_verdict=new_result.verdict,
        resolved_questions=resolved_questions,
        resolved_findings=resolved_findings,
        new_findings=new_findings,
        changes_summary=changes_summary,
    )

    return AnswerQuestionsSummary(
        review_id=new_result.review_id,
        previous_review_id=prev_result.review_id,
        summary=build_review_summary(new_result),
        what_changed=what_changed,
    )


@server.tool(
    name="get_report",
    description=(
        "Получить полный итоговый Markdown-отчет о проверке ТЗ по review_id. "
        "Если анализ еще выполняется, возвращает {'status': 'running'}."
    ),
)
def get_report(review_id: str) -> str | dict[str, str]:
    status, run_data = get_run_status(review_id)
    if status == "running":
        return {"status": "running"}

    result: ReviewResult = run_data  # type: ignore[assignment]
    try:
        return api.render_markdown(result)
    except NotImplementedError:
        # Резервный генератор отчета на случай, если api.render_markdown в разработке
        lines = [
            f"# Отчет проверки ТЗ: {result.passport.document}",
            "",
            "Подготовлено ИИ-агентом. Решение принимает человек.",
            "",
            "## Паспорт прогона",
            f"- **Документ**: `{result.passport.document}`",
            f"- **SHA-256**: `{result.passport.sha256}`",
            f"- **Статус**: `{result.passport.status}`",
            f"- **Модель**: `{result.passport.model_requested}`",
            f"- **Длительность**: {result.passport.duration_s:.1f} сек",
            "",
            "## Вердикт",
            f"- **Разработка**: {result.verdict.development}",
            f"- **Тестирование**: {result.verdict.testing}",
            f"- **Резюме**: {result.verdict.summary}",
            "",
            "## Замечания",
        ]
        if not result.findings:
            lines.append("Замечаний не обнаружено.")
        else:
            for f in result.findings:
                lines.append(f"### [{f.severity.upper()}] {f.id}: {f.title}")
                lines.append(f"- **Категория**: {f.category} ({f.kind})")
                lines.append(f"- **Свойство**: {f.property}")
                lines.append(f"- **Обоснование**: {f.rationale}")
                if f.scenario:
                    lines.append(f"- **Сценарий**: {f.scenario}")
                for ev in f.evidence:
                    lines.append(f"> «{ev.quote}» (блок {ev.block_id})")
                lines.append("")

        if result.questions:
            lines.append("## Вопросы к автору")
            for q in result.questions:
                block_mark = " [БЛОКИРУЮЩИЙ]" if q.blocking else ""
                lines.append(f"- **{q.id}{block_mark}**: {q.text}")
                lines.append(f"  - Влияние: {q.impact}")
                lines.append(f"  - Варианты: {', '.join(q.options)}")
                if q.answer:
                    lines.append(f"  - **Ответ**: {q.answer}")
            lines.append("")

        return "\n".join(lines)


@server.tool(
    name="get_block",
    description="Получить оригинальный фрагмент текста ТЗ (Block) по review_id и block_id.",
)
def get_block(review_id: str, block_id: str) -> Block | dict[str, str]:
    status, run_data = get_run_status(review_id)
    if status == "running":
        return {"status": "running"}

    result: ReviewResult = run_data  # type: ignore[assignment]
    for b in result.blocks:
        if b.id == block_id:
            return b
    raise KeyError(f"Блок с ID '{block_id}' не найден в прогоне '{review_id}'")


@server.prompt(
    name="review-tz",
    description="Инструкция для агента по проведению статической проверки технического задания",
)
def review_tz_prompt() -> str:
    return (
        "Инструкция по проведению проверки технического задания через MCP:\n\n"
        "1. Запустите проверку ТЗ вызовом инструмента `review_tz(path='<путь к документу>')`.\n"
        "2. Изучите возвращенную краткую сводку: статус прогона, вердикт, счётчики и главные замечания.\n"
        "3. Если есть блокирующие вопросы (`blocking_questions`), ознакомьтесь с ними через `get_questions`.\n"
        "4. Задайте пользователю вопросы с вариантами выбора и получите ответы.\n"
        "5. Отправьте ответы вызовом `answer_questions(review_id='...', answers={...})` для обновления вердикта.\n"
        "6. При необходимости изучить конкретные дефекты вызывайте `get_findings(review_id, severity=...)`.\n"
        "7. Чтобы просмотреть точный контекст и цитату из ТЗ, используйте `get_block(review_id, block_id)`.\n"
        "8. Для вывода полного чистого отчета вызовите `get_report(review_id)`."
    )


class AuthMiddleware(BaseHTTPMiddleware):
    """Проверяет наличие валидного Bearer-токена в заголовке Authorization."""

    def __init__(self, app: Any, token: str):
        super().__init__(app)
        self.token = token

    async def dispatch(self, request: Any, call_next: Any) -> Any:
        auth_header = request.headers.get("Authorization", "")
        if not auth_header.startswith("Bearer "):
            return PlainTextResponse("Unauthorized", status_code=401)
        provided_token = auth_header[7:].strip()
        if not hmac.compare_digest(
            provided_token.encode("utf-8"), self.token.encode("utf-8")
        ):
            return PlainTextResponse("Unauthorized", status_code=401)
        return await call_next(request)


def create_http_app(token: str, host: str = "127.0.0.1") -> Any:
    """Создает Starlette-приложение Streamable HTTP с Bearer-авторизацией."""
    app = server.streamable_http_app(host=host)
    app.add_middleware(AuthMiddleware, token=token)
    return app


def main() -> None:
    """Точка входа запуска MCP-сервера в режиме stdio или Streamable HTTP."""
    parser = argparse.ArgumentParser(description="MCP-сервер статической проверки ТЗ")
    parser.add_argument(
        "--http",
        action="store_true",
        help="Запустить сервер в режиме Streamable HTTP (по умолчанию: stdio)",
    )
    parser.add_argument(
        "--host",
        default="127.0.0.1",
        help="Хост для привязки сервера (по умолчанию: 127.0.0.1)",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=8765,
        help="Порт HTTP-сервера (по умолчанию: 8765)",
    )
    args = parser.parse_args()

    if not args.http:
        # Стандартный режим stdio
        server.run("stdio")
        return

    # Режим Streamable HTTP
    token = os.environ.get("TZ_REVIEW_MCP_TOKEN", "").strip()
    if not token or len(token) < 32:
        sys.stderr.write(
            "Ошибка: для запуска в режиме --http требуется переменная окружения TZ_REVIEW_MCP_TOKEN "
            "длиной не менее 32 символов.\n"
            "Пример: export TZ_REVIEW_MCP_TOKEN=\"$(openssl rand -hex 16)\"\n"
        )
        sys.exit(1)

    docs_dir_env = os.environ.get("TZ_REVIEW_DOCS_DIR", "").strip()
    if not docs_dir_env:
        sys.stderr.write(
            "Ошибка: для запуска в режиме --http требуется переменная окружения TZ_REVIEW_DOCS_DIR "
            "с путем к разрешенному каталогу документов.\n"
        )
        sys.exit(1)

    docs_dir = Path(docs_dir_env).expanduser().resolve()
    if not docs_dir.is_dir():
        sys.stderr.write(
            f"Ошибка: каталог TZ_REVIEW_DOCS_DIR не существует: {docs_dir}\n"
        )
        sys.exit(1)

    if args.host != "127.0.0.1":
        logger.warning(
            "ВНИМАНИЕ: Сервер запускается на внешнем адресе %s (не 127.0.0.1)! "
            "Убедитесь в наличии сетевой защиты.",
            args.host,
        )

    app = create_http_app(token=token, host=args.host)
    import uvicorn

    uvicorn.run(app, host=args.host, port=args.port, log_level="info")


if __name__ == "__main__":
    main()
