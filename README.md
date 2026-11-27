# tz-review

Статическая проверка ТЗ: MD, текстовый PDF и DOCX → отчёт на русском. Цитаты и ссылки проверяет код; решение принимает человек. [Разбор](src/tz_review/parsing.py), [проверки](src/tz_review/validation.py), [пример отчёта](examples/requirements.report.md).

## Установка и одна команда

Нужен Python 3.12: [параметры проекта](pyproject.toml). Установка uv — [официальная инструкция](https://docs.astral.sh/uv/getting-started/installation/).

```sh
uv sync --locked
cp .env.example .env
# Заполните GEMINI_API_KEY в .env
uv run tz-review examples/requirements.pdf -o report.md
```

Ключ Gemini: [Google AI Studio](https://aistudio.google.com/apikey). Переменные — [.env.example](.env.example); .env исключён из Git: [.gitignore](.gitignore). Команда и выходные MD/JSON — [cli.py](src/tz_review/cli.py), [api.py](src/tz_review/api.py).

### Другая модель или локальная

Команда та же, меняются переменные. Клиент принимает OpenAI-совместимый адрес; совместимость конкретного сервиса проверяется отдельно: [реализация провайдера](src/tz_review/llm.py). Примеры адресов — OpenAI, vLLM, LM Studio или внутренний сервис с таким API.

```sh
LLM_PROVIDER=openai_compat OPENAI_BASE_URL="<адрес>/v1" OPENAI_MODEL="<модель>" OPENAI_API_KEY="<ключ>" uv run tz-review examples/requirements.md -o report.md
```

Локально через [Ollama](#ollama), один поток:

```sh
LLM_PROVIDER=openai_compat OPENAI_BASE_URL=http://localhost:11434/v1 OPENAI_API_KEY=ollama OPENAI_MODEL="<модель>" TZ_REVIEW_PARALLELISM=1 TZ_REVIEW_BATCH_SIZE=1 TZ_REVIEW_BUDGET_S=5400 LLM_TIMEOUT=120 uv run tz-review examples/requirements.md -o report.md
```

Другую Gemini задаёт GEMINI_MODEL=<модель>: [выбор модели](src/tz_review/llm.py). Для официального OpenAI API используйте OPENAI_API_MODE=responses; ключ — [OpenAI Platform](https://platform.openai.com/api-keys). [Проверенный путь запуска](scripts/run_openai.py).

### Ollama

Контекст задаётся на сервере явно: например, производная модель с num_ctx 16384 и num_predict 2048. Это настройки измеренного локального запуска, а не гарантия качества: [паспорт среды](eval/local-4b/runtime.json), [результаты](eval/RESULTS.md). Формат параметров — [официальный Modelfile](https://docs.ollama.com/modelfile).

### Без uv и без ключа

```sh
python3.12 -m venv .venv
.venv/bin/pip install -e .
.venv/bin/tz-review examples/requirements.md --no-llm -o offline.md
```

Режим --no-llm выполняет разбор и правила, сохраняет partial и возвращает 0. Остальные коды: 0 — complete, 2 — partial с моделью, 1 — failed/ошибка ввода. [Реализация CLI](src/tz_review/cli.py).

## Результаты

Модель gpt-6.2-sol; найденные ошибки и ловушки — по [ручной сверке](eval/holdout/adjudication-final.md). Время и цена каждого запуска связаны с его паспортом и usage.

### Отложенное ТЗ — после фиксации настройки

| Прогон | Найдено | Ловушки | Время, с | Цена, $ |
| --- | --- | --- | --- | --- |
| [Агент 1](eval/holdout/runs/run-1/autopay-tz.report.json) | 11/16 | 1/5 | [283.292](eval/holdout/runs/run-1/autopay-tz.report.json) | [0.646478](eval/holdout/runs/run-1/autopay-tz.report.usage.json) |
| [Агент 2](eval/holdout/runs/run-2/autopay-tz.report.json) | 11/16 | 1/5 | [280.249](eval/holdout/runs/run-2/autopay-tz.report.json) | [0.598118](eval/holdout/runs/run-2/autopay-tz.report.usage.json) |
| [Обычный промпт](eval/holdout/runs/baseline-4/autopay-tz.report.json) | 10/16 | 0/5 | [38.745](eval/holdout/runs/baseline-4/autopay-tz.report.json) | [0.067000](eval/holdout/runs/baseline-4/autopay-tz.report.usage.json) |

Критик в двух прогонах агента ограничен ценой: проверены 52/59 и 32/70 кандидатов; поэтому вердикт не разрешает начинать работы. Числа ручной сверки не меняются. [Диагностика run-1](eval/holdout/runs/run-1/autopay-tz.report.json), [run-2](eval/holdout/runs/run-2/autopay-tz.report.json), [разбор причины](eval/RESULTS.md).

### Тестовое ТЗ — на нём отлаживали

| Прогон | Найдено | Ловушки | Время, с | Цена, $ |
| --- | --- | --- | --- | --- |
| [Агент](eval/openai-runs/agent-2.json) | 10/17 | 2/5 | [290.501](eval/openai-runs/agent-2.json) | [0.688412](eval/openai-runs/agent-2.usage.json) |
| [Обычный промпт 1](eval/openai-runs/baseline-1.json) | 6/17 | 1/5 | [49.016](eval/openai-runs/baseline-1.json) | [0.083718](eval/openai-runs/baseline-1.usage.json) |
| [Обычный промпт 2](eval/openai-runs/baseline-2.json) | 6/17 | 1/5 | [52.642](eval/openai-runs/baseline-2.json) | [0.088400](eval/openai-runs/baseline-2.usage.json) |

Ограниченные запуски не входят в сравнение: [методика и исключения](eval/RESULTS.md), [исходные результаты](eval/openai-runs/).

## Что даёт обвязка

- Цитату и ссылку на исходный блок проверяет код: [validation.py](src/tz_review/validation.py).
- Одинаковая структура отчёта MD/JSON: [models.py](src/tz_review/models.py), [reporting.py](src/tz_review/reporting.py).
- Разделение «доказано / уточнить», отдельные улучшения и отклонённые пункты: [reporting.py](src/tz_review/reporting.py).
- Паспорт с моделью, версией, временем, вызовами и ограничениями: [api.py](src/tz_review/api.py), [пример JSON](examples/requirements.report.json).
- Настраиваемый OpenAI-совместимый адрес: [llm.py](src/tz_review/llm.py).
- MCP для работы из чата: [настройка](docs/mcp.md), [шаблоны подключений](docs/integrations.md).

Обычный промпт в замере получает ту же обвязку: это сравнение способов спрашивать модель, а не агента с произвольным сообщением в чате. [Режим baseline](src/tz_review/pipeline.py), [сверка чисел](eval/value-stats.json).

Узкие вопросы — **непроверенная гипотеза для слабых моделей**; сравнения с обычным промптом на слабой модели в финальной обвязке нет. Объединение подходов и сравнение с живым проверяющим — план к 4 декабря. [Ограничения и план](eval/RESULTS.md).

## Повторная проверка и ограничения

Контекст передаётся через --context, ответы автора — через --answers; формат параметров и интерактивный режим описаны в [CLI](src/tz_review/cli.py), [MCP](docs/mcp.md).

```sh
uv run tz-review --replay eval/final/requirements.model.json --presentation-only -o report.md
uv run pytest -q
```

Replay подачи не вызывает модель: [replay.py](src/tz_review/replay.py). Приложенный отчёт получен на gpt-6.2-sol за 247.508 с и $0.560500; позднее пересобрана только подача. [Паспорт](examples/requirements.report.json), [usage](examples/requirements.report.usage.json), [PDF](examples/requirements.report.pdf).

Статическая проверка текста не доказывает корректность системы и полное соответствие стандарту; отсутствие замечаний не доказывает полноту. OCR не выполняется. [Границы проверки](docs/security.md), [архитектура](docs/architecture.md), [тесты](tests/).
