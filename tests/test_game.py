"""The game engine with a fake Music Assistant."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import pytest

from music_quiz_plus.game import (
    GameConfig,
    GameError,
    GameMode,
    Phase,
    QuizEngine,
    TrackInfo,
)
from music_quiz_plus.snippet import SnippetMode

SONGS = [
    TrackInfo(uri=f"lib://track/{i}", title=f"Song {i}", artist="Band", year=1970 + i, duration=200)
    for i in range(6)
]


class FakeBackend:
    """Records what the engine asks of Music Assistant."""

    def __init__(self, tracks: list[TrackInfo] | None = None, ai: list[str] | None = None) -> None:
        self.tracks = SONGS if tracks is None else tracks
        self.ai = list(ai or [])
        self.played: list[tuple[str, str, float]] = []
        self.stopped: list[str] = []

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        return list(self.tracks)

    async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
        return 42.0

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        self.played.append((player_id, track.uri, start_position))

    async def stop(self, player_id: str) -> None:
        self.stopped.append(player_id)

    async def ai_query(self, prompt: str) -> str:
        if not self.ai:
            raise RuntimeError("no more answers")
        return self.ai.pop(0)


class Clock:
    """A clock the test moves by hand."""

    def __init__(self) -> None:
        self.now = 1_800_000_000.0

    def __call__(self) -> float:
        return self.now


def _engine(backend: FakeBackend, clock: Clock | None = None) -> QuizEngine:
    return QuizEngine(backend, lambda: None, clock=clock or Clock(), rng=random.Random(1))


def _config(mode: GameMode = GameMode.YEAR_GUESS, rounds: int = 3) -> GameConfig:
    return GameConfig(
        mode=mode,
        source_uris=["lib://playlist/1"],
        player_id="receiver",
        round_count=rounds,
        answer_seconds=30,
        listen_seconds=10,
        auto_advance_seconds=0,
    )


async def _prepared(engine: QuizEngine) -> None:
    for _ in range(100):
        if engine.game is not None and not engine.game.preparing:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("rounds were not prepared")


async def test_year_game_from_lobby_to_end() -> None:
    """Players guess years, points go by distance, the music plays from the snippet."""
    backend = FakeBackend()
    clock = Clock()
    engine = _engine(backend, clock)
    await engine.create(_config(rounds=2))
    await _prepared(engine)
    anna = engine.join("Anna")
    ben = engine.join("Ben")

    await engine.start()
    assert engine.game is not None and engine.game.phase == Phase.ANSWERING
    assert backend.played[0][0] == "receiver" and backend.played[0][2] == 42.0
    year = engine.game.rounds[0].track.year
    assert year is not None
    public = json.dumps(engine.public_state())
    assert "Song " not in public and str(year) not in public

    await engine.answer(anna, year)
    await engine.answer(ben, year + 2)  # the last answer reveals the round
    assert engine.game.phase == Phase.REVEAL
    reveal = engine.public_state()
    assert reveal is not None
    assert reveal["current_round"]["year"] == year
    assert {g["name"]: g["points"] for g in reveal["current_round"]["guesses"]} == {
        "Anna": 10,
        "Ben": 5,
    }
    assert engine.player_state(ben)["you"]["points"] == 5

    await engine.next()
    await engine.reveal()
    await engine.next()
    assert engine.game.phase == Phase.FINISHED
    assert backend.stopped == ["receiver"]
    await engine.end()


async def test_answers_are_checked() -> None:
    """Wrong phase, unknown players, double answers and odd years are refused."""
    engine = _engine(FakeBackend())
    await engine.create(_config())
    await _prepared(engine)
    token = engine.join("Anna")
    with pytest.raises(GameError):
        await engine.answer(token, 1980)  # still in the lobby
    with pytest.raises(GameError):
        engine.join("anna")  # name taken
    await engine.start()
    with pytest.raises(GameError):
        await engine.answer("nobody", 1980)
    with pytest.raises(GameError):
        await engine.answer(token, 1800)
    engine.join("Ben")
    await engine.answer(token, 1980)
    with pytest.raises(GameError):
        await engine.answer(token, 1981)
    await engine.end()


async def test_rejoin_with_token_keeps_the_player() -> None:
    """A reloaded phone gets its player back."""
    engine = _engine(FakeBackend())
    await engine.create(_config())
    token = engine.join("Anna")
    assert engine.join("", token) == token
    await engine.end()


async def test_year_game_skips_songs_without_year() -> None:
    """Only songs with a release year make rounds."""
    tracks = [*SONGS[:1], TrackInfo(uri="lib://track/x", title="X", artist="Y")]
    engine = _engine(FakeBackend(tracks))
    await engine.create(_config(rounds=5))
    await _prepared(engine)
    assert engine.game is not None
    assert [r.track.uri for r in engine.game.rounds] == [SONGS[0].uri]
    assert engine.public_state()["round_count"] == 1  # type: ignore[index]
    await engine.end()


def _question(correct: str, confidence: float = 0.9) -> str:
    return json.dumps(
        {
            "category": "Entstehung",
            "question": "Wo wurde der Song aufgenommen?",
            "correct": correct,
            "wrong": ["Berlin", "Paris", "Rom"],
            "explanation": "Weil.",
            "confidence": confidence,
        }
    )


async def test_facts_game_listens_then_asks() -> None:
    """The question comes after the listening time, unsure AI answers drop the song."""
    backend = FakeBackend(
        ai=[
            _question("London"),
            _question("Wien", 0.2),
            _question("Wien", 0.2),
            _question("Montreux"),
        ]
    )
    clock = Clock()
    engine = _engine(backend, clock)
    await engine.create(_config(GameMode.FACTS, rounds=2))
    await _prepared(engine)
    game = engine.game
    assert game is not None and len(game.rounds) == 2
    token = engine.join("Anna")

    await engine.start()
    assert game.phase == Phase.LISTENING
    listening = engine.public_state()
    assert listening is not None and "question" not in listening["current_round"]

    clock.now += 10
    await engine._open_question()
    assert game.phase == Phase.ANSWERING
    question = game.rounds[0].question
    assert question is not None
    clock.now += 3
    await engine.answer(token, question.correct_index)
    assert game.phase == Phase.REVEAL
    reveal = engine.public_state()
    assert reveal is not None
    assert reveal["current_round"]["correct_option"] == "London"
    assert reveal["players"][0]["points"] == 14  # 10 + speed bonus for 3 of 30 seconds
    await engine.end()


async def test_facts_game_without_any_sure_question_reports_it() -> None:
    """When the AI has no sure question at all, the host sees why."""
    engine = _engine(FakeBackend(ai=[]))
    await engine.create(_config(GameMode.FACTS, rounds=2))
    await _prepared(engine)
    assert engine.game is not None and engine.game.error
    with pytest.raises(GameError):
        await engine.start()
    await engine.end()


async def test_round_times_out_and_advances_by_itself() -> None:
    """The timer reveals a round and the auto advance starts the next one."""
    engine = _engine(FakeBackend())
    config = _config(rounds=2)
    config.answer_seconds = 5
    config.auto_advance_seconds = 1
    await engine.create(config)
    await _prepared(engine)
    engine.join("Anna")
    engine._set_timer = _fast_timer(engine)  # type: ignore[method-assign]
    await engine.start()
    for _ in range(100):
        if engine.game and engine.game.current == 1:
            break
        await asyncio.sleep(0.01)
    assert engine.game is not None and engine.game.current == 1
    await engine.end()


def _fast_timer(engine: QuizEngine) -> Any:
    original = QuizEngine._set_timer

    def fast(seconds: float, action: Any) -> None:
        original(engine, 0.01, action)

    return fast
