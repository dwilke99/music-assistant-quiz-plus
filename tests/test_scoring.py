"""Points of a round."""

from music_quiz_plus.scoring import order_points, year_points


def test_year_points_by_distance() -> None:
    """The closer the guess, the more points."""
    assert [year_points(1984 + off, 1984) for off in (0, 1, -2, 3, 5, 9, 11)] == [
        1000,
        700,
        500,
        300,
        200,
        100,
        0,
    ]
    assert year_points(None, 1984) == 0


def test_order_points_reward_the_first() -> None:
    """As in the built-in quiz: with four right answers 1000, 750, 500 and 250."""
    assert order_points(["a", "b", "c", "d"]) == {"a": 1000, "b": 750, "c": 500, "d": 250}
    assert order_points(["a", "b"]) == {"a": 1000, "b": 500}
    assert order_points([]) == {}
