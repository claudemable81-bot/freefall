"""A heartbeat or unrelated animation must not release the next scroll."""

import asyncio

import pytest
from test_instant import NoNetwork, ack, client, frame, send, until


@pytest.mark.parametrize("evidence", ["heartbeat", "banner", "actual", "different_display"])
def test_scroll_requires_evidence_on_the_original_screen(monkeypatch, evidence):
    NoNetwork(monkeypatch)

    async def run():
        async with client("drive") as (ws, session):
            session.cfg.app_response_timeout_s = 0.28
            banner = [0, 78, 128, 18]

            async def picture(seq, color, rect, display=7):
                await ws.send(frame(seq=seq, color=color, ts=seq + 0.5))
                await send(
                    ws,
                    "media.frame.meta",
                    seq=seq,
                    display=display,
                    captured=(seq - 10) / 10 if seq < 20 else 1.1 + (seq - 20) / 10,
                    changed_rect=rect,
                )

            await send(ws, "client.state", frontmost_app="Safari")
            await picture(18, "ivory", banner)
            await picture(19, "silver", banner)
            await send(ws, "input.text.append", text="scroll down")
            cmd = (await until(ws, "computer.commands"))["cmds"][0]
            await ack(ws, cmd)
            async with asyncio.timeout(1):
                while session._checking_scroll is None:
                    await asyncio.sleep(0.001)
            first = session.job
            await send(ws, "input.text.append", text="a little more")
            if evidence == "different_display":
                await picture(20, "gray", [0, 0, 128, 96], display=8)
            else:
                await picture(20, "gray", [] if evidence == "heartbeat" else banner)
            if evidence == "actual":
                await asyncio.sleep(0.04)
                assert not first.done()
                await picture(21, "black", [0, 0, 128, 70])
                second = (await until(ws, "computer.commands"))["cmds"][0]
                assert second["line"] == "scroll 64 48 0 180"
                await ack(ws, second)
                await picture(22, "white", [0, 0, 128, 70])
                await asyncio.wait_for(session.job, 1)
                assert not session.stopped
            else:
                await asyncio.wait_for(first, 1)
                assert session.job is first and session.stopped

    asyncio.run(asyncio.wait_for(run(), 4))
