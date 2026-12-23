from __future__ import annotations

from jira_sherpa.domain.models.analysis import CandidateScore, MemberWorkload
from jira_sherpa.domain.models.jira import Issue
from jira_sherpa.domain.models.team import TeamMemberConfig, TeamPolicy


class AssignmentService:
    def rank_candidates(
        self,
        issue: Issue,
        policy: TeamPolicy,
        workloads: dict[str, MemberWorkload],
        exclude_account_id: str | None = None,
    ) -> list[CandidateScore]:
        results: list[CandidateScore] = []
        issue_tokens = {c.lower() for c in issue.components} | {l.lower() for l in issue.labels}
        weights = policy.scoring_weights

        for member in policy.members:
            if exclude_account_id and member.jira_account_id == exclude_account_id:
                continue

            wl = workloads.get(member.jira_account_id)
            exclusions = self._check_hard_constraints(member, wl)

            if exclusions:
                results.append(
                    CandidateScore(
                        account_id=member.jira_account_id,
                        display_name=member.display_name,
                        eligible=False,
                        exclusion_reasons=exclusions,
                    )
                )
                continue

            skill_score = self._overlap_score(issue_tokens, {s.lower() for s in member.skills})
            ownership_score = self._overlap_score(
                {c.lower() for c in issue.components},
                {c.lower() for c in member.component_ownership},
            )
            capacity_score = max(0.0, 1.0 - (wl.capacity_utilization if wl else 0.0))

            total = round(
                (skill_score * weights.skill_fit)
                + (ownership_score * weights.component_ownership)
                + (capacity_score * weights.capacity_fit),
                4,
            )

            results.append(
                CandidateScore(
                    account_id=member.jira_account_id,
                    display_name=member.display_name,
                    eligible=True,
                    total_score=total,
                    skill_score=round(skill_score, 4),
                    ownership_score=round(ownership_score, 4),
                    capacity_score=round(capacity_score, 4),
                )
            )

        results.sort(key=lambda c: (c.eligible, c.total_score), reverse=True)
        return results

    @staticmethod
    def _check_hard_constraints(
        member: TeamMemberConfig, wl: MemberWorkload | None
    ) -> list[str]:
        reasons: list[str] = []
        if not member.active:
            reasons.append("inactive_user")
        if wl and wl.wip_count >= member.wip_limit:
            reasons.append(f"wip_limit_reached ({wl.wip_count}/{member.wip_limit})")
        return reasons

    @staticmethod
    def _overlap_score(required: set[str], available: set[str]) -> float:
        if not required:
            return 0.5  # Neutral when issue has no component/label tags
        if not available:
            return 0.0
        return len(required & available) / len(required)