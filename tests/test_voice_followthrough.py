import asyncio
from types import SimpleNamespace

import pytest

from freefall.audio import VoicePipeline
from freefall.decide import Answer


@pytest.mark.parametrize(
    "scores",
    [
        {"addressed_to_agent": 0.95},
        {"intent_complete": 0.95},
        {"addressed_to_agent": 0.95, "intent_complete": None},
        {"addressed_to_agent": 0.95, "intent_complete": 0.95},
    ],
)
def test_early_action_requires_both_answers_and_keeps_final_correction(scores):
    calls, intents, finals = [], [], []
    initial = "open the notes app"
    corrected = "open the notes app and find my shopping list"

    async def transcribe(pcm, rate):
        calls.append(len(pcm))
        return corrected if pcm.endswith(bytes(100)) else initial

    async def decide(questions, **kwargs):
        values = scores if len(questions) == 2 else {"addressed_to_agent": 1.0}
        return [Answer(name, "predicate", probability=p) for name, p in values.items()]

    async def chunks():
        for _ in range(11):
            yield b"\x00\x20" * 1600, 16000
            await asyncio.sleep(0)
        yield bytes(16000), 16000

    pipe = VoicePipeline(
        SimpleNamespace(transcribe=transcribe),
        SimpleNamespace(decide=decide),
        partial_every_s=0,
        on_intent=intents.append,
        on_final=finals.append,
    )
    asyncio.run(pipe.run(chunks()))
    assert finals == [corrected]
    if scores.get("intent_complete") and scores.get("addressed_to_agent"):
        assert intents == [initial]
        assert len(calls) == 2
    else:
        assert intents == [corrected]
