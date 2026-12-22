"""Exercise the exact stdio entry point without observing the screen or posting input."""

import asyncio
import json
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


async def check():
    server = StdioServerParameters(command=str(Path(__file__).resolve().with_name("claude-mcp.sh")))
    async with asyncio.timeout(30), stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        missing = {"freefall_connection", "freefall_observe", "freefall_act", "freefall_stop"} - names
        if missing:
            raise RuntimeError(f"Missing tools {sorted(missing)}")
        result = await client.call_tool("freefall_connection", {})
        if result.isError:
            raise RuntimeError(result.content[0].text)
        status = json.loads(result.content[0].text)
        print(f"Freefall MCP passed. {len(names)} tools. Client connected = {status['connected']}")


if __name__ == "__main__":
    asyncio.run(check())
