"""Declarative YAML/Markdown loader for `/agents` and `/skills` plus safe DB sync."""

from __future__ import annotations

import logging
import re
from pathlib import Path
from typing import Any

import yaml
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.studio import BUILTIN_AGENT_SLUGS, BUILTIN_SKILL_SLUGS
from app.db.models import AgentProfile, AgentSource
from app.schemas.agent import AgentDefinition, SkillDefinition

logger = logging.getLogger(__name__)

_FRONTMATTER_RE = re.compile(r"^---\s*\r?\n(.*?)\r?\n---\s*\r?\n?(.*)$", re.DOTALL)


def _parse_markdown_frontmatter(text: str, file_path: Path) -> tuple[dict[str, Any], str]:
    """Extract YAML frontmatter dictionary and body content from a Markdown file."""
    match = _FRONTMATTER_RE.match(text)
    if not match:
        raise ValueError(f"Skill file '{file_path.name}' is missing YAML frontmatter delimiters.")
    raw_frontmatter, body = match.groups()
    metadata = yaml.safe_load(raw_frontmatter) or {}
    if not isinstance(metadata, dict):
        raise ValueError(f"Skill frontmatter in '{file_path.name}' must be a YAML mapping.")
    return metadata, body.strip()


class AgentLoader:
    """Loads, validates, and caches declarative Agent and Skill definitions from disk."""

    def __init__(self, agents_dir: Path, skills_dir: Path) -> None:
        self.agents_dir = agents_dir
        self.skills_dir = skills_dir
        self._agents: list[AgentDefinition] = []
        self._skills: list[SkillDefinition] = []
        self._warnings: list[str] = []

    @property
    def agents(self) -> list[AgentDefinition]:
        """Return cached list of loaded AgentDefinition objects."""
        return list(self._agents)

    @property
    def skills(self) -> list[SkillDefinition]:
        """Return cached list of loaded SkillDefinition objects."""
        return list(self._skills)

    @property
    def warnings(self) -> list[str]:
        """Return reference validation warnings from the most recent reload."""
        return list(self._warnings)

    def load_skills(self) -> list[SkillDefinition]:
        """Parse all `*.md` skill modules inside `skills_dir`."""
        if not self.skills_dir.exists():
            logger.warning("Skills directory does not exist: %s", self.skills_dir)
            return []

        skills: list[SkillDefinition] = []
        seen_slugs: set[str] = set()
        for path in sorted(self.skills_dir.glob("*.md")):
            raw_text = path.read_text(encoding="utf-8")
            metadata, body = _parse_markdown_frontmatter(raw_text, path)
            slug = str(metadata.get("slug") or path.stem)
            if slug in seen_slugs:
                raise ValueError(f"Duplicate skill slug '{slug}' detected in '{path.name}'.")
            seen_slugs.add(slug)

            skill = SkillDefinition(
                slug=slug,
                name=str(metadata.get("name") or slug.replace("_", " ").title()),
                description=str(metadata.get("description") or ""),
                version=str(metadata.get("version") or "1.0.0"),
                tags=[str(tag) for tag in metadata.get("tags", [])],
                content=body,
                source_file=path.name,
                is_builtin=slug in BUILTIN_SKILL_SLUGS,
            )
            skills.append(skill)
        return skills

    def load_agents(self) -> list[AgentDefinition]:
        """Parse all `*.yaml` / `*.yml` virtual employee definitions inside `agents_dir`."""
        if not self.agents_dir.exists():
            logger.warning("Agents directory does not exist: %s", self.agents_dir)
            return []

        agent_files = sorted(
            [*self.agents_dir.glob("*.yaml"), *self.agents_dir.glob("*.yml")],
            key=lambda item: item.name,
        )
        agents: list[AgentDefinition] = []
        seen_slugs: set[str] = set()
        for path in agent_files:
            payload = yaml.safe_load(path.read_text(encoding="utf-8"))
            if not isinstance(payload, dict):
                raise ValueError(f"Agent definition in '{path.name}' must be a YAML mapping.")
            slug = str(payload.get("slug") or path.stem)
            if slug in seen_slugs:
                raise ValueError(f"Duplicate agent slug '{slug}' detected in '{path.name}'.")
            seen_slugs.add(slug)

            agent = AgentDefinition(
                slug=slug,
                name=payload["name"],
                role_title=payload["role_title"],
                department=payload["department"],
                description=str(payload.get("description") or ""),
                preferred_pool=payload.get("preferred_pool", "default"),
                model_override=payload.get("model_override"),
                skills=[str(item) for item in payload.get("skills", [])],
                allowed_tools=[str(item) for item in payload.get("allowed_tools", [])],
                system_prompt=payload["system_prompt"].strip(),
                source_file=path.name,
                is_builtin=slug in BUILTIN_AGENT_SLUGS,
            )
            agents.append(agent)
        return agents

    def validate_references(
        self,
        agents: list[AgentDefinition],
        skills: list[SkillDefinition],
    ) -> list[str]:
        """Return warnings for any agent skill references missing from loaded skills."""
        known_skills = {skill.slug for skill in skills}
        warnings: list[str] = []
        for agent in agents:
            for skill_slug in agent.skills:
                if skill_slug not in known_skills:
                    message = (
                        f"Agent '{agent.slug}' ({agent.source_file}) references "
                        f"unknown skill '{skill_slug}'."
                    )
                    logger.warning(message)
                    warnings.append(message)
        return warnings

    def reload(self) -> tuple[list[AgentDefinition], list[SkillDefinition]]:
        """Reload skills and agents from disk, validate cross-references, and cache results."""
        skills = self.load_skills()
        agents = self.load_agents()
        warnings = self.validate_references(agents, skills)
        self._skills = skills
        self._agents = agents
        self._warnings = warnings
        logger.info(
            "Loaded %d agents and %d skills (%d warnings).",
            len(agents),
            len(skills),
            len(warnings),
        )
        return agents, skills


async def sync_agents_to_db(
    session: AsyncSession,
    agents: list[AgentDefinition],
) -> dict[str, int]:
    """Seed or update YAML-backed AgentProfile records without overwriting user edits.

    Rules:
    - Missing slug -> insert with `source=AgentSource.YAML`, `is_customized=False`.
    - Existing slug with `source == YAML` and `is_customized == False` -> refresh fields.
    - Existing slug with `source == CUSTOM` or `is_customized == True` -> skip untouched.
    """
    result = await session.execute(select(AgentProfile))
    existing_by_slug = {profile.slug: profile for profile in result.scalars().all()}

    counts = {"created": 0, "updated": 0, "skipped": 0}
    for agent in agents:
        profile = existing_by_slug.get(agent.slug)
        if profile is None:
            session.add(
                AgentProfile(
                    slug=agent.slug,
                    name=agent.name,
                    role_title=agent.role_title,
                    department=agent.department,
                    system_prompt=agent.system_prompt,
                    preferred_pool=agent.preferred_pool,
                    model_override=agent.model_override,
                    skills_json=list(agent.skills),
                    allowed_tools_json=list(agent.allowed_tools),
                    source=AgentSource.YAML,
                    is_customized=False,
                    is_active=True,
                )
            )
            counts["created"] += 1
        elif profile.source == AgentSource.YAML and not profile.is_customized:
            profile.name = agent.name
            profile.role_title = agent.role_title
            profile.department = agent.department
            profile.system_prompt = agent.system_prompt
            profile.preferred_pool = agent.preferred_pool
            profile.model_override = agent.model_override
            profile.skills_json = list(agent.skills)
            profile.allowed_tools_json = list(agent.allowed_tools)
            counts["updated"] += 1
        else:
            counts["skipped"] += 1

    await session.commit()
    return counts
