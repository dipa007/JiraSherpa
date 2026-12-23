from __future__ import annotations

from jira_sherpa.domain.models.analysis import MemberWorkload
from jira_sherpa.domain.models.jira import Issue
from jira_sherpa.domain.models.team import TeamPolicy

_DONE_STATUSES = {"done", "closed", "resolved"}
_WIP_STATUSES = {"in progress", "in review", "blocked"}


def is_done(issue: Issue) -> bool:
    return issue.status.strip().lower() in _DONE_STATUSES


def is_wip(issue: Issue) -> bool:
    return issue.status.strip().lower() in _WIP_STATUSES


def calculate_member_workloads(
    issues: list[Issue], policy: TeamPolicy
) -> dict[str, MemberWorkload]:
    workloads: dict[str, MemberWorkload] = {
        m.jira_account_id: MemberWorkload(
            account_id=m.jira_account_id,
            display_name=m.display_name,
            active=m.active,
            wip_count=0,
            wip_limit=m.wip_limit,
            assigned_points=0.0,
            capacity_points=m.capacity_points,
        )
        for m in policy.members
    }

    for issue in issues:
        if not issue.assignee or is_done(issue):
            continue
        acc_id = issue.assignee.account_id
        if acc_id not in workloads:
            continue

        wl = workloads[acc_id]
        if is_wip(issue):
            wl.wip_count += 1
        if issue.story_points is None:
            wl.unestimated_issue_keys.append(issue.key)
        else:
            wl.assigned_points += issue.story_points

    return workloads