from __future__ import annotations

import json
import sqlite3
from datetime import datetime
from pathlib import Path

from contextlib import contextmanager
from typing import Iterator

from jira_sherpa.governance.models import ActionProposal, ApprovalRecord, AuditEvent, ProposalStatus


class GovernanceStore:
    def __init__(self, db_path: Path) -> None:
        self.db_path = db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._init_schema()

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        conn = sqlite3.connect(self.db_path)
        conn.row_factory = sqlite3.Row
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def _init_schema(self) -> None:
        with self._connect() as conn:
            conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS action_proposals (
                    id TEXT PRIMARY KEY,
                    run_id TEXT NOT NULL,
                    action_type TEXT NOT NULL,
                    target_issue_key TEXT NOT NULL,
                    from_account_id TEXT,
                    to_account_id TEXT NOT NULL,
                    expected_state TEXT NOT NULL,
                    canonical_payload TEXT NOT NULL,
                    payload_digest TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    status TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS approvals (
                    id TEXT PRIMARY KEY,
                    proposal_id TEXT NOT NULL,
                    approver_id TEXT NOT NULL,
                    approved_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    nonce TEXT NOT NULL UNIQUE,
                    signature TEXT NOT NULL,
                    policy_version TEXT NOT NULL,
                    status TEXT NOT NULL,
                    consumed_at TEXT
                );

                CREATE TABLE IF NOT EXISTS audit_events (
                    id TEXT PRIMARY KEY,
                    correlation_id TEXT NOT NULL,
                    event_type TEXT NOT NULL,
                    actor TEXT NOT NULL,
                    entity_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    sanitized_metadata TEXT NOT NULL
                );
                """
            )

    def save_proposal(self, proposal: ActionProposal) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO action_proposals (
                    id, run_id, action_type, target_issue_key, from_account_id, to_account_id,
                    expected_state, canonical_payload, payload_digest, policy_version,
                    created_at, expires_at, status
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    proposal.id,
                    proposal.run_id,
                    proposal.action_type,
                    proposal.target_issue_key,
                    proposal.from_account_id,
                    proposal.to_account_id,
                    json.dumps(proposal.expected_state),
                    proposal.canonical_payload,
                    proposal.payload_digest,
                    proposal.policy_version,
                    proposal.created_at.isoformat(),
                    proposal.expires_at.isoformat(),
                    proposal.status,
                ),
            )

    def get_proposal(self, proposal_id: str) -> ActionProposal | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM action_proposals WHERE id = ?", (proposal_id,)
            ).fetchone()
        if not row:
            return None
        return ActionProposal(
            id=row["id"],
            run_id=row["run_id"],
            action_type=row["action_type"],
            target_issue_key=row["target_issue_key"],
            from_account_id=row["from_account_id"],
            to_account_id=row["to_account_id"],
            expected_state=json.loads(row["expected_state"]),
            canonical_payload=row["canonical_payload"],
            payload_digest=row["payload_digest"],
            policy_version=row["policy_version"],
            created_at=datetime.fromisoformat(row["created_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            status=row["status"],
        )

    def update_proposal_status(self, proposal_id: str, status: ProposalStatus) -> None:
        with self._connect() as conn:
            conn.execute(
                "UPDATE action_proposals SET status = ? WHERE id = ?",
                (status, proposal_id),
            )

    def save_approval(self, approval: ApprovalRecord) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO approvals (
                    id, proposal_id, approver_id, approved_at, expires_at,
                    nonce, signature, policy_version, status, consumed_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    approval.id,
                    approval.proposal_id,
                    approval.approver_id,
                    approval.approved_at.isoformat(),
                    approval.expires_at.isoformat(),
                    approval.nonce,
                    approval.signature,
                    approval.policy_version,
                    approval.status,
                    approval.consumed_at.isoformat() if approval.consumed_at else None,
                ),
            )

    def get_latest_approval(self, proposal_id: str) -> ApprovalRecord | None:
        with self._connect() as conn:
            row = conn.execute(
                "SELECT * FROM approvals WHERE proposal_id = ? ORDER BY approved_at DESC LIMIT 1",
                (proposal_id,),
            ).fetchone()
        if not row:
            return None
        return ApprovalRecord(
            id=row["id"],
            proposal_id=row["proposal_id"],
            approver_id=row["approver_id"],
            approved_at=datetime.fromisoformat(row["approved_at"]),
            expires_at=datetime.fromisoformat(row["expires_at"]),
            nonce=row["nonce"],
            signature=row["signature"],
            policy_version=row["policy_version"],
            status=row["status"],
            consumed_at=datetime.fromisoformat(row["consumed_at"]) if row["consumed_at"] else None,
        )

    def consume_approval_atomic(self, approval_id: str, consumed_at: datetime) -> bool:
        """Atomically marks an approved record as consumed. Returns False on replay."""
        with self._connect() as conn:
            cur = conn.execute(
                "UPDATE approvals SET status = 'consumed', consumed_at = ? "
                "WHERE id = ? AND status = 'approved'",
                (consumed_at.isoformat(), approval_id),
            )
            return cur.rowcount == 1

    def append_audit(self, event: AuditEvent) -> None:
        with self._connect() as conn:
            conn.execute(
                """
                INSERT INTO audit_events (
                    id, correlation_id, event_type, actor, entity_id, timestamp, sanitized_metadata
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    event.id,
                    event.correlation_id,
                    event.event_type,
                    event.actor,
                    event.entity_id,
                    event.timestamp.isoformat(),
                    json.dumps(event.sanitized_metadata),
                ),
            )

    def list_audit_events(self, entity_id: str | None = None) -> list[AuditEvent]:
        with self._connect() as conn:
            if entity_id:
                rows = conn.execute(
                    "SELECT * FROM audit_events WHERE entity_id = ? ORDER BY timestamp ASC",
                    (entity_id,),
                ).fetchall()
            else:
                rows = conn.execute(
                    "SELECT * FROM audit_events ORDER BY timestamp ASC"
                ).fetchall()
        return [
            AuditEvent(
                id=r["id"],
                correlation_id=r["correlation_id"],
                event_type=r["event_type"],
                actor=r["actor"],
                entity_id=r["entity_id"],
                timestamp=datetime.fromisoformat(r["timestamp"]),
                sanitized_metadata=json.loads(r["sanitized_metadata"]),
            )
            for r in rows
        ]
    def list_proposals(self, limit: int = 25) -> list[ActionProposal]:
        with self._connect() as conn:
            rows = conn.execute(
                "SELECT id FROM action_proposals ORDER BY created_at DESC LIMIT ?",
                (limit,),
            ).fetchall()
        proposals: list[ActionProposal] = []
        for row in rows:
            prop = self.get_proposal(row[0])
            if prop:
                proposals.append(prop)
        return proposals