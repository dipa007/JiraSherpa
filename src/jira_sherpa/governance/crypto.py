from __future__ import annotations

import hashlib
import hmac
import json
from typing import Any


def canonicalize_payload(payload: dict[str, Any]) -> str:
    """Deterministic JSON serialization for hashing and signing."""
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def compute_digest(canonical_payload: str) -> str:
    return hashlib.sha256(canonical_payload.encode("utf-8")).hexdigest()


def sign_approval(
    secret: str,
    proposal_id: str,
    payload_digest: str,
    approver_id: str,
    expires_at_iso: str,
    nonce: str,
    policy_version: str,
) -> str:
    if not secret:
        raise ValueError("APPROVAL_SECRET must be set to sign approvals.")
    message = "|".join(
        [proposal_id, payload_digest, approver_id, expires_at_iso, nonce, policy_version]
    )
    return hmac.new(
        secret.encode("utf-8"),
        message.encode("utf-8"),
        hashlib.sha256,
    ).hexdigest()


def verify_signature(expected_sig: str, actual_sig: str) -> bool:
    return hmac.compare_digest(expected_sig, actual_sig)