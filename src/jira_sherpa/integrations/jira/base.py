from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any

from jira_sherpa.domain.models.jira import CapabilityReport, Issue, Project, Sprint, User


class JiraGateway(ABC):
    @property
    @abstractmethod
    def provider_name(self) -> str:
        raise NotImplementedError

    @abstractmethod
    def discover_capabilities(self) -> CapabilityReport:
        raise NotImplementedError

    @abstractmethod
    def get_project(self, project_key: str) -> Project:
        raise NotImplementedError

    @abstractmethod
    def get_sprint(self, sprint_id: int) -> Sprint:
        raise NotImplementedError

    @abstractmethod
    def list_sprint_issues(self, project_key: str, sprint_id: int | None = None) -> list[Issue]:
        raise NotImplementedError

    @abstractmethod
    def list_project_issues(self, project_key: str) -> list[Issue]:
        raise NotImplementedError

    @abstractmethod
    def list_project_users(self, project_key: str) -> list[User]:
        raise NotImplementedError

    @abstractmethod
    def get_issue(self, issue_key: str) -> Issue | None:
        raise NotImplementedError

    @abstractmethod
    def assign_issue(self, issue_key: str, account_id: str) -> Issue:
        raise NotImplementedError

    @abstractmethod
    def get_issue_changelogs(self, issue_keys: list[str]) -> dict[str, list[dict[str, Any]]]:
        raise NotImplementedError

    def list_projects(self) -> list[Project]:
        return []