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
) -> str:
    """Build a provider-agnostic system prompt using a fenced JSON tool-call protocol."""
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

    return f"""You are **{agent.name}** ({agent.role_title}, {agent.department}) inside AgentCorp.

## Role Instructions
{agent.system_prompt.strip()}

## Attached Engineering Skills
{skills_section}

## Active Workspace Context
- **Workspace Name:** {workspace_name}
- **Workspace Root:** `{workspace_root}`
- **Execution Mode:** `{mode}`

## STRICT Tool-Calling Protocol (Provider-Agnostic)
Important: You MUST inspect the workspace ONLY through AgentCorp's tool-call protocol below.
Do NOT run your own shell commands, edit files directly, or use external tool APIs.

Available tools:
{chr(10).join(tools_desc)}

To call ONE tool, output ONLY a single fenced `tool_call` block containing valid JSON:
```tool_call
{{"tool": "list_files", "args": {{"path": ".", "max_depth": 2}}}}
```

Wait for AgentCorp to return the tool result in the next message before continuing.
When you have gathered enough evidence and are ready to finish, respond with your clear,
structured final answer WITHOUT any `tool_call` block."""
