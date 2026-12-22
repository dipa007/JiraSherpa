from pathlib import Path
from typer.testing import CliRunner

from jira_sherpa.cli.main import app
from jira_sherpa.persistence.repositories.team_config import TeamConfigRepository

runner = CliRunner()


def test_init_creates_team_yaml_and_sync_preserves_custom_wip(tmp_path: Path):
    cfg = tmp_path / "team.yaml"

    res1 = runner.invoke(app, ["init", "--project", "PROJ", "--config", str(cfg), "--mock"])
    assert res1.exit_code == 0
    assert cfg.exists()

    repo = TeamConfigRepository(cfg)
    policy, loaded = repo.get_policy("PROJ")
    assert loaded is True
    assert len(policy.members) == 3

    # Customize one member's WIP limit and skills, then run --sync
    policy.members[0].wip_limit = 5
    policy.members[0].skills = ["python", "mcp"]
    repo.save_policy(policy)

    res2 = runner.invoke(app, ["init", "--project", "PROJ", "--config", str(cfg), "--sync", "--mock"])
    assert res2.exit_code == 0

    synced_policy, _ = repo.get_policy("PROJ")
    assert synced_policy.members[0].wip_limit == 5
    assert synced_policy.members[0].skills == ["python", "mcp"]


def test_missing_team_yaml_falls_back_to_defaults(tmp_path: Path):
    repo = TeamConfigRepository(tmp_path / "nonexistent.yaml")
    policy, loaded = repo.get_policy("PROJ")
    assert loaded is False
    assert policy.source == "built_in_defaults"
    assert policy.capacity_unit == "story_points"