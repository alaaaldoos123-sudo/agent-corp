"""Registry endpoints serving declarative Agents, Skills, and runtime AgentBindings."""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.models import AgentBinding
from app.db.session import get_db_session
from app.engine.agent_loader import AgentLoader
from app.schemas.agent import (
    AgentBindingRead,
    AgentBindingUpdate,
    AgentDefinition,
    AgentListResponse,
    SkillListResponse,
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
