"""Checking a typed song title or artist name, forgiving case, accents and small typos."""

from __future__ import annotations

import re
from enum import StrEnum
from typing import Final

from .lyrics import _distance, _words

# words that may be left out of a title or name
FILLER_WORDS: Final = frozenset({"the", "a", "an", "der", "die", "das", "and", "und"})
# what a title often carries that nobody types: "(Remastered 2011)", "- Radio Edit", "[Live]"
TITLE_EXTRAS: Final = re.compile(r"\s*[\(\[][^\)\]]*[\)\]]|\s+[-–]\s+.*$", re.IGNORECASE)
# how artists of one song are joined
ARTIST_SPLIT: Final = re.compile(
    r"\s*(?:,|&|\+|/|\bfeat\.?|\bft\.?|\bfeaturing\b|\bmit\b|\bwith\b|\bx\b|\bvs\.?)\s*",
    re.IGNORECASE,
)


class TypoTolerance(StrEnum):
    """How many typos a typed answer may have."""

    STRICT = "strict"
    NORMAL = "normal"
    LENIENT = "lenient"


# letters per allowed typo, and the most typos, by tolerance
TYPO_RULES: Final = {
    TypoTolerance.STRICT: (8, 1),
    TypoTolerance.NORMAL: (5, 3),
    TypoTolerance.LENIENT: (3, 4),
}


def allowed_typos(length: int, tolerance: TypoTolerance = TypoTolerance.NORMAL) -> int:
    """Return how many typos an answer of some letters may have."""
    per, most = TYPO_RULES[tolerance]
    return min(most, length // per)


def title_variants(title: str) -> list[str]:
    """Return the forms of a title that count as right: as it is, and without extras."""
    variants = [title]
    short = TITLE_EXTRAS.sub("", title).strip()
    if short and short != title:
        variants.append(short)
    return variants


def artist_variants(artist: str) -> list[str]:
    """Return the forms of an artist that count as right: all of them, or any one."""
    parts = [part.strip() for part in ARTIST_SPLIT.split(artist) if part and part.strip()]
    return [artist, *(part for part in parts if part != artist)]


def matches(
    guess: str,
    accepted: list[str],
    tolerance: TypoTolerance = TypoTolerance.NORMAL,
    max_typos: int | None = None,
) -> bool:
    """
    Return whether a typed guess is one of the accepted answers.

    Case, accents, punctuation and filler words do not count, and a few typos are forgiven
    as the tolerance allows.

    :param guess: What the player typed.
    :param accepted: The forms of the answer that count as right.
    :param tolerance: How many typos are forgiven.
    :param max_typos: The most typos however long the answer, such as fewer than the
        letters still hidden, so typing only the shown letters is never enough.
    """
    return check_guess(guess, accepted, tolerance, max_typos)[0]


def check_guess(
    guess: str,
    accepted: list[str],
    tolerance: TypoTolerance = TypoTolerance.NORMAL,
    max_typos: int | None = None,
) -> tuple[bool, bool]:
    """Return whether a typed guess is right, and whether a wrong one came close."""
    given = _key(guess)
    if not given:
        return False, False
    close = False
    for answer in accepted:
        expected = _key(answer)
        if not expected:
            continue
        if given == expected:
            return True, False
        allowed = allowed_typos(len(expected), tolerance)
        if max_typos is not None:
            allowed = min(allowed, max(max_typos, 0))
        if abs(len(given) - len(expected)) > allowed + 2:
            continue
        distance = _distance(given, expected)
        if distance <= allowed:
            return True, False
        if distance <= allowed + 1 and len(expected) >= 4:
            close = True
    return False, close


def _key(text: str) -> str:
    """Return a text folded for comparing: its words without filler, joined."""
    words = _words(text)
    kept = [word for word in words if word not in FILLER_WORDS] or words
    return "".join(kept)
