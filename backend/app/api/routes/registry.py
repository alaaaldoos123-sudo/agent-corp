"""Registry & Company Studio CRUD endpoints for Agents, Skills, and runtime AgentBindings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.studio import (
    PROTECTED_AGENT_SLUGS,
    delete_agent_yaml,
    delete_skill_markdown,
    validate_slug,
    write_agent_yaml,
    write_skill_markdown,
)
from app.db.models import AgentBinding, AgentProfile, AgentSource
from app.db.session import get_db_session
from app.engine.agent_loader import AgentLoader
from app.schemas.agent import (
    AgentBindingRead,
    AgentBindingUpdate,
    AgentCreate,
    AgentDefinition,
    AgentListResponse,
    AgentUpdate,
    SkillCreate,
    SkillDefinition,
    SkillListResponse,
    SkillUpdate,
)

router = APIRouter(tags=["registry"])


def _merge_binding(agent: AgentDefinition, binding: AgentBinding | None) -> AgentDefinition:
    if binding is None:
        return agent.model_copy(
            update={
                "target_pool_name": "default",
                "enabled_skills": list(agent.skills),
                "max_steps": 6,
            }
        )
    return agent.model_copy(
        update={
            "target_pool_name": binding.target_pool_name,
            "model_override": binding.model_override,
            "effort_override": binding.effort_override,
            "enabled_skills": list(binding.enabled_skills_json),
            "max_steps": binding.max_steps,
        }
    )


@router.get("/agents", response_model=AgentListResponse)
async def list_agents(
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AgentListResponse:
    """Return all virtual employee personas enriched with their persisted runtime bindings."""
    loader: AgentLoader = request.app.state.agent_loader
    result = await session.execute(select(AgentBinding))
    bindings_by_id = {row.agent_id: row for row in result.scalars().all()}
    agents = [_merge_binding(agent, bindings_by_id.get(agent.slug)) for agent in loader.agents]
    return AgentListResponse(count=len(agents), agents=agents)


@router.post("/agents", response_model=AgentDefinition, status_code=status.HTTP_201_CREATED)
async def create_agent(
    payload: AgentCreate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AgentDefinition:
    """Create a new custom virtual employee YAML blueprint + initial runtime binding."""
    try:
        safe_slug = validate_slug(payload.slug)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    loader: AgentLoader = request.app.state.agent_loader
    if any(a.slug == safe_slug for a in loader.agents):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Agent slug '{safe_slug}' already exists.",
        )

    target_pool = (payload.target_pool_name or payload.preferred_pool or "default").strip()
    deduped_skills = list(dict.fromkeys(s.strip() for s in payload.skills if s.strip()))
    deduped_tools = list(dict.fromkeys(t.strip() for t in payload.allowed_tools if t.strip()))

    write_agent_yaml(
        loader.agents_dir,
        slug=safe_slug,
        name=payload.name,
        role_title=payload.role_title,
        department=payload.department,
        description=payload.description,
        preferred_pool=target_pool,
        model_override=payload.model_override,
        skills=deduped_skills,
        allowed_tools=deduped_tools,
        system_prompt=payload.system_prompt,
    )
    loader.reload()

    binding = await session.get(AgentBinding, safe_slug)
    if binding is None:
        binding = AgentBinding(
            agent_id=safe_slug,
            target_pool_name=target_pool,
            model_override=payload.model_override.strip() if payload.model_override else None,
            effort_override=payload.effort_override,
            enabled_skills_json=deduped_skills,
            max_steps=payload.max_steps,
        )
        session.add(binding)
    else:
        binding.target_pool_name = target_pool
        binding.model_override = (
            payload.model_override.strip() if payload.model_override else None
        )
        binding.effort_override = payload.effort_override
        binding.enabled_skills_json = deduped_skills
        binding.max_steps = payload.max_steps

    profile = await session.scalar(select(AgentProfile).where(AgentProfile.slug == safe_slug))
    if profile is None:
        session.add(
            AgentProfile(
                slug=safe_slug,
                name=payload.name.strip(),
                role_title=payload.role_title.strip(),
                department=payload.department.strip(),
                system_prompt=payload.system_prompt.strip(),
                preferred_pool=target_pool,
                model_override=payload.model_override.strip() if payload.model_override else None,
                skills_json=deduped_skills,
                allowed_tools_json=deduped_tools,
                source=AgentSource.CUSTOM,
                is_customized=True,
                is_active=True,
            )
        )
    await session.commit()
    await session.refresh(binding)

    created = next(a for a in loader.agents if a.slug == safe_slug)
    return _merge_binding(created, binding)


@router.put("/agents/{agent_id}", response_model=AgentDefinition)
async def update_agent(
    agent_id: str,
    payload: AgentUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AgentDefinition:
    """Update an employee's YAML blueprint and optional persisted binding settings."""
    loader: AgentLoader = request.app.state.agent_loader
    existing = next((a for a in loader.agents if a.slug == agent_id), None)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent blueprint '{agent_id}' was not found.",
        )

    deduped_skills = list(dict.fromkeys(s.strip() for s in payload.skills if s.strip()))
    deduped_tools = list(
        dict.fromkeys(
            t.strip() for t in (payload.allowed_tools or existing.allowed_tools) if t.strip()
        )
    )
    preferred_pool = (payload.target_pool_name or payload.preferred_pool or "default").strip()

    write_agent_yaml(
        loader.agents_dir,
        slug=existing.slug,
        name=payload.name,
        role_title=payload.role_title,
        department=payload.department,
        description=payload.description,
        preferred_pool=preferred_pool,
        model_override=payload.model_override,
        skills=deduped_skills,
        allowed_tools=deduped_tools,
        system_prompt=payload.system_prompt,
        filename=existing.source_file,
    )
    loader.reload()

    binding = await session.get(AgentBinding, existing.slug)
    if binding is None:
        binding = AgentBinding(
            agent_id=existing.slug,
            target_pool_name=preferred_pool,
            model_override=payload.model_override.strip() if payload.model_override else None,
            effort_override=payload.effort_override,
            enabled_skills_json=deduped_skills,
            max_steps=payload.max_steps or 6,
        )
        session.add(binding)
    else:
        if payload.target_pool_name is not None:
            binding.target_pool_name = payload.target_pool_name.strip()
        if "model_override" in payload.model_fields_set:
            binding.model_override = (
                payload.model_override.strip() if payload.model_override else None
            )
        if "effort_override" in payload.model_fields_set:
            binding.effort_override = payload.effort_override
        binding.enabled_skills_json = deduped_skills
        if payload.max_steps is not None:
            binding.max_steps = payload.max_steps

    profile = await session.scalar(select(AgentProfile).where(AgentProfile.slug == existing.slug))
    if profile is not None:
        profile.name = payload.name.strip()
        profile.role_title = payload.role_title.strip()
        profile.department = payload.department.strip()
        profile.system_prompt = payload.system_prompt.strip()
        profile.preferred_pool = binding.target_pool_name
        profile.model_override = binding.model_override
        profile.skills_json = deduped_skills
        profile.allowed_tools_json = deduped_tools
        profile.is_customized = True

    await session.commit()
    await session.refresh(binding)

    updated = next(a for a in loader.agents if a.slug == existing.slug)
    return _merge_binding(updated, binding)


@router.delete("/agents/{agent_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_agent(
    agent_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete an employee YAML blueprint and its binding (core `planner` is protected)."""
    if agent_id in PROTECTED_AGENT_SLUGS:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=(
                f"Core agent '{agent_id}' is required by Auto-Orchestrator and cannot be deleted."
            ),
        )

    loader: AgentLoader = request.app.state.agent_loader
    existing = next((a for a in loader.agents if a.slug == agent_id), None)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent blueprint '{agent_id}' was not found.",
        )

    delete_agent_yaml(loader.agents_dir, existing.source_file)
    loader.reload()

    binding = await session.get(AgentBinding, existing.slug)
    if binding is not None:
        await session.delete(binding)
    profile = await session.scalar(select(AgentProfile).where(AgentProfile.slug == existing.slug))
    if profile is not None:
        await session.delete(profile)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.patch("/agents/{agent_id}/binding", response_model=AgentBindingRead)
async def update_agent_binding(
    agent_id: str,
    payload: AgentBindingUpdate,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> AgentBindingRead:
    """Update an employee's target pool, model override, enabled skills, or max steps."""
    loader: AgentLoader = request.app.state.agent_loader
    blueprint = next((a for a in loader.agents if a.slug == agent_id), None)
    if blueprint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Agent blueprint '{agent_id}' was not found.",
        )

    binding = await session.get(AgentBinding, agent_id)
    if binding is None:
        binding = AgentBinding(
            agent_id=agent_id,
            target_pool_name="default",
            model_override=blueprint.model_override,
            enabled_skills_json=list(blueprint.skills),
            max_steps=6,
        )
        session.add(binding)
        await session.flush()

    fields_set = payload.model_fields_set
    if "target_pool_name" in fields_set and payload.target_pool_name is not None:
        binding.target_pool_name = payload.target_pool_name.strip()
    if "model_override" in fields_set:
        binding.model_override = (
            payload.model_override.strip() if payload.model_override else None
        )
    if "effort_override" in fields_set:
        binding.effort_override = payload.effort_override
    if "enabled_skills" in fields_set and payload.enabled_skills is not None:
        binding.enabled_skills_json = list(dict.fromkeys(payload.enabled_skills))
    if "max_steps" in fields_set and payload.max_steps is not None:
        binding.max_steps = payload.max_steps

    await session.commit()
    await session.refresh(binding)
    return AgentBindingRead.model_validate(binding)


@router.get("/skills", response_model=SkillListResponse)
async def list_skills(request: Request) -> SkillListResponse:
    """Return all reusable domain skills loaded from `/skills`."""
    loader: AgentLoader = request.app.state.agent_loader
    skills = loader.skills
    return SkillListResponse(count=len(skills), skills=skills)


@router.post("/skills", response_model=SkillDefinition, status_code=status.HTTP_201_CREATED)
async def create_skill(
    payload: SkillCreate,
    request: Request,
) -> SkillDefinition:
    """Create a new reusable Markdown skill file inside `/skills` and reload immediately."""
    try:
        safe_slug = validate_slug(payload.slug)
    except ValueError as exc:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail=str(exc)) from exc

    loader: AgentLoader = request.app.state.agent_loader
    if any(s.slug == safe_slug for s in loader.skills):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Skill slug '{safe_slug}' already exists.",
        )

    write_skill_markdown(
        loader.skills_dir,
        slug=safe_slug,
        name=payload.name,
        description=payload.description,
        version=payload.version,
        tags=payload.tags,
        content=payload.content,
    )
    loader.reload()
    return next(s for s in loader.skills if s.slug == safe_slug)


@router.put("/skills/{skill_id}", response_model=SkillDefinition)
async def update_skill(
    skill_id: str,
    payload: SkillUpdate,
    request: Request,
) -> SkillDefinition:
    """Update an existing skill's frontmatter and Markdown content and reload immediately."""
    loader: AgentLoader = request.app.state.agent_loader
    existing = next((s for s in loader.skills if s.slug == skill_id), None)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Skill '{skill_id}' was not found.",
        )

    write_skill_markdown(
        loader.skills_dir,
        slug=existing.slug,
        name=payload.name,
        description=payload.description,
        version=payload.version,
        tags=payload.tags,
        content=payload.content,
        filename=existing.source_file,
    )
    loader.reload()
    return next(s for s in loader.skills if s.slug == existing.slug)


@router.delete("/skills/{skill_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_skill(
    skill_id: str,
    request: Request,
    session: AsyncSession = Depends(get_db_session),  # noqa: B008
) -> Response:
    """Delete a skill file and strip dangling references from AgentBinding records."""
    loader: AgentLoader = request.app.state.agent_loader
    existing = next((s for s in loader.skills if s.slug == skill_id), None)
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail=f"Skill '{skill_id}' was not found.",
        )

    delete_skill_markdown(loader.skills_dir, existing.source_file)
    loader.reload()

    bindings = (await session.execute(select(AgentBinding))).scalars().all()
    changed = False
    for binding in bindings:
        if skill_id in (binding.enabled_skills_json or []):
            binding.enabled_skills_json = [
                s for s in binding.enabled_skills_json if s != skill_id
            ]
            changed = True
    if changed:
        await session.commit()

    return Response(status_code=status.HTTP_204_NO_CONTENT)
