from typer.testing import CliRunner

from jira_sherpa.cli.main import app
from jira_sherpa.config import AppSettings
from jira_sherpa.persistence.user_config import UserConfig, UserConfigStore, mask_secret

runner = CliRunner()


def test_user_config_store_round_trip_and_auto_secret():
    store = UserConfigStore()
    assert not store.exists()

    store.save(
        UserConfig(
            jira_site_url="https://acme.atlassian.net",
            jira_username="dev@acme.com",
            mcp_server_command="uvx mcp-atlassian",
            default_project="ACME",
            llm_provider="deepseek",
            authorized_approvers="dev@acme.com",
            write_mode_enabled=False,
        )
    )
    store.set_secret("jira_api_token", "ATATT-secret-9988")
    store.set_secret("llm_api_key", "sk-deepseek-1234")
    secret1 = store.ensure_approval_secret()
    secret2 = store.ensure_approval_secret()

    assert secret1 == secret2
    assert len(secret1) == 64
    assert store.is_configured()
    assert mask_secret("sk-deepseek-1234") == "••••1234"


def test_app_settings_merges_user_config_and_env_overrides(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("JIRA_SITE_URL", raising=False)
    monkeypatch.delenv("LLM_PROVIDER", raising=False)
    monkeypatch.delenv("LLM_API_KEY", raising=False)
    monkeypatch.delenv("DEFAULT_PROJECT", raising=False)

    store = UserConfigStore()
    store.save(
        UserConfig(
            jira_site_url="https://acme.atlassian.net",
            default_project="ACME",
            llm_provider="deepseek",
        )
    )
    store.set_secret("llm_api_key", "sk-from-store")

    settings = AppSettings()
    assert settings.jira_site_url == "https://acme.atlassian.net"
    assert settings.default_project == "ACME"
    assert settings.llm_provider == "deepseek"
    assert settings.llm_api_key.get_secret_value() == "sk-from-store"
    assert settings.resolve_team_config("ACME") == store.team_config_path("ACME")

    # Explicit environment variable takes precedence over stored user config
    monkeypatch.setenv("LLM_PROVIDER", "groq")
    overridden = AppSettings()
    assert overridden.llm_provider == "groq"


def test_cli_uses_default_project_when_omitted(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    store = UserConfigStore()
    store.save(UserConfig(default_project="ACME"))

    result = runner.invoke(app, ["inspect-sprint", "--mock"])
    assert result.exit_code == 0
    assert "inspect-sprint (success)" in result.stdout