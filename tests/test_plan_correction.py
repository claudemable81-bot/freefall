"""Mid-task corrections go through a fresh planner and safety checks."""

import asyncio

import pytest
from test_server import HEADER, ack, client, frame, send, until

from freefall.providers.fake import FakeProvider


@pytest.mark.parametrize("spoken", [False, True])
def test_correction_cancels_pending_action_and_replans_on_fresh_frame(monkeypatch, spoken):
    requests = []

    class Planner(FakeProvider):
        async def stream(self, messages, **kw):
            requests.append(str(messages))
            if len(requests) == 1:
                yield "click 4 6\nclick 8 9\n"
            else:
                yield "click 12 14\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())

    async def run():
        async with client() as (ws, session):
            await send(ws, "input.text.append", text="choose the red square without submitting")
            first = (await until(ws, "computer.commands"))["cmds"][0]
            before, old = session.job, session.current
            correction = "Actually, choose the blue square"
            if spoken:

                async def hear(pcm):
                    return correction

                session.transcribe = hear
                await ws.send(HEADER.pack(2, 0, 1) + b"\x00\x20" * 2400)
                await send(ws, "input.audio.end")
            else:
                await send(ws, "input.text.append", text=correction)
            await until(ws, "computer.label.updated", label="Paused")
            await until(ws, "computer.label.updated", label="Thinking")
            assert before.done() and old in session.stopped
            assert len(requests) == 1 and not session.pending
            await ack(ws, first)
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            await send(ws, "media.frame.meta", seq=18, display=7)
            await until(ws, "computer.safety.finished", outcome="allow")
            second = (await until(ws, "computer.commands"))["cmds"][0]
            assert second["line"] == "click 12 14" and second["seq"] == 18
            assert correction in requests[1] and "without submitting" in requests[1]
            assert "Do not repeat completed actions" in requests[1]

    asyncio.run(asyncio.wait_for(run(), 6))


def test_unrelated_or_replayed_text_does_not_interrupt_and_correction_can_stop():
    async def run():
        async with client() as (ws, session):
            await send(ws, "input.text.append", text="choose a folder")
            await until(ws, "computer.commands")
            original = session.job
            for text, replay in [("open Notes", False), ("Instead, click", True), ('type "actually, click"', False)]:
                await send(ws, "input.text.append", text=text, replay=replay)
                await until(ws, "error")
                assert session.job is original and not original.done()
            await send(ws, "input.text.append", text="Actually, stop.")
            await until(ws, "computer.label.updated", label="Paused")
            assert original.done() and session.job is original and session.current is None

    asyncio.run(asyncio.wait_for(run(), 6))


def test_repeated_corrections_keep_constraints_then_stop_clears_context(monkeypatch):
    prompts = []

    class Planner(FakeProvider):
        async def stream(self, messages, **kwargs):
            prompts.append(str(messages))
            yield "click 4 6\n"

    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: Planner())

    async def run():
        async with client() as (ws, session):
            await send(ws, "input.text.append", text="choose a folder without deleting anything")
            await until(ws, "computer.commands")
            for seq, text in enumerate(["Correction: the blue folder", "Instead, use the smaller one"], 18):
                await send(ws, "input.text.append", text=text)
                await until(ws, "computer.label.updated", label="Thinking")
                await asyncio.sleep(0.02)
                await ws.send(frame(seq))
                await send(ws, "media.frame.meta", seq=seq, display=7)
                await until(ws, "computer.commands")
            assert "without deleting anything" in prompts[-1] and "the blue folder" in prompts[-1]
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            assert not session._prior_requests and session._editable_task is None
            assert not session.pending

    asyncio.run(asyncio.wait_for(run(), 6))


def test_approval_for_cancelled_plan_cannot_authorize_replacement(monkeypatch):
    from brain_host import as_brain_host
    from test_server import DELETE

    as_brain_host(monkeypatch, "macos")
    monkeypatch.setattr("freefall.server.session.get_provider", lambda *_: FakeProvider(script=DELETE + "\n"))
    monkeypatch.setenv("OPENROUTER_API_KEY", "fixture-only")

    async def run():
        async with client("background") as (ws, session):
            session.cfg.provider = "openrouter:test/planner"
            await send(ws, "input.text.append", text="remove the selected file")
            first = (await until(ws, "confirm.request"))["confirm_id"]
            await send(ws, "input.text.append", text="Actually, remove the other file")
            await until(ws, "computer.label.updated", label="Paused")
            assert first not in session.pending
            await until(ws, "computer.label.updated", label="Thinking")
            await asyncio.sleep(0.02)
            await ws.send(frame(18))
            await send(ws, "media.frame.meta", seq=18, display=7)
            second = (await until(ws, "confirm.request"))["confirm_id"]
            assert first != second
            await send(ws, "confirm.reply", confirm_id=first, approved=True)
            await send(ws, "client.state", held=[], frontmost_app="Fixture")
            async with asyncio.timeout(1):
                while session.state.get("frontmost_app") != "Fixture":
                    await asyncio.sleep(0)
            assert not session.pending[second].done()
            assert not session.acted
            await send(ws, "computer.input.nack", scope="escape", cmd_ids=[])
            await until(ws, "computer.label.updated", label="Paused")
            assert not session.pending

    asyncio.run(asyncio.wait_for(run(), 6))
