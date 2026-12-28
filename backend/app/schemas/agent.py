"""Agent and Skill registry DTO schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.db.models import AgentSource


class SkillDefinition(BaseModel):
    """Parsed reusable domain skill loaded from `/skills/*.md`."""

    slug: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    version: str = "1.0.0"
    tags: list[str] = Field(default_factory=list)
    content: str
    source_file: str


class AgentDefinition(BaseModel):
    """Parsed declarative virtual employee loaded from `/agents/*.yaml`."""

    slug: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=120)
    role_title: str = Field(..., min_length=1, max_length=150)
    department: str = Field(..., min_length=1, max_length=120)
    preferred_pool: str = Field(default="default", min_length=1, max_length=100)
    model_override: str | None = None
    skills: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    system_prompt: str = Field(..., min_length=1)
    source_file: str


class AgentListResponse(BaseModel):
    """Response wrapper for GET /api/v1/agents."""

    count: int
    agents: list[AgentDefinition]


class SkillListResponse(BaseModel):
    """Response wrapper for GET /api/v1/skills."""

    count: int
    skills: list[SkillDefinition]


class AgentProfileRead(BaseModel):
    """Serialized ORM representation of an AgentProfile."""

    model_config = ConfigDict(from_attributes=True)

    id: str
    slug: str
    name: str
    role_title: str
    department: str
    system_prompt: str
    preferred_pool: str
    model_override: str | None = None
    skills_json: list[str] = Field(default_factory=list)
    allowed_tools_json: list[str] = Field(default_factory=list)
    source: AgentSource
    is_customized: bool
    is_active: bool
    created_at: datetime
    updated_at: datetime
