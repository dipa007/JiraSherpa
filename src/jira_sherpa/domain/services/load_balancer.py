from __future__ import annotations

from jira_sherpa.domain.models.analysis import ReassignmentMove
from jira_sherpa.domain.models.jira import Issue
from jira_sherpa.domain.models.team import TeamPolicy
from jira_sherpa.domain.services.assignment import AssignmentService
from jira_sherpa.domain.services.workload import calculate_member_workloads, is_done, is_wip


class LoadBalancer:
    def __init__(self, assignment_service: AssignmentService | None = None) -> None:
        self._assignment = assignment_service or AssignmentService()

    def propose_moves(self, issues: list[Issue], policy: TeamPolicy) -> list[ReassignmentMove]:
        workloads = calculate_member_workloads(issues, policy)
        moves: list[ReassignmentMove] = []

        overloaded_ids = [
            acc_id
            for acc_id, wl in workloads.items()
            if wl.active and (wl.wip_count > wl.wip_limit or wl.capacity_utilization > 1.0)
        ]

        for acc_id in overloaded_ids:
            source_wl = workloads[acc_id]
            movable = [
                i for i in issues
                if i.assignee and i.assignee.account_id == acc_id and not is_done(i)
            ]
            # Prefer moving non-WIP or lower-point items first
            movable.sort(key=lambda i: (is_wip(i), i.story_points or 0.0))

            for issue in movable:
                if source_wl.wip_count <= source_wl.wip_limit and source_wl.capacity_utilization <= 1.0:
                    break

                candidates = self._assignment.rank_candidates(
                    issue, policy, workloads, exclude_account_id=acc_id
                )
                eligible = [c for c in candidates if c.eligible]
                if not eligible:
                    continue

                best = eligible[0]
                target_wl = workloads[best.account_id]
                wip_delta = 1 if is_wip(issue) else 0

                if target_wl.wip_count + wip_delta > target_wl.wip_limit:
                    continue

                caveats: list[str] = []
                if issue.story_points is None:
                    caveats.append("Issue has no story point estimate; capacity impact is unknown.")

                moves.append(
                    ReassignmentMove(
                        issue_key=issue.key,
                        from_account_id=acc_id,
                        to_account_id=best.account_id,
                        story_points=issue.story_points,
                        reason=f"Source overloaded (WIP {source_wl.wip_count}/{source_wl.wip_limit}); "
                        f"target {best.display_name} ranked highest (score={best.total_score}).",
                        from_wip_before=source_wl.wip_count,
                        from_wip_after=source_wl.wip_count - wip_delta,
                        to_wip_before=target_wl.wip_count,
                        to_wip_after=target_wl.wip_count + wip_delta,
                        caveats=caveats,
                    )
                )

                # Update in-memory snapshot so subsequent moves respect updated WIP/capacity
                source_wl.wip_count -= wip_delta
                target_wl.wip_count += wip_delta
                if issue.story_points is not None:
                    source_wl.assigned_points = max(0.0, source_wl.assigned_points - issue.story_points)
                    target_wl.assigned_points += issue.story_points

        return moves