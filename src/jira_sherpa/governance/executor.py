from __future__ import annotations

import uuid
from dataclasses import dataclass

from jira_sherpa.domain.models.team import TeamPolicy
from jira_sherpa.domain.services.assignment import AssignmentService
from jira_sherpa.domain.services.workload import calculate_member_workloads
from jira_sherpa.governance.models import ActionProposal, AuditEvent
from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.persistence.sqlite_store import GovernanceStore


class StaleStateError(Exception):
    """Raised when live Jira state or team policy drifted since proposal creation (Exit 5)."""


@dataclass
class MutationOutcome:
    proposal: ActionProposal
    reconciled_after_timeout: bool = False


class MutationExecutor:
    def __init__(
        self,
        gateway: JiraGateway,
        store: GovernanceStore,
        governance: GovernanceService,
        write_mode_enabled: bool,
    ) -> None:
        self._gateway = gateway
        self._store = store
        self._governance = governance
        self._write_mode_enabled = write_mode_enabled
        self._assignment = AssignmentService()

    def apply(
        self,
        proposal_id: str,
        policy: TeamPolicy,
        correlation_id: str,
    ) -> MutationOutcome:
        if not self._write_mode_enabled:
            raise GovernanceError("Write mode is disabled (WRITE_MODE_ENABLED=false).")

        # 1. Cryptographic verification, authorization, expiry, and atomic nonce consumption
        proposal, approval = self._governance.verify_and_consume_approval(
            proposal_id=proposal_id,
            correlation_id=correlation_id,
        )

        # 2. Re-fetch live Jira target state (FR-021 / PR-09)
        live_issue = self._gateway.get_issue(proposal.target_issue_key)
        if not live_issue:
            self._store.update_proposal_status(proposal.id, "stale")
            raise StaleStateError(f"Target issue {proposal.target_issue_key} no longer exists.")

        live_assignee = live_issue.assignee.account_id if live_issue.assignee else None
        expected_assignee = proposal.expected_state.get("assignee_account_id")
        if live_assignee != expected_assignee:
            self._store.update_proposal_status(proposal.id, "stale")
            self._audit(
                correlation_id,
                "mutation_blocked_stale",
                approval.approver_id,
                proposal.id,
                {"expected_assignee": expected_assignee, "live_assignee": live_assignee},
            )
            raise StaleStateError(
                f"Stale state for {proposal.target_issue_key}: expected assignee "
                f"{expected_assignee}, found {live_assignee}."
            )

        # 3. Re-run deterministic WIP & eligibility policy check
        sprint_issues = self._gateway.list_sprint_issues(policy.project_key, sprint_id=None)
        workloads = calculate_member_workloads(sprint_issues, policy)
        ranked = self._assignment.rank_candidates(live_issue, policy, workloads)
        target_candidate = next(
            (c for c in ranked if c.account_id == proposal.to_account_id), None
        )
        if not target_candidate or not target_candidate.eligible:
            self._store.update_proposal_status(proposal.id, "stale")
            reasons = target_candidate.exclusion_reasons if target_candidate else ["unknown_member"]
            raise StaleStateError(
                f"Target {proposal.to_account_id} is no longer eligible: {reasons}"
            )

        # 4. Execute exact approved mutation with timeout reconciliation (AC-15)
        self._store.update_proposal_status(proposal.id, "executing")
        reconciled = False
        try:
            self._gateway.assign_issue(proposal.target_issue_key, proposal.to_account_id)
        except TimeoutError:
            # Ambiguous write: reconcile against Jira before deciding outcome
            refetched = self._gateway.get_issue(proposal.target_issue_key)
            if refetched and refetched.assignee and refetched.assignee.account_id == proposal.to_account_id:
                reconciled = True
            else:
                self._store.update_proposal_status(proposal.id, "failed")
                self._audit(
                    correlation_id,
                    "mutation_timeout_unreconciled",
                    approval.approver_id,
                    proposal.id,
                    {"target": proposal.target_issue_key},
                )
                raise

        self._store.update_proposal_status(proposal.id, "executed")
        updated_prop = self._store.get_proposal(proposal.id) or proposal
        self._audit(
            correlation_id,
            "mutation_executed",
            approval.approver_id,
            proposal.id,
            {
                "target_issue_key": proposal.target_issue_key,
                "to_account_id": proposal.to_account_id,
                "reconciled_after_timeout": reconciled,
            },
        )
        return MutationOutcome(proposal=updated_prop, reconciled_after_timeout=reconciled)

    def _audit(
        self,
        correlation_id: str,
        event_type: str,
        actor: str,
        entity_id: str,
        metadata: dict[str, object],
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