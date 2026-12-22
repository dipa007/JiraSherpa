from __future__ import annotations

from datetime import datetime, timezone
from typing import Literal

from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class TeamMemberConfig(BaseModel):
    member_key: str
    jira_account_id: str
    display_name: str
    active: bool = True
    skills: list[str] = Field(default_factory=list)
    component_ownership: list[str] = Field(default_factory=list)
    capacity_points: float = Field(default=10.0, ge=0.0)
    wip_limit: int = Field(default=3, ge=1)
    source: str = "manual"
    updated_at: datetime = Field(default_factory=utc_now)


class RiskThresholds(BaseModel):
    stale_days: int = Field(default=3, ge=1)
    high_wip_ratio: float = Field(default=0.85, gt=0.0, le=1.0)
    max_unestimated_ratio: float = Field(default=0.25, ge=0.0, le=1.0)


class ScoringWeights(BaseModel):
    skill_fit: float = 0.45
    component_ownership: float = 0.30
    capacity_fit: float = 0.25


class TeamPolicy(BaseModel):
    project_key: str
    capacity_unit: Literal["story_points"] = "story_points"
    sprint_duration_days: int = Field(default=14, ge=1)
    policy_version: str = "1.0"
    source: str = "default"
    updated_at: datetime = Field(default_factory=utc_now)
    thresholds: RiskThresholds = Field(default_factory=RiskThresholds)
    scoring_weights: ScoringWeights = Field(default_factory=ScoringWeights)
    members: list[TeamMemberConfig] = Field(default_factory=list)