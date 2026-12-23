from __future__ import annotations

from datetime import datetime, timedelta, timezone

from jira_sherpa.domain.models.analysis import Finding
from jira_sherpa.domain.models.jira import Issue
from jira_sherpa.domain.models.team import TeamPolicy
from jira_sherpa.domain.services.workload import is_done


class SprintInspector:
    def inspect(
        self, issues: list[Issue], policy: TeamPolicy, now: datetime | None = None
    ) -> list[Finding]:
        ref_now = now or datetime.now(timezone.utc)
        stale_cutoff = ref_now - timedelta(days=policy.thresholds.stale_days)
        findings: list[Finding] = []

        for issue in issues:
            if is_done(issue):
                continue

            if issue.updated_at < stale_cutoff:
                days_stale = (ref_now - issue.updated_at).days
                findings.append(
                    Finding(
                        category="stale",
                        severity="medium" if days_stale < policy.thresholds.stale_days * 2 else "high",
                        issue_key=issue.key,
                        rule_triggered=f"stale_days>{policy.thresholds.stale_days}",
                        message=f"{issue.key} has not been updated for {days_stale} days.",
                        evidence={"updated_at": issue.updated_at.isoformat(), "days_stale": days_stale},
                    )
                )

            if issue.status.strip().lower() == "blocked" or "blocked" in {
                l.lower() for l in issue.labels
            }:
                findings.append(
                    Finding(
                        category="blocker",
                        severity="high",
                        issue_key=issue.key,
                        rule_triggered="status_or_label_blocked",
                        message=f"{issue.key} is marked as blocked.",
                        evidence={"status": issue.status, "labels": issue.labels},
                    )
                )

            if issue.assignee is None:
                findings.append(
                    Finding(
                        category="unassigned",
                        severity="medium",
                        issue_key=issue.key,
                        rule_triggered="active_issue_unassigned",
                        message=f"{issue.key} has no assignee.",
                        evidence={"status": issue.status},
                    )
                )

            if issue.story_points is None:
                findings.append(
                    Finding(
                        category="missing_estimate",
                        severity="low",
                        issue_key=issue.key,
                        rule_triggered="missing_story_points",
                        message=f"{issue.key} is missing a story point estimate (not treated as 0).",
                        evidence={"story_points": None},
                    )
                )

            if issue.due_date and issue.due_date < ref_now:
                findings.append(
                    Finding(
                        category="overdue",
                        severity="high",
                        issue_key=issue.key,
                        rule_triggered="past_due_date",
                        message=f"{issue.key} is past its due date.",
                        evidence={"due_date": issue.due_date.isoformat()},
                    )
                )

        return findings