from __future__ import annotations

from datetime import datetime, timezone
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class User(BaseModel):
    account_id: str
    display_name: str
    active: bool = True


class Project(BaseModel):
    id: str
    key: str
    name: str


class Sprint(BaseModel):
    id: int
    name: str
    state: str
    start_date: datetime | None = None
    end_date: datetime | None = None
    goal: str | None = None
    board_id: int | None = None


class IssueLink(BaseModel):
    link_type: str
    direction: str
    target_issue_key: str


class Issue(BaseModel):
    id: str
    key: str
    project_key: str
    summary: str
    description: str | None = None
    issue_type: str
    status: str
    priority: str | None = None
    assignee: User | None = None
    components: list[str] = Field(default_factory=list)
    labels: list[str] = Field(default_factory=list)
    story_points: float | None = None  # Never silently default None to 0
    due_date: datetime | None = None
    created_at: datetime
    updated_at: datetime
    links: list[IssueLink] = Field(default_factory=list)


class Activity(BaseModel):
    issue_key: str
    timestamp: datetime
    actor: str
    field: str
    from_value: str | None = None
    to_value: str | None = None


class CapabilityReport(BaseModel):
    provider: str
    connected: bool
    discovered_tools: list[str] = Field(default_factory=list)
    missing_capabilities: list[str] = Field(default_factory=list)
    retrieved_at: datetime = Field(default_factory=utc_now)