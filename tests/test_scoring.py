"""Points of a round."""

from music_quiz_plus.scoring import question_points, year_points


def test_year_points_by_distance() -> None:
    """The closer the guess, the more points."""
    assert [year_points(1984 + off, 1984) for off in (0, 1, -2, 3, 5, 9, 11)] == [
        10,
        7,
        5,
        3,
        2,
        1,
        0,
    ]
    assert year_points(None, 1984) == 0


def test_question_points_reward_right_and_fast() -> None:
    """A right answer gives 10 and up to 5 for speed, a wrong one nothing."""
    assert question_points(True, 0, 30) == 15
    assert question_points(True, 15, 30) == 12
    assert question_points(True, 30, 30) == 10
    assert question_points(False, 1, 30) == 0
