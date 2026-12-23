from datetime import datetime, timedelta, timezone

from jira_sherpa.domain.models.jira import Issue, User
from jira_sherpa.domain.models.team import TeamMemberConfig, TeamPolicy
from jira_sherpa.domain.services.assignment import AssignmentService
from jira_sherpa.domain.services.inspector import SprintInspector
from jira_sherpa.domain.services.load_balancer import LoadBalancer
from jira_sherpa.domain.services.workload import calculate_member_workloads


def _sample_policy() -> TeamPolicy:
    return TeamPolicy(
        project_key="PROJ",
        members=[
            TeamMemberConfig(
                member_key="dev1",
                jira_account_id="acc-1",
                display_name="Dev One",
                active=True,
                skills=["python", "backend"],
                component_ownership=["backend"],
                capacity_points=10.0,
                wip_limit=1,
            ),
            TeamMemberConfig(
                member_key="dev2",
                jira_account_id="acc-2",
                display_name="Dev Two",
                active=True,
                skills=["python", "backend"],
                component_ownership=["backend"],
                capacity_points=10.0,
                wip_limit=3,
            ),
            TeamMemberConfig(
                member_key="dev3",
                jira_account_id="acc-3",
                display_name="Inactive Dev",
                active=False,
                skills=["python"],
                wip_limit=3,
            ),
        ],
    )


def test_wip_and_inactive_developers_are_excluded_ac04():
    now = datetime.now(timezone.utc)
    policy = _sample_policy()
    dev1 = User(account_id="acc-1", display_name="Dev One")

    issues = [
        Issue(
            id="1", key="PROJ-1", project_key="PROJ", summary="In progress work",
            issue_type="Story", status="In Progress", assignee=dev1,
            components=["backend"], story_points=5.0, created_at=now, updated_at=now,
        ),
        Issue(
            id="2", key="PROJ-2", project_key="PROJ", summary="New backend ticket",
            issue_type="Bug", status="To Do", assignee=None,
            components=["backend"], story_points=3.0, created_at=now, updated_at=now,
        ),
    ]

    workloads = calculate_member_workloads(issues, policy)
    ranked = AssignmentService().rank_candidates(issues[1], policy, workloads)

    by_id = {c.account_id: c for c in ranked}
    assert by_id["acc-1"].eligible is False
    assert any("wip_limit_reached" in r for r in by_id["acc-1"].exclusion_reasons)
    assert by_id["acc-3"].eligible is False
    assert "inactive_user" in by_id["acc-3"].exclusion_reasons
    assert by_id["acc-2"].eligible is True
    assert ranked[0].account_id == "acc-2"


def test_missing_estimates_and_stale_rules_disclosed_ac03_ac06():
    now = datetime.now(timezone.utc)
    policy = _sample_policy()
    dev1 = User(account_id="acc-1", display_name="Dev One")

    issues = [
        Issue(
            id="10", key="PROJ-10", project_key="PROJ", summary="Stale unestimated item",
            issue_type="Story", status="In Progress", assignee=dev1,
            story_points=None, created_at=now - timedelta(days=7), updated_at=now - timedelta(days=5),
        ),
    ]

    workloads = calculate_member_workloads(issues, policy)
    assert workloads["acc-1"].assigned_points == 0.0
    assert workloads["acc-1"].unestimated_issue_keys == ["PROJ-10"]

    findings = SprintInspector().inspect(issues, policy, now=now)
    categories = {f.category for f in findings}
    assert "stale" in categories
    assert "missing_estimate" in categories
    assert all(f.issue_key == "PROJ-10" and f.rule_triggered for f in findings)


def test_load_balancer_proposes_safe_move_without_violating_wip():
    now = datetime.now(timezone.utc)
    policy = _sample_policy()
    dev1 = User(account_id="acc-1", display_name="Dev One")

    # Dev One has wip_limit=1 but 2 In Progress issues
    issues = [
        Issue(
            id="1", key="PROJ-1", project_key="PROJ", summary="Task A",
            issue_type="Story", status="In Progress", assignee=dev1,
            components=["backend"], story_points=3.0, created_at=now, updated_at=now,
        ),
        Issue(
            id="2", key="PROJ-2", project_key="PROJ", summary="Task B",
            issue_type="Story", status="In Progress", assignee=dev1,
            components=["backend"], story_points=2.0, created_at=now, updated_at=now,
        ),
    ]

    moves = LoadBalancer().propose_moves(issues, policy)
    assert len(moves) == 1
    assert moves[0].from_account_id == "acc-1"
    assert moves[0].to_account_id == "acc-2"
    assert moves[0].from_wip_after == 1
    assert moves[0].to_wip_after == 1