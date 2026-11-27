# Руководство по интеграции с агентными харнессами

Инженер может подключить `tz-review` к любому поддерживаемому харнессу одной правкой конфигурационного файла, заменив плейсхолдер `<REPO>` на абсолютный путь к репозиторию.

---

## 1. Сводная таблица интеграций

| Харнесс | Файл шаблона | Куда положить | Как проверить | Ограничение по времени |
|---|---|---|---|---|
| **Claude Code** | `integrations/claude-code/.mcp.json` | `~/.claude/mcp.json` или `.mcp.json` в корне проекта | `claude` → `/mcp` (статус connected) | По умолчанию (для долгих вызовов см. `wait=false`) |
| **Claude Code (субагент)** | `integrations/claude-code/agents/tz-reviewer.md` | `~/.claude/agents/tz-reviewer.md` или `.claude/agents/` | Запрос в чате: «Вызови субагента tz-reviewer» | Управляется родительским сеансом |
| **Codex CLI** | `integrations/codex/config.toml` | `~/.codex/config.toml` | `codex` → `/mcp` или `codex mcp list` | `timeout = 600` (10 мин, вместо дефолтных 60с) |
| **OpenCode** | `integrations/opencode/opencode.json` | `~/.config/opencode/opencode.json` или в корне проекта | `opencode` → список доступных субагентов | `timeout = 600000` (мс, 10 мин) |
| **Gemini CLI** | `integrations/gemini/gemini.json` | `~/.gemini/settings.json` | `gemini` → `tools` | `timeout = 600` (сек) |
| **Cursor IDE** | `integrations/cursor/mcp.json` | `.cursor/mcp.json` в проекте или настройки Cursor | Cursor Settings → MCP → Green indicator | Таймаут клиента Cursor |

---

## 2. Подробные инструкции и официальная документация

### 2.1 Claude Code
- **Официальная документация:** [Anthropic Claude Code MCP Docs](https://docs.anthropic.com/en/docs/agents-and-tools/claude-code/mcp)
- **Субагенты:** Скопируйте файл `integrations/claude-code/agents/tz-reviewer.md` в папку агентов Claude Code. Субагенту передаются только 6 специализированных инструментов `tz-review`, исключая доступ к bash или посторонним утилитам.

### 2.2 Codex CLI
- **Официальная документация:** [OpenAI Codex CLI Guide](https://developers.openai.com/codex)
- **Настройка таймаута:** Проверка объемных ТЗ через LLM-пайплайн занимает 1–3 минуты. По умолчанию Codex завершает вызов инструмента через 60 секунд. В `config.toml` установлено значение `timeout = 600` (10 минут).
- **Подключение навыка (Skill):**
  ```bash
  mkdir -p ~/.codex/skills
  cp -r <REPO>/skills/tz-review ~/.codex/skills/
  ```

### 2.3 OpenCode
- **Официальная документация:** [OpenCode Configuration Schema](https://opencode.ai/docs/config)
- Шаблон `integrations/opencode/opencode.json` регистрирует одновременно и сервер в секции `mcp.servers`, и изолированного субагента `tz-reviewer` с белым списком инструментов.

### 2.4 Gemini CLI и Cursor
- **Cursor IDE:** [Cursor MCP Documentation](https://docs.cursor.com/context/model-context-protocol). Файл `.cursor/mcp.json` подключается автоматически при открытии проекта.
- **Gemini CLI:** Регистрируется в секции `mcpServers` конфигурационного файла пользователя.

---

## 3. Сетевой режим (Streamable HTTP) с авторизацией

При работе по локальной сети или через корпоративный proxy, MCP-сервер запускается командой:
```bash
TZ_REVIEW_MCP_TOKEN="секретный_токен_длиной_не_менее_32_символов" \
TZ_REVIEW_DOCS_DIR="/path/to/allowed/docs" \
uv run tz-review-mcp --http --port 8765
```

### Подключение сетевого режима в Claude Code:
```json
{
  "mcpServers": {
    "tz-review": {
      "url": "http://127.0.0.1:8765/mcp",
      "headers": {
        "Authorization": "Bearer секретный_токен_длиной_не_менее_32_символов"
      }
    }
  }
}
```

### Подключение сетевого режима в Codex CLI (`config.toml`):
```toml
[mcp_servers.tz-review]
url = "http://127.0.0.1:8765/mcp"
timeout = 600

[mcp_servers.tz-review.headers]
Authorization = "Bearer секретный_токен_длиной_не_менее_32_символов"
```
