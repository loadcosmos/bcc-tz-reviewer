# Подключение MCP-сервера `tz-review-mcp`

Сервер предоставляет инструменты статической проверки технических заданий (ТЗ) по стандарту Model Context Protocol (MCP v2 / спецификация 2026-07-28, транспорт `stdio`).

---

## 1. Запуск вручную

Проверить доступность сервера можно командой в терминале:

```bash
uv run tz-review-mcp
```

Сервер запускается в режиме stdio JSON-RPC.

---

## 2. Подключение к Claude Code

### Вариант A. Через CLI команду `claude mcp add`

```bash
claude mcp add tz-review uv -- --directory /Users/zhandos/projects/bcc-tz-reviewer run tz-review-mcp
```

### Вариант B. Через конфигурационный файл (`~/.claude/mcp.json` или `.claude/mcp.json`)

```json
{
  "mcpServers": {
    "tz-review": {
      "command": "uv",
      "args": [
        "--directory",
        "/Users/zhandos/projects/bcc-tz-reviewer",
        "run",
        "tz-review-mcp"
      ]
    }
  }
}
```

---

## 3. Подключение к Codex (OpenAI Codex CLI / Harness)

В конфигурации агентов Codex (обычно `~/.codex/config.json` либо `mcp.json` в рабочей директории проекта):

```json
{
  "mcpServers": {
    "tz-review": {
      "command": "uv",
      "args": [
        "--directory",
        "/Users/zhandos/projects/bcc-tz-reviewer",
        "run",
        "tz-review-mcp"
      ],
      "env": {}
    }
  }
}
```

*Примечание:* Если в CLI Codex используется команда регистрации:
```bash
codex mcp add tz-review -- uv --directory /Users/zhandos/projects/bcc-tz-reviewer run tz-review-mcp
```

---

## 4. Подключение к Cursor

В Cursor перейдите в **Settings** → **Features** → **MCP** → **+ Add New MCP Server**:

- **Name**: `tz-review`
- **Type**: `command`
- **Command**: `uv --directory /Users/zhandos/projects/bcc-tz-reviewer run tz-review-mcp`

Либо создайте файл конфигурации `.cursor/mcp.json` в корне проекта:

```json
{
  "mcpServers": {
    "tz-review": {
      "command": "uv",
      "args": [
        "--directory",
        "/Users/zhandos/projects/bcc-tz-reviewer",
        "run",
        "tz-review-mcp"
      ]
    }
  }
}
```

---

## 5. Доступные инструменты и сценарий работы

| Инструмент | Назначение |
|---|---|
| `review_tz(path, context_dir, ask)` | Запуск первичного анализа ТЗ (.md, .pdf, .docx), возвращает краткую сводку, не перегружая контекст |
| `get_findings(review_id, severity, category)` | Получение детального списка замечаний с фильтрами |
| `get_questions(review_id)` | Получение списка вопросов к автору ТЗ |
| `answer_questions(review_id, answers)` | Передача ответов на вопросы, повторный прогон и анализ изменений |
| `get_report(review_id)` | Получение полного Markdown-отчета |
| `get_block(review_id, block_id)` | Извлечение исходной цитаты и контекста блока ТЗ |

### Промпт `review-tz`
Для агента доступен стандартный промпт `review-tz`, задающий шаги проведения проверки:
1. Запуск `review_tz`.
2. Вывод сводки и блокирующих вопросов человеку.
3. Передача ответов через `answer_questions`.
4. Демонстрация итогового Markdown-отчета через `get_report`.

---

## 6. Безопасность для контура банка

Сервер только читает документы, аргументы валидируются, повторный вызов безопасен (`review_id`, без побочных эффектов), нет сети и shell, запись только в `.tz-review/`; поэтому его можно отдать агентам через внутренний control plane с OAuth и аудитом. Модель для ядра в банке подключается через OpenAI-совместимый адрес (их внутренняя платформа). Без выдуманных фактов о банке.

