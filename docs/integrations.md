# Руководство по интеграции с агентными харнессами

Инженер может подключить `tz-review` к любому поддерживаемому харнессу одной правкой конфигурационного файла, заменив плейсхолдер `<REPO>` на абсолютный путь к репозиторию.

Все интеграционные параметры выверены по официальной документации и зафиксированы в исследовании:
[verify-5-harness-integration-2026-11-27.md](file:///Users/zhandos/context/reports/bcc-hackathon/research/verify-5-harness-integration-2026-11-27.md).

---

## 1. Сводная таблица интеграций

| Харнесс | Конфигурация | Куда положить | Ограничение инструментов субагента | Таймаут вызова инструмента (умолчание / как поднять) |
|---|---|---|---|---|
| **Claude Code** | `integrations/claude-code/.mcp.json`<br>`integrations/claude-code/agents/tz-reviewer.md` | `.mcp.json` в корне или `~/.claude.json`<br>`.claude/agents/tz-reviewer.md` | Да: `tools: ["mcp__tz-review__*"]` или перечисление `mcp__tz-review__<tool>` | `MCP_TOOL_TIMEOUT`: 100 000 000 мс (~28 ч). **Важно:** таймер 60с на первый байт для HTTP! Задавать `"timeout": 900000` в конфиге сервера |
| **Codex CLI** | `integrations/codex/config.toml` | `~/.codex/config.toml` или `.codex/config.toml` | **Нет**: Codex не изолирует MCP по субагентам. Рекомендуется подключать навык `skills/tz-review` | По умолчанию 60с (режет ревью!). Установить `tool_timeout_sec = 900`, `startup_timeout_sec = 30` |
| **OpenCode (V2)** | `integrations/opencode/opencode.json`<br>`integrations/opencode/agents/tz-reviewer.md` | `opencode.json` в корне<br>`.opencode/agents/tz-reviewer.md` | Да: `permissions: [{ action: "tz-review_*" }]` | `mcp.timeout.execution`: 12 часов (43 200 000 мс) по умолчанию |
| **Gemini CLI** | `integrations/gemini/gemini.json`<br>`integrations/gemini/agents/tz-reviewer.md` | `.gemini/settings.json` или `~/.gemini/settings.json`<br>`.gemini/agents/tz-reviewer.md` | Да: `tools: ["mcp_tz-review_*"]` или перечисление `mcp_tz-review_<tool>` | По умолчанию 600 000 мс (10 минут), поле `timeout` (мс) |
| **Cursor IDE** | `integrations/cursor/mcp.json` | `.cursor/mcp.json` в проекте | **Нет**: в Cursor нет фильтра инструментов для субагентов | Не документировано в официальных источниках |

---

## 2. Подробные инструкции и официальная документация

### 2.1 Claude Code
- **Официальная документация:**
  - MCP: [Claude Code MCP Docs](https://code.claude.com/docs/en/mcp.md)
  - Субагенты: [Claude Code Sub-agents](https://code.claude.com/docs/en/sub-agents.md)
  - Переменные окружения: [Claude Code Env Vars](https://code.claude.com/docs/en/env-vars.md)
- **Именование инструментов:** В Claude Code MCP-инструменты получают префикс `mcp__<serverName>__<toolName>`. Для сервера `tz-review` префикс — `mcp__tz-review__*`.
- **Таймауты и первый байт:** При работе по HTTP Claude Code накладывает таймер в 60 секунд до получения первого байта ответа. В шаблоне `.mcp.json` явно задан `"timeout": 900000` (15 минут). Кроме того, сервер `tz-review-mcp` каждые 10 секунд отправляет уведомления о прогрессе (`report_progress`), что сбрасывает таймер простоя (`CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`).

### 2.2 Codex CLI
- **Официальная документация:**
  - MCP в CLI: [Codex CLI MCP Guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
  - Конфигурация: [Codex Config Reference](https://learn.chatgpt.com/docs/config-file/config-reference)
  - Субагенты: [Codex Subagents](https://learn.chatgpt.com/docs/agent-configuration/subagents)
- **Критическая настройка таймаутов:** Анализ объемного ТЗ занимает 1–3 минуты. Дефолтный лимит Codex в 60 секунд прерывает процесс с ошибкой. В шаблоне `config.toml` задано:
  - `tool_timeout_sec = 900` (15 минут на вызов инструмента)
  - `startup_timeout_sec = 30` (30 секунд на запуск процесса через uv)
- **Ограничение субагентов:** Codex не поддерживает ограничение видимости MCP-инструментов в `.codex/agents/*.toml`. Рекомендуется использовать Agent Skill:
  ```bash
  mkdir -p ~/.codex/skills
  cp -r <REPO>/skills/tz-review ~/.codex/skills/
  ```

### 2.3 OpenCode (Спецификация V2)
- **Официальная документация:**
  - MCP-серверы V2: [OpenCode V2 MCP Docs](https://opencode.ai/docs/mcp-servers/)
  - Субагенты V2: [OpenCode V2 Agents](https://opencode.ai/docs/agents/)
- **Формат V2:** Конфигурация использует актуальную схему OpenCode V2:
  - Серверы объявляются в объекте `mcp.servers.tz-review` с `type: "local"` и массивом аргументов `command`.
  - Субагент объявляется в `.opencode/agents/tz-reviewer.md` с `mode: subagent` и правилом разрешений `permissions: [{ action: "tz-review_*" }]`.

### 2.4 Gemini CLI
- **Официальная документация:**
  - MCP-серверы: [Gemini CLI MCP Tools](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md)
  - Субагенты: [Gemini CLI Subagents](https://github.com/google-gemini/gemini-cli/blob/main/docs/core/subagents.md)
- **Именование инструментов:** Инструменты именуются с одиночным подчеркиванием: `mcp_<serverName>_<toolName>`. Для сервера `tz-review` маска — `mcp_tz-review_*`.
- **Таймаут:** Значение задается в миллисекундах (`"timeout": 600000` = 10 минут).

### 2.5 Cursor IDE
- **Официальная документация:** [Cursor MCP Context](https://cursor.com/docs/context/mcp)
- Шаблон `.cursor/mcp.json` подключается при открытии рабочей области. В Cursor субагенты не изолируются по MCP-инструментам, а таймаут вызова инструмента определяется внутренним клиентом.

---

## 3. Сетевой режим (Streamable HTTP) с авторизацией

При централизованном развертывании в контуре банка MCP-сервер запускается в режиме Streamable HTTP:
```bash
TZ_REVIEW_MCP_TOKEN="секретный_токен_длиной_не_менее_32_символов" \
TZ_REVIEW_DOCS_DIR="/path/to/allowed/docs" \
uv run tz-review-mcp --http --port 8765
```

### Подключение в Claude Code (HTTP):
```json
{
  "mcpServers": {
    "tz-review": {
      "type": "http",
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer ${TZ_REVIEW_MCP_TOKEN}"
      },
      "timeout": 900000
    }
  }
}
```

### Подключение в Codex CLI (`config.toml` HTTP):
```toml
[mcp_servers.tz-review]
url = "http://127.0.0.1:8765/mcp"
bearer_token_env_var = "TZ_REVIEW_MCP_TOKEN"
startup_timeout_sec = 30
tool_timeout_sec = 900
```

---

## 4. Архитектурная перспектива: Agent-to-Agent (A2A)

Из пяти исследованных сред разработки прямую поддержку протокола A2A на текущий момент заявляет только **Gemini CLI** (через директиву `kind: remote` в конфигурации субагента). В рамках текущей фазы проекта интеграция всех сред унифицирована на базе стандартного протокола MCP (Model Context Protocol), что гарантирует 100% совместимость со всеми ключевыми AI-инструментами разработки. Поддержка удаленных агентов по протоколу A2A запланирована как этап масштабирования финальной архитектуры.
