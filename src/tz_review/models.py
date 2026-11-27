"""Контракт результатов проверки ТЗ. Менять только через Kuri."""
from __future__ import annotations

from typing import Literal

from pydantic import BaseModel

BlockKind = Literal["heading", "paragraph", "list_item", "table_row", "code", "other"]
Severity = Literal["high", "medium", "low"]
Category = Literal["defect", "question", "improvement", "missing_context"]
DefectKind = Literal[
    "contradiction", "ambiguity", "unverifiable", "incomplete", "api_contract",
    "inconsistency", "non_atomic", "undefined_term", "traceability", "injection", "other",
]
FindingStatus = Literal["confirmed", "downgraded", "rejected", "answered"]
RunStatus = Literal["complete", "partial", "failed"]
YesPartialNo = Literal["yes", "partial", "no"]


class Block(BaseModel):
    id: str                       # B001…
    section: str                  # «Часть A / Функциональные требования»
    kind: BlockKind
    text: str
    page: int | None = None
    line: int | None = None
    source: str = "document"      # "document" или имя файла из --context


class Requirement(BaseModel):
    id: str                       # R-01…
    doc_id: str | None = None     # «Ф-1», если есть в документе
    summary: str
    block_ids: list[str]


class Evidence(BaseModel):
    block_id: str
    quote: str                    # подставляет код из Block.text, не модель


class Finding(BaseModel):
    id: str                       # F-01…
    scope: Literal["requirement", "set"]
    requirement_ids: list[str] = []
    category: Category
    kind: DefectKind
    property: str                 # «однозначность — ISO/IEC/IEEE 29148 §5.2.5»
    severity: Severity
    title: str
    rationale: str
    evidence: list[Evidence]
    scenario: str | None = None   # обязательно для contradiction
    source: Literal["llm", "lint", "context"] = "llm"
    status: FindingStatus = "confirmed"
    critic_note: str | None = None


class Question(BaseModel):
    id: str                       # Q-01…
    blocking: bool
    text: str
    options: list[str]            # 2–3 варианта
    impact: str                   # что меняется в реализации или приёмке
    block_ids: list[str]
    finding_ids: list[str] = []
    answer: str | None = None


class ChecklistRow(BaseModel):
    item: str                     # пункт таблицы «Ревью требований» из документа
    status: Literal["ok", "issue", "not_applicable", "unknown"]
    finding_ids: list[str] = []
    note: str = ""


class Verdict(BaseModel):
    development: YesPartialNo
    testing: YesPartialNo
    summary: str
    fix_first: list[str]          # ID замечаний и вопросов по порядку
    rules_applied: list[str]


class Passport(BaseModel):
    document: str
    sha256: str
    started_at: str               # ISO 8601, Asia/Almaty
    finished_at: str
    model_requested: str
    model_version: str | None = None
    fallbacks_used: list[str] = []
    agent_version: str
    status: RunStatus
    llm_calls: int = 0
    tokens_in: int = 0
    tokens_out: int = 0
    duration_s: float = 0.0
    notes: list[str] = []


class ReviewResult(BaseModel):
    review_id: str
    passport: Passport
    blocks: list[Block]
    requirements: list[Requirement]
    findings: list[Finding]
    questions: list[Question]
    checklist: list[ChecklistRow] = []
    verdict: Verdict
