from datetime import datetime, timedelta, timezone
from pathlib import Path
import pytest

from jira_sherpa.governance.service import GovernanceError, GovernanceService
from jira_sherpa.persistence.sqlite_store import GovernanceStore


def _make_service(tmp_path: Path, secret: str | None = "test-hmac-secret-key") -> tuple[GovernanceStore, GovernanceService]:
    store = GovernanceStore(tmp_path / "gov.db")
    svc = GovernanceService(store=store, approval_secret=secret, authorized_approvers=["lead-1"])
    return store, svc


def test_missing_approval_is_rejected_ac10(tmp_path: Path):
    _, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None})

    with pytest.raises(GovernanceError, match="No approval record"):
        svc.verify_and_consume_approval(prop.id, "corr_1")


def test_unauthorized_approver_is_rejected(tmp_path: Path):
    _, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None})

    with pytest.raises(GovernanceError, match="not in AUTHORIZED_APPROVERS"):
        svc.approve_proposal(prop.id, approver_id="random-user", correlation_id="corr_1")


def test_payload_tampering_invalidates_approval_ac11(tmp_path: Path):
    store, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None})
    svc.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    # Simulate database tampering of canonical payload after approval
    with store._connect() as conn:
        conn.execute(
            "UPDATE action_proposals SET canonical_payload = ? WHERE id = ?",
            ('{"tampered":true}', prop.id),
        )

    with pytest.raises(GovernanceError, match="digest mismatch"):
        svc.verify_and_consume_approval(prop.id, "corr_1")


def test_approval_replay_cannot_execute_twice_ac12(tmp_path: Path):
    _, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None})
    svc.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    # First consumption succeeds
    svc.verify_and_consume_approval(prop.id, "corr_1")

    # Second consumption (replay) must fail
    with pytest.raises(GovernanceError, match="replay"):
        svc.verify_and_consume_approval(prop.id, "corr_1")


def test_expired_approval_is_rejected(tmp_path: Path):
    _, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None}, ttl_minutes=5)
    svc.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")

    future = datetime.now(timezone.utc) + timedelta(minutes=10)
    with pytest.raises(GovernanceError, match="expired"):
        svc.verify_and_consume_approval(prop.id, "corr_1", now=future)


def test_audit_links_proposal_and_approval_ac16(tmp_path: Path):
    store, svc = _make_service(tmp_path)
    prop = svc.create_proposal("run_1", "corr_1", "PROJ-102", None, "acc-dev-2", {"assignee": None})
    svc.approve_proposal(prop.id, approver_id="lead-1", correlation_id="corr_1")
    svc.verify_and_consume_approval(prop.id, "corr_1")

    events = store.list_audit_events(entity_id=prop.id)
    types = [e.event_type for e in events]
    assert types == ["proposal_created", "approval_granted", "approval_consumed"]