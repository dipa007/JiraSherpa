from __future__ import annotations

from jira_sherpa.domain.models.jira import CapabilityReport, Issue, Project, Sprint, User
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.integrations.mcp.client import MCPStdioClient

_REQUIRED_CAPABILITY_HINTS = {
    "project": ("project",),
    "sprint": ("sprint",),
    "search_issues": ("search", "issue"),
    "users": ("user",),
}


class MCPJiraGateway(JiraGateway):
    def __init__(self, mcp_client: MCPStdioClient) -> None:
        self._mcp = mcp_client
        self._discovered_tools: list[str] = []

    def discover_capabilities(self) -> CapabilityReport:
        try:
            self._discovered_tools = self._mcp.list_tools()
        except Exception as exc:
            return CapabilityReport(
                provider="mcp-stdio",
                connected=False,
                discovered_tools=[],
                missing_capabilities=[f"connection_failed: {type(exc).__name__}"],
            )

        lower_tools = [t.lower() for t in self._discovered_tools]
        missing = [
            cap
            for cap, hints in _REQUIRED_CAPABILITY_HINTS.items()
            if not any(all(h in tool for h in hints) for tool in lower_tools)
        ]

        return CapabilityReport(
            provider="mcp-stdio",
            connected=True,
            discovered_tools=self._discovered_tools,
            missing_capabilities=missing,
        )

    def get_project(self, project_key: str) -> Project:
        raise NotImplementedError("Bind to discovered project tool schema after live MCP probe.")

    def get_sprint(self, sprint_id: int) -> Sprint:
        raise NotImplementedError("Bind to discovered sprint tool schema after live MCP probe.")

    def list_sprint_issues(self, project_key: str, sprint_id: int) -> list[Issue]:
        raise NotImplementedError("Bind to discovered issue search tool schema after live MCP probe.")

    def list_project_users(self, project_key: str) -> list[User]:
        raise NotImplementedError("Bind to discovered user listing tool schema after live MCP probe.")

    def get_issue(self, issue_key: str) -> Issue | None:
        raise NotImplementedError("Bind to discovered get_issue tool schema after live MCP probe.")

    def assign_issue(self, issue_key: str, account_id: str) -> Issue:
        raise NotImplementedError("Bind to discovered assign_issue tool schema after live MCP probe.")