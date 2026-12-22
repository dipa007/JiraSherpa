from __future__ import annotations

from pathlib import Path
import yaml

from jira_sherpa.domain.models.jira import User
from jira_sherpa.domain.models.team import TeamMemberConfig, TeamPolicy, utc_now


class TeamConfigRepository:
    def __init__(self, config_path: Path) -> None:
        self.config_path = config_path

    def exists(self) -> bool:
        return self.config_path.exists()

    def get_policy(self, project_key: str) -> tuple[TeamPolicy, bool]:
        """Returns (TeamPolicy, loaded_from_file). Falls back to defaults if file is absent."""
        if not self.config_path.exists():
            return TeamPolicy(project_key=project_key, source="built_in_defaults"), False

        raw = yaml.safe_load(self.config_path.read_text(encoding="utf-8")) or {}
        policy = TeamPolicy.model_validate(raw)
        return policy, True

    def save_policy(self, policy: TeamPolicy) -> Path:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        data = policy.model_dump(mode="json")
        header = (
            "# Jira Sherpa Team Policy (auto-generated via `jsherpa init`)\n"
            "# Edit skills, component_ownership, capacity_points, and wip_limit as needed.\n"
        )
        self.config_path.write_text(
            header + yaml.safe_dump(data, sort_keys=False),
            encoding="utf-8",
        )
        return self.config_path

    def build_or_sync_from_users(
        self, project_key: str, users: list[User], sync: bool = False
    ) -> TeamPolicy:
        now = utc_now()
        existing_by_id: dict[str, TeamMemberConfig] = {}

        if sync and self.config_path.exists():
            current_policy, _ = self.get_policy(project_key)
            existing_by_id = {m.jira_account_id: m for m in current_policy.members}
        else:
            current_policy = TeamPolicy(project_key=project_key, source="jsherpa_init", updated_at=now)

        merged_members: list[TeamMemberConfig] = []
        for idx, user in enumerate(users, start=1):
            if user.account_id in existing_by_id:
                member = existing_by_id[user.account_id]
                member.display_name = user.display_name
                member.active = user.active
                merged_members.append(member)
            else:
                slug = user.display_name.lower().replace(" ", "_") or f"dev_{idx}"
                merged_members.append(
                    TeamMemberConfig(
                        member_key=slug,
                        jira_account_id=user.account_id,
                        display_name=user.display_name,
                        active=user.active,
                        source="jira_mcp_sync",
                        updated_at=now,
                    )
                )

        current_policy.project_key = project_key
        current_policy.members = merged_members
        current_policy.updated_at = now
        return current_policy