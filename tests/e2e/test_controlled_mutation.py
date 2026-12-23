from pathlib import Path
import pytest

from jira_sherpa.domain.models.team import TeamMemberConfig, TeamPolicy
from jira_sherpa.governance.executor import MutationExecutor, StaleStateError
from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.integrations.jira.mock import MockJiraGateway
from jira_sherpa.persistence.sqlite_store import GovernanceStore


def _policy() -> TeamPolicy:
    return TeamPolicy(
        project_key="PROJ",
        members=[
            TeamMemberConfig(member_key="dev1", jira_account_id="acc-dev-1", display_name="Aarav Mehta", wip_limit=3),
            TeamMemberConfig(member_key="dev2", jira_account_id="acc-dev-2", display_name="Priya Nair", wip_limit=3),
        ],
    )


def test_approved_assignment_executes_and_audits_ac16(tmp_path: Path):
    gateway = MockJiraGateway()
    store = GovernanceStore(tmp_path / "gov.db")
    gov = GovernanceService(store, approval_secret="secret-key", authorized_approvers=["lead-1"])
    executor = MutationExecutor(gateway, store, gov, write_mode_enabled=True)

    prop = gov.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee_account_id": None})
    gov.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    outcome = executor.apply(prop.id, policy=_policy(), correlation_id="corr_1")
    assert outcome.proposal.status == "executed"
    assert gateway.get_issue("PROJ-102").assignee.account_id == "acc-dev-2"

    events = [e.event_type for e in store.list_audit_events(entity_id=prop.id)]
    assert events == ["proposal_created", "approval_granted", "approval_consumed", "mutation_executed"]


def test_write_mode_disabled_blocks_mutation(tmp_path: Path):
    gateway = MockJiraGateway()
    store = GovernanceStore(tmp_path / "gov.db")
    gov = GovernanceService(store, approval_secret="secret-key", authorized_approvers=["lead-1"])
    executor = MutationExecutor(gateway, store, gov, write_mode_enabled=False)

    prop = gov.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee_account_id": None})
    gov.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    with pytest.raises(GovernanceError, match="Write mode is disabled"):
        executor.apply(prop.id, policy=_policy(), correlation_id="corr_1")


def test_stale_jira_precondition_marks_proposal_stale_ac13(tmp_path: Path):
    gateway = MockJiraGateway()
    store = GovernanceStore(tmp_path / "gov.db")
    gov = GovernanceService(store, approval_secret="secret-key", authorized_approvers=["lead-1"])
    executor = MutationExecutor(gateway, store, gov, write_mode_enabled=True)

    prop = gov.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee_account_id": None})
    gov.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    # Simulate someone else assigning PROJ-102 in Jira before apply
    gateway.assign_issue("PROJ-102", "acc-dev-1")

    with pytest.raises(StaleStateError, match="Stale state"):
        executor.apply(prop.id, policy=_policy(), correlation_id="corr_1")

    assert store.get_proposal(prop.id).status == "stale"


def test_write_timeout_reconciles_against_jira_ac15(tmp_path: Path):
    class TimeoutAfterWriteGateway(MockJiraGateway):
        def assign_issue(self, issue_key: str, account_id: str):
            super().assign_issue(issue_key, account_id)
            raise TimeoutError("Simulated network timeout after Jira applied write")

    gateway = TimeoutAfterWriteGateway()
    store = GovernanceStore(tmp_path / "gov.db")
    gov = GovernanceService(store, approval_secret="secret-key", authorized_approvers=["lead-1"])
    executor = MutationExecutor(gateway, store, gov, write_mode_enabled=True)

    prop = gov.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee_account_id": None})
    gov.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    outcome = executor.apply(prop.id, policy=_policy(), correlation_id="corr_1")
    assert outcome.reconciled_after_timeout is True
    assert outcome.proposal.status == "executed"