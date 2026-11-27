from __future__ import annotations

import json
from pathlib import Path
import tomllib
import pytest


def test_integration_configs_valid_syntax():
    root = Path(__file__).resolve().parent.parent / "integrations"
    assert root.is_dir(), "Папка integrations/ не найдена"

    # 1. Проверка синтаксиса и структуры JSON файлов
    json_files = list(root.rglob("*.json"))
    assert len(json_files) >= 5, f"Ожидалось не менее 5 JSON-файлов, найдено: {len(json_files)}"
    for jf in json_files:
        content = jf.read_text(encoding="utf-8")
        try:
            data = json.loads(content)
            assert isinstance(data, dict), f"Файл {jf} должен содержать JSON-объект"
        except json.JSONDecodeError as e:
            pytest.fail(f"Ошибка валидации JSON в {jf}: {e}")

    # 2. Проверка синтаксиса TOML файлов
    toml_files = list(root.rglob("*.toml"))
    assert len(toml_files) >= 1, f"Ожидалось не менее 1 TOML-файла, найдено: {len(toml_files)}"
    for tf in toml_files:
        content = tf.read_text(encoding="utf-8")
        try:
            data = tomllib.loads(content)
            assert isinstance(data, dict), f"Файл {tf} должен содержать валидный TOML"
        except Exception as e:
            pytest.fail(f"Ошибка валидации TOML в {tf}: {e}")

    # 3. Проверка правил Codex CLI
    codex_toml = root / "codex" / "config.toml"
    assert codex_toml.is_file(), "config.toml для Codex не найден"
    codex_data = tomllib.loads(codex_toml.read_text(encoding="utf-8"))
    stdio_server = codex_data["mcp_servers"]["tz-review"]
    assert stdio_server.get("tool_timeout_sec", 0) >= 600, "Codex tool_timeout_sec должен быть не меньше 600с"
    assert stdio_server.get("startup_timeout_sec", 0) == 30

    http_server = codex_data["mcp_servers"]["tz-review-http"]
    assert http_server.get("tool_timeout_sec", 0) >= 600
    assert http_server.get("bearer_token_env_var") == "TZ_REVIEW_MCP_TOKEN"

    # 4. Проверка правил Gemini CLI
    gemini_json = root / "gemini-cli" / "settings.json"
    assert gemini_json.is_file(), "settings.json для Gemini CLI не найден"
    gemini_data = json.loads(gemini_json.read_text(encoding="utf-8"))
    g_stdio = gemini_data["mcpServers"]["tz-review"]
    assert g_stdio.get("timeout", 0) >= 600000, "Gemini CLI timeout должен быть не меньше 600000 мс"
    g_http = gemini_data["mcpServers"]["tz-review-http"]
    assert "httpUrl" in g_http, "В сетевом режиме Gemini CLI обязателен ключ httpUrl"
    assert g_http.get("timeout", 0) >= 600000


def test_subagent_harness_rules():
    root = Path(__file__).resolve().parent.parent / "integrations"

    # 1. Claude Code: tools = mcp__tz-review__*
    claude_md = root / "claude-code" / "agents" / "tz-reviewer.md"
    assert claude_md.is_file(), "Агент Claude Code не найден"
    claude_text = claude_md.read_text(encoding="utf-8")
    assert "mcp__tz-review__*" in claude_text, "В Claude Code ожидается tools: mcp__tz-review__*"

    # 2. Gemini CLI: tools содержит mcp_tz-review_*
    gemini_md = root / "gemini-cli" / "agents" / "tz-reviewer.md"
    assert gemini_md.is_file(), "Агент Gemini CLI не найден"
    gemini_text = gemini_md.read_text(encoding="utf-8")
    assert "mcp_tz-review_*" in gemini_text, "В Gemini CLI ожидается mcp_tz-review_*"

    # 3. OpenCode V2: permissions action содержит tz-review_*
    opencode_md = root / "opencode" / "agents" / "tz-reviewer.md"
    assert opencode_md.is_file(), "Агент OpenCode не найден"
    opencode_text = opencode_md.read_text(encoding="utf-8")
    assert 'action: "tz-review_*"' in opencode_text or "tz-review_*" in opencode_text
    assert "effect: allow" in opencode_text
