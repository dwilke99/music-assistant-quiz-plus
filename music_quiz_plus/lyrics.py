"""
The game mode 'Lyrics ergänzen': the music stops in the middle of the song and the players type
the words that come next.

Works with synced lyrics (LRC) that Music Assistant gets from its lyrics providers, such as
LRCLIB. Pure Python, no Music Assistant imports.
"""

from __future__ import annotations

import random
import re
import unicodedata
from dataclasses import dataclass
from typing import Final

LRC_LINE = re.compile(r"\[(\d{1,3}):(\d{2})(?:[.:](\d{1,3}))?\]")
# the words a player has to complete
MIN_ANSWER_WORDS: Final = 3
MAX_ANSWER_WORDS: Final = 6
# how much of the song plays before the stop
LEAD_IN_SECONDS: Final = 14.0
MIN_LEAD_IN_SECONDS: Final = 6.0
# where in the song the line may be: not the first lines, not the outro
EDGE_SHARE: Final = 0.15
MAX_POINTS: Final = 10


@dataclass(frozen=True)
class LyricLine:
    """A line of synced lyrics."""

    time: float
    text: str


@dataclass(frozen=True)
class LyricTask:
    """Where the music stops and what the players complete."""

    clip_start: float
    cut_at: float
    lead_in: str  # the line sung just before the stop, shown as a hint
    answer: str  # the words the players type


def parse_lrc(lrc: str) -> list[LyricLine]:
    """Return the timed lines of LRC lyrics, in order, without empty lines."""
    lines: list[LyricLine] = []
    for raw in lrc.splitlines():
        stamps = list(LRC_LINE.finditer(raw))
        if not stamps:
            continue
        text = LRC_LINE.sub("", raw).strip()
        if not text:
            continue
        for stamp in stamps:
            minutes, seconds, fraction = stamp.groups()
            time = (
                int(minutes) * 60
                + int(seconds)
                + (int(fraction) / 10 ** len(fraction) if fraction else 0)
            )
            lines.append(LyricLine(time=time, text=text))
    return sorted(lines, key=lambda line: line.time)


def pick_task(
    lines: list[LyricLine], duration: float | None, rng: random.Random | None = None
) -> LyricTask | None:
    """
    Return a stop for a song: before a line with enough words, after a line that leads to it.

    :param lines: The timed lines of the song.
    :param duration: The length of the song in seconds.
    :param rng: Random source for picking among the fitting lines.
    """
    if len(lines) < 4:
        return None
    end = duration or lines[-1].time + 10
    candidates = []
    for index in range(1, len(lines)):
        line, before = lines[index], lines[index - 1]
        if not EDGE_SHARE * end <= line.time <= (1 - EDGE_SHARE) * end:
            continue
        if len(_words(line.text)) < MIN_ANSWER_WORDS or line.time - before.time > 20:
            continue
        if line.time < MIN_LEAD_IN_SECONDS:
            continue
        candidates.append(index)
    if not candidates:
        return None
    index = (rng or random).choice(candidates)
    line, before = lines[index], lines[index - 1]
    answer = " ".join(line.text.split()[:MAX_ANSWER_WORDS])
    cut_at = max(line.time - 0.15, 0.0)
    clip_start = max(min(before.time, cut_at - MIN_LEAD_IN_SECONDS), cut_at - LEAD_IN_SECONDS, 0.0)
    return LyricTask(
        clip_start=round(clip_start, 2), cut_at=round(cut_at, 2), lead_in=before.text, answer=answer
    )


def lyric_points(guess: str, answer: str) -> int:
    """
    Return the points of a guess: by how many of the words it has in the right order.

    Case, accents, punctuation and small typos do not count.

    :param guess: What the player typed.
    :param answer: The words of the song.
    """
    expected = _words(answer)
    given = _words(guess)
    if not expected or not given:
        return 0
    matched = _ordered_matches(expected, given)
    if matched == len(expected):
        return MAX_POINTS
    return round(MAX_POINTS * 0.8 * matched / len(expected))


def _ordered_matches(expected: list[str], given: list[str]) -> int:
    """Return the length of the longest common subsequence of near-equal words."""
    rows = [[0] * (len(given) + 1) for _ in range(len(expected) + 1)]
    for i, word in enumerate(expected, 1):
        for j, other in enumerate(given, 1):
            if _near(word, other):
                rows[i][j] = rows[i - 1][j - 1] + 1
            else:
                rows[i][j] = max(rows[i - 1][j], rows[i][j - 1])
    return rows[-1][-1]


def _near(a: str, b: str) -> bool:
    """Return whether two words are the same, allowing one typo in longer words."""
    if a == b:
        return True
    if min(len(a), len(b)) < 4 or abs(len(a) - len(b)) > 1:
        return False
    return _distance(a, b) <= 1


def _distance(a: str, b: str) -> int:
    """Return the edit distance of two words; two swapped letters count as one edit."""
    rows = [list(range(len(b) + 1))]
    for i, char_a in enumerate(a, 1):
        row = [i]
        for j, char_b in enumerate(b, 1):
            cost = min(rows[-1][j] + 1, row[j - 1] + 1, rows[-1][j - 1] + (char_a != char_b))
            if i > 1 and j > 1 and char_a == b[j - 2] and a[i - 2] == char_b:
                cost = min(cost, rows[-2][j - 2] + 1)
            row.append(cost)
        rows.append(row)
    return rows[-1][-1]


def _words(text: str) -> list[str]:
    """Return the words of a text, folded for comparing."""
    folded = unicodedata.normalize("NFKD", text.casefold())
    folded = "".join(char for char in folded if not unicodedata.combining(char))
    folded = folded.replace("ß", "ss")
    return re.findall(r"[a-z0-9]+(?:'[a-z]+)?", folded)
