"""Checking a typed song title or artist name, forgiving case, accents and small typos."""

from __future__ import annotations

import re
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


def matches(guess: str, accepted: list[str]) -> bool:
    """
    Return whether a typed guess is one of the accepted answers.

    Case, accents, punctuation and filler words do not count, and a few typos are forgiven:
    one per five letters, at most three.

    :param guess: What the player typed.
    :param accepted: The forms of the answer that count as right.
    """
    given = _key(guess)
    if not given:
        return False
    for answer in accepted:
        expected = _key(answer)
        if not expected:
            continue
        if given == expected:
            return True
        allowed = min(3, len(expected) // 5)
        if allowed and abs(len(given) - len(expected)) <= allowed:
            if _distance(given, expected) <= allowed:
                return True
    return False


def _key(text: str) -> str:
    """Return a text folded for comparing: its words without filler, joined."""
    words = _words(text)
    kept = [word for word in words if word not in FILLER_WORDS] or words
    return "".join(kept)
