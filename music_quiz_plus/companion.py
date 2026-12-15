"""
Build the state the companion screen (Begleitbildschirm) shows.

The built-in Music Quiz of Music Assistant broadcasts a guest-safe public state. That state
still holds the answer options of a multiple-choice round, and in Guess the Song those
options are the song titles, so a TV that shows them gives the answer away to the room.

The companion state is built from a whitelist: only what is listed here ever reaches the
screen. While a round is being answered it holds no title, artist, cover or answer option
(unless the host explicitly allows options). Once the round is revealed it holds the answer.

This module has no Music Assistant imports so that it can be tested on its own.
"""

from __future__ import annotations

from typing import Any

ANSWERING = "answering"
REVEAL = "reveal"
FINISHED = "finished"
LOBBY = "lobby"

# game-level keys of the public state that are safe at every phase
_GAME_KEYS = (
    "phase",
    "name",
    "quiz_type",
    "answer_type",
    "mode",
    "round_count",
    "answer_duration",
    "auto_start_at",
    "preparing",
    "join_url",
)
# round keys that are safe at every phase
_ROUND_KEYS = ("round_index", "started_at", "deadline", "auto_advance_at", "question")
# round keys the built-in quiz only sends once revealed; copied only after the reveal anyway
_REVEALED_ROUND_KEYS = ("answer_label", "image_url", "fastest", "result")


def build_companion_state(
    public_state: dict[str, Any] | None,
    *,
    now: float,
    show_options: bool = False,
) -> dict[str, Any]:
    """
    Return what the companion screen may show for a public Music Quiz state.

    :param public_state: The public state of the built-in quiz, or None without a game.
    :param now: The server time (epoch seconds), so the screen can sync its countdown.
    :param show_options: Show the answer options while a round is answered.
    """
    if not public_state:
        return {"phase": "idle", "server_time": now}
    phase = public_state.get("phase")
    revealed = phase in (REVEAL, FINISHED)
    state: dict[str, Any] = {key: public_state[key] for key in _GAME_KEYS if key in public_state}
    state["server_time"] = now
    state["players"] = [
        _companion_player(player, revealed=revealed)
        for player in public_state.get("players") or []
        if isinstance(player, dict)
    ]
    state["current_round"] = _companion_round(
        public_state.get("current_round"), revealed=revealed, show_options=show_options
    )
    if phase == FINISHED and isinstance(public_state.get("awards"), list):
        state["awards"] = public_state["awards"]
    return state


def _companion_player(player: dict[str, Any], *, revealed: bool) -> dict[str, Any]:
    """Return the name, score and answer progress of a player, never what they answered."""
    entry: dict[str, Any] = {
        "name": player.get("name"),
        "score": player.get("score", 0),
        "ready": bool(player.get("ready")),
        "answered": bool(player.get("answered")),
    }
    last_answer = player.get("last_answer")
    if revealed and isinstance(last_answer, dict):
        entry["correct"] = last_answer.get("correct")
        entry["points"] = last_answer.get("points")
    return entry


def _companion_round(
    game_round: Any, *, revealed: bool, show_options: bool
) -> dict[str, Any] | None:
    """Return the round as the screen may show it."""
    if not isinstance(game_round, dict):
        return None
    state: dict[str, Any] = {key: game_round[key] for key in _ROUND_KEYS if key in game_round}
    # Title Reveal: the masked title is the game itself (unrevealed letters are null)
    if isinstance(game_round.get("mask"), list):
        state["mask"] = game_round["mask"]
    # Music Timeline: only songs placed in earlier rounds, which are revealed already
    if isinstance(game_round.get("timeline"), list):
        state["timeline"] = [
            _timeline_entry(entry) for entry in game_round["timeline"] if isinstance(entry, dict)
        ]
    suggestions = game_round.get("suggestions")
    if revealed:
        for key in _REVEALED_ROUND_KEYS:
            if key in game_round:
                state[key] = game_round[key]
        if isinstance(game_round.get("revealed_entry"), dict):
            state["revealed_entry"] = _timeline_entry(game_round["revealed_entry"])
        correct_id = game_round.get("correct_suggestion_id")
        if isinstance(suggestions, list) and correct_id is not None:
            state["correct_option"] = next(
                (s.get("label") for s in suggestions if s.get("suggestion_id") == correct_id),
                None,
            )
    elif show_options and isinstance(suggestions, list):
        state["options"] = [s.get("label") for s in suggestions if isinstance(s, dict)]
    return state


def _timeline_entry(entry: dict[str, Any]) -> dict[str, Any]:
    """Return the year, title and artist of a song already placed on the shared timeline."""
    return {
        "year": entry.get("release_year"),
        "title": entry.get("title"),
        "artist": entry.get("artist"),
    }
