"""Plugin skills as MCP content: server `instructions`, prompts and resources.

A skill is {plugin, summary, skill} (see MCPHost.list_plugin_skills). The same helpers serve the host's
own MCP server and the per-agent endpoint of the agents plugin.
"""
from __future__ import annotations

import re
from typing import Any

MAX_INSTRUCTIONS_CHARS = 12000
_BAD = re.compile(r"[^a-zA-Z0-9_-]")


def safe_slug(name: str) -> str:
    return _BAD.sub("_", name)


def build_instructions(
    header: str, skills: list[dict[str, str]], more_hint: str, limit: int = MAX_INSTRUCTIONS_CHARS
) -> str:
    """header + one `## <plugin>` section per skill. Past `limit` characters the remaining skills are
    only listed, with `more_hint` (a format string taking {plugin}) saying how to fetch each one."""
    if not skills:
        return ""
    parts = [header.strip()]
    used = len(parts[0])
    listed: list[dict[str, str]] = []
    for item in skills:
        section = f"## {item['plugin']}\n{item['skill'].strip()}"
        if used + len(section) + 2 > limit and parts:
            listed.append(item)
            continue
        parts.append(section)
        used += len(section) + 2
    if listed:
        lines = ["## More skills (not inlined)"]
        lines += [f"- {i['plugin']}: {i['summary']} -> {more_hint.format(plugin=i['plugin'])}" for i in listed]
        parts.append("\n".join(lines))
    return "\n\n".join(parts)


def prompt_name(plugin: str) -> str:
    return f"skill_{safe_slug(plugin)}"


def prompts_list(skills: list[dict[str, str]]) -> dict[str, Any]:
    return {"prompts": [
        {"name": prompt_name(s["plugin"]), "description": s["summary"], "arguments": []} for s in skills
    ]}


def prompt_get(skills: list[dict[str, str]], name: Any) -> dict[str, Any] | None:
    for s in skills:
        if name == prompt_name(s["plugin"]):
            return {
                "description": s["summary"],
                "messages": [{"role": "user", "content": {"type": "text", "text": s["skill"]}}],
            }
    return None


def resources_list(skills: list[dict[str, str]]) -> dict[str, Any]:
    return {"resources": [
        {"uri": f"skill://{s['plugin']}", "name": f"{s['plugin']} skill", "description": s["summary"],
         "mimeType": "text/markdown"} for s in skills
    ]}


def resource_read(skills: list[dict[str, str]], uri: Any) -> dict[str, Any] | None:
    for s in skills:
        if uri == f"skill://{s['plugin']}":
            return {"contents": [{"uri": uri, "mimeType": "text/markdown", "text": s["skill"]}]}
    return None
