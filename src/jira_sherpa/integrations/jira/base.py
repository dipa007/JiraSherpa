# src/jira_sherpa/integrations/jira/base.py
from __future__ import annotations

from abc import ABC, abstractmethod
from jira_sherpa.domain.models.jira import CapabilityReport, Issue, Project, Sprint, User


class JiraGateway(ABC):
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
    def list_sprint_issues(self, project_key: str, sprint_id: int) -> list[Issue]:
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