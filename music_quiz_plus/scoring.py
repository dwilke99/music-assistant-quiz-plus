"""Points of a round, without Music Assistant imports."""

from __future__ import annotations

from typing import Final

# points for a year guess by how many years it is off
YEAR_POINTS: Final[tuple[tuple[int, int], ...]] = (
    (0, 10),
    (1, 7),
    (2, 5),
    (3, 3),
    (5, 2),
    (10, 1),
)
# a right answer to a question, and the most a quick answer adds
QUESTION_POINTS: Final = 10
MAX_SPEED_BONUS: Final = 5


def year_points(guess: int | None, year: int) -> int:
    """
    Return the points of a year guess.

    :param guess: The guessed year, None without a guess.
    :param year: The release year of the song.
    """
    if guess is None:
        return 0
    off = abs(guess - year)
    for max_off, points in YEAR_POINTS:
        if off <= max_off:
            return points
    return 0


def question_points(correct: bool, answered_after: float, answer_window: float) -> int:
    """
    Return the points of an answer to a question: a right answer and a bonus for speed.

    :param correct: Whether the answer is right.
    :param answered_after: Seconds between the question showing and the answer.
    :param answer_window: Seconds the players have to answer.
    """
    if not correct:
        return 0
    if answer_window <= 0:
        return QUESTION_POINTS
    share_left = max(0.0, 1.0 - answered_after / answer_window)
    return QUESTION_POINTS + round(MAX_SPEED_BONUS * share_left)
