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

    json_files = list(root.rglob("*.json"))
    assert len(json_files) >= 4, f"Ожидалось не менее 4 JSON-файлов, найдено: {len(json_files)}"
    for jf in json_files:
        content = jf.read_text(encoding="utf-8")
        try:
            data = json.loads(content)
            assert isinstance(data, dict), f"Файл {jf} должен содержать JSON-объект"
        except json.JSONDecodeError as e:
            pytest.fail(f"Ошибка валидации JSON в {jf}: {e}")

    toml_files = list(root.rglob("*.toml"))
    assert len(toml_files) >= 1, f"Ожидалось не менее 1 TOML-файла, найдено: {len(toml_files)}"
    for tf in toml_files:
        content = tf.read_text(encoding="utf-8")
        try:
            data = tomllib.loads(content)
            assert isinstance(data, dict), f"Файл {tf} должен содержать валидный TOML"
        except Exception as e:
            pytest.fail(f"Ошибка валидации TOML в {tf}: {e}")


@pytest.mark.anyio
async def test_subagent_tool_names_match_server():
    tools = await server.list_tools()
    server_tool_names = set(t.name for t in tools)

    # 1. Проверяем Claude Code agent
    claude_agent_md = Path("integrations/claude-code/agents/tz-reviewer.md")
    assert claude_agent_md.is_file()
    md_text = claude_agent_md.read_text(encoding="utf-8")
    for tool_name in server_tool_names:
        assert tool_name in md_text, f"Инструмент '{tool_name}' отсутствует в {claude_agent_md}"

    # 2. Проверяем OpenCode config
    opencode_json = Path("integrations/opencode/opencode.json")
    assert opencode_json.is_file()
    opencode_data = json.loads(opencode_json.read_text(encoding="utf-8"))
    agent_tools = opencode_data["subagents"]["tz-reviewer"]["tools"]
    assert set(agent_tools) == server_tool_names, (
        f"Список инструментов субагента в OpenCode {agent_tools} не совпадает с сервером {server_tool_names}"
    )
