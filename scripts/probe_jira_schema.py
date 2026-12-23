import asyncio
from mcp import ClientSession
from mcp.client.stdio import stdio_client

from jira_sherpa.config import AppSettings
from jira_sherpa.integrations.mcp.client import MCPStdioClient


async def main() -> None:
    s = AppSettings()
    client = MCPStdioClient(
        s.mcp_server_command,
        {
            "JIRA_URL": s.jira_site_url,
            "JIRA_USERNAME": s.jira_username,
            "JIRA_API_TOKEN": s.jira_api_token.get_secret_value(),
        },
    )
    targets = {
        "jira_search",
        "jira_get_issue",
        "jira_get_agile_boards",
        "jira_get_sprints_from_board",
        "jira_get_sprint_issues",
        "jira_batch_get_changelogs",
        "jira_search_fields",
    }

    async with stdio_client(client._params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()

            print("=== TOOL SCHEMAS ===")
            for t in tools.tools:
                if t.name in targets:
                    schema = getattr(t, "input_schema", None) or getattr(t, "inputSchema", {}) or {}
                    props = list(schema.get("properties", {}).keys())
                    req = schema.get("required", [])
                    print(f"{t.name}: params={props} required={req}")

            print("\n=== STORY POINT FIELDS ===")
            res_fields = await session.call_tool("jira_search_fields", {"keyword": "point"})
            print(res_fields.content[0].text[:1500])

            print("\n=== BOARDS FOR SHERPA ===")
            res_boards = await session.call_tool("jira_get_agile_boards", {"project_key": "SHERPA"})
            print(res_boards.content[0].text[:1500])

            print("\n=== SHERPA-1 RAW (*all) ===")
            res_issue = await session.call_tool("jira_get_issue", {"issue_key": "SHERPA-1", "fields": "*all"})
            print(res_issue.content[0].text[:2500])


if __name__ == "__main__":
    asyncio.run(main())