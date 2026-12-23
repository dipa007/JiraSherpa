from __future__ import annotations

from pathlib import Path
from typing import Any

import os

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from jira_sherpa.persistence.user_config import UserConfigStore


class AppSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_log_level: str = "INFO"

    jsherpa_team_config: Path = Path("./config/team.yaml")
    jsherpa_db_url: str = "sqlite:///./data/jira_sherpa.db"

    jira_site_url: str | None = None
    jira_username: str | None = None
    jira_api_token: SecretStr | None = None
    mcp_server_command: str | None = None
    default_project: str | None = None

    llm_provider: str = "mock"
    llm_api_key: SecretStr | None = None
    llm_base_url: str | None = None
    llm_model: str | None = None

    approval_secret: SecretStr | None = None
    authorized_approvers: str | None = None
    write_mode_enabled: bool = False

    def __init__(self, **values: Any) -> None:
        if os.environ.get("JSHERPA_IGNORE_DOTENV", "").strip().lower() in ("1", "true", "yes"):
            values.setdefault("_env_file", None)
        super().__init__(**values)

    def model_post_init(self, __context: Any) -> None:
        store = UserConfigStore()
        if not store.exists():
            return

        uc = store.load()
        non_secret_fields = (
            "jira_site_url",
            "jira_username",
            "mcp_server_command",
            "default_project",
            "llm_provider",
            "llm_model",
            "llm_base_url",
            "authorized_approvers",
            "write_mode_enabled",
        )
        for field_name in non_secret_fields:
            if field_name not in self.model_fields_set:
                val = getattr(uc, field_name)
                if val is not None:
                    setattr(self, field_name, val)

        if "jsherpa_db_url" not in self.model_fields_set:
            store.base_dir.mkdir(parents=True, exist_ok=True)
            self.jsherpa_db_url = f"sqlite:///{store.db_path.as_posix()}"

        for secret_field in ("jira_api_token", "llm_api_key", "approval_secret"):
            if secret_field not in self.model_fields_set:
                secret_val = store.get_secret(secret_field)
                if secret_val:
                    setattr(self, secret_field, SecretStr(secret_val))

    def approver_allowlist(self) -> set[str]:
        if not self.authorized_approvers:
            return set()
        return {item.strip() for item in self.authorized_approvers.split(",") if item.strip()}

    def resolve_team_config(self, project_key: str, cli_override: Path | None = None) -> Path:
        if cli_override is not None:
            return cli_override
        if "jsherpa_team_config" in self.model_fields_set:
            return self.jsherpa_team_config
        store = UserConfigStore()
        if store.exists():
            return store.team_config_path(project_key)
        return self.jsherpa_team_config

    def redacted_summary(self) -> dict[str, Any]:
        store = UserConfigStore()
        team_path = (
            self.resolve_team_config(self.default_project)
            if self.default_project
            else self.jsherpa_team_config
        )
        return {
            "app_env": self.app_env,
            "user_config_dir": str(store.base_dir),
            "user_config_exists": store.exists(),
            "default_project": self.default_project or "<unset>",
            "team_config_path": str(team_path),
            "team_config_exists": team_path.exists(),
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