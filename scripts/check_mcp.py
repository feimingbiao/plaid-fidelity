"""Verify the stdio MCP protocol against the running portfolio API."""
import asyncio
import sys
from pathlib import Path
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def main():
    params = StdioServerParameters(command=sys.executable, args=[str(Path(__file__).resolve().parents[1] / 'portfolio_mcp.py')])
    async with stdio_client(params) as (read, write):
        async with ClientSession(read, write) as session:
            await session.initialize()
            tools = await session.list_tools()
            assert len(tools.tools) == 8
            for tool in tools.tools:
                result = await session.call_tool(tool.name, {})
                assert not result.isError, tool.name
                print('OK:', tool.name)


if __name__ == '__main__':
    asyncio.run(main())
