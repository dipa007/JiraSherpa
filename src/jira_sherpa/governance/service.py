from __future__ import annotations

import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from jira_sherpa.governance.crypto import canonicalize_payload, compute_digest, sign_approval, verify_signature
from jira_sherpa.governance.models import ActionProposal, ApprovalRecord, AuditEvent
from jira_sherpa.persistence.sqlite_store import GovernanceStore


class GovernanceError(Exception):
    """Raised when approval, authorization, integrity, or replay checks fail."""


class GovernanceService:
    def __init__(
        self,
        store: GovernanceStore,
        approval_secret: str | None,
        authorized_approvers: list[str],
    ) -> None:
        self._store = store
        self._secret = approval_secret
        self._authorized = set(authorized_approvers)

    def create_proposal(
        self,
        run_id: str,
        correlation_id: str,
        target_issue_key: str,
        from_account_id: str | None,
        to_account_id: str,
        expected_state: dict[str, Any],
        policy_version: str = "1.0",
        ttl_minutes: int = 30,
    ) -> ActionProposal:
        now = datetime.now(timezone.utc)
        proposal_id = f"prop_{uuid.uuid4().hex[:8]}"
        expires_at = now + timedelta(minutes=ttl_minutes)

        payload_dict = {
            "proposal_id": proposal_id,
            "action_type": "reassign_issue",
            "target_issue_key": target_issue_key,
            "from_account_id": from_account_id,
            "to_account_id": to_account_id,
            "expected_state": expected_state,
            "expires_at": expires_at.isoformat(),
            "policy_version": policy_version,
        }
        canonical = canonicalize_payload(payload_dict)
        digest = compute_digest(canonical)

        proposal = ActionProposal(
            id=proposal_id,
            run_id=run_id,
            target_issue_key=target_issue_key,
            from_account_id=from_account_id,
            to_account_id=to_account_id,
            expected_state=expected_state,
            canonical_payload=canonical,
            payload_digest=digest,
            policy_version=policy_version,
            created_at=now,
            expires_at=expires_at,
            status="pending_approval",
        )
        self._store.save_proposal(proposal)
        self._audit(
            correlation_id=correlation_id,
            event_type="proposal_created",
            actor="system",
            entity_id=proposal.id,
            metadata={"target_issue_key": target_issue_key, "to_account_id": to_account_id},
        )
        return proposal

    def approve_proposal(
        self,
        proposal_id: str,
        approver_id: str,
        correlation_id: str,
        now: datetime | None = None,
    ) -> ApprovalRecord:
        ref_now = now or datetime.now(timezone.utc)

        if not self._secret:
            raise GovernanceError("Fail-closed: APPROVAL_SECRET is not configured.")

        if approver_id not in self._authorized:
            self._audit(
                correlation_id, "approval_denied", approver_id, proposal_id, {"reason": "unauthorized"}
            )
            raise GovernanceError(f"Approver '{approver_id}' is not in AUTHORIZED_APPROVERS.")

        proposal = self._store.get_proposal(proposal_id)
        if not proposal:
            raise GovernanceError(f"Proposal '{proposal_id}' not found.")
        if proposal.status != "pending_approval":
            raise GovernanceError(f"Proposal '{proposal_id}' is not pending approval (status={proposal.status}).")
        if ref_now > proposal.expires_at:
            self._store.update_proposal_status(proposal_id, "expired")
            raise GovernanceError(f"Proposal '{proposal_id}' has expired.")

        nonce = secrets.token_hex(16)
        signature = sign_approval(
            secret=self._secret,
            proposal_id=proposal.id,
            payload_digest=proposal.payload_digest,
            approver_id=approver_id,
            expires_at_iso=proposal.expires_at.isoformat(),
            nonce=nonce,
            policy_version=proposal.policy_version,
        )

        record = ApprovalRecord(
            id=f"appr_{uuid.uuid4().hex[:8]}",
            proposal_id=proposal.id,
            approver_id=approver_id,
            approved_at=ref_now,
            expires_at=proposal.expires_at,
            nonce=nonce,
            signature=signature,
            policy_version=proposal.policy_version,
            status="approved",
        )
        self._store.save_approval(record)
        self._store.update_proposal_status(proposal.id, "approved")
        self._audit(
            correlation_id,
            "approval_granted",
            approver_id,
            proposal.id,
            {"approval_id": record.id, "payload_digest": proposal.payload_digest},
        )
        return record

    def verify_and_consume_approval(
        self,
        proposal_id: str,
        correlation_id: str,
        now: datetime | None = None,
    ) -> tuple[ActionProposal, ApprovalRecord]:
        ref_now = now or datetime.now(timezone.utc)

        if not self._secret:
            raise GovernanceError("Fail-closed: APPROVAL_SECRET is not configured.")

        proposal = self._store.get_proposal(proposal_id)
        if not proposal:
            raise GovernanceError(f"Proposal '{proposal_id}' not found.")

        approval = self._store.get_latest_approval(proposal_id)
        if not approval:
            raise GovernanceError(f"No approval record found for proposal '{proposal_id}'.")

        if approval.status == "consumed":
            raise GovernanceError("Approval replay detected: approval already consumed.")

        if ref_now > approval.expires_at or ref_now > proposal.expires_at:
            self._store.update_proposal_status(proposal_id, "expired")
            raise GovernanceError("Approval or proposal has expired.")

        if approval.approver_id not in self._authorized:
            raise GovernanceError("Approver is no longer authorized.")

        # Recompute digest from canonical payload to detect tampering (AC-11)
        recomputed_digest = compute_digest(proposal.canonical_payload)
        if recomputed_digest != proposal.payload_digest:
            raise GovernanceError("Payload integrity failure: digest mismatch.")

        expected_sig = sign_approval(
            secret=self._secret,
            proposal_id=proposal.id,
            payload_digest=recomputed_digest,
            approver_id=approval.approver_id,
            expires_at_iso=approval.expires_at.isoformat(),
            nonce=approval.nonce,
            policy_version=approval.policy_version,
        )
        if not verify_signature(expected_sig, approval.signature):
            raise GovernanceError("Invalid approval HMAC signature.")

        # Atomic one-time consumption (AC-12)
        if not self._store.consume_approval_atomic(approval.id, ref_now):
            raise GovernanceError("Approval replay detected during atomic consumption.")

        self._audit(
            correlation_id,
            "approval_consumed",
            approval.approver_id,
            proposal.id,
            {"approval_id": approval.id},
        )
        return proposal, approval

    def _audit(
        self,
        correlation_id: str,
        event_type: str,
        actor: str,
        entity_id: str,
        metadata: dict[str, Any],
    ) -> None:
        self._store.append_audit(
            AuditEvent(
                id=f"aud_{uuid.uuid4().hex[:8]}",
                correlation_id=correlation_id,
                event_type=event_type,
                actor=actor,
                entity_id=entity_id,
                sanitized_metadata=metadata,
            )
        )