"""MCP-сервер для статической проверки ТЗ (FastMCP / MCPServer).

Предоставляет инструменты анализа, фильтрации замечаний, ответов на вопросы
и получения Markdown-отчетов для агентов (Claude Code, Codex, Cursor и др.).
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
from typing import Any, Literal

from mcp.server.mcpserver import Context, MCPServer
from pydantic import BaseModel, Field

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
    status: Literal["complete", "partial", "failed"]
    verdict: Verdict
    counts_by_category: dict[str, int]
    counts_by_severity: dict[str, int]
    top_findings: list[FindingSummary] = Field(
        default_factory=list,
        description="До 5 главных замечаний (наивысшая тяжесть)",
    )
    blocking_questions: list[Question] = Field(
        default_factory=list,
        description="Блокирующие вопросы автору документа",
    )
    summary_message: str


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


def validate_input_path(path_str: str) -> Path:
    """Проверяет безопасность и расширение входного файла."""
    path = Path(path_str).expanduser().resolve()
    if path.suffix.lower() not in ALLOWED_EXTENSIONS:
        raise ValueError(
            f"Недопустимое расширение файла '{path.name}'. "
            f"Разрешены только: {', '.join(sorted(ALLOWED_EXTENSIONS))}"
        )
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


def save_run(result: ReviewResult) -> Path:
    """Сохраняет ReviewResult в .tz-review/runs/<review_id>.json."""
    STORAGE_DIR.mkdir(parents=True, exist_ok=True)
    target = get_storage_path(result.review_id)
    target.write_text(result.model_dump_json(indent=2), encoding="utf-8")
    return target


def load_run(review_id: str) -> ReviewResult:
    """Загружает ReviewResult из .tz-review/runs/<review_id>.json."""
    target = get_storage_path(review_id)
    if not target.is_file():
        raise FileNotFoundError(
            f"Результаты прогона review_id='{review_id}' не найдены в {STORAGE_DIR}"
        )
    data = json.loads(target.read_text(encoding="utf-8"))
    return ReviewResult.model_validate(data)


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
        "Возвращает краткую структурированную сводку, не забивая контекст. "
        "Если ask=True и клиент поддерживает elicitation, блокирующие вопросы задаются интерактивно."
    ),
)
async def review_tz(
    path: str,
    context_dir: str | None = None,
    ask: bool = False,
    ctx: Context | None = None,
) -> ReviewSummary:
    valid_path = validate_input_path(path)
    valid_context_dir = validate_context_dir(context_dir)

    result = api.review(
        str(valid_path),
        context_dir=str(valid_context_dir) if valid_context_dir else None,
    )
    save_run(result)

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
                context_dir=str(valid_context_dir) if valid_context_dir else None,
                answers=answers,
            )
            save_run(result)

    return build_review_summary(result)


@server.tool(
    name="get_findings",
    description=(
        "Получить подробный список замечаний по review_id с возможностью фильтрации "
        "по уровню критичности (severity: high, medium, low) и категории (category: defect, question, improvement, missing_context)."
    ),
)
def get_findings(
    review_id: str,
    severity: Severity | None = None,
    category: Category | None = None,
) -> list[Finding]:
    result = load_run(review_id)
    findings = result.findings

    if severity:
        findings = [f for f in findings if f.severity.lower() == severity.lower()]
    if category:
        findings = [f for f in findings if f.category.lower() == category.lower()]

    return findings


@server.tool(
    name="get_questions",
    description="Получить список уточняющих вопросов к автору ТЗ по review_id.",
)
def get_questions(review_id: str) -> list[Question]:
    result = load_run(review_id)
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

    # Путь к исходному документу
    doc_path = prev_result.passport.document
    if not Path(doc_path).is_file():
        # Поиск по имени файла в текущей папке
        alt_path = Path.cwd() / Path(doc_path).name
        if alt_path.is_file():
            doc_path = str(alt_path)

    new_result = api.review(doc_path, answers=answers)
    save_run(new_result)

    # Анализ изменений
    prev_q_ids = {q.id for q in prev_result.questions if not q.answer}
    new_q_ids = {q.id for q in new_result.questions if not q.answer}
    resolved_questions = sorted(list(prev_q_ids - new_q_ids | set(answers.keys())))

    prev_findings_ids = {f.id for f in prev_result.findings if f.status == "confirmed"}
    new_findings_ids = {f.id for f in new_result.findings if f.status == "confirmed"}
    resolved_findings = sorted(list(prev_findings_ids - new_findings_ids))
    new_findings = sorted(list(new_findings_ids - prev_findings_ids))

    changes_summary = (
        f"Учтено ответов: {len(answers)}. Снято вопросов: {len(resolved_questions)}. "
        f"Закрыто замечаний: {len(resolved_findings)}. Новых замечаний: {len(new_findings)}. "
        f"Вердикт разработки: {prev_result.verdict.development} -> {new_result.verdict.development}."
    )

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
    description="Получить полный итоговый Markdown-отчет о проверке ТЗ по review_id.",
)
def get_report(review_id: str) -> str:
    result = load_run(review_id)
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
def get_block(review_id: str, block_id: str) -> Block:
    result = load_run(review_id)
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


def main() -> None:
    """Точка входа запуска MCP-сервера по транспорту stdio."""
    server.run("stdio")


if __name__ == "__main__":
    main()
