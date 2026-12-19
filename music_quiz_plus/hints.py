"""Uncovering the letters of a title or artist over a round, as in the built-in title reveal."""

from __future__ import annotations

import math
import random
from dataclasses import dataclass
from enum import StrEnum
from itertools import zip_longest
from typing import Final

from .guessing import ARTIST_SPLIT, TITLE_EXTRAS

# the first letter waits, so who knows the song at once earns full points; the last one
# comes before the end, so it can still help
FIRST_HINT_SHARE: Final = 0.2
LAST_HINT_SHARE: Final = 0.85
MIN_HIDDEN_LETTERS: Final = 2
MAX_HINT_LENGTH: Final = 60


class HintSpeed(StrEnum):
    """How many letters a round uncovers."""

    SLOW = "slow"
    NORMAL = "normal"
    FAST = "fast"


# share of the letters uncovered by the end of the answer time
HINT_SHARES: Final = {HintSpeed.SLOW: 0.4, HintSpeed.NORMAL: 0.6, HintSpeed.FAST: 0.75}


@dataclass(frozen=True)
class HintTask:
    """A title or artist to type, and when which of its letters show."""

    answer: str
    # letter positions in the order they are uncovered
    order: tuple[int, ...]
    # seconds after the round opened at which the next letter shows, one per letter
    times: tuple[float, ...]

    @property
    def letter_count(self) -> int:
        """Return how many letters start hidden."""
        return sum(1 for character in self.answer if character.isalnum())

    def shown(self, elapsed: float) -> int:
        """Return how many letters show after some seconds of the round."""
        return sum(1 for at in self.times if at <= elapsed)

    def mask(self, elapsed: float | None) -> list[str | None]:
        """Return the answer with every hidden letter as None; all of it when elapsed is None."""
        if elapsed is None:
            return list(self.answer)
        uncovered = set(self.order[: self.shown(elapsed)])
        return [
            character if not character.isalnum() or index in uncovered else None
            for index, character in enumerate(self.answer)
        ]

    def hidden(self, elapsed: float) -> int:
        """Return how many letters are still hidden."""
        return self.letter_count - self.shown(elapsed)


def hint_title(title: str) -> str:
    """Return a title without what nobody types, such as '(Remastered)' or '- Live'."""
    return " ".join((TITLE_EXTRAS.sub("", title).strip() or title).split())


def hint_artist(artist: str) -> str:
    """Return the first of the artists of a song."""
    parts = [part.strip() for part in ARTIST_SPLIT.split(artist) if part and part.strip()]
    return " ".join((parts[0] if parts else artist).split())


def make_hint(answer: str, seconds: float, speed: HintSpeed, rng: random.Random) -> HintTask | None:
    """
    Return the hints for an answer, None when it is too short or too long to type.

    :param answer: The cleaned title or artist.
    :param seconds: The answer time of the round.
    :param speed: How many letters the round uncovers.
    :param rng: Random source for the order of the letters.
    """
    letters = [index for index, character in enumerate(answer) if character.isalnum()]
    if len(letters) < MIN_HIDDEN_LETTERS or len(answer) > MAX_HINT_LENGTH:
        return None
    count = min(math.floor(len(letters) * HINT_SHARES[speed]), len(letters) - 1)
    return HintTask(answer=answer, order=_reveal_order(answer, rng), times=_times(count, seconds))


def _reveal_order(answer: str, rng: random.Random) -> tuple[int, ...]:
    """Return an order of the letters that gives every word a letter before a second one."""
    words: list[list[int]] = []
    word: list[int] = []
    for index, character in enumerate(answer):
        if character.isalnum():
            word.append(index)
        elif word:
            words.append(word)
            word = []
    if word:
        words.append(word)
    for item in words:
        rng.shuffle(item)
    rng.shuffle(words)
    return tuple(index for layer in zip_longest(*words) for index in layer if index is not None)


def _times(count: int, seconds: float) -> tuple[float, ...]:
    """Return when each of count letters shows, spread over the answer time."""
    if count <= 0:
        return ()
    if count == 1:
        return (round(seconds * FIRST_HINT_SHARE, 2),)
    step = (LAST_HINT_SHARE - FIRST_HINT_SHARE) / (count - 1)
    return tuple(round(seconds * (FIRST_HINT_SHARE + step * i), 2) for i in range(count))
