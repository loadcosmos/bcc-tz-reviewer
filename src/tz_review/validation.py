from __future__ import annotations

from tz_review.models import Finding, Question, Verdict


def make_verdict(status: str, findings: list[Finding], questions: list[Question]) -> Verdict:
    active = [f for f in findings if f.status not in {'rejected','answered'} and f.kind != 'injection' and f.source != 'lint']
    blocking = [q.id for q in questions if q.blocking and not q.answer]
    conflicts = [f.id for f in active if f.category == 'defect' and f.kind == 'contradiction' and f.severity == 'high']
    priority = blocking + conflicts + [f.id for f in sorted(active,key=lambda f:{'high':0,'medium':1,'low':2}[f.severity]) if f.id not in conflicts]
    if status != 'complete':
        return Verdict(development='no',testing='no',summary='Проверка не выполнена полностью. Решение о начале разработки и тестирования не выдано.',fix_first=priority,
            rules_applied=['Сбой или частичный прогон → проверка не выполнена; разрешение на начало работ не выдаётся.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])
    if blocking or conflicts:
        return Verdict(development='partial',testing='no',summary='Начинать можно только независимые части; приёмку не утверждать до закрытия: '+', '.join(blocking+conflicts)+'.',fix_first=priority,
            rules_applied=['Доказанное противоречие высокой тяжести или открытый блокирующий вопрос → только независимые части, приёмку не утверждать.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])
    return Verdict(development='yes',testing='yes',summary='Можно начинать разработку и тестирование в границах проверенного текста; решение принимает человек.',fix_first=priority,
        rules_applied=['Полный прогон без доказанного противоречия высокой тяжести и открытых блокирующих вопросов → можно начинать.', 'Подсказки линтера и текст команд для ИИ не влияют на вердикт.'])
