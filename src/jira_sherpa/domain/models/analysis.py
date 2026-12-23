from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, Field


class MemberWorkload(BaseModel):
    account_id: str
    display_name: str
    active: bool
    wip_count: int
    wip_limit: int
    assigned_points: float
    capacity_points: float
    unestimated_issue_keys: list[str] = Field(default_factory=list)

    @property
    def wip_available(self) -> int:
        return self.wip_limit - self.wip_count

    @property
    def capacity_utilization(self) -> float:
        if self.capacity_points <= 0:
            return 1.0 if self.assigned_points > 0 else 0.0
        return round(self.assigned_points / self.capacity_points, 3)


class CandidateScore(BaseModel):
    account_id: str
    display_name: str
    eligible: bool
    exclusion_reasons: list[str] = Field(default_factory=list)
    total_score: float = 0.0
    skill_score: float = 0.0
    ownership_score: float = 0.0
    capacity_score: float = 0.0


class ReassignmentMove(BaseModel):
    issue_key: str
    from_account_id: str
    to_account_id: str
    story_points: float | None
    reason: str
    from_wip_before: int
    from_wip_after: int
    to_wip_before: int
    to_wip_after: int
    caveats: list[str] = Field(default_factory=list)


class Finding(BaseModel):
    category: Literal["stale", "blocker", "unassigned", "overdue", "missing_estimate", "risk"]
    severity: Literal["low", "medium", "high"]
    issue_key: str | None = None
    rule_triggered: str
    message: str
    evidence: dict[str, object] = Field(default_factory=dict)