from __future__ import annotations

import json
import re
from typing import Literal

from pydantic import BaseModel

from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.providers.openai_compat import MockLLMAdapter

AllowedWorkflow = Literal[
    "shape-sprint",
    "triage-queue",
    "suggest-owner",
    "balance-load",
    "inspect-sprint",
    "surface-risk",
    "progress-pulse",
    "standup-brief",
    "retro-notes",
    "unsupported",
]

_ISSUE_KEY_RE = re.compile(r"\b([A-Z][A-Z0-9_]+-\d+)\b")

_ROUTER_SYSTEM_PROMPT = """You are the strict intent router for Jira Sherpa.
Map the user's question to EXACTLY ONE allowed read-only workflow, or "unsupported" if they request a destructive or out-of-scope Jira action (such as deleting issues, editing descriptions, closing sprints, or bypassing approval).

Allowed workflows:
- "standup-brief": daily standup summary, what is done/in progress/blocked today
- "inspect-sprint": sprint health check, blockers, unassigned sprint items, missing estimates
- "surface-risk": delivery risks, high/medium threats to sprint completion
- "progress-pulse": sprint progress, recent status transitions, velocity/movement over time
- "triage-queue": backlog triage, bug urgency, missing metadata across project + backlog
- "shape-sprint": sprint planning, capacity check, what fits in the next sprint
- "suggest-owner": who should own or be assigned to a specific issue key (always dry-run proposal only)
- "balance-load": workload balancing, developer overload, WIP reassignments (always dry-run proposals only)
- "retro-notes": retrospective themes, sprint patterns, lessons learned
- "unsupported": destructive actions (delete/purge/close sprint), arbitrary edits, or requests to bypass governance/WIP limits

Return ONLY a single JSON object with keys:
{
  "workflow": "<one of the allowed values>",
  "issue_key": "<e.g. SHERPA-4 or null>",
  "since": "<YYYY-MM-DD or null>",
  "reason": "<1 short sentence explaining the route>"
}
Do not include markdown prose outside the JSON object."""


class RoutedDecision(BaseModel):
    workflow: AllowedWorkflow
    issue_key: str | None = None
    since: str | None = None
    reason: str


def _extract_json_object(raw: str) -> dict | None:
    cleaned = raw.strip()
    if cleaned.startswith("```"):
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
    start = cleaned.find("{")
    end = cleaned.rfind("}")
    if start == -1 or end == -1 or end < start:
        return None
    try:
        return json.loads(cleaned[start : end + 1])
    except json.JSONDecodeError:
        return None


def _heuristic_route(question: str) -> RoutedDecision:
    q = question.lower()
    issue_match = _ISSUE_KEY_RE.search(question)
    issue_key = issue_match.group(1) if issue_match else None

    if any(w in q for w in ("delete ", "remove ", "purge ", "close sprint", "bypass approval")):
        return RoutedDecision(
            workflow="unsupported",
            reason="Destructive or governance-bypassing Jira actions are not exposed to the AI router.",
        )
    if any(w in q for w in ("standup", "morning brief", "daily brief")):
        return RoutedDecision(workflow="standup-brief", reason="Matched standup briefing intent.")
    if any(w in q for w in ("retro", "retrospective", "lessons")):
        return RoutedDecision(workflow="retro-notes", reason="Matched retrospective intent.")
    if any(w in q for w in ("progress", "transition", "changelog", "moved", "pulse")):
        return RoutedDecision(workflow="progress-pulse", reason="Matched sprint progress/changelog intent.")
    if any(w in q for w in ("triage", "backlog", "injection", "bug queue")):
        return RoutedDecision(workflow="triage-queue", reason="Matched backlog triage intent.")
    if any(w in q for w in ("shape", "plan sprint", "capacity", "next sprint")):
        return RoutedDecision(workflow="shape-sprint", reason="Matched sprint planning intent.")
    if any(w in q for w in ("balance", "overload", "rebalance", "redistribute")):
        return RoutedDecision(workflow="balance-load", reason="Matched workload balancing intent.")
    if any(w in q for w in ("assign", "owner", " own ", "who should take", "who can take", "who should handle")):
        if issue_key:
            return RoutedDecision(
                workflow="suggest-owner",
                issue_key=issue_key,
                reason=f"Routed assignment query for {issue_key} to gated dry-run suggest-owner.",
            )
        return RoutedDecision(workflow="balance-load", reason="Routed team assignment query to balance-load.")
    if any(w in q for w in ("risk", "danger", "slip", "miss deadline")):
        return RoutedDecision(workflow="surface-risk", reason="Matched delivery risk intent.")
    return RoutedDecision(workflow="inspect-sprint", reason="Defaulted general sprint query to inspect-sprint.")


class IntentRouter:
    def __init__(self, llm: LLMAdapter) -> None:
        self._llm = llm

    def route(self, question: str) -> RoutedDecision:
        if isinstance(self._llm, MockLLMAdapter):
            return _heuristic_route(question)

        # Hard pre-check for destructive requests before even spending an LLM call
        q_lower = question.lower()
        if any(w in q_lower for w in ("delete ", "purge ", "drop ", "close sprint", "bypass approval")):
            return RoutedDecision(
                workflow="unsupported",
                reason="Blocked destructive or governance-bypassing request before routing.",
            )

        try:
            raw = self._llm.synthesize(_ROUTER_SYSTEM_PROMPT, question)
            parsed = _extract_json_object(raw)
            if parsed:
                decision = RoutedDecision.model_validate(parsed)
                if decision.workflow == "suggest-owner" and not decision.issue_key:
                    m = _ISSUE_KEY_RE.search(question)
                    if m:
                        decision.issue_key = m.group(1)
                return decision
        except Exception:
            pass

        fallback = _heuristic_route(question)
        fallback.reason = f"{fallback.reason} (fallback heuristic)"
        return fallback