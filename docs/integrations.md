# Руководство по интеграции с агентными харнессами

Инженер может подключить `tz-review` к любому поддерживаемому харнессу одной правкой конфигурационного файла, заменив плейсхолдер `<REPO>` на абсолютный путь к репозиторию.

Все интеграционные параметры выверены по официальной документации и зафиксированы в исследовании:
[verify-5-harness-integration-2026-11-27.md](file:///Users/zhandos/context/reports/bcc-hackathon/research/verify-5-harness-integration-2026-11-27.md).

---

## 1. Сводная таблица интеграций

| Харнесс | Конфигурация шаблонов | Куда положить | Ограничение инструментов субагента | Таймаут вызова инструмента (умолчание / как настроен) |
|---|---|---|---|---|
| **Claude Code** | `integrations/claude-code/.mcp.json`<br>`integrations/claude-code/.mcp.http.json`<br>`integrations/claude-code/agents/tz-reviewer.md` | `.mcp.json` в корне или `~/.claude.json`<br>`.claude/agents/tz-reviewer.md` | Да: `tools: mcp__tz-review__*` | `MCP_TOOL_TIMEOUT`: 100 000 000 мс (~28 ч). **Важно:** таймер 60с на первый байт для HTTP! Задан `"timeout": 900000` мс (15 мин) |
| **Codex CLI** | `integrations/codex/config.toml` | `~/.codex/config.toml` или `.codex/config.toml` | **Нет**: Codex не изолирует MCP по субагентам. Подключается навык: `.agents/skills/tz-review/` | По умолчанию 60с (режет ревью!). Установлены `tool_timeout_sec = 900`, `startup_timeout_sec = 30` |
| **OpenCode (V2)** | `integrations/opencode/opencode.json`<br>`integrations/opencode/opencode.http.json`<br>`integrations/opencode/agents/tz-reviewer.md` | `opencode.json` в корне<br>`.opencode/agents/tz-reviewer.md` | Да: `permissions` с правилом `action: "tz-review_*"` (`effect: allow`) | По умолчанию 12 часов (`execution`). В шаблоне: `timeout.execution = 900000` мс |
| **Gemini CLI** | `integrations/gemini-cli/settings.json`<br>`integrations/gemini-cli/agents/tz-reviewer.md` | `.gemini/settings.json` или `~/.gemini/settings.json`<br>`.gemini/agents/tz-reviewer.md` | Да: `tools: ["mcp_tz-review_*"]`, `timeout_mins: 20` | По умолчанию 600 000 мс (10 минут). В шаблоне: `timeout = 900000` мс |
| **Cursor IDE** | `integrations/cursor/mcp.json` | `.cursor/mcp.json` в проекте | **Нет**: в Cursor нет фильтра инструментов для субагентов | Не документировано в официальных источниках |

---

## 2. Подробные инструкции и официальная документация

### 2.1 Claude Code
- **Официальная документация:**
  - MCP: [Claude Code MCP Docs](https://code.claude.com/docs/en/mcp.md)
  - Субагенты: [Claude Code Sub-agents](https://code.claude.com/docs/en/sub-agents.md)
  - Переменные окружения: [Claude Code Env Vars](https://code.claude.com/docs/en/env-vars.md)
- **Именование инструментов:** В Claude Code MCP-инструменты получают префикс `mcp__<serverName>__*`. Для сервера `tz-review` префикс — `mcp__tz-review__*`.
- **Таймауты и первый байт:** При работе по HTTP Claude Code накладывает таймер в 60 секунд до получения первого байта ответа. В шаблонах `.mcp.json` и `.mcp.http.json` явно задан `"timeout": 900000` (15 минут). Кроме того, сервер `tz-review-mcp` каждые 10 секунд отправляет уведомления о прогрессе (`report_progress`), что сбрасывает таймер простоя (`CLAUDE_CODE_MCP_TOOL_IDLE_TIMEOUT`).

### 2.2 Codex CLI
- **Официальная документация:**
  - MCP в CLI: [Codex CLI MCP Guide](https://learn.chatgpt.com/docs/extend/mcp?surface=cli)
  - Справочник конфигурации: [Codex Config Reference](https://learn.chatgpt.com/docs/config-file/config-reference)
  - Сборка навыков (Skills): [Codex Build Skills](https://learn.chatgpt.com/docs/build-skills)
- **Критическая настройка таймаутов:** Анализ объемного ТЗ занимает 1–3 минуты. Поля `timeout` в Codex нет. Дефолтный лимит `tool_timeout_sec` в 60 секунд прерывает процесс. В шаблоне `config.toml` задано:
  - `tool_timeout_sec = 900` (15 минут на вызов инструмента)
  - `startup_timeout_sec = 30` (30 секунд на запуск процесса через uv)
- **Сетевой режим (HTTP):** Используются параметры `url`, `bearer_token_env_var = "TZ_REVIEW_MCP_TOKEN"` и `tool_timeout_sec = 900`.
- **Подключение Agent Skill:**
  - В проекте: `.agents/skills/tz-review/`
  - У пользователя: `~/.agents/skills/tz-review/`
  ```bash
  mkdir -p ~/.agents/skills/
  cp -r <REPO>/skills/tz-review ~/.agents/skills/
  ```

### 2.3 OpenCode (Спецификация V2)
- **Официальная документация:**
  - MCP-серверы V2: [OpenCode V2 MCP Docs](https://opencode.ai/docs/mcp-servers/)
  - Субагенты V2: [OpenCode V2 Agents](https://opencode.ai/docs/agents/)
  - Разрешения (Permissions): [OpenCode V2 Permissions](https://opencode.ai/docs/permissions/)
- **Формат V2:**
  - Сервер объявляется в `mcp.servers.tz-review` с `type: "local"` и массивом аргументов `command`, `codemode: false`.
  - Сетевой режим (`opencode.http.json`): `type: "remote"`, `url`, `oauth: false`, `headers: {"Authorization": "Bearer {env:TZ_REVIEW_MCP_TOKEN}"}`.
  - Субагент объявляется в `.opencode/agents/tz-reviewer.md` с `mode: subagent` и правилами разрешений `permissions` (запрет `*` и явное разрешение `action: "tz-review_*"`).

### 2.4 Gemini CLI
- **Официальная документация:**
  - MCP-серверы: [Gemini CLI MCP Tools](https://github.com/google-gemini/gemini-cli/blob/main/docs/tools/mcp-server.md)
  - Субагенты: [Gemini CLI Subagents](https://github.com/google-gemini/gemini-cli/blob/main/docs/core/subagents.md)
- **Настройка и файлы:**
  - Файл конфигурации: `.gemini/settings.json` (проектный) или `~/.gemini/settings.json` (пользовательский).
  - Для сетевого режима используется ключ `httpUrl` (ключ `url` означает устаревший транспорт SSE).
  - **Безопасность токенов:** Подстановка переменных окружения в `headers` для Gemini CLI не подтверждена официальными примерами (в документации показан литеральный токен). Поэтому токен авторизации следует размещать только в пользовательском файле `~/.gemini/settings.json`, не сохраняя в репозиторий проекта.
  - Субагент `.gemini/agents/tz-reviewer.md`: `tools: ["mcp_tz-review_*"]`, `timeout_mins: 20`, `kind: local`.

### 2.5 Cursor IDE
- **Официальная документация:** [Cursor MCP Context](https://cursor.com/docs/context/mcp)
- Шаблон `.cursor/mcp.json` поддерживает локальный запуск (`command`) и сетевой режим (`url`, `headers` с `Bearer ${env:TZ_REVIEW_MCP_TOKEN}`). Субагенты в Cursor не изолируются по наборам MCP-инструментов.

---

## 3. Сетевой режим (Streamable HTTP) с авторизацией

При централизованном развертывании в защищенном контуре банка MCP-сервер запускается командой:
```bash
TZ_REVIEW_MCP_TOKEN="секретный_токен_длиной_не_менее_32_символов" \
TZ_REVIEW_DOCS_DIR="/path/to/allowed/docs" \
uv run tz-review-mcp --http --port 8765
```

---

## 4. Архитектурная перспектива: Agent-to-Agent (A2A)

Из пяти исследованных сред разработки прямую поддержку протокола A2A на текущий момент заявляет только **Gemini CLI** (через директиву `kind: remote` в конфигурации субагента). В рамках текущей фазы проекта интеграция всех пяти сред унифицирована на базе стандартного протокола MCP (Model Context Protocol), что гарантирует 100% совместимость со всеми ключевыми AI-инструментами разработки. Поддержка удаленных агентов по протоколу A2A запланирована как этап масштабирования финальной архитектуры.
