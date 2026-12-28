"""Tests for declarative YAML agent loader, Markdown skill loader, and registry API."""

from __future__ import annotations

from pathlib import Path

import pytest
from httpx import AsyncClient

from app.engine.agent_loader import AgentLoader

REPO_ROOT = Path(__file__).resolve().parents[2]
EXPECTED_AGENTS = {
    "planner",
    "ui_designer",
    "db_architect",
    "code_reviewer",
    "security_auditor",
}
EXPECTED_SKILLS = {
    "clean_ui_guidelines",
    "relational_db_design",
    "owasp_security_checklist",
}


def test_load_all_sample_agents_and_skills() -> None:
    """All 5 sample agents and 3 skills should parse cleanly with valid cross-references."""
    loader = AgentLoader(
        agents_dir=REPO_ROOT / "agents",
        skills_dir=REPO_ROOT / "skills",
    )
    agents, skills = loader.reload()

    assert {agent.slug for agent in agents} == EXPECTED_AGENTS
    assert {skill.slug for skill in skills} == EXPECTED_SKILLS
    assert loader.warnings == []

    for agent in agents:
        assert agent.name.strip()
        assert agent.role_title.strip()
        assert agent.department.strip()
        assert agent.preferred_pool.strip()
        assert len(agent.allowed_tools) > 0
        assert len(agent.system_prompt) > 80

    for skill in skills:
        assert skill.name.strip()
        assert skill.description.strip()
        assert "- [ ]" in skill.content


@pytest.mark.asyncio
async def test_registry_api_endpoints(client: AsyncClient) -> None:
    """Registry endpoints should return all loaded agents and skills."""
    agents_resp = await client.get("/api/v1/agents")
    assert agents_resp.status_code == 200
    agents_data = agents_resp.json()
    assert agents_data["count"] == 5
    assert {item["slug"] for item in agents_data["agents"]} == EXPECTED_AGENTS

    skills_resp = await client.get("/api/v1/skills")
    assert skills_resp.status_code == 200
    skills_data = skills_resp.json()
    assert skills_data["count"] == 3
    assert {item["slug"] for item in skills_data["skills"]} == EXPECTED_SKILLS
