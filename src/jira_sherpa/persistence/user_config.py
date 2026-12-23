from __future__ import annotations

import json
import os
import secrets
import stat
from pathlib import Path

from pydantic import BaseModel

SERVICE_NAME = "jira-sherpa"
SECRET_NAMES = ("jira_api_token", "llm_api_key", "approval_secret")


class UserConfig(BaseModel):
    jira_site_url: str | None = None
    jira_username: str | None = None
    mcp_server_command: str | None = None
    default_project: str | None = None
    llm_provider: str = "mock"
    llm_model: str | None = None
    llm_base_url: str | None = None
    authorized_approvers: str | None = None
    write_mode_enabled: bool = False


def mask_secret(value: str | None) -> str:
    if not value:
        return "<unset>"
    if len(value) <= 4:
        return "••••"
    return f"••••{value[-4:]}"


class UserConfigStore:
    """Manages ~/.jira-sherpa/ settings and OS keychain secrets shared by CLI and Web UI."""

    def __init__(self, base_dir: Path | None = None) -> None:
        if base_dir is not None:
            self.base_dir = base_dir
        elif os.environ.get("JSHERPA_HOME"):
            self.base_dir = Path(os.environ["JSHERPA_HOME"])
        else:
            self.base_dir = Path.home() / ".jira-sherpa"

    @property
    def config_path(self) -> Path:
        return self.base_dir / "config.json"

    @property
    def db_path(self) -> Path:
        return self.base_dir / "jira_sherpa.db"

    @property
    def teams_dir(self) -> Path:
        return self.base_dir / "teams"

    @property
    def _fallback_secrets_path(self) -> Path:
        return self.base_dir / ".secrets.json"

    def team_config_path(self, project_key: str) -> Path:
        return self.teams_dir / f"{project_key.upper()}.yaml"

    def exists(self) -> bool:
        return self.config_path.exists()

    def load(self) -> UserConfig:
        if not self.config_path.exists():
            return UserConfig()
        raw = json.loads(self.config_path.read_text(encoding="utf-8"))
        return UserConfig.model_validate(raw)

    def save(self, config: UserConfig) -> Path:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.teams_dir.mkdir(parents=True, exist_ok=True)
        self.config_path.write_text(config.model_dump_json(indent=2), encoding="utf-8")
        return self.config_path

    def _keyring_disabled(self) -> bool:
        return os.environ.get("JSHERPA_DISABLE_KEYRING", "").strip().lower() in ("1", "true", "yes")

    def _read_fallback_secrets(self) -> dict[str, str]:
        if not self._fallback_secrets_path.exists():
            return {}
        try:
            data = json.loads(self._fallback_secrets_path.read_text(encoding="utf-8"))
            return {str(k): str(v) for k, v in data.items()} if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    def _write_fallback_secrets(self, data: dict[str, str]) -> None:
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self._fallback_secrets_path.write_text(json.dumps(data, indent=2), encoding="utf-8")
        try:
            os.chmod(self._fallback_secrets_path, stat.S_IRUSR | stat.S_IWUSR)
        except OSError:
            pass

    def set_secret(self, name: str, value: str) -> str:
        """Store a secret in OS keychain, falling back to restricted local file if unavailable."""
        cleaned = value.strip()
        if not cleaned:
            self.delete_secret(name)
            return "deleted"

        if not self._keyring_disabled():
            try:
                import keyring

                keyring.set_password(SERVICE_NAME, name, cleaned)
                return "keyring"
            except Exception:
                pass

        data = self._read_fallback_secrets()
        data[name] = cleaned
        self._write_fallback_secrets(data)
        return "local-file"

    def get_secret(self, name: str) -> str | None:
        if not self._keyring_disabled():
            try:
                import keyring

                val = keyring.get_password(SERVICE_NAME, name)
                if val:
                    return val
            except Exception:
                pass

        val = self._read_fallback_secrets().get(name)
        return val or None

    def delete_secret(self, name: str) -> None:
        if not self._keyring_disabled():
            try:
                import keyring

                keyring.delete_password(SERVICE_NAME, name)
            except Exception:
                pass

        data = self._read_fallback_secrets()
        if name in data:
            del data[name]
            self._write_fallback_secrets(data)

    def ensure_approval_secret(self) -> str:
        existing = self.get_secret("approval_secret")
        if existing:
            return existing
        generated = secrets.token_hex(32)
        self.set_secret("approval_secret", generated)
        return generated

    def is_configured(self) -> bool:
        if not self.exists():
            return False
        cfg = self.load()
        return bool(
            cfg.jira_site_url
            and cfg.jira_username
            and cfg.default_project
            and self.get_secret("jira_api_token")
        )