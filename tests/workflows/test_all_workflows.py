import json
from pathlib import Path
import pytest
from typer.testing import CliRunner

from jira_sherpa.cli.main import app

runner = CliRunner()


@pytest.mark.parametrize(
    "args",
    [
        ["shape-sprint", "--project", "PROJ", "--sprint", "42"],
        ["triage-queue", "--project", "PROJ"],
        ["suggest-owner", "--project", "PROJ", "--issue", "PROJ-102"],
        ["balance-load", "--project", "PROJ", "--sprint", "42", "--dry-run"],
        ["inspect-sprint", "--project", "PROJ", "--sprint", "42"],
        ["surface-risk", "--project", "PROJ", "--sprint", "42"],
        ["progress-pulse", "--project", "PROJ", "--since", "2026-12-20"],
        ["standup-brief", "--project", "PROJ", "--date", "2026-12-23"],
        ["retro-notes", "--project", "PROJ", "--sprint", "42"],
    ],
)
def test_all_nine_workflows_run_in_mock_mode_ac02(tmp_path: Path, args: list[str]):
    cfg = tmp_path / "team.yaml"
    init_res = runner.invoke(app, ["init", "--project", "PROJ", "--config", str(cfg), "--mock"])
    assert init_res.exit_code == 0

    res = runner.invoke(app, [*args, "--config", str(cfg), "--format", "json", "--mock"])
    assert res.exit_code == 0, res.stdout
    data = json.loads(res.stdout)
    assert data["schema_version"] == "0.1.0"
    assert data["workflow"] == args[0]
    assert data["status"] in ("success", "partial")
    assert "run_id" in data and "correlation_id" in data
    assert data["source"]["project_key"] == "PROJ"