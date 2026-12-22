"""Check installed local recognizers against the five voice-bench WAVs.

Run with the app's Contents/Resources/brain/python/bin/python3 -IB
scripts/bench_local_speech.py parakeet:v3 (or canary:180m-flash).
No download, microphone, screen access or input. Measures recognition
after model load, checks Safari routing, and prints text for human review.
A correct route alone cannot verify proper names or planner behavior.
"""

import argparse
import statistics
import time
from pathlib import Path

from freefall.audio import local_speech, read_wav
from freefall.audio.sources import resample
from freefall.audio.utterance import clean_transcript
from freefall.instant import match

WAVS = Path(__file__).resolve().parents[1] / "tests/fixtures/voice-bench"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("model", choices=sorted(local_speech.MODELS))
    parser.add_argument("--runs", type=int, default=5)
    args = parser.parse_args()
    if args.runs < 1 or not local_speech.installed(args.model):
        parser.error("Install the model first and specify at least one run.")
    start = time.perf_counter()
    local_speech._run(args.model, None)
    print(f"Model load {(time.perf_counter() - start) * 1000:.0f} ms")
    failed = False
    for case in ("scroll", "find", "search", "answer", "click"):
        pcm = resample(*read_wav(WAVS / f"{case}.wav"), 24000)
        expected = {
            "scroll": match("scroll down", app="Safari", platform="macos"),
            "find": match("find", app="Safari", platform="macos"),
        }.get(case)
        samples = []
        transcripts = set()
        errors = 0
        for _ in range(args.runs):
            start = time.perf_counter()
            text = clean_transcript(local_speech._run(args.model, pcm, 24000, "en"))
            samples.append((time.perf_counter() - start) * 1000)
            transcripts.add(text)
            if not text or match(text, app="Safari", platform="macos") != expected:
                errors += 1
        failed |= errors > 0
        print(f"{case}: median {statistics.median(samples):.0f} ms, {errors} routing errors, {sorted(transcripts)}")
    return int(failed)


if __name__ == "__main__":
    raise SystemExit(main())
