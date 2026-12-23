from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Literal
from pydantic import BaseModel, Field


def utc_now() -> datetime:
    return datetime.now(timezone.utc)


ProposalStatus = Literal[
    "draft",
    "pending_approval",
    "approved",
    "executing",
    "executed",
    "rejected",
    "expired",
    "failed",
    "stale",
    "cancelled",
]

ApprovalStatus = Literal["pending", "approved", "rejected", "expired", "consumed"]


class ActionProposal(BaseModel):
    id: str
    run_id: str
    action_type: Literal["reassign_issue"] = "reassign_issue"
    target_issue_key: str
    from_account_id: str | None = None
    to_account_id: str
    expected_state: dict[str, Any]
    canonical_payload: str
    payload_digest: str
    policy_version: str = "1.0"
    created_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    status: ProposalStatus = "pending_approval"


class ApprovalRecord(BaseModel):
    id: str
    proposal_id: str
    approver_id: str
    approved_at: datetime = Field(default_factory=utc_now)
    expires_at: datetime
    nonce: str
    signature: str
    policy_version: str = "1.0"
    status: ApprovalStatus = "approved"
    consumed_at: datetime | None = None


class AuditEvent(BaseModel):
    id: str
    correlation_id: str
    event_type: str
    actor: str
    entity_id: str
    timestamp: datetime = Field(default_factory=utc_now)
    sanitized_metadata: dict[str, Any] = Field(default_factory=dict)