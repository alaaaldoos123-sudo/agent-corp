"""Prompt compiler injecting Agent Persona, Skills, Workspace metadata, and Tool protocol."""

from __future__ import annotations

from typing import Literal

from app.schemas.agent import AgentDefinition, SkillDefinition

RunMode = Literal["read_only", "safe_review"]


def compile_agent_system_prompt(
    *,
    agent: AgentDefinition,
    skills: list[SkillDefinition],
    workspace_name: str,
    workspace_root: str,
    mode: RunMode,
    workspace_tree: str | None = None,
    extra_instructions: str | None = None,
    allow_tools: bool = True,
) -> str:
    """Build a provider-agnostic system prompt using a plain-text host relay protocol."""
    skill_blocks: list[str] = []
    for skill in skills:
        skill_blocks.append(
            f"#### Skill: {skill.name} (`{skill.slug}`)\n{skill.content.strip()}"
        )
    skills_section = (
        "\n\n".join(skill_blocks)
        if skill_blocks
        else "(No additional skills attached.)"
    )

    tools_desc = [
        '- `list_files`: `{"path": ".", "max_depth": 3}` — list files/folders in the workspace.',
        (
            '- `read_file`: `{"path": "README.md", "start_line": 1, "end_line": 200}` — '
            "read numbered lines."
        ),
        (
            '- `search_code`: `{"query": "FastAPI", "path": ".", "max_results": 40}` — '
            "search text/regex."
        ),
    ]
    if mode == "safe_review":
        tools_desc.append(
            '- `propose_file_change`: `{"path": "path/to/file", "content": "full file text", '
            '"summary": "short reason"}` — stage a diff for human review (does NOT write to disk).'
        )
    else:
        tools_desc.append(
            "- `propose_file_change` is DISABLED in `read_only` mode. "
            "Report recommendations in text."
        )

    snapshot_section = ""
    if workspace_tree and workspace_tree.strip():
        snapshot_section = (
            "\n\n## Workspace Snapshot (Top-Level Files)\n"
            "The host orchestrator pre-loaded this directory snapshot from the workspace:\n"
            f"```\n{workspace_tree.strip()}\n```"
        )

    extra_section = ""
    if extra_instructions and extra_instructions.strip():
        extra_section = (
            f"\n\n## Additional Orchestration Instructions\n{extra_instructions.strip()}"
        )

    if allow_tools:
        protocol_section = f"""## Plain-Text Host Relay Protocol (Provider-Agnostic)
CRITICAL: `list_files`, `read_file`, `search_code`, and `propose_file_change` are **NOT native
function-calling tools** in your CLI runtime.
- Do NOT look for them in your native tool registry.
- Do NOT refuse or say "tools are unavailable" / "I don't have access".
- Do NOT invoke your own built-in shell or filesystem tools.

You are communicating over plain text with an **external host orchestrator (AgentCorp)** that
parses your text reply. Whenever you need to inspect the workspace or propose a file change,
simply **print** a single plain-text Markdown fenced block labeled `tool_call` containing valid
JSON and stop immediately. The external host will automatically execute that request against the
workspace and send you the file contents in the very next turn.

Supported relay actions:
{chr(10).join(tools_desc)}

Example — print ONLY this single block and stop:
```tool_call
{{"tool": "read_file", "args": {{"path": "README.md", "start_line": 1, "end_line": 120}}}}
```

Wait for AgentCorp to return the tool result in the next message before continuing.
When you have gathered enough evidence and are ready to finish, respond with your clear,
structured final answer WITHOUT any `tool_call` block."""
    else:
        protocol_section = (
            "## Response Mode\n"
            "No tools are needed or available in this synthesis step. "
            "Respond directly with your clear, structured final Markdown answer."
        )

    return f"""You are **{agent.name}** ({agent.role_title}, {agent.department}) inside AgentCorp.

## Role Instructions
{agent.system_prompt.strip()}

## Attached Engineering Skills
{skills_section}

## Active Workspace Context
- **Workspace Name:** {workspace_name}
- **Workspace Root:** `{workspace_root}`
- **Execution Mode:** `{mode}`{snapshot_section}{extra_section}

{protocol_section}"""
