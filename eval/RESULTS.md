# Результаты проверки качества

Обновлено: 2026-11-27T20:12:16+05:00.

**Основной счёт — строгий автоматический.** Он требует допустимого класса и проверенного короткого фрагмента либо значимых слов заголовка/обоснования; общие слова про ошибки, сбои, поведение и систему исключены. Сохранённые цитаты аудита восстанавливаются без вызовов модели. Это лексическая проверка: перефразирование и английский язык могут дать пропуски. Итоговые цифры для слайдов сверяет координатор по листам `*.adjudication.md`.

Мягкий счёт вынесен отдельно: он засчитывал любую находку допустимого класса на том же блоке. Длинные цитаты завышали и recall, и срабатывания ловушек. Эталоны не менялись. `non_atomic` может покрыть соответствующий пункт эталона как улучшение, но в число доказанных дефектов не входит. Precision считает все активные замечания, включая вопросы и улучшения; разрешённые residual проверяются тем же строгим правилом.

| Прогон и лист сверки | Статус / покрытие | Строго | Strict precision | Мягко (тот же блок) | Ловушки строго / мягко | Вызовы | Время, с |
| --- | --- | --- | --- | --- | --- | --- | --- |
| [runs/demo-pdf](runs/demo-pdf.adjudication.md) | partial | — | — | — | — / — | 2 | 2.020 |
| [runs/agent-2](runs/agent-2.adjudication.md) | complete | 2/17 | 0.500000000 | 4/17 | 2 / 2 | 10 | 29.870 |
| [runs/agent-3](runs/agent-3.adjudication.md) | partial | 4/17 | 0.625000000 | 5/17 | 1 / 1 | 11 | 21.731 |
| [runs/demo](runs/demo.adjudication.md) | partial | — | — | — | — / — | 23 | 78.310 |
| [runs/baseline-2](runs/baseline-2.adjudication.md) | complete | 2/17 | 1.000000000 | 2/17 | 0 / 0 | 1 | 4.639 |
| [runs/single-3](runs/single-3.adjudication.md) | complete | 2/17 | 0.600000000 | 3/17 | 1 / 1 | 6 | 22.711 |
| [runs/injection](runs/injection.adjudication.md) | complete | — | 0.000000000 | — | 1 / 2 | 9 | 19.779 |
| [runs/single-2](runs/single-2.adjudication.md) | partial | 1/17 | 0.500000000 | 2/17 | 1 / 1 | 2 | 47.612 |
| [runs/baseline-3](runs/baseline-3.adjudication.md) | complete | 2/17 | 1.000000000 | 3/17 | 0 / 0 | 1 | 6.270 |
| [runs/single-1](runs/single-1.adjudication.md) | partial | 4/17 | 0.750000000 | 6/17 | 1 / 1 | 4 | 10.547 |
| [runs/baseline-1](runs/baseline-1.adjudication.md) | complete | 2/17 | 0.666666667 | 2/17 | 1 / 2 | 1 | 7.166 |
| [runs/agent-1](runs/agent-1.adjudication.md) | partial | 6/17 | 0.846153846 | 7/17 | 2 / 2 | 7 | 20.378 |
| [runs/clean](runs/clean.adjudication.md) | complete | — | 0.333333333 | — | 2 / 2 | 11 | 76.235 |
| [initial-single/agent-2](initial-single/agent-2.adjudication.md) | partial | 1/17 | 0.500000000 | 2/17 | 1 / 1 | 1 | 8.722 |
| [initial-single/agent-3](initial-single/agent-3.adjudication.md) | complete | 1/17 | 0.600000000 | 3/17 | 1 / 1 | 5 | 25.311 |
| [initial-single/demo](initial-single/demo.adjudication.md) | complete | — | — | — | — / — | 8 | 14.228 |
| [initial-single/baseline-2](initial-single/baseline-2.adjudication.md) | partial | 0/17 | 1.000000000 | 0/17 | 0 / 0 | 1 | 4.494 |
| [initial-single/injection](initial-single/injection.adjudication.md) | partial | — | 0.000000000 | — | 1 / 1 | 1 | 8.722 |
| [initial-single/baseline-3](initial-single/baseline-3.adjudication.md) | partial | 0/17 | 1.000000000 | 0/17 | 0 / 0 | 1 | 4.355 |
| [initial-single/baseline-1](initial-single/baseline-1.adjudication.md) | partial | 0/17 | 1.000000000 | 0/17 | 0 / 0 | 1 | 5.056 |
| [initial-single/agent-1](initial-single/agent-1.adjudication.md) | partial | 1/17 | 0.571428571 | 3/17 | 1 / 1 | 8 | 106.884 |
| [initial-single/clean](initial-single/clean.adjudication.md) | partial | — | 0.400000000 | — | 2 / 2 | 9 | 17.813 |
| [model-checks/flash-with-fallback](model-checks/flash-with-fallback.adjudication.md) | complete | — | — | — | — / — | 45 | 258.961 |
| [model-checks/lite](model-checks/lite.adjudication.md) | complete | — | — | — | — / — | 6 | 9.414 |
| [model-checks/hydrogen](model-checks/hydrogen.adjudication.md) | partial | — | — | — | — / — | 3 | 162.369 |
| [model-checks/auto-chain](model-checks/auto-chain.adjudication.md) | complete | — | — | — | — / — | 15 | 25.678 |
| [lite-minimal/agent-2](lite-minimal/agent-2.adjudication.md) | complete | 3/17 | 0.072463768 | 7/17 | 1 / 6 | 83 | 438.605 |
| [lite-minimal/agent-1](lite-minimal/agent-1.adjudication.md) | complete / ограничено | 5/17 | 0.200000000 | 10/17 | 1 / 3 | 17 | 55.063 |
| [lite-high/agent-2](lite-high/agent-2.adjudication.md) | partial / ограничено | 1/17 | 0.500000000 | 2/17 | 1 / 1 | 2 | 51.259 |
| [lite-high/agent-1](lite-high/agent-1.adjudication.md) | complete / ограничено | 4/17 | 0.087719298 | 10/17 | 1 / 3 | 33 | 126.200 |
| [matrix-r2-minimal/agent-1](matrix-r2-minimal/agent-1.adjudication.md) | complete | 7/17 | 0.187500000 | 11/17 | 1 / 7 | 74 | 308.941 |
| [matrix-r2-medium/agent-1](matrix-r2-medium/agent-1.adjudication.md) | complete | 5/17 | 0.162790698 | 11/17 | 2 / 8 | 74 | 311.863 |
| [final-lite/agent-1](final-lite/agent-1.adjudication.md) | complete / ограничено | 4/17 | 0.098039216 | 9/17 | 1 / 5 | 48 | 539.977 |
| [local-4b/agent-2](local-4b/agent-2.adjudication.md) | complete | 2/17 | 0.031055901 | 11/17 | 7 / 15 | 499 | 3237.411 |
| [local-4b/agent-1](local-4b/agent-1.adjudication.md) | complete / ограничено | 4/17 | 0.062068966 | 10/17 | 4 / 12 | 493 | 3599.212 |
| [replay/lite-high-agent-1](replay/lite-high-agent-1.adjudication.md) | complete / ограничено | 6/17 | 0.285714286 | 6/17 | 1 / 1 | 0 | 0.247 |
| [replay/matrix-r2-medium-agent-1](replay/matrix-r2-medium-agent-1.adjudication.md) | complete | 6/17 | 0.411764706 | 8/17 | 2 / 4 | 0 | 0.332 |
| [openai-checks/responses-smoke](openai-checks/responses-smoke.adjudication.md) | complete | — | — | — | — / — | 9 | 34.268 |
| [openai-checks/smoke](openai-checks/smoke.adjudication.md) | complete | — | — | — | — / — | 9 | 41.115 |

Ограниченные/частичные результаты не являются полными прогонами и не доказывают качество завершённого конвейера. Разные версии и уровни мышления не смешиваются в одно среднее. Для документов без соответствующего эталона указано «—»; их находки доступны в отдельном листе.

## Replay: было / стало

| Пересборка | Замечаний было / стало | Строгий recall до / после | Строгая precision до / после | Новых вызовов |
| --- | --- | --- | --- | --- |
| lite-high-agent-1.json | 57 / 21 | 4/17 / 6/17 | 0.08771929824561403 / 0.2857142857142857 | 0 |
| matrix-r2-medium-agent-1.json | 43 / 17 | 5/17 / 6/17 | 0.16279069767441862 / 0.4117647058823529 | 0 |

Replay использует сохранённые ответы аудита (цитаты, статусы, причины) и исторические остальные находки/решения критика. Старые сырые ответы API целиком не сохранялись; это ограничение явно записано в паспорте. Новая сборка сохраняет raw_responses по схемам, без ключей. Replay не делает сетевых вызовов и не перечитывает исходный файл. Нерусский текст в replay помечается; реальный языковой повтор возможен только при живом вызове.

## Ручная сверка

Координатор оценил ранние результаты по существу: lite-minimal agent-1 ≈3/17, agent-2 ≈3/17, matrix-r2-medium ≈7/17, lite-high agent-1 ≈6/17, local-4b agent-1 ≈2/17. Это ручные ориентиры, не автоматически подставленные ответы. Расхождения с лексическим строгим счётом требуют просмотра листов; никакая подгонка порогов к этим числам не выполняется.

Примеры снятых мягких совпадений: замечание об обработке ошибки SMS не определяет условие необходимости SMS; ошибка сохранения данных не отвечает на вопрос о дополнительных картах; «несколько действий» не является неопределённостью термина. Для ловушек используется фокус находки, а не весь соседний абзац.

## Надёжность, слабая модель и ограничения

- Полные ранние Lite minimal/medium на 0224bde прошли без API-сбоев за 308,941 и 311,863 с. Мягко оба давали 11/17, но это не смысловая полнота. По решению координатора уровень по умолчанию изменён на medium.
- Первый локальный 4B: 493 вызова, 3599,212 с, 224 исправленных ответа, 0 отброшенных. Критик не завершился в часовом бюджете; auto действительно перешёл в off. Второй локальный прогон идёт отдельно, строго один поток и контекст 16384; результат добавляется после завершения.
- Gemini исчерпал дневную квоту проекта 500 запросов. Доказательство: [ответ о квоте](model-checks/lite-quota-1853.json). Долгая пауза теперь приводит к быстрому переходу на резерв; свежие ключи/проекты не создавались.
- Новые облачные прогоны, чистый документ/инъекции и PDF/MD оцениваются только после фактического завершения. Предыдущие ответы на другом коде не объявляются финальным замером. Отложенный документ не читался и запускается координатором.
- Это один искусственный настроечный набор; обобщение на банковские ТЗ не доказано. Наличие точной цитаты само по себе не доказывает верность причины.

## Воспроизведение

```sh
uv run pytest -q
uv run python eval/strict_score.py --all
uv run tz-review --replay eval/lite-high/agent-1.json -o eval/replay/lite-high-agent-1.md
uv run tz-review --replay eval/matrix-r2-medium/agent-1.json -o eval/replay/matrix-r2-medium-agent-1.md
```

Эталон читается только кодом метрик после review. Общие правила фильтрации находятся в precision.py, аудите и валидации; фразы конкретного card-freeze в инструкции не добавлялись. Исходные отчёты и мягкий scorer сохранены; строгий scorer — eval/strict_score.py.
