"""Agent and Skill registry DTO schemas."""

from __future__ import annotations

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field, field_validator

from app.db.models import AgentSource
from app.providers.model_sync import validate_effort_level, validate_model_id


class SkillDefinition(BaseModel):
    """Parsed reusable domain skill loaded from `/skills/*.md`."""

    slug: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    version: str = "1.0.0"
    tags: list[str] = Field(default_factory=list)
    content: str
    source_file: str
    is_builtin: bool = False


class SkillCreate(BaseModel):
    """Payload to create a custom reusable engineering skill in `/skills`."""

    slug: str = Field(..., min_length=2, max_length=49)
    name: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    version: str = "1.0.0"
    tags: list[str] = Field(default_factory=list)
    content: str = Field(..., min_length=1)


class SkillUpdate(BaseModel):
    """Payload to update an existing skill's frontmatter and Markdown content."""

    name: str = Field(..., min_length=1, max_length=150)
    description: str = ""
    version: str = "1.0.0"
    tags: list[str] = Field(default_factory=list)
    content: str = Field(..., min_length=1)


class AgentDefinition(BaseModel):
    """Parsed declarative virtual employee loaded from `/agents/*.yaml`."""

    slug: str = Field(..., min_length=1, max_length=100)
    name: str = Field(..., min_length=1, max_length=120)
    role_title: str = Field(..., min_length=1, max_length=150)
    department: str = Field(..., min_length=1, max_length=120)
    description: str = ""
    preferred_pool: str = Field(default="default", min_length=1, max_length=100)
    model_override: str | None = None
    effort_override: str | None = None
    skills: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    system_prompt: str = Field(..., min_length=1)
    source_file: str
    is_builtin: bool = False
    # Phase 2 persisted runtime binding fields
    target_pool_name: str = "default"
    enabled_skills: list[str] = Field(default_factory=list)
    max_steps: int = 6


class AgentCreate(BaseModel):
    """Payload to create a custom virtual employee file in `/agents` + runtime binding."""

    slug: str = Field(..., min_length=2, max_length=49)
    name: str = Field(..., min_length=1, max_length=120)
    role_title: str = Field(..., min_length=1, max_length=150)
    department: str = Field(default="Engineering", min_length=1, max_length=120)
    description: str = ""
    system_prompt: str = Field(..., min_length=1)
    skills: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(
        default_factory=lambda: ["read_file", "list_files", "search_code", "propose_file_change"]
    )
    preferred_pool: str = Field(default="default", min_length=1, max_length=100)
    target_pool_name: str | None = Field(default=None, min_length=1, max_length=100)
    model_override: str | None = Field(default=None, max_length=200)
    effort_override: str | None = Field(default=None, max_length=20)
    max_steps: int = Field(default=6, ge=1, le=15)

    @field_validator("model_override", mode="before")
    @classmethod
    def check_model_override(cls, value: str | None) -> str | None:
        return validate_model_id(value)

    @field_validator("effort_override", mode="before")
    @classmethod
    def check_effort_override(cls, value: str | None) -> str | None:
        return validate_effort_level(value)


class AgentUpdate(BaseModel):
    """Payload to update a virtual employee's YAML blueprint and optional runtime binding."""

    name: str = Field(..., min_length=1, max_length=120)
    role_title: str = Field(..., min_length=1, max_length=150)
    department: str = Field(default="Engineering", min_length=1, max_length=120)
    description: str = ""
    system_prompt: str = Field(..., min_length=1)
    skills: list[str] = Field(default_factory=list)
    allowed_tools: list[str] = Field(default_factory=list)
    preferred_pool: str = Field(default="default", min_length=1, max_length=100)
    target_pool_name: str | None = Field(default=None, min_length=1, max_length=100)
    model_override: str | None = Field(default=None, max_length=200)
    effort_override: str | None = Field(default=None, max_length=20)
    max_steps: int | None = Field(default=None, ge=1, le=15)

    @field_validator("model_override", mode="before")
    @classmethod
    def check_model_override(cls, value: str | None) -> str | None:
        return validate_model_id(value)

    @field_validator("effort_override", mode="before")
    @classmethod
    def check_effort_override(cls, value: str | None) -> str | None:
        return validate_effort_level(value)


class AgentBindingUpdate(BaseModel):
    """Payload to update an employee's runtime pool, model, skills, or step cap."""

    target_pool_name: str | None = Field(default=None, min_length=1, max_length=100)
    model_override: str | None = Field(default=None, max_length=200)
    effort_override: str | None = Field(default=None, max_length=20)
    enabled_skills: list[str] | None = None
    max_steps: int | None = Field(default=None, ge=1, le=15)

    @field_validator("model_override", mode="before")
    @classmethod
    def check_model_override(cls, value: str | None) -> str | None:
        return validate_model_id(value)

    @field_validator("effort_override", mode="before")
    @classmethod
    def check_effort_override(cls, value: str | None) -> str | None:
        return validate_effort_level(value)


class AgentBindingRead(BaseModel):
    """Serialized runtime binding for one virtual employee."""

    model_config = ConfigDict(from_attributes=True)

    agent_id: str
    target_pool_name: str
    model_override: str | None = None
    effort_override: str | None = None
    enabled_skills_json: list[str] = Field(default_factory=list)
    max_steps: int
    updated_at: datetime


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
