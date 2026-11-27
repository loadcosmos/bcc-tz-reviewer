from __future__ import annotations

import asyncio
import json
from pathlib import Path
import tomllib
import pytest

from tz_review.mcp_server import server


def test_integration_configs_valid_syntax():
    root = Path(__file__).resolve().parent.parent / "integrations"
    assert root.is_dir(), "Папка integrations/ не найдена"

    # Проверка JSON файлов
    json_files = list(root.rglob("*.json"))
    assert len(json_files) >= 4, f"Ожидалось не менее 4 JSON-файлов, найдено: {len(json_files)}"
    for jf in json_files:
        content = jf.read_text(encoding="utf-8")
        try:
            data = json.loads(content)
            assert isinstance(data, dict), f"Файл {jf} должен содержать JSON-объект"
        except json.JSONDecodeError as e:
            pytest.fail(f"Ошибка валидации JSON в {jf}: {e}")

    # Проверка TOML файлов
    toml_files = list(root.rglob("*.toml"))
    assert len(toml_files) >= 1, f"Ожидалось не менее 1 TOML-файла, найдено: {len(toml_files)}"
    for tf in toml_files:
        content = tf.read_text(encoding="utf-8")
        try:
            data = tomllib.loads(content)
            assert isinstance(data, dict), f"Файл {tf} должен содержать валидный TOML"
            # Проверяем специфичные для Codex параметры таймаутов
            if "codex" in str(tf):
                server_cfg = data.get("mcp_servers", {}).get("tz-review", {})
                assert server_cfg.get("tool_timeout_sec") == 900, "Codex config должен иметь tool_timeout_sec = 900"
                assert server_cfg.get("startup_timeout_sec") == 30, "Codex config должен иметь startup_timeout_sec = 30"
        except Exception as e:
            pytest.fail(f"Ошибка валидации TOML в {tf}: {e}")


@pytest.mark.anyio
async def test_subagent_tool_names_match_server():
    tools = await server.list_tools()
    server_tool_names = set(t.name for t in tools)
    assert len(server_tool_names) == 6

    # 1. Проверяем Claude Code agent (формат mcp__tz-review__*)
    claude_agent_md = Path("integrations/claude-code/agents/tz-reviewer.md")
    assert claude_agent_md.is_file()
    md_text = claude_agent_md.read_text(encoding="utf-8")
    assert "mcp__tz-review__*" in md_text
    for tool_name in server_tool_names:
        assert f"mcp__tz-review__{tool_name}" in md_text

    # 2. Проверяем Gemini CLI agent (формат mcp_tz-review_*)
    gemini_agent_md = Path("integrations/gemini/agents/tz-reviewer.md")
    assert gemini_agent_md.is_file()
    gemini_text = gemini_agent_md.read_text(encoding="utf-8")
    assert "mcp_tz-review_*" in gemini_text
    for tool_name in server_tool_names:
        assert f"mcp_tz-review_{tool_name}" in gemini_text

    # 3. Проверяем OpenCode V2 agent (permissions action tz-review_*)
    opencode_agent_md = Path("integrations/opencode/agents/tz-reviewer.md")
    assert opencode_agent_md.is_file()
    opencode_text = opencode_agent_md.read_text(encoding="utf-8")
    assert "tz-review_*" in opencode_text
