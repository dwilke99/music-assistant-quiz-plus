"""Checking the questions an AI writes."""

from __future__ import annotations

import json
import random

import pytest

from music_quiz_plus.ai_questions import SongFacts, build_prompt, parse_question

GOOD = {
    "category": "Entstehung",
    "question": "In welchem Land wurde der Song aufgenommen?",
    "correct": "Schweiz",
    "wrong": ["Frankreich", "Italien", "Österreich"],
    "explanation": "Die Band nahm das Album in Montreux am Genfersee auf.",
    "confidence": 0.9,
}


def test_prompt_names_the_song_and_asks_for_json() -> None:
    """The prompt holds the metadata and the JSON shape."""
    prompt = build_prompt(SongFacts("Smoke on the Water", "Deep Purple", "Machine Head", 1972))
    assert '"Smoke on the Water"' in prompt
    assert "1972" in prompt
    assert '"confidence"' in prompt


def test_parse_shuffles_and_keeps_the_right_answer() -> None:
    """The right answer is among four options at the index the question names."""
    question = parse_question(json.dumps(GOOD), rng=random.Random(3))
    assert len(question.options) == 4
    assert question.options[question.correct_index] == "Schweiz"


def test_parse_accepts_a_code_fence_and_a_preamble() -> None:
    """Models like to wrap JSON in a code fence or put a sentence in front."""
    assert parse_question("Gern!\n```json\n" + json.dumps(GOOD) + "\n```").question
    assert parse_question("Hier: " + json.dumps(GOOD)).question


@pytest.mark.parametrize(
    "change",
    [
        {"confidence": 0.4},
        {"confidence": "hoch"},
        {"wrong": ["Frankreich", "frankreich", "Schweiz"]},
        {"question": ""},
        {"question": "x" * 300},
    ],
)
def test_parse_refuses_unsure_or_broken_questions(change: dict[str, object]) -> None:
    """Unsure answers, duplicate options and broken fields drop the question."""
    with pytest.raises(ValueError):
        parse_question(json.dumps(GOOD | change))


def test_parse_refuses_text_without_json() -> None:
    """A refusal in plain text is no question."""
    with pytest.raises(ValueError):
        parse_question("Dazu weiß ich leider nichts.")
