from __future__ import annotations

from tz_review.models import (
    Block,
    Evidence,
    Finding,
    Passport,
    Question,
    Requirement,
    ReviewResult,
    Verdict,
)


def fake_result() -> ReviewResult:
    """Возвращает правдоподобный ReviewResult:

    3 блока, 2 требования, 2 замечания, 2 вопроса (один блокирующий), вердикт.
    """
    blocks = [
        Block(
            id="B001",
            section="1. Введение",
            kind="heading",
            text="1. Введение и общие положения",
            page=1,
            line=1,
            source="document",
        ),
        Block(
            id="B002",
            section="2. Функциональные требования",
            kind="paragraph",
            text="Система должна мгновенно блокировать карту при подозрении на мошенничество.",
            page=1,
            line=10,
            source="document",
        ),
        Block(
            id="B003",
            section="2. Функциональные требования",
            kind="paragraph",
            text="Разблокировка карты выполняется пользователем в мобильном приложении без подтверждения оператором.",
            page=2,
            line=25,
            source="document",
        ),
    ]

    requirements = [
        Requirement(
            id="R-01",
            doc_id="Ф-1",
            summary="Мгновенная блокировка карты при подозрении на фрод",
            block_ids=["B002"],
        ),
        Requirement(
            id="R-02",
            doc_id="Ф-2",
            summary="Самостоятельная разблокировка карты клиентом в приложении",
            block_ids=["B003"],
        ),
    ]

    findings = [
        Finding(
            id="F-01",
            scope="requirement",
            requirement_ids=["R-01"],
            category="defect",
            kind="ambiguity",
            property="однозначность — ISO/IEC/IEEE 29148 §5.2.5",
            severity="high",
            title="Неопределенный термин времени обработки 'мгновенно'",
            rationale="Слово 'мгновенно' не задает измеримого SLA или тайм-аута в миллисекундах.",
            evidence=[
                Evidence(
                    block_id="B002",
                    quote="Система должна мгновенно блокировать карту при подозрении на мошенничество.",
                )
            ],
            scenario=None,
            source="llm",
            status="confirmed",
            critic_note=None,
        ),
        Finding(
            id="F-02",
            scope="set",
            requirement_ids=["R-01", "R-02"],
            category="defect",
            kind="contradiction",
            property="непротиворечивость — ISO/IEC/IEEE 29148 §5.2.6",
            severity="medium",
            title="Противоречие в политике безопасности блокировки и разблокировки",
            rationale="Карта, заблокированная банком по подозрению в мошенничестве, не может бесконтрольно разблокироваться клиентом без верификации.",
            evidence=[
                Evidence(
                    block_id="B002",
                    quote="Система должна мгновенно блокировать карту при подозрении на мошенничество.",
                ),
                Evidence(
                    block_id="B003",
                    quote="Разблокировка карты выполняется пользователем в мобильном приложении без подтверждения оператором.",
                ),
            ],
            scenario="Мошенник завладел телефоном жертвы: банк заблокировал карту, но мошенник тут же разблокировал её через приложение.",
            source="llm",
            status="confirmed",
            critic_note=None,
        ),
    ]

    questions = [
        Question(
            id="Q-01",
            blocking=True,
            text="Какой предельный SLA (в секундах/мс) допустим для операции блокировки карты?",
            options=["До 500 мс", "До 2 секунд", "До 5 секунд"],
            impact="Определяет выбор синхронного или асинхронного протокола интеграции с процессингом.",
            block_ids=["B002"],
            finding_ids=["F-01"],
            answer=None,
        ),
        Question(
            id="Q-02",
            blocking=False,
            text="Требуется ли биометрическое подтверждение (Face/Touch ID) при разблокировке?",
            options=["Да, обязательно", "Достаточно SMS-OTP", "Без дополнительного подтверждения"],
            impact="Влияет на скоуп клиентских интерфейсов мобильного приложения.",
            block_ids=["B003"],
            finding_ids=["F-02"],
            answer=None,
        ),
    ]

    verdict = Verdict(
        development="partial",
        testing="no",
        summary="Требуется устранить неоднозначность таймингов и противоречие в сценарии разблокировки скомпрометированной карты.",
        fix_first=["Q-01", "F-01", "F-02"],
        rules_applied=[
            "Блокирующий вопрос Q-01 не закрыт -> development: partial",
            "Критическое противоречие безопасности F-02 -> testing: no",
        ],
    )

    passport = Passport(
        document="requirements.md",
        sha256="e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
        started_at="2026-11-27T15:30:00+05:00",
        finished_at="2026-11-27T15:30:15+05:00",
        model_requested="gemini-4-hydrogen",
        model_version="gemini-4-hydrogen-20261101",
        fallbacks_used=[],
        agent_version="0.1.0",
        status="complete",
        llm_calls=2,
        tokens_in=1200,
        tokens_out=450,
        duration_s=15.2,
        notes=["Демонстрационный прогон тестовых фикстур"],
    )

    return ReviewResult(
        review_id="rev-20261127-001",
        passport=passport,
        blocks=blocks,
        requirements=requirements,
        findings=findings,
        questions=questions,
        checklist=[],
        verdict=verdict,
    )
