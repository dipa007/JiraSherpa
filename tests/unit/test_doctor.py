import json
from typer.testing import CliRunner
from jira_sherpa.cli.main import app

runner = CliRunner()


def test_doctor_mock_mode_succeeds_and_redacts_secrets(monkeypatch):
    monkeypatch.setenv("LLM_API_KEY", "sk-super-secret-value-123")
    monkeypatch.setenv("APPROVAL_SECRET", "hmac-top-secret-456")

    result = runner.invoke(app, ["doctor", "--mock", "--format", "json"])
    assert result.exit_code == 0
    assert "sk-super-secret-value-123" not in result.stdout
    assert "hmac-top-secret-456" not in result.stdout

    data = json.loads(result.stdout)
    assert data["status"] == "success"
    assert data["config"]["llm_api_key"] == "***REDACTED***"
    assert data["config"]["approval_secret"] == "***REDACTED***"
    assert data["capabilities"]["connected"] is True


def test_doctor_live_mode_reports_missing_config_with_exit_code_2(monkeypatch):
    monkeypatch.delenv("JIRA_SITE_URL", raising=False)
    monkeypatch.delenv("MCP_SERVER_COMMAND", raising=False)

    result = runner.invoke(app, ["doctor", "--format", "json"])
    assert result.exit_code == 2
    data = json.loads(result.stdout)
    assert data["status"] == "failed"
    assert any("JIRA_SITE_URL" in msg for msg in data["issues"])