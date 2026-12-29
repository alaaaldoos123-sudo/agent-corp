"""Safe file-backed CRUD helpers for dynamic Company Studio agents and skills."""

from __future__ import annotations

import os
import re
import tempfile
from pathlib import Path
from typing import Any

import yaml

SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{1,48}$")

BUILTIN_AGENT_SLUGS: frozenset[str] = frozenset(
    {
        "planner",
        "ui_designer",
        "db_architect",
        "code_reviewer",
        "security_auditor",
    }
)
PROTECTED_AGENT_SLUGS: frozenset[str] = frozenset({"planner"})
BUILTIN_SKILL_SLUGS: frozenset[str] = frozenset(
    {
        "clean_ui_guidelines",
        "relational_db_design",
        "owasp_security_checklist",
    }
)


def validate_slug(raw_slug: str) -> str:
    """Strictly validate an agent/skill slug to prevent path traversal and invalid filenames."""
    slug = raw_slug.strip()
    if not SLUG_RE.match(slug):
        raise ValueError(
            "Slug must be 2–49 characters matching ^[a-z0-9][a-z0-9_-]{1,48}$ "
            "(lowercase letters, digits, '-' or '_')."
        )
    return slug


def _resolve_child_file(base_dir: Path, filename: str) -> Path:
    if "/" in filename or "\\" in filename or ".." in filename or "\x00" in filename:
        raise ValueError(f"Unsafe filename rejected: '{filename}'.")
    base_resolved = base_dir.resolve()
    target = (base_resolved / filename).resolve(strict=False)
    if not target.is_relative_to(base_resolved) or target.parent != base_resolved:
        raise ValueError(f"Filename escapes target directory: '{filename}'.")
    return target


def _atomic_write_text(target: Path, content: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=str(target.parent), prefix=".studio_tmp_")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(content)
        os.replace(tmp_name, target)
    except Exception:
        if os.path.exists(tmp_name):
            os.unlink(tmp_name)
        raise


def write_agent_yaml(
    agents_dir: Path,
    *,
    slug: str,
    name: str,
    role_title: str,
    department: str,
    description: str = "",
    preferred_pool: str = "default",
    model_override: str | None = None,
    skills: list[str] | None = None,
    allowed_tools: list[str] | None = None,
    system_prompt: str,
    filename: str | None = None,
) -> str:
    """Serialize and atomically write an agent YAML definition inside `agents_dir`."""
    safe_slug = validate_slug(slug)
    target_filename = filename or f"{safe_slug}.yaml"
    target = _resolve_child_file(agents_dir, target_filename)

    payload: dict[str, Any] = {
        "slug": safe_slug,
        "name": name.strip(),
        "role_title": role_title.strip(),
        "department": department.strip(),
    }
    if description.strip():
        payload["description"] = description.strip()
    payload.update(
        {
            "preferred_pool": preferred_pool.strip() or "default",
            "model_override": model_override.strip() if model_override else None,
            "skills": list(dict.fromkeys(s.strip() for s in (skills or []) if s.strip())),
            "allowed_tools": list(
                dict.fromkeys(t.strip() for t in (allowed_tools or []) if t.strip())
            ),
            "system_prompt": system_prompt.strip(),
        }
    )

    rendered = yaml.safe_dump(
        payload,
        sort_keys=False,
        allow_unicode=True,
        width=120,
    )
    _atomic_write_text(target, rendered)
    return target.name


def delete_agent_yaml(agents_dir: Path, source_file: str) -> None:
    """Safely delete an agent YAML file strictly inside `agents_dir`."""
    target = _resolve_child_file(agents_dir, source_file)
    if target.exists():
        target.unlink()


def write_skill_markdown(
    skills_dir: Path,
    *,
    slug: str,
    name: str,
    description: str = "",
    version: str = "1.0.0",
    tags: list[str] | None = None,
    content: str,
    filename: str | None = None,
) -> str:
    """Serialize and atomically write a skill Markdown file with YAML frontmatter."""
    safe_slug = validate_slug(slug)
    target_filename = filename or f"{safe_slug}.md"
    target = _resolve_child_file(skills_dir, target_filename)

    frontmatter: dict[str, Any] = {
        "slug": safe_slug,
        "name": name.strip(),
        "description": description.strip(),
        "version": version.strip() or "1.0.0",
        "tags": list(dict.fromkeys(t.strip() for t in (tags or []) if t.strip())),
    }
    fm_yaml = yaml.safe_dump(frontmatter, sort_keys=False, allow_unicode=True).strip()
    rendered = f"---\n{fm_yaml}\n---\n\n{content.strip()}\n"
    _atomic_write_text(target, rendered)
    return target.name


def delete_skill_markdown(skills_dir: Path, source_file: str) -> None:
    """Safely delete a skill Markdown file strictly inside `skills_dir`."""
    target = _resolve_child_file(skills_dir, source_file)
    if target.exists():
        target.unlink()
