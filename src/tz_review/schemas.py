"""Внутренние схемы LLM. Публичный контракт models.py остаётся неизменным."""
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field
from tz_review.models import Category, ChecklistRow, DefectKind, Requirement, Severity


class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid')


class FindingDraft(StrictModel):
    id: str
    scope: Literal['requirement','set']
    requirement_ids: list[str]
    category: Category
    kind: DefectKind
    property: str
    severity: Severity
    title: str
    rationale: str
    block_ids: list[str]
    scenario: str | None = None
    common_conditions: str | None = None


class QuestionDraft(StrictModel):
    id: str
    blocking: bool
    text: str
    options: list[str]
    impact: str
    block_ids: list[str]
    finding_ids: list[str]


class Analysis(StrictModel):
    requirements: list[Requirement]
    findings: list[FindingDraft]
    questions: list[QuestionDraft]
    checklist: list[ChecklistRow]
    answered_finding_ids: list[str] = Field(default_factory=list)


class CriticDecision(StrictModel):
    finding_id: str
    decision: Literal['keep','reject','downgrade']
    reason: Literal['defined_elsewhere','out_of_scope','no_textual_basis','no_conflict_scenario','duplicate','supported']
    note: str
    block_ids: list[str]
    duplicate_of: str | None = None


class Criticism(StrictModel):
    decisions: list[CriticDecision]
