from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


class WorkflowSource(BaseModel):
    provider: str
    project_key: str
    sprint_id: int | None = None
    issue_key: str | None = None
    retrieved_at: datetime = Field(default_factory=utc_now)


class ActionProposalPreview(BaseModel):
    action_type: Literal["reassign_issue"] = "reassign_issue"
    target_issue_key: str
    from_account_id: str | None = None
    to_account_id: str
    reason: str
    dry_run: bool = True
    metadata: dict[str, Any] = Field(default_factory=dict)


class WorkflowRequest(BaseModel):
    workflow: str
    project_key: str
    sprint_id: int | None = None
    issue_key: str | None = None
    since: str | None = None
    target_date: str | None = None
    dry_run: bool = True


class WorkflowResult(BaseModel):
    schema_version: str = "0.1.0"
    run_id: str
    correlation_id: str
    workflow: str
    status: Literal["success", "partial", "blocked", "failed"]
    generated_at: datetime = Field(default_factory=utc_now)
    source: WorkflowSource
    summary: str
    ai_analysis: str | None = None
    findings: list[dict[str, Any]] = Field(default_factory=list)
    proposals: list[ActionProposalPreview] = Field(default_factory=list)
    caveats: list[str] = Field(default_factory=list)