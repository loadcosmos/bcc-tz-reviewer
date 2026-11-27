from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path

import yaml

from tz_review import api


def main() -> None:
    parser = argparse.ArgumentParser(description='Статическое ревью ТЗ. Отчёт Markdown + JSON.')
    parser.add_argument('input', nargs='?', help='Путь к .md, .pdf или .docx')
    parser.add_argument('--replay',help='Сохранённый run.json: пересобрать отчёт без вызовов модели')
    parser.add_argument('--presentation-only',action='store_true',help='С --replay: обновить только подачу, сохранить находки и паспорт затрат')
    parser.add_argument('-o','--output', required=True, help='Путь к отчёту .md')
    parser.add_argument('--context', help='Папка глоссария, API и процессов')
    parser.add_argument('--answers', help='YAML: Q-ID или текст вопроса → ответ человека')
    parser.add_argument('--single-pass', action='store_true', help='Один широкий проход аналитика вместо узких проходов')
    parser.add_argument('--baseline', action='store_true', help='Один вызов модели для сравнения')
    parser.add_argument('--no-llm', action='store_true', help='Только разбор и правила; статус partial')
    parser.add_argument('--interactive', action='store_true', help='Спросить блокирующие вопросы перед повторным ревью')
    args = parser.parse_args()
    if not args.input and not args.replay:parser.error('Укажите документ или --replay run.json')
    if args.presentation_only and not args.replay:parser.error('--presentation-only требует --replay run.json')
    answers: dict[str,str] = {}
    try:
        if args.answers:
            raw = yaml.safe_load(Path(args.answers).read_text(encoding='utf-8'))
            if not isinstance(raw,dict) or not all(isinstance(k,str) and isinstance(v,str) and v.strip() for k,v in raw.items()):
                raise ValueError('Ответы должны быть словарём строк с непустыми значениями.')
            answers.update(raw)
        if args.single_pass:
            os.environ['TZ_REVIEW_ANALYSIS_MODE'] = 'single'
        if args.no_llm:
            os.environ['TZ_REVIEW_OFFLINE'] = '1'
        if args.replay:
            from tz_review.replay import replay_review
            result=replay_review(args.replay,presentation_only=args.presentation_only)
        else:result = api.review(args.input,context_dir=args.context,answers=answers,baseline=args.baseline)
        if args.interactive and not args.replay and not args.no_llm and sys.stdin.isatty():
            for q in result.questions:
                if q.blocking and not q.answer:
                    print(f'{q.id}: {q.text}')
                    print(' / '.join(q.options))
                    value = input('Ответ (Enter — оставить открытым): ').strip()
                    if value:
                        answers[q.id] = value
                        answers[q.text] = value
            if answers:
                result = api.review(args.input,context_dir=args.context,answers=answers,baseline=args.baseline)
        api.save(result,args.output)
    except (OSError,ValueError,yaml.YAMLError) as exc:
        # Не печатаем строки из входного YAML и исключения клиентов с ключами.
        print(f'Не удалось создать отчёт ({type(exc).__name__}). Проверьте пути, формат ответа и расширение .md.', file=sys.stderr)
        raise SystemExit(1)
    print(f'Статус: {result.passport.status}. Отчёт: {args.output}; JSON: {Path(args.output).with_suffix(".json")}')
    raise SystemExit(0 if args.no_llm and result.passport.status=='partial' else {'complete':0,'partial':2,'failed':1}[result.passport.status])


if __name__ == '__main__':
    main()
