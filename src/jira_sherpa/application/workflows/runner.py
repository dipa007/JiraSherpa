from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from jira_sherpa.ai.providers.base import LLMAdapter
from jira_sherpa.ai.providers.openai_compat import MockLLMAdapter
from jira_sherpa.ai.synthesizer import WorkflowSynthesizer
from jira_sherpa.application.workflows.models import (
    ActionProposalPreview,
    WorkflowRequest,
    WorkflowResult,
    WorkflowSource,
)
from jira_sherpa.domain.models.jira import Issue
from jira_sherpa.domain.models.team import TeamPolicy
from jira_sherpa.domain.services.assignment import AssignmentService
from jira_sherpa.domain.services.inspector import SprintInspector
from jira_sherpa.domain.services.load_balancer import LoadBalancer
from jira_sherpa.domain.services.workload import calculate_member_workloads, is_done, is_wip
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.persistence.repositories.team_config import TeamConfigRepository


class WorkflowRunner:
    def __init__(
        self,
        gateway: JiraGateway,
        team_repo: TeamConfigRepository,
        llm: LLMAdapter | None = None,
    ) -> None:
        self._gateway = gateway
        self._team_repo = team_repo
        self._synthesizer = WorkflowSynthesizer(llm or MockLLMAdapter())
        self._assignment = AssignmentService()
        self._balancer = LoadBalancer(self._assignment)
        self._inspector = SprintInspector()

    def run(self, req: WorkflowRequest) -> WorkflowResult:
        run_id = f"run_{uuid.uuid4().hex[:8]}"
        correlation_id = f"corr_{uuid.uuid4().hex[:8]}"
        policy, loaded_from_file = self._team_repo.get_policy(req.project_key)

        source = WorkflowSource(
            provider=self._gateway.provider_name,
            project_key=req.project_key,
            sprint_id=req.sprint_id,
            issue_key=req.issue_key,
        )
        caveats: list[str] = []
        if not loaded_from_file:
            caveats.append(
                "No team.yaml found; using built-in defaults. Run `jsherpa init` for team skills/WIP."
            )

        handlers = {
            "shape-sprint": self._shape_sprint,
            "triage-queue": self._triage_queue,
            "suggest-owner": self._suggest_owner,
            "balance-load": self._balance_load,
            "inspect-sprint": self._inspect_sprint,
            "surface-risk": self._surface_risk,
            "progress-pulse": self._progress_pulse,
            "standup-brief": self._standup_brief,
            "retro-notes": self._retro_notes,
        }
        if req.workflow not in handlers:
            raise ValueError(f"Unknown workflow: {req.workflow}")

        issues = self._fetch_issues(req)
        summary, findings, proposals, extra_caveats, status = handlers[req.workflow](req, policy, issues)
        caveats.extend(extra_caveats)

        ai_analysis: str | None = None
        if status not in ("failed", "blocked"):
            ai_analysis, llm_caveat = self._synthesizer.synthesize(
                workflow=req.workflow,
                deterministic_summary=summary,
                findings=findings,
                issues=issues,
            )
            if llm_caveat:
                caveats.append(llm_caveat)

        return WorkflowResult(
            run_id=run_id,
            correlation_id=correlation_id,
            workflow=req.workflow,
            status=status,
            source=source,
            summary=summary,
            ai_analysis=ai_analysis,
            findings=findings,
            proposals=proposals,
            caveats=caveats,
        )

    def _fetch_issues(self, req: WorkflowRequest) -> list[Issue]:
        if req.workflow in ("triage-queue", "shape-sprint"):
            return self._gateway.list_project_issues(req.project_key)
        return self._gateway.list_sprint_issues(req.project_key, req.sprint_id)

    def _shape_sprint(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        total_capacity = sum(m.capacity_points for m in policy.members if m.active)
        if total_capacity <= 0:
            total_capacity = 20.0

        priority_rank = {"highest": 1, "high": 2, "medium": 3, "low": 4}
        ordered = sorted(
            issues,
            key=lambda i: (priority_rank.get((i.priority or "medium").lower(), 3), i.key),
        )

        included: list[dict[str, Any]] = []
        deferred: list[dict[str, Any]] = []
        used_points = 0.0
        caveats: list[str] = []

        for issue in ordered:
            if issue.story_points is None:
                deferred.append({
                    "issue_key": issue.key,
                    "decision": "deferred",
                    "reason": "missing_story_points",
                })
                caveats.append(f"{issue.key} deferred: missing story point estimate.")
                continue

            if used_points + issue.story_points <= total_capacity:
                used_points += issue.story_points
                included.append({
                    "issue_key": issue.key,
                    "decision": "included",
                    "story_points": issue.story_points,
                    "priority": issue.priority,
                })
            else:
                deferred.append({
                    "issue_key": issue.key,
                    "decision": "deferred",
                    "story_points": issue.story_points,
                    "reason": f"exceeds_capacity ({used_points}/{total_capacity} pts)",
                })

        summary = (
            f"Proposed sprint scope: {len(included)} included ({used_points}/{total_capacity} pts), "
            f"{len(deferred)} deferred."
        )
        return summary, included + deferred, [], caveats, "success"

    def _triage_queue(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        findings: list[dict[str, Any]] = []
        for issue in issues:
            missing: list[str] = []
            if issue.story_points is None:
                missing.append("story_points")
            if issue.assignee is None:
                missing.append("assignee")
            if not issue.priority:
                missing.append("priority")

            if is_done(issue):
                action = "closed"
            elif missing:
                action = "clarify"
            elif is_wip(issue):
                action = "monitor"
            else:
                action = "prioritize"

            findings.append({
                "issue_key": issue.key,
                "issue_type": issue.issue_type,
                "priority": issue.priority or "unset",
                "missing_metadata": missing,
                "recommended_action": action,
            })

        summary = f"Triaged {len(findings)} issues in {req.project_key}."
        return summary, findings, [], [], "success"

    def _suggest_owner(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        target = next((i for i in issues if i.key == req.issue_key), None)
        if not target and req.issue_key:
            target = self._gateway.get_issue(req.issue_key)
        if not target:
            return f"Issue {req.issue_key} not found.", [], [], ["Issue key not found in Jira."], "failed"

        if not policy.members:
            return (
                "Cannot rank owners without team members in team.yaml.",
                [],
                [],
                ["Run `jsherpa init --project <KEY>` to populate team members."],
                "blocked",
            )

        workloads = calculate_member_workloads(issues, policy)
        if all(i.key != target.key for i in issues):
            issues.append(target)
        
        ranked = self._assignment.rank_candidates(target, policy, workloads)
        findings = [c.model_dump() for c in ranked]
        proposals: list[ActionProposalPreview] = []

        eligible = [c for c in ranked if c.eligible]
        if eligible:
            best = eligible[0]
            proposals.append(
                ActionProposalPreview(
                    target_issue_key=target.key,
                    from_account_id=target.assignee.account_id if target.assignee else None,
                    to_account_id=best.account_id,
                    reason=f"Top eligible candidate ({best.display_name}, score={best.total_score}).",
                    dry_run=True,
                )
            )
            summary = f"Top owner for {target.key}: {best.display_name} ({best.account_id})."
        else:
            summary = f"No eligible developers available for {target.key} under current WIP/active rules."

        return summary, findings, proposals, [], "success"

    def _balance_load(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        if not policy.members:
            return (
                "Cannot balance load without team members in team.yaml.",
                [],
                [],
                ["Run `jsherpa init --project <KEY>` to populate team members."],
                "blocked",
            )

        moves = self._balancer.propose_moves(issues, policy)
        findings = [m.model_dump() for m in moves]
        proposals = [
            ActionProposalPreview(
                target_issue_key=m.issue_key,
                from_account_id=m.from_account_id,
                to_account_id=m.to_account_id,
                reason=m.reason,
                dry_run=True,
                metadata={
                    "from_wip_before": m.from_wip_before,
                    "from_wip_after": m.from_wip_after,
                    "to_wip_before": m.to_wip_before,
                    "to_wip_after": m.to_wip_after,
                },
            )
            for m in moves
        ]
        summary = f"Proposed {len(moves)} safe reassignment(s) to balance workload."
        return summary, findings, proposals, [], "success"

    def _inspect_sprint(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        findings = [f.model_dump() for f in self._inspector.inspect(issues, policy)]
        summary = f"Sprint inspection found {len(findings)} issue(s) requiring attention."
        return summary, findings, [], [], "success"

    def _surface_risk(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        raw_findings = self._inspector.inspect(issues, policy)
        high_or_med = [f.model_dump() for f in raw_findings if f.severity in ("high", "medium")]
        summary = f"Surfaced {len(high_or_med)} medium/high delivery risk(s)."
        return summary, high_or_med, [], [], "success"

    def _progress_pulse(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        by_status: dict[str, list[str]] = {}
        for issue in issues:
            by_status.setdefault(issue.status, []).append(issue.key)

        changelogs = self._gateway.get_issue_changelogs([i.key for i in issues])
        since_dt: datetime | None = None
        if req.since:
            try:
                since_dt = datetime.fromisoformat(req.since.replace("Z", "+00:00"))
                if since_dt.tzinfo is None:
                    since_dt = since_dt.replace(tzinfo=timezone.utc)
            except ValueError:
                since_dt = None

        transitions: list[dict[str, Any]] = []
        id_to_key = {i.id: i.key for i in issues}
        transitions: list[dict[str, Any]] = []
        for raw_id, events in changelogs.items():
            resolved_key = id_to_key.get(raw_id, raw_id)
            for ev in events:
                ...
                transitions.append({"issue_key": resolved_key, **ev})
        for issue_key, events in changelogs.items():
            for ev in events:
                ev_time_str = str(ev.get("created") or "")
                if since_dt and ev_time_str:
                    try:
                        ev_dt = datetime.fromisoformat(ev_time_str.replace("Z", "+00:00"))
                    except ValueError:
                        try:
                            ev_dt = datetime.strptime(ev_time_str[:19], "%Y-%m-%d %H:%M:%S").replace(
                                tzinfo=timezone.utc
                            )
                        except ValueError:
                            ev_dt = None
                    if ev_dt and ev_dt.tzinfo is None:
                        ev_dt = ev_dt.replace(tzinfo=timezone.utc)
                    if ev_dt and ev_dt < since_dt:
                        continue
                transitions.append({"issue_key": issue_key, **ev})

        findings: list[dict[str, Any]] = [
            {"status": k, "count": len(v), "issues": v} for k, v in by_status.items()
        ]
        if transitions:
            findings.append({"recent_transitions": transitions})

        caveats: list[str] = []
        status = "success" if changelogs else "partial"
        if not changelogs:
            caveats.append("No Jira changelog entries returned; showing current status snapshot.")

        summary = (
            f"Progress pulse across {len(issues)} sprint issue(s) "
            f"with {len(transitions)} recorded transition(s) (since={req.since or 'sprint start'})."
        )
        return summary, findings, [], caveats, status

    def _standup_brief(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        completed = [i.key for i in issues if is_done(i)]
        in_progress = [
            {"issue_key": i.key, "assignee": i.assignee.display_name if i.assignee else "Unassigned"}
            for i in issues if is_wip(i)
        ]
        blocked = [
            i.key for i in issues
            if i.status.lower() == "blocked" or "blocked" in {l.lower() for l in i.labels}
        ]
        findings = [
            {"section": "completed", "items": completed},
            {"section": "in_progress", "items": in_progress},
            {"section": "blocked", "items": blocked},
        ]
        caveats = ["Compiled strictly from Jira issue fields; no developer statements were fabricated."]
        summary = (
            f"Standup brief ({req.target_date or datetime.now(timezone.utc).date().isoformat()}): "
            f"{len(completed)} done, {len(in_progress)} in progress, {len(blocked)} blocked."
        )
        return summary, findings, [], caveats, "success"

    def _retro_notes(
        self, req: WorkflowRequest, policy: TeamPolicy, issues: list[Issue]
    ) -> tuple[str, list[dict[str, Any]], list[ActionProposalPreview], list[str], str]:
        inspected = self._inspector.inspect(issues, policy)
        stale_keys = [f.issue_key for f in inspected if f.category == "stale"]
        unestimated_keys = [f.issue_key for f in inspected if f.category == "missing_estimate"]

        findings = [
            {
                "pattern": "aging_work",
                "evidence_issues": stale_keys,
                "discussion_prompt": "What slowed down aging tickets, and should we tighten WIP limits?",
            },
            {
                "pattern": "missing_estimates",
                "evidence_issues": unestimated_keys,
                "discussion_prompt": "Should we add an estimation check to our Definition of Ready?",
            },
        ]
        caveats = ["Discussion aid based on Jira patterns only; not attributed team testimony."]
        summary = f"Prepared {len(findings)} evidence-backed retrospective discussion prompt(s)."
        return summary, findings, [], caveats, "success"