"""Exercise the exact stdio entry point without observing the screen or posting input."""

import asyncio
import base64
import json
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client
from PIL import Image, ImageDraw

from freefall.config import Config
from freefall.server import Hub, Session
from freefall.server.session import HEADER


async def simulate():
    """Prove the observation, click and acknowledgment path on an isolated socket."""

    class Fixture:
        clicked = False

        def render(self):
            image = Image.new("RGB", (160, 100), "white")
            ImageDraw.Draw(image).rectangle((40, 30, 120, 70), fill="green" if self.clicked else "blue")
            out = BytesIO()
            image.save(out, format="JPEG")
            return out.getvalue()

        async def send(self, message):
            event = json.loads(message)
            if event["type"] != "computer.commands":
                return
            (cmd,) = event["data"]["cmds"]
            if cmd["mode"] != "dry-run" or cmd["line"] != "click 80 50" or self.clicked:
                raise RuntimeError("Unexpected simulated command")
            self.clicked = True
            session.media(HEADER.pack(1, 2, 2) + self.render())
            session.resolve(cmd["cmd_id"], {"ok": True, "at": 1.5})

    fixture = Fixture()
    hub = Hub(Config(provider="fake", decider="fake"))
    session = Session(hub.cfg, fixture)
    hub.sessions.add(session)
    with TemporaryDirectory(dir="/tmp") as home:
        control = Path(home) / ".freefall"
        control.mkdir(mode=0o700)
        socket = await asyncio.start_unix_server(hub.control, control / "control-8765.sock")
        server = StdioServerParameters(
            command=str(Path(__file__).resolve().with_name("claude-mcp.sh")), env={"HOME": home}
        )
        try:
            await session.create({"mode": "dry-run", "modes": ["dry-run"]})
            session.media(HEADER.pack(1, 1, 1) + fixture.render())
            async with socket, stdio_client(server) as streams, ClientSession(*streams) as client:
                await client.initialize()

                def verify(response):
                    if response.isError or base64.b64decode(response.content[1].data) != fixture.render():
                        raise RuntimeError("Unexpected simulated screen")
                    return json.loads(response.content[0].text)["observation_id"]

                token = verify(await client.call_tool("freefall_observe", {}))
                result = await client.call_tool("freefall_step", {"line": "click 80 50", "observation_id": token})
                if result.isError or not fixture.clicked or verify(result) == token:
                    raise RuntimeError("Simulated action did not produce a new observation")
                print("Verified a dry-run click and the resulting simulated screen. No desktop input.")
        finally:
            await hub.cancel_control()
            await session.close()


async def check():
    server = StdioServerParameters(command=str(Path(__file__).resolve().with_name("claude-mcp.sh")))
    async with asyncio.timeout(30), stdio_client(server) as streams, ClientSession(*streams) as client:
        await client.initialize()
        names = {tool.name for tool in (await client.list_tools()).tools}
        missing = {"freefall_connection", "freefall_observe", "freefall_act", "freefall_step", "freefall_stop"} - names
        if missing:
            raise RuntimeError(f"Missing tools {sorted(missing)}")
        result = await client.call_tool("freefall_connection", {})
        if result.isError:
            raise RuntimeError(result.content[0].text)
        status = json.loads(result.content[0].text)
        print(f"Freefall MCP passed. {len(names)} tools. Client connected = {status['connected']}")


if __name__ == "__main__":

    async def main():
        await check()
        async with asyncio.timeout(15):
            await simulate()

    asyncio.run(main())
