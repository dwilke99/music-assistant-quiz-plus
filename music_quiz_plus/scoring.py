"""Points of a round, without Music Assistant imports."""

from __future__ import annotations

from typing import Final

# the most points of a round, as in the built-in Music Quiz
MAX_POINTS: Final = 1000
# points for a year guess by how many years it is off
YEAR_POINTS: Final[tuple[tuple[int, int], ...]] = (
    (0, 1000),
    (1, 700),
    (2, 500),
    (3, 300),
    (5, 200),
    (10, 100),
)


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


def order_points(right_in_order: list[str], max_points: int = MAX_POINTS) -> dict[str, int]:
    """
    Return the points of the right answers by their order, as the built-in Music Quiz does.

    The first gets all points, the last a share by how many were right: with four right
    answers 1000, 750, 500 and 250.

    :param right_in_order: The players who answered right, the fastest first.
    :param max_points: The points of the first.
    """
    count = len(right_in_order)
    return {
        token: round(max_points * (count - index) / count)
        for index, token in enumerate(right_in_order)
    }
