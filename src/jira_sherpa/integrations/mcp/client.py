from __future__ import annotations

import asyncio
import os
import shlex
from typing import Any

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class MCPStdioClient:
    """Thin stdio MCP client with runtime tool discovery."""

    def __init__(self, command_str: str, env_overrides: dict[str, str] | None = None) -> None:
        parts = shlex.split(command_str)
        if not parts:
            raise ValueError("MCP_SERVER_COMMAND cannot be empty.")

        env = os.environ.copy()
        if env_overrides:
            env.update({k: v for k, v in env_overrides.items() if v})

        self._params = StdioServerParameters(command=parts[0], args=parts[1:], env=env)

    async def _list_tools_async(self) -> list[str]:
        async with stdio_client(self._params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                response = await session.list_tools()
                return [tool.name for tool in response.tools]

    async def _call_tool_async(self, name: str, arguments: dict[str, Any]) -> Any:
        async with stdio_client(self._params) as (read, write):
            async with ClientSession(read, write) as session:
                await session.initialize()
                return await session.call_tool(name, arguments=arguments)

    def list_tools(self) -> list[str]:
        return asyncio.run(self._list_tools_async())

    def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        return asyncio.run(self._call_tool_async(name, arguments))