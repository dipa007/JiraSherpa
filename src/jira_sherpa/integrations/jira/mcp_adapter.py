from __future__ import annotations

import json
from datetime import datetime, timezone
from typing import Any

from jira_sherpa.domain.models.jira import CapabilityReport, Issue, Project, Sprint, User
from jira_sherpa.integrations.jira.base import JiraGateway
from jira_sherpa.integrations.mcp.client import MCPStdioClient

_REQUIRED_CAPABILITY_HINTS = {
    "project": ("project",),
    "sprint": ("sprint",),
    "search_issues": ("search",),
    "users": ("user",),
}

_ISSUE_FIELDS = (
    "summary,description,status,issuetype,priority,assignee,labels,"
    "components,duedate,created,updated,customfield_10016,customfield_10020"
)


def _parse_mcp_json(result: Any) -> Any:
    """Extract and parse JSON text from an MCP CallToolResult."""
    content = getattr(result, "content", None)
    if not content:
        return {}
    texts = [getattr(item, "text", "") for item in content if getattr(item, "text", None)]
    raw = "\n".join(texts).strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return {"raw_text": raw}


def _parse_dt(value: Any) -> datetime:
    if isinstance(value, datetime):
        return value.astimezone(timezone.utc)
    if isinstance(value, str) and value:
        cleaned = value.replace("Z", "+00:00")
        try:
            return datetime.fromisoformat(cleaned).astimezone(timezone.utc)
        except ValueError:
            pass
        try:
            # Handles "2026-12-23 13:43:11 India Standard Time"
            return datetime.strptime(value[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
        except ValueError:
            pass
    return datetime.now(timezone.utc)


def _unwrap_field(val: Any) -> Any:
    """Unwrap mcp-atlassian custom field wrappers like {'value': 5.0}."""
    if isinstance(val, dict) and "value" in val:
        return val["value"]
    return val


def _normalize_user(raw: Any) -> User | None:
    if not isinstance(raw, dict):
        return None
    acc_id = raw.get("account_id") or raw.get("accountId") or raw.get("name") or raw.get("email")
    if not acc_id:
        return None
    return User(
        account_id=str(acc_id),
        display_name=str(raw.get("display_name") or raw.get("displayName") or acc_id),
        active=bool(raw.get("active", True)),
    )


def _normalize_issue(raw: dict[str, Any], default_project: str = "") -> Issue:
    fields = raw.get("fields", raw)
    key = str(raw.get("key") or fields.get("key") or "UNKNOWN")
    project_key = default_project or key.split("-")[0]

    status_raw = fields.get("status")
    status = status_raw.get("name") if isinstance(status_raw, dict) else str(status_raw or "To Do")

    type_raw = fields.get("issue_type") or fields.get("issuetype")
    issue_type = type_raw.get("name") if isinstance(type_raw, dict) else str(type_raw or "Task")

    prio_raw = fields.get("priority")
    priority = prio_raw.get("name") if isinstance(prio_raw, dict) else (str(prio_raw) if prio_raw else None)

    comp_raw = fields.get("components") or []
    components = [c.get("name", str(c)) if isinstance(c, dict) else str(c) for c in comp_raw]

    sp_raw = _unwrap_field(fields.get("story_points"))
    if sp_raw is None:
        sp_raw = _unwrap_field(fields.get("customfield_10016"))
    story_points = float(sp_raw) if sp_raw is not None else None

    due_raw = _unwrap_field(fields.get("duedate") or fields.get("due_date"))
    due_date = _parse_dt(due_raw) if due_raw else None

    return Issue(
        id=str(raw.get("id") or key),
        key=key,
        project_key=project_key,
        summary=str(fields.get("summary") or ""),
        description=fields.get("description") if isinstance(fields.get("description"), str) else None,
        issue_type=issue_type,
        status=status,
        priority=priority,
        assignee=_normalize_user(fields.get("assignee")),
        components=components,
        labels=[str(lbl) for lbl in (fields.get("labels") or [])],
        story_points=story_points,
        due_date=due_date,
        created_at=_parse_dt(fields.get("created")),
        updated_at=_parse_dt(fields.get("updated")),
    )


def _extract_changelog_entries(raw_data: Any) -> dict[str, list[dict[str, Any]]]:
    """Normalize mcp-atlassian jira_batch_get_changelogs output into {issue_key: [events]}."""
    result: dict[str, list[dict[str, Any]]] = {}
    records: list[dict[str, Any]] = []

    if isinstance(raw_data, list):
        records = [r for r in raw_data if isinstance(r, dict)]
    elif isinstance(raw_data, dict):
        if isinstance(raw_data.get("results"), list):
            records = [r for r in raw_data["results"] if isinstance(r, dict)]
        elif isinstance(raw_data.get("issues"), list):
            records = [r for r in raw_data["issues"] if isinstance(r, dict)]
        else:
            for k, v in raw_data.items():
                if isinstance(v, list):
                    records.append({"issue_key": k, "changelogs": v})

    for rec in records:
        key = str(rec.get("issue_key") or rec.get("key") or rec.get("issue_id") or "")
        if not key:
            continue
        histories = rec.get("changelogs") or rec.get("histories") or []
        events: list[dict[str, Any]] = []
        for hist in histories:
            if not isinstance(hist, dict):
                continue
            created = str(hist.get("created") or "")
            author_raw = hist.get("author")
            author = (
                author_raw.get("display_name") or author_raw.get("displayName") or "unknown"
                if isinstance(author_raw, dict)
                else str(author_raw or "unknown")
            )
            for item in hist.get("items") or []:
                if not isinstance(item, dict):
                    continue
                field = str(item.get("field") or "").lower()
                if field in ("status", "assignee", "sprint", "story point estimate"):
                    events.append(
                        {
                            "created": created,
                            "author": author,
                            "field": field,
                            "from": item.get("from_string") or item.get("fromString"),
                            "to": item.get("to_string") or item.get("toString"),
                        }
                    )
        result[key] = events
    return result


class MCPJiraGateway(JiraGateway):
    def __init__(self, mcp_client: MCPStdioClient) -> None:
        self._mcp = mcp_client
        self._discovered_tools: list[str] = []

    @property
    def provider_name(self) -> str:
        return "mcp-stdio"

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
        data = _parse_mcp_json(self._mcp.call_tool("jira_get_all_projects", {}))
        projects = data if isinstance(data, list) else data.get("projects", [])
        for p in projects:
            if isinstance(p, dict) and p.get("key") == project_key:
                return Project(id=str(p.get("id", "")), key=project_key, name=str(p.get("name", project_key)))
        return Project(id="", key=project_key, name=project_key)

    def get_sprint(self, sprint_id: int) -> Sprint:
        return Sprint(id=sprint_id, name=f"Sprint {sprint_id}", state="active")

    def list_project_issues(self, project_key: str) -> list[Issue]:
        jql = f"project = {project_key} ORDER BY updated DESC"
        data = _parse_mcp_json(
            self._mcp.call_tool("jira_search", {"jql": jql, "fields": _ISSUE_FIELDS, "limit": 50})
        )
        raw_issues = data if isinstance(data, list) else data.get("issues", [])
        return [_normalize_issue(item, default_project=project_key) for item in raw_issues if isinstance(item, dict)]

    def list_sprint_issues(self, project_key: str, sprint_id: int | None = None) -> list[Issue]:
        if sprint_id is not None:
            data = _parse_mcp_json(
                self._mcp.call_tool(
                    "jira_get_sprint_issues",
                    {"sprint_id": str(sprint_id), "fields": _ISSUE_FIELDS, "limit": 50},
                )
            )
        else:
            jql = f"project = {project_key} AND sprint in openSprints() ORDER BY updated DESC"
            data = _parse_mcp_json(
                self._mcp.call_tool("jira_search", {"jql": jql, "fields": _ISSUE_FIELDS, "limit": 50})
            )
        raw_issues = data if isinstance(data, list) else data.get("issues", [])
        return [_normalize_issue(item, default_project=project_key) for item in raw_issues if isinstance(item, dict)]

    def list_project_users(self, project_key: str) -> list[User]:
        data = _parse_mcp_json(
            self._mcp.call_tool(
                "jira_search_assignable_users",
                {"project_key": project_key, "query": ""},
            )
        )
        raw_users = data if isinstance(data, list) else data.get("users", [])
        users: list[User] = []
        for item in raw_users:
            u = _normalize_user(item)
            if u:
                users.append(u)
        return users

    def get_issue(self, issue_key: str) -> Issue | None:
        data = _parse_mcp_json(
            self._mcp.call_tool("jira_get_issue", {"issue_key": issue_key, "fields": _ISSUE_FIELDS})
        )
        if not isinstance(data, dict) or not (data.get("key") or data.get("fields")):
            return None
        return _normalize_issue(data)

    def assign_issue(self, issue_key: str, account_id: str) -> Issue:
        self._mcp.call_tool(
            "jira_assign_issue",
            {"issue_key": issue_key, "assignee": account_id},
        )
        updated = self.get_issue(issue_key)
        if not updated:
            raise RuntimeError(f"Failed to re-fetch {issue_key} after assignment.")
        return updated

    def list_projects(self) -> list[Project]:
        data = _parse_mcp_json(self._mcp.call_tool("jira_get_all_projects", {}))
        raw_projects = data if isinstance(data, list) else data.get("projects", [])
        projects: list[Project] = []
        for p in raw_projects:
            if isinstance(p, dict) and p.get("key"):
                projects.append(
                    Project(
                        id=str(p.get("id", "")),
                        key=str(p["key"]),
                        name=str(p.get("name") or p["key"]),
                    )
                )
        return projects

    def get_issue_changelogs(self, issue_keys: list[str]) -> dict[str, list[dict[str, Any]]]:
        if not issue_keys:
            return {}
        try:
            data = _parse_mcp_json(
                self._mcp.call_tool(
                    "jira_batch_get_changelogs",
                    {"issue_ids_or_keys": ",".join(issue_keys), "limit": 20},
                )
            )
            return _extract_changelog_entries(data)
        except Exception:
            return {}