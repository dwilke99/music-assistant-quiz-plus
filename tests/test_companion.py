"""The companion state never shows the answer before the reveal."""

from __future__ import annotations

import json
from typing import Any

from music_quiz_plus.companion import build_companion_state

TITLE = "Bohemian Rhapsody"


def _state(phase: str, **round_extra: Any) -> dict[str, Any]:
    """Return a public Music Quiz state of a Guess the Song round in the given phase."""
    revealed = phase in ("reveal", "finished")
    current_round: dict[str, Any] = {
        "round_index": 2,
        "started_at": 1000.0,
        "deadline": 1030.0,
        "auto_advance_at": None,
        "question": None,
        "suggestions": [
            {"suggestion_id": "a", "label": TITLE},
            {"suggestion_id": "b", "label": "Under Pressure"},
        ],
        **round_extra,
    }
    players = [
        {"name": "Dirk", "score": 10, "ready": True, "active_from_round": 0, "answered": True},
        {"name": "Anna", "score": 20, "ready": True, "active_from_round": 0, "answered": False},
    ]
    if revealed:
        current_round |= {
            "correct_suggestion_id": "a",
            "answer_label": f"{TITLE} – Queen",
            "track_uri": "library://track/1",
            "image_url": "http://ma:8097/imageproxy/x",
            "result": {"correct": 1, "total": 2},
            "fastest": {"name": "Dirk", "seconds": 3.2},
        }
        players[0]["last_answer"] = {"suggestion_id": "a", "correct": True, "points": 8}
    return {
        "phase": phase,
        "name": "Freitagsquiz",
        "quiz_type": "guess_the_song",
        "answer_type": "multiple_choice",
        "mode": "venue",
        "round_count": 10,
        "answer_duration": 30,
        "join_url": "http://ma/join?code=1",
        "players": players,
        "current_round": current_round,
    }


def test_no_title_while_answering() -> None:
    """While a round is answered, no option, title, cover or track reaches the screen."""
    result = build_companion_state(_state("answering"), now=1010.0)

    dumped = json.dumps(result)
    assert TITLE not in dumped
    assert "Under Pressure" not in dumped
    assert "track_uri" not in dumped
    assert "image_url" not in dumped
    assert result["current_round"]["deadline"] == 1030.0
    assert result["server_time"] == 1010.0
    assert [p["answered"] for p in result["players"]] == [True, False]


def test_options_only_when_allowed() -> None:
    """The host can choose to show the options like the built-in present mode."""
    result = build_companion_state(_state("answering"), now=0, show_options=True)

    assert result["current_round"]["options"] == [TITLE, "Under Pressure"]
    assert "correct_option" not in result["current_round"]


def test_reveal_shows_the_answer_and_points() -> None:
    """Once revealed, the screen shows the answer, the cover and who got it right."""
    result = build_companion_state(_state("reveal"), now=0)

    current_round = result["current_round"]
    assert current_round["answer_label"] == f"{TITLE} – Queen"
    assert current_round["correct_option"] == TITLE
    assert current_round["image_url"].endswith("/imageproxy/x")
    assert current_round["result"] == {"correct": 1, "total": 2}
    assert "track_uri" not in current_round
    assert result["players"][0] == {
        "name": "Dirk",
        "score": 10,
        "ready": True,
        "answered": True,
        "correct": True,
        "points": 8,
    }


def test_title_reveal_mask_is_kept() -> None:
    """Title Reveal shows the masked title, which is the game itself."""
    mask = ["B", None, None, " ", None]
    state = _state("answering", mask=mask)
    state["quiz_type"] = "title_reveal"

    assert build_companion_state(state, now=0)["current_round"]["mask"] == mask


def test_timeline_keeps_only_placed_songs() -> None:
    """Music Timeline shows the songs placed in earlier rounds, by year, title and artist."""
    entry = {
        "entry_id": "e1",
        "release_year": 1985,
        "title": "Take On Me",
        "artist": "a-ha",
        "track_uri": "library://track/9",
        "image_url": "x",
        "is_anchor": True,
    }
    state = _state("answering", timeline=[entry])

    assert build_companion_state(state, now=0)["current_round"]["timeline"] == [
        {"year": 1985, "title": "Take On Me", "artist": "a-ha"}
    ]


def test_without_game() -> None:
    """Without a running quiz the screen waits."""
    assert build_companion_state(None, now=5) == {"phase": "idle", "server_time": 5}
