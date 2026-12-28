"""Registry endpoints serving declarative Agents and Skills loaded from disk."""

from __future__ import annotations

from fastapi import APIRouter, Request

from app.engine.agent_loader import AgentLoader
from app.schemas.agent import AgentListResponse, SkillListResponse

router = APIRouter(tags=["registry"])


@router.get("/agents", response_model=AgentListResponse)
async def list_agents(request: Request) -> AgentListResponse:
    """Return all virtual employee personas loaded from `/agents`."""
    loader: AgentLoader = request.app.state.agent_loader
    agents = loader.agents
    return AgentListResponse(count=len(agents), agents=agents)


@router.get("/skills", response_model=SkillListResponse)
async def list_skills(request: Request) -> SkillListResponse:
    """Return all reusable domain skills loaded from `/skills`."""
    loader: AgentLoader = request.app.state.agent_loader
    skills = loader.skills
    return SkillListResponse(count=len(skills), skills=skills)
