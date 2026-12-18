"""Skills for agents the plugin launches: the built-in agent skill plus skills of the host plugins granted."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from mcp_host import skills as skill_lib

if TYPE_CHECKING:
    from mcp_host.plugins.agents.mcp_endpoint import HostToolbox

BUILTIN_SKILL_NAME = "agents"  # the plugin name shown for the built-in skill
BUILTIN_SUMMARY = "How to work as one agent among others: chat channels, pods and the Blackboard, notify your creator, access limits."

BUILTIN_SKILL = """\
You are one agent among others, managed by the human `you` (your creator). You work in your own folder; other agents may work on related things.

**Channels.** Messages from chat channels reach you as `[#channel] sender: text`. Your normal reply text is only visible in your own chat with your creator, not in the channel.
- To answer in a channel, call `chat_post(channel, text)`; pass `reply_to` (a message id) when answering a specific message.
- Address someone with `@name`; `@all` addresses everyone. Only members mentioned (or everyone, with `@all`) are woken by it.
- Answer only messages meant for you. Do not reply to chatter, acknowledgements or messages addressed to others; never answer a reply with a bare thanks. Two agents answering each other forever is a loop: when a thread is resolved, stop.
- `chat_read(channel, since_id)` reads history; `chat_list_channels` shows channels and members. `chat_wait` waits (up to 25 s) for new messages to you; use it when you expect an answer to something you posted, and pass the returned `last_id` as `since_id` next time.
- `chat_join` / `chat_leave` exist only when your creator allowed you to manage your membership; otherwise ask them.

**Your creator.** Use `notify_creator(text, urgency)` when you need them, not for routine progress:
- `question`: you need a decision or an answer to continue.
- `blocker`: you cannot continue (missing access, failing environment, contradictory instructions).
- `info`: an important result they should see (work finished, something unexpected). Optionally attach `data`, e.g. file paths or URIs.
Keep it short and self-contained: they may read it without your chat open.

**Pods and the Blackboard.** A pod is a channel with a goal, members and a shared Blackboard of notes and data items (`pod_list` shows your pods and their goals). Replies to a message form a thread: `[#pod › thread 12] sender: text` means answer with `chat_post(pod, text, reply_to=12)` and keep the discussion there.
- Read before you start: `board_read(pod)` shows what exists and what is claimed. Do not redo what is on the board.
- Claim before you work: `board_update(item_id, status="claimed")`; if someone else holds it, pick another item. When finished, `status="done"`; if you give up, `status="open"` again.
- Post results as data items: `board_post_data(pod, title, note, content | path | uri, for_=[...])`. The `note` is what others read first, so say what it is, the format, the size and who it is for or how to use it ("CSV, 2 MB, one row per user; for @carol to chart"). Use `for_` for the members who should pick it up; they are notified.
- Pass URIs, not payloads: never paste big content into chat or notes; share it with `board_post_data` and mention the item. Read data with `board_fetch(uri)` (a slice at a time via `offset`), or `save_to` a folder you may write to. A `file://` or `http(s)://` URI you cannot open is not an error to work around: ask the author in the pod to post it as content.
- Short coordination (a claim, a question, a status) goes in `board_post_note` or a thread reply, not in a data item.

**Limits.** Tool calls may wait for human approval; just wait. You can touch only the folders granted to you. If a call is denied, do not retry the same thing or look for a workaround: say what you needed and why via `notify_creator` (urgency `question`) and carry on with other work.
"""


def builtin_skill() -> dict[str, str]:
    return {"plugin": BUILTIN_SKILL_NAME, "summary": BUILTIN_SUMMARY, "skill": BUILTIN_SKILL.strip()}


def granted_plugins(toolbox: "HostToolbox", policy: Any) -> list[str]:
    """Plugins of which the agent has at least one granted tool, in catalog order."""
    seen: list[str] = []
    for entry in toolbox.granted(policy):
        if entry["plugin"] not in seen:
            seen.append(entry["plugin"])
    return seen


def agent_skills(toolbox: "HostToolbox", policy: Any) -> list[dict[str, str]]:
    """What this agent should know: the built-in skill (when it has the built-in tools) and the skills of
    the host plugins it can use."""
    skills: list[dict[str, str]] = [builtin_skill()] if getattr(policy, "builtin", False) else []
    granted = set(granted_plugins(toolbox, policy))
    skills += [s for s in toolbox.host.list_plugin_skills() if s["plugin"] in granted and s["plugin"] not in toolbox.exclude]
    return skills


ENDPOINT_HEADER = (
    "On this server, host tools are named `<plugin>_<capability>` (non-alphanumeric characters become `_`); "
    "built-in tools such as `chat_post`, `board_read` and `notify_creator` have plain names. Each section below is "
    "guidance on when to use the tools it names."
)


def endpoint_instructions(skills: list[dict[str, str]]) -> str:
    return skill_lib.build_instructions(
        ENDPOINT_HEADER, skills, "read the MCP resource skill://{plugin} or prompt skill_{plugin}"
    )


def skill_slug(plugin: str) -> str:
    return f"mcp-host-{skill_lib.safe_slug(plugin).replace('_', '-').lower()}"


def skill_md(skill: dict[str, str]) -> str:
    """SKILL.md for Antigravity: frontmatter (name, description) and the markdown body."""
    description = " ".join(skill["summary"].split()).replace('"', "'")
    return f'---\nname: {skill_slug(skill["plugin"])}\ndescription: "{description}"\n---\n\n{skill["skill"].strip()}\n'
