from __future__ import annotations

from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: Literal["development", "integration", "demo", "production"] = "development"
    app_log_level: str = "INFO"

    jsherpa_team_config: Path = Field(default=Path("./config/team.yaml"))
    jsherpa_db_url: str = "sqlite:///./data/jira_sherpa.db"

    jira_site_url: str | None = None
    jira_username: str | None = None
    jira_api_token: SecretStr | None = None
    mcp_server_command: str | None = None

    llm_provider: str = "mock"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None

    approval_secret: SecretStr | None = None
    authorized_approvers: str = ""
    write_mode_enabled: bool = False

    def approver_allowlist(self) -> list[str]:
        return [a.strip() for a in self.authorized_approvers.split(",") if a.strip()]

    def redacted_summary(self) -> dict[str, object]:
        return {
            "app_env": self.app_env,
            "team_config_path": str(self.jsherpa_team_config),
            "team_config_exists": self.jsherpa_team_config.exists(),
            "db_url": self.jsherpa_db_url,
            "jira_site_url": self.jira_site_url or "<unset>",
            "mcp_server_configured": bool(self.mcp_server_command),
            "llm_provider": self.llm_provider,
            "llm_model": self.llm_model or "<default>",
            "llm_base_url": self.llm_base_url or "<default>",
            "llm_api_key": "***REDACTED***" if self.llm_api_key else "<unset>",
            "approval_secret": "***REDACTED***" if self.approval_secret else "<unset>",
            "authorized_approvers_count": len(self.approver_allowlist()),
            "write_mode_enabled": self.write_mode_enabled,
            "jira_username": self.jira_username or "<unset>",
            "jira_api_token": "***REDACTED***" if self.jira_api_token else "<unset>",
        }