"""Two identified Mac push-to-talk releases can overlap without replaying a stale action."""

import asyncio
import json
from unittest.mock import AsyncMock

import pytest

from freefall.config import Config
from freefall.server.session import HEADER, Session


async def release(session, seq, *, silence=False):
    pcm = bytes(4800) if silence else b"\x00\x20" * 2400
    await session.receive(HEADER.pack(2, 0.1, seq) + pcm)
    data = {"pointer": {"x": seq, "y": 12}}
    await session.receive(json.dumps({"type": "input.audio.end", "id": f"evt_{seq}", "data": data}))
    return session.transcription


@pytest.mark.parametrize("second", ["Stop!", "scroll down", "error"])
def test_second_release_supersedes_unstarted_action_even_if_stt_returns_after_cancel(second):
    async def run():
        session = Session(Config(stt="fake"))
        session.emit = AsyncMock()
        session.start = AsyncMock()
        listening, resume = asyncio.Event(), asyncio.Event()

        async def recognize(pcm):
            if not listening.is_set():
                listening.set()
                try:
                    await resume.wait()
                except asyncio.CancelledError:
                    pass
                return "click"
            if second == "error":
                raise RuntimeError("private recording")
            return second

        session.transcribe = recognize
        try:
            first = await release(session, 1)
            await listening.wait()
            latest = await release(session, 2)
            assert latest is not first
            if second != "Stop!":
                await asyncio.sleep(0)
                session.start.assert_not_awaited()
                resume.set()
            await latest
            if second == "Stop!":
                assert first.done()
            resume.set()
            await first
            if second == "scroll down":
                session.start.assert_awaited_once_with(second, user=True, pointer={"x": 2, "y": 12})
            else:
                session.start.assert_not_awaited()
            if second == "error":
                assert session.emit.await_args.kwargs["speech_id"] == "evt_2"
                assert session.request_pointer == {"x": 2, "y": 12}
        finally:
            resume.set()
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_silence_does_not_supersede_and_overload_is_bounded():
    async def run():
        session = Session(Config(stt="fake"))
        session.emit = AsyncMock()
        session.start = AsyncMock()
        gate = asyncio.Event()

        async def wait(pcm):
            await gate.wait()
            return "click"

        session.transcribe = wait
        try:
            first = await release(session, 1)
            assert await release(session, 2, silence=True) is first
            second = await release(session, 3)
            assert second is not first
            assert await release(session, 4) is second
            assert session.emit.await_args.kwargs["code"] == "audio_busy"
            assert not session.audio
            await session.stop()
            assert first.done() and second.done()
            session.start.assert_not_awaited()
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_slow_first_stop_prevents_faster_second_click():
    async def run():
        session = Session(Config(stt="fake"))
        session.emit = AsyncMock()
        session.start = AsyncMock()
        second_decoded = asyncio.Event()

        async def recognize(pcm):
            if asyncio.current_task() is first:
                await second_decoded.wait()
                return "Stop"
            second_decoded.set()
            return "click"

        session.transcribe = recognize
        try:
            first = await release(session, 1)
            second = await release(session, 2)
            await first
            assert second.cancelled()
            session.start.assert_not_awaited()
        finally:
            await session.close()

    asyncio.run(asyncio.wait_for(run(), 3))


def test_release_id_and_pointer_survive_real_socket_round_trip(monkeypatch):
    from test_instant import NoNetwork, ack, client, until

    NoNetwork(monkeypatch)

    async def run():
        async with client() as (ws, session):
            started, second, ready = asyncio.Event(), asyncio.Event(), asyncio.Event()

            async def recognize(pcm):
                if not started.is_set():
                    started.set()
                    await ready.wait()
                    return "right click"
                second.set()
                return "click"

            session.transcribe = recognize
            for seq, x in [(1, 110), (2, 132)]:
                await ws.send(HEADER.pack(2, 0.1, seq) + b"\x00\x20" * 2400)
                data = {"pointer": {"x": x, "y": 74}}
                await ws.send(json.dumps({"type": "input.audio.end", "id": f"evt_{seq}", "data": data}))
                await (started if seq == 1 else second).wait()
            assert session.job is None
            ready.set()
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            assert cmd["line"] == "click 64 48"
            await ack(ws, cmd)
            await asyncio.wait_for(session.job, 2)
            assert [t.title for t in session.tasks.list()] == ["click"]

    asyncio.run(asyncio.wait_for(run(), 5))
