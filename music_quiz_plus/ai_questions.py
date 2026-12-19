"""
Background questions about a song, written by an AI model.

The model gets the metadata of the song and writes one multiple-choice question about what is
special about the song or its artist: where and how it was made, the story behind it, its
success, a sample or cover it is based on. Models invent facts about lesser known songs, so the
model rates how sure it is, and a question below the threshold, or one that breaks the format,
is dropped. The round then uses the next song.

The prompt and the check of the answer have no Music Assistant imports, so they can be tested
on their own.
"""

from __future__ import annotations

import json
import random
import re
from dataclasses import dataclass
from typing import Any, Final

MIN_CONFIDENCE: Final = 0.75
MIN_COVER_CONFIDENCE: Final = 0.85
MAX_QUESTION_LENGTH: Final = 220
MAX_OPTION_LENGTH: Final = 90
MAX_EXPLANATION_LENGTH: Final = 400
WRONG_OPTION_COUNT: Final = 3
CATEGORIES: Final = (
    "Entstehung (Ort, Studio, Jahr der Aufnahme)",
    "Geschichte oder Anekdote hinter dem Song",
    "Besonderheit des Künstlers oder der Band",
    "Erfolg (Charts, Auszeichnungen, Rekorde)",
    "Sample, Coverversion oder Original",
    "Song in Film, Serie oder Werbung",
)


@dataclass(frozen=True)
class SongFacts:
    """What the model is told about a song."""

    title: str
    artist: str
    album: str | None = None
    year: int | None = None


@dataclass(frozen=True)
class BackgroundQuestion:
    """A checked question with its options in the order the players see them."""

    question: str
    options: tuple[str, ...]
    correct_index: int
    explanation: str
    category: str | None = None


def build_prompt(song: SongFacts, *, language: str = "Deutsch", avoid: str | None = None) -> str:
    """
    Return the prompt asking for one background question about a song.

    :param song: The song.
    :param language: The language of the question.
    :param avoid: A category to avoid, e.g. the one of the previous round.
    """
    details = [f'Titel: "{song.title}"', f"Künstler: {song.artist}"]
    if song.album:
        details.append(f"Album: {song.album}")
    if song.year:
        details.append(f"Erscheinungsjahr: {song.year}")
    categories = "\n".join(f"- {category}" for category in CATEGORIES if category != avoid)
    return (
        "Du schreibst eine Quizfrage für ein Musikquiz. Die Spieler haben gerade diesen Song "
        "gehört und kennen Titel und Künstler.\n\n"
        + "\n".join(details)
        + "\n\nSchreibe genau eine Multiple-Choice-Frage über das Besondere an diesem Song "
        "oder seinem Künstler. Wähle eine dieser Kategorien:\n"
        f"{categories}\n\n"
        "Regeln:\n"
        "- Nur gut belegte, allgemein bekannte Fakten. Erfinde nichts.\n"
        "- Frag nicht nach Titel, Künstler oder Erscheinungsjahr, die sind bekannt.\n"
        "- Drei falsche Antworten, die plausibel klingen, aber eindeutig falsch sind.\n"
        "- Eine kurze Erklärung (höchstens zwei Sätze) für die Auflösung.\n"
        "- confidence: wie sicher du bist, dass die richtige Antwort stimmt, von 0 bis 1. "
        "Kennst du den Song kaum, gib einen kleinen Wert an.\n"
        f"- Sprache: {language}.\n\n"
        "Antworte nur mit JSON in genau dieser Form, ohne weiteren Text:\n"
        '{"category": "...", "question": "...", "correct": "...", '
        '"wrong": ["...", "...", "..."], "explanation": "...", "confidence": 0.0}'
    )


def parse_question(
    response: str, *, rng: random.Random | None = None, min_confidence: float = MIN_CONFIDENCE
) -> BackgroundQuestion:
    """
    Return the checked question in a model's response.

    :param response: The text the model answered with.
    :param rng: Random source for the order of the options.
    :param min_confidence: The least confidence a question needs.
    :raises ValueError: When the response breaks the format or the model is not sure enough.
    """
    data = _load_json(response)
    question = _text(data, "question", MAX_QUESTION_LENGTH)
    correct = _text(data, "correct", MAX_OPTION_LENGTH)
    explanation = _text(data, "explanation", MAX_EXPLANATION_LENGTH)
    wrong_raw = data.get("wrong")
    if not isinstance(wrong_raw, list):
        raise ValueError("wrong is not a list")
    wrong: list[str] = []
    seen = {_normalize(correct)}
    for item in wrong_raw:
        if not isinstance(item, str) or not item.strip() or len(item) > MAX_OPTION_LENGTH:
            continue
        if _normalize(item) in seen:
            continue
        seen.add(_normalize(item))
        wrong.append(item.strip())
    if len(wrong) < WRONG_OPTION_COUNT:
        raise ValueError("fewer than three distinct wrong answers")
    confidence = data.get("confidence")
    if not isinstance(confidence, int | float) or isinstance(confidence, bool):
        raise ValueError("confidence is not a number")
    if confidence < min_confidence:
        raise ValueError(f"confidence {confidence} below {min_confidence}")
    options = [correct, *wrong[:WRONG_OPTION_COUNT]]
    (rng or random).shuffle(options)
    category = data.get("category")
    return BackgroundQuestion(
        question=question,
        options=tuple(options),
        correct_index=options.index(correct),
        explanation=explanation,
        category=category if isinstance(category, str) else None,
    )


def _load_json(response: str) -> dict[str, Any]:
    """Return the JSON object in a response, also inside a code fence or after a preamble."""
    text = response.strip()
    fence = re.search(r"```(?:json)?\s*(.*?)```", text, re.S)
    if fence:
        text = fence.group(1).strip()
    if not text.startswith("{"):
        first, last = text.find("{"), text.rfind("}")
        if first < 0 or last <= first:
            raise ValueError("no JSON object in the response")
        text = text[first : last + 1]
    try:
        data = json.loads(text)
    except json.JSONDecodeError as err:
        raise ValueError(f"invalid JSON: {err}") from err
    if not isinstance(data, dict):
        raise ValueError("the response is not a JSON object")
    return data


def _text(data: dict[str, Any], key: str, max_length: int) -> str:
    """Return a non-empty string field of at most the given length."""
    value = data.get(key)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{key} is missing")
    value = value.strip()
    if len(value) > max_length:
        raise ValueError(f"{key} is too long")
    return value


def _normalize(text: str) -> str:
    """Return text for comparing options: lower case, without spaces and punctuation."""
    return re.sub(r"\W+", "", text.casefold())


@dataclass(frozen=True)
class CoverInfo:
    """Whether a song is a cover version, and of whom."""

    original_artist: str
    original_year: int | None = None


def build_cover_prompt(songs: list[SongFacts]) -> str:
    """Return the prompt asking which of the songs are cover versions, and of whom."""
    listing = "\n".join(
        f"{i}: {s.artist} – {s.title}" + (f" ({s.year})" if s.year else "")
        for i, s in enumerate(songs)
    )
    return (
        "Welche dieser Songs sind Coverversionen eines bekannten älteren Songs eines anderen "
        "Künstlers? Nimm nur Fälle, bei denen du dir sicher bist.\n\n"
        f"{listing}\n\n"
        "Antworte nur mit JSON, ohne weiteren Text:\n"
        '{"covers": [{"n": 0, "original_artist": "...", "original_year": 0, '
        '"confidence": 0.0}]}\n'
        "confidence: wie sicher du bist, von 0 bis 1."
    )


def parse_cover(
    response: str, songs: list[SongFacts], *, min_confidence: float = MIN_COVER_CONFIDENCE
) -> dict[int, CoverInfo]:
    """
    Return the sure cover versions in a model's response, by the number of the song.

    :param response: The text the model answered with.
    :param songs: The songs that were asked about, in the order of the prompt.
    :param min_confidence: The least confidence a cover needs.
    :raises ValueError: When the response breaks the format.
    """
    data = _load_json(response)
    entries = data.get("covers")
    if not isinstance(entries, list):
        raise ValueError("covers is not a list")
    result: dict[int, CoverInfo] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        number, original = entry.get("n"), entry.get("original_artist")
        confidence = entry.get("confidence")
        if not isinstance(number, int) or not 0 <= number < len(songs):
            continue
        if not isinstance(confidence, int | float) or confidence < min_confidence:
            continue
        if not isinstance(original, str) or not original.strip():
            continue
        if len(original) > MAX_OPTION_LENGTH:
            continue
        if _normalize(original) == _normalize(songs[number].artist):
            continue
        year = entry.get("original_year")
        result[number] = CoverInfo(
            original_artist=original.strip(),
            original_year=year if isinstance(year, int) and 1900 <= year <= 2100 else None,
        )
    return result


def build_one_hit_prompt(songs: list[SongFacts]) -> str:
    """Return the prompt asking which of the songs are hits of one-hit wonders."""
    listing = "\n".join(f"{i}: {s.artist} – {s.title}" for i, s in enumerate(songs))
    return (
        "Welche dieser Songs sind der einzige große Hit ihres Künstlers (One-Hit-Wonder)? "
        "Nimm nur Fälle, bei denen du dir sicher bist.\n\n"
        f"{listing}\n\n"
        'Antworte nur mit JSON, ohne weiteren Text: {"one_hit_wonders": [Nummern]}'
    )


def parse_one_hit(response: str, count: int) -> list[int]:
    """Return the numbers of the one-hit wonders in a model's response."""
    data = _load_json(response)
    numbers = data.get("one_hit_wonders")
    if not isinstance(numbers, list):
        raise ValueError("one_hit_wonders is not a list")
    return sorted({n for n in numbers if isinstance(n, int) and 0 <= n < count})


def choice_question(
    question: str,
    correct: str,
    candidates: list[str],
    *,
    rng: random.Random | None = None,
    explanation: str = "",
    option_count: int = 4,
    keep_order: bool = False,
) -> BackgroundQuestion | None:
    """
    Return a multiple-choice question from a right answer and candidates for wrong ones.

    :param question: The question.
    :param correct: The right answer.
    :param candidates: Possible wrong answers; duplicates and the right one are left out.
    :param rng: Random source for the wrong answers and the order.
    :param explanation: Shown at the reveal.
    :param option_count: How many options, the right one included.
    :param keep_order: Take the candidates in their order, best first, instead of at random.
    """
    rng = rng or random.Random()
    seen = {_normalize(correct)}
    wrong: list[str] = []
    pool = list(candidates)
    if not keep_order:
        rng.shuffle(pool)
    for candidate in pool:
        key = _normalize(candidate)
        if candidate and key and key not in seen:
            seen.add(key)
            wrong.append(candidate)
        if len(wrong) == option_count - 1:
            break
    if not wrong:
        return None
    options = [correct, *wrong]
    rng.shuffle(options)
    return BackgroundQuestion(
        question=question,
        options=tuple(options),
        correct_index=options.index(correct),
        explanation=explanation,
    )
