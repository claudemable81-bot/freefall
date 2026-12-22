"""The Claude launcher never silently changes from app control to independent capture."""

import asyncio
import json

import pytest
from mcp.shared.memory import create_connected_server_and_client_session

from freefall.mcp import Bridge, build
from test_server import client


def test_disconnected_claude_does_not_start_capture(monkeypatch):
    monkeypatch.setenv("FREEFALL_MCP_REQUIRE_APP", "1")

    async def offline(*args, **kwargs):
        raise FileNotFoundError

    monkeypatch.setattr(asyncio, "open_unix_connection", offline, raising=False)
    monkeypatch.setattr(Bridge, "_open_windows", staticmethod(lambda path: asyncio.sleep(0)))

    async def run():
        bridge = Bridge()
        assert not (await bridge.call("connection"))["connected"]
        for op in ("observe", "act", "run_task"):
            with pytest.raises(ValueError, match="No Freefall client"):
                await bridge.call(op)
        assert bridge.local is None

    asyncio.run(run())


def test_mcp_connection_status_excludes_content_and_unapproved_drive():
    async def run():
        async with client() as (_, session), create_connected_server_and_client_session(build(session)) as mcp:

            async def status():
                result = await mcp.call_tool("freefall_connection", {})
                assert not result.isError and len(result.content) == 1
                return json.loads(result.content[0].text)

            assert await status() == {
                "connected": True,
                "mode": "dry-run",
                "available_modes": ["background", "dry-run"],
                "busy": False,
                "frame_available": True,
            }
            session.frames_held = "paused"
            assert not (await status())["frame_available"]

    asyncio.run(run())


def test_guarded_action_rechecks_view_after_gate():
    from test_server import frame

    async def run():
        async with client() as (_, session):
            await session.receive(frame(21))
            seen = await session.call("observe")
            assert (seen["width"], seen["height"]) == (128, 96)
            original = session.label

            async def change(label):
                if label == "Working":
                    await session.receive(frame(22, "blue"))
                await original(label)

            session.label = change
            with pytest.raises(ValueError, match="Screen or input context changed"):
                await session.call("act", lines=["click 40 40"], observation_id=seen["observation_id"])
            assert session.sent_cmd_id is None

    asyncio.run(run())


def test_observation_rejects_changed_context_and_reuse():
    from test_server import frame

    async def run():
        async with client() as (_, session):
            await session.receive(frame(21))
            for change in ("pixels", "display", "mode", "focus"):
                seen = await session.call("observe")
                if change == "pixels":
                    await session.receive(frame(22, "blue"))
                elif change == "display":
                    session.ring.newest().meta["display"] = 33
                elif change == "mode":
                    session.mode = "background"
                else:
                    session.state["frontmost_app"] = "Mail"
                with pytest.raises(ValueError, match="Screen or input context changed"):
                    await session.call("act", lines=["click 40 40"], observation_id=seen["observation_id"])
                with pytest.raises(ValueError, match="superseded"):
                    await session.call("act", lines=["click 40 40"], observation_id=seen["observation_id"])
                assert session.sent_cmd_id is None

    asyncio.run(run())


def test_claude_stdio_through_control_socket_and_simulated_app():
    import os
    import sys
    from pathlib import Path

    from mcp import ClientSession, StdioServerParameters
    from mcp.client.stdio import stdio_client
    from test_server import ack, frame, until
    from ws_test_server import socket_dir

    from freefall.server import Hub

    if sys.platform == "win32":
        pytest.skip("Mac launcher uses a Unix socket")
    launcher = Path(__file__).resolve().parents[1] / "scripts/claude-mcp.sh"
    if not (launcher.parents[1] / ".venv/bin/python").exists():
        pytest.skip("needs the source install")

    async def run(home):
        path = Path(home) / ".freefall"
        path.mkdir(mode=0o700)
        params = StdioServerParameters(command=str(launcher), env={"HOME": home, "PATH": os.environ["PATH"]})
        async with client() as (ws, session):
            hub = Hub(session.cfg)
            server = await asyncio.start_unix_server(hub.control, path / "control-8765.sock")
            async with server, stdio_client(params) as streams, ClientSession(*streams) as mcp:
                await mcp.initialize()
                assert (await mcp.call_tool("freefall_observe", {})).isError
                hub.sessions.add(session)
                await session.receive(frame(21))
                result = await mcp.call_tool("freefall_observe", {})
                assert result.content[1].mimeType == "image/jpeg"
                token = json.loads(result.content[0].text)["observation_id"]
                await session.receive(frame(22))  # identical heartbeat
                args = {"lines": ["click 40 40"], "observation_id": token}
                action = asyncio.create_task(mcp.call_tool("freefall_act", args))
                command = (await until(ws, "computer.commands"))["cmds"][0]
                assert command["mode"] == "dry-run" and command["line"] == "click 40 40"
                await ack(ws, command)
                assert not (await action).isError
                assert (await mcp.call_tool("freefall_act", args)).isError
                assert not (await mcp.call_tool("freefall_stop", {})).isError
                hub.sessions.clear()
                assert (await mcp.call_tool("freefall_observe", {})).isError

    with socket_dir() as home:
        asyncio.run(run(home))


@pytest.mark.parametrize("before_ack", [True, False])
def test_observe_verifies_post_action_capture_even_if_pixels_are_unchanged(before_ack):
    from test_server import ack, until
    from test_settle_race import frame

    async def run():
        async with client("background", target_app="FixtureApp") as (ws, session):
            await frame(ws, 20, 0.8, "white", captured=0.75)
            await session.ring.wait_for(lambda f: f.seq == 20 and "captured" in f.meta, 1)
            seen = await session.call("observe")
            action = asyncio.create_task(
                session.call("act", lines=["click 40 40"], observation_id=seen["observation_id"])
            )
            command = (await until(ws, "computer.commands"))["cmds"][0]
            if before_ack:
                await frame(ws, 21, 1.2, "white", captured=1.1)
            await ack(ws, command)  # posted at 1.0
            await action
            check = asyncio.create_task(session.call("observe"))
            if not before_ack:
                await frame(ws, 21, 1.2, "blue", captured=0.95, meta_delay=0.01)
                await asyncio.sleep(0.02)
                assert not check.done()
                await frame(ws, 22, 1.4, "blue", captured=1.3)
            result = await asyncio.wait_for(check, 1)
            assert result["seq"] == (21 if before_ack else 22)

    asyncio.run(run())


@pytest.mark.parametrize("missing", [True, False])
def test_combined_step_preserves_outcome_when_screen_is_late(missing, monkeypatch):
    from test_server import ack, until
    from test_settle_race import frame

    async def run():
        async with client("background", target_app="FixtureApp") as (ws, session):
            await frame(ws, 20, 0.8, "white", captured=0.75)
            await session.ring.wait_for(lambda f: f.seq == 20 and "captured" in f.meta, 1)
            observed = await session.call("observe")
            token = observed["observation_id"]
            if missing:

                async def timeout(*args, **kwargs):
                    return None

                monkeypatch.setattr(session.ring, "wait_change_after", timeout)
            async with create_connected_server_and_client_session(build(session)) as mcp:
                args = {"line": "click 40 40", "observation_id": token}
                pending = asyncio.create_task(mcp.call_tool("freefall_step", args))
                cmd = (await until(ws, "computer.commands"))["cmds"][0]
                await ack(ws, cmd)
                if not missing:
                    await frame(ws, 21, 1.5, "blue", captured=1.4)
                result = await pending
                assert not result.isError
                data = json.loads(result.content[0].text)
                assert data["action"] and data["mode"] == "background"
                if missing:
                    assert len(result.content) == 1 and "observation_error" in data
                    assert "Do not repeat" in data["next_step"]
                else:
                    assert result.content[1].mimeType == "image/jpeg"
                    assert data["seq"] == 21 and data["observation_id"] != token
                assert (await mcp.call_tool("freefall_step", args)).isError
                assert session.serial == 1

    asyncio.run(run())


def test_no_mcp_screenshot_after_capture_guard_trips():
    from types import SimpleNamespace

    async def run():
        async with client() as (_, session):
            session.frame_guard = SimpleNamespace(tripped=True)
            with pytest.raises(ValueError, match="Screen unavailable"):
                await session.call("observe")
            assert session._observation is None

    asyncio.run(run())
