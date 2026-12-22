import pytest

from freefall.audio.utterance import clean_transcript, is_stop
from freefall.instant import match


@pytest.mark.parametrize(
    "text",
    [
        "click Save (not Submit)",
        "select [paid] but leave [draft] alone",
        "stop (the timer)",
        "cancel [the meeting]",
        "type “Total (USD) [draft]”",
        'type "Use *bold* here"',
        'type "[music] (silence)"',
        "type ‘[noise]’",
    ],
)
def test_keep_instruction_details(text):
    assert clean_transcript(text) == text
    assert not is_stop(text)


def test_quoted_text_reaches_the_command_with_noise_outside():
    intent = match(clean_transcript("[noise] type “Total (USD) [draft]” (coughing)"))
    assert intent.text == "Total (USD) [draft]"


@pytest.mark.parametrize("text", ["[BLANK_AUDIO] stop", "stop (coughs)", "stop *laughs*", "♪ stop ♪"])
def test_stop_still_works_around_sound_tags(text):
    assert is_stop(text)


def test_unknown_noise_alone_is_not_a_command():
    assert not clean_transcript("[a door shuts] (a dog barks)")
