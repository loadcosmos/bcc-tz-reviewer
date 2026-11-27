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
    fragments: dict[str,str] = Field(default_factory=dict)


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
    counter_block_ids: list[str] = Field(default_factory=list)
    counterexample_scenario: str | None = None


class Criticism(StrictModel):
    decisions: list[CriticDecision]


class CheckAnswer(StrictModel):
    quote: str = ''
    second_quote: str = ''
    status: Literal['ok','issue','unknown','not_applicable']
    explanation: str
    block_ids: list[str]
    severity: Severity = 'medium'


class RequirementAudit(StrictModel):
    requirement_id: str
    role: Literal['requirement','context','unknown']
    verifiability: CheckAnswer
    bounds_units: CheckAnswer
    failure: CheckAnswer
    trigger: CheckAnswer
    terms: CheckAnswer
    atomicity: CheckAnswer


class AuditBatch(StrictModel):
    audits: list[RequirementAudit]


class PairIssue(StrictModel):
    kind: Literal['contradiction','inconsistency','api_contract']
    category: Category
    severity: Severity
    title: str
    rationale: str
    common_conditions: str
    scenario: str
    block_ids: list[str]


class PairAssessment(StrictModel):
    group_id: str
    result: Literal['compatible','incompatible','unknown']
    explanation: str
    issues: list[PairIssue]


class PairBatch(StrictModel):
    assessments: list[PairAssessment]


class SmallIssue(StrictModel):
    kind: DefectKind
    reason: str = Field(description='Обоснование только на русском языке; имена API сохраняй дословно.')
    block_ids: list[str]
    quote: str = ''
    scenario: str | None = None
    common_conditions: str | None = None
    severity: Severity = 'medium'


class SmallReview(StrictModel):
    issues: list[SmallIssue]


class Clarification(StrictModel):
    text: str
    options: list[str]
    impact: str
    blocking: bool


class CriticReply(StrictModel):
    decision: Literal['keep','reject','downgrade']
    reason: Literal['defined_elsewhere','out_of_scope','no_textual_basis','no_conflict_scenario','duplicate','supported']
    note: str
    counter_block_ids: list[str] = Field(default_factory=list)
    counterexample_scenario: str | None = None
    duplicate_of: str | None = None


class AnswerResolution(StrictModel):
    resolved_finding_ids: list[str]
    reason: str = Field(description='Обоснование только на русском языке; имена API сохраняй дословно.')


class AnswerDecision(StrictModel):
    resolved: bool
    reason: str = Field(description='Обоснование только на русском языке; имена API сохраняй дословно.')


class BinaryResult(StrictModel):
    requirement_id: str
    answer: Literal['yes','no','unknown','not_applicable']
    quote: str
    reason: str = Field(description='Обоснование только на русском языке; имена API сохраняй дословно.')
    second_quote: str = ''


class BinaryBatch(StrictModel):
    results: list[BinaryResult]


class PairDecision(StrictModel):
    answer: Literal['yes','no','unknown']
    kind: Literal['contradiction','inconsistency','api_contract']
    reason: str = Field(description='Обоснование только на русском языке; имена API сохраняй дословно.')
    common_conditions: str = ''
    scenario: str = ''
    quote_left: str = ''
    quote_right: str = ''


class NamedClarification(Clarification):
    finding_id: str


class ClarificationBatch(StrictModel):
    questions: list[NamedClarification]
