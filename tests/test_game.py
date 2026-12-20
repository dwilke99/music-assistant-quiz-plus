"""The game engine with a fake Music Assistant."""

from __future__ import annotations

import asyncio
import json
import random
from typing import Any

import pytest

from music_quiz_plus.game import (
    INTRO_POINTS,
    INTRO_STAGES,
    SHORT_FADE,
    AnswerStyle,
    Clip,
    Difficulty,
    GameConfig,
    GameError,
    GameMode,
    Phase,
    QuizEngine,
    TrackInfo,
)
from music_quiz_plus.guessing import TypoTolerance
from music_quiz_plus.hints import HintSpeed
from music_quiz_plus.snippet import SnippetMode

SONGS = [
    TrackInfo(uri=f"lib://track/{i}", title=f"Song {i}", artist="Band", year=1970 + i, duration=200)
    for i in range(6)
]


class FakeBackend:
    """Records what the engine asks of Music Assistant."""

    def __init__(self, tracks: list[TrackInfo] | None = None, ai: list[str] | None = None) -> None:
        self.years: dict[str, int] = {}
        self.tracks = SONGS if tracks is None else tracks
        self.ai = list(ai or [])
        self.played: list[tuple[str, str, float]] = []
        self.clips: list[tuple[str, str, Clip]] = []
        self.prepared: list[tuple[str, Clip]] = []
        self.stopped: list[str] = []
        self.lyrics: dict[str, str] = {}
        self.clips_fail = False
        self.related: list[TrackInfo] = []
        self.unplayable: set[str] = set()
        self.clip_fails_for: set[str] = set()
        self.related_asked: list[bool] = []

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        return list(self.tracks)

    async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
        return 42.0

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        self.played.append((player_id, track.uri, start_position))

    async def play_clip(self, player_id: str, track: TrackInfo, clip: Clip) -> None:
        if self.clips_fail or track.uri in self.clip_fails_for:
            raise RuntimeError("no stream")
        self.clips.append((player_id, track.uri, clip))

    async def prepare_clip(self, track: TrackInfo, clip: Clip) -> None:
        self.prepared.append((track.uri, clip))

    async def find_year(self, track: TrackInfo) -> int | None:
        return self.years.get(track.uri)

    async def get_lyrics(self, track: TrackInfo) -> str | None:
        return self.lyrics.get(track.uri)

    async def playable(self, track: TrackInfo) -> bool:
        return track.uri not in self.unplayable

    async def related_tracks(self, track: TrackInfo, similar: bool) -> list[TrackInfo]:
        self.related_asked.append(similar)
        return list(self.related)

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
    player_id, _uri, clip = backend.clips[0]
    # the clip runs a minute past the answer time, so the song goes on at the reveal
    assert player_id == "receiver" and clip.start == 42.0 and clip.duration == 100.0
    assert not backend.played  # the song itself only plays at the reveal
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
        "Anna": 1000,
        "Ben": 500,
    }
    assert engine.player_state(ben)["you"]["points"] == 500
    assert not backend.played  # the clip plays on, no switch to the song itself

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
    assert reveal["players"][0]["points"] == 1000  # the first right answer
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


async def test_failed_clip_plays_the_song_itself() -> None:
    """When no clip can be made, a year round plays the song from its snippet."""
    backend = FakeBackend()
    backend.clips_fail = True
    engine = _engine(backend)
    await engine.create(_config())
    await _prepared(engine)
    engine.join("Anna")
    await engine.start()
    assert backend.played[0][2] == 42.0
    assert engine.game is not None and engine.game.error is None
    await engine.end()


async def test_teams_add_up_and_balance() -> None:
    """New players fill the smallest team; a team scores what its members score."""
    engine = _engine(FakeBackend())
    config = _config(rounds=1)
    config.teams = 2
    await engine.create(config)
    await _prepared(engine)
    anna = engine.join("Anna")
    ben = engine.join("Ben")
    cleo = engine.join("Cleo", team=0)
    assert engine.game is not None
    teams = {p.name: p.team for p in engine.game.players.values()}
    assert teams == {"Anna": 0, "Ben": 1, "Cleo": 0}
    engine.join("", ben, team=0)  # switching in the lobby
    assert engine.game.players[ben].team == 0
    engine.join("", ben, team=1)

    await engine.start()
    year = engine.game.rounds[0].track.year
    assert year is not None
    await engine.answer(anna, year)
    await engine.answer(cleo, year + 1)
    await engine.answer(ben, year + 3)
    state = engine.public_state()
    assert state is not None
    assert [(t["name"], t["score"], t["members"]) for t in state["teams"]] == [
        ("Rot", 1700, ["Anna", "Cleo"]),
        ("Blau", 300, ["Ben"]),
    ]
    await engine.end()


async def test_intro_blitz_gives_more_points_for_earlier_answers() -> None:
    """The intro plays longer stage by stage; the stage of the answer sets the points."""
    backend = FakeBackend()
    engine = _engine(backend)
    await engine.create(_config(GameMode.INTRO, rounds=1))
    await _prepared(engine)
    game = engine.game
    assert game is not None
    anna = engine.join("Anna")
    ben = engine.join("Ben")
    await engine.start()
    question = game.rounds[0].question
    assert question is not None and len(question.options) == 4
    assert question.options[question.correct_index] == game.rounds[0].track.label
    assert backend.clips[-1][2] == Clip(0.0, float(INTRO_STAGES[0]), fade_out=SHORT_FADE)
    state = engine.public_state()
    assert state is not None and state["current_round"]["stage"]["points"] == INTRO_POINTS[0]
    assert len(state["current_round"]["options"]) == 4

    await engine.answer(anna, question.correct_index)
    await engine._next_stage()
    await engine._next_stage()
    assert backend.clips[-1][2] == Clip(0.0, float(INTRO_STAGES[2]), fade_out=SHORT_FADE)
    await engine.answer(ben, question.correct_index)
    assert game.phase == Phase.REVEAL
    assert game.rounds[0].points == {anna: 1000, ben: 150}  # second, and a third of it
    assert backend.played[-1][2] == 0.0
    await engine.end()


async def test_effects_mode_distorts_the_clip() -> None:
    """A round of 'Verfremdet' plays its clip with the effect and asks for the song."""
    backend = FakeBackend()
    engine = _engine(backend)
    config = _config(GameMode.EFFECTS, rounds=2)
    config.effects = ("fast",)
    await engine.create(config)
    await _prepared(engine)
    engine.join("Anna")
    await engine.start()
    clip = backend.clips[-1][2]
    assert clip.filters == ("atempo=2.0",) and clip.duration == 80.0  # twice the 40 s
    state = engine.public_state()
    assert state is not None and state["current_round"]["effect"] == "Doppelt so schnell"
    assert state["current_round"]["question"] == "Welcher Song ist das?"
    await asyncio.sleep(0)
    assert backend.prepared and backend.prepared[0][0] == engine.game.rounds[1].track.uri  # type: ignore[union-attr]
    await engine.end()


LRC = "\n".join(
    f"[{m:02d}:{s:02d}.00]{text}"
    for m, s, text in [
        (0, 10, "Erste Zeile hier"),
        (0, 40, "Zweite Zeile kommt jetzt"),
        (1, 0, "Und dann singen alle mit"),
        (1, 20, "Noch eine Zeile zum Schluss"),
        (2, 50, "Ende vom Lied ist das"),
    ]
)


async def test_lyrics_mode_stops_and_scores_typed_words() -> None:
    """The music stops before a line; typed words score by how many match."""
    backend = FakeBackend()
    backend.lyrics = {SONGS[0].uri: LRC}
    clock = Clock()
    engine = _engine(backend, clock)
    await engine.create(_config(GameMode.LYRICS, rounds=3))
    await _prepared(engine)
    game = engine.game
    assert game is not None and len(game.rounds) == 1  # only one song has lyrics
    anna = engine.join("Anna")
    ben = engine.join("Ben")
    await engine.start()
    task = game.rounds[0].lyric
    assert task is not None
    clip = backend.clips[-1][2]
    assert clip.start == task.clip_start and clip.start + (clip.duration or 0) == task.cut_at
    assert game.phase == Phase.LISTENING
    clock.now += 20
    await engine._open_question()
    state = engine.public_state()
    assert state is not None
    assert state["current_round"]["lead_in"] and "lyric_answer" not in state["current_round"]
    await engine.answer(anna, task.answer.upper() + "!")
    await engine.answer(ben, "irgendwas")
    assert game.rounds[0].points == {anna: 1000, ben: 0}
    reveal = engine.public_state()
    assert reveal is not None and reveal["current_round"]["lyric_answer"] == task.answer
    assert reveal["current_round"]["guesses"][0]["name"] == "Anna"
    assert backend.played[-1][2] == max(task.cut_at - 1, 0)
    await engine.end()


async def test_who_sings_asks_for_the_original_artist() -> None:
    """The AI finds the covers among the songs; the round asks for the original artist."""
    tracks = [
        TrackInfo(uri=f"lib://track/{i}", title=f"Song {i}", artist=f"Band {i}", year=2000)
        for i in range(5)
    ]
    covers = json.dumps(
        {
            "covers": [
                {"n": 0, "original_artist": "Original A", "original_year": 1969, "confidence": 0.9},
                {"n": 1, "original_artist": "Original B", "confidence": 0.3},
            ]
        }
    )
    backend = FakeBackend(tracks, ai=[covers])
    engine = _engine(backend)
    await engine.create(_config(GameMode.WHO_SINGS, rounds=3))
    await _prepared(engine)
    game = engine.game
    assert game is not None and len(game.rounds) == 1
    question = game.rounds[0].question
    assert question is not None and question.question == "Wer hat das Original gesungen?"
    correct = question.options[question.correct_index]
    assert correct == "Original A"  # the other cover is not sure enough
    assert "1969" in question.explanation
    assert game.rounds[0].track.artist in question.explanation
    await engine.end()


async def test_proceed_walks_through_the_game() -> None:
    """One button starts, reveals and goes on."""
    engine = _engine(FakeBackend())
    await engine.create(_config(rounds=1))
    await _prepared(engine)
    engine.join("Anna")
    await engine.proceed()
    assert engine.game is not None and engine.game.phase == Phase.ANSWERING
    await engine.proceed()
    assert engine.game.phase == Phase.REVEAL
    await engine.proceed()
    assert engine.game.phase == Phase.FINISHED
    await engine.end()


async def test_year_guess_looks_up_missing_years() -> None:
    """Songs from a music service without a year get it looked up instead of being dropped."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist="A") for i in range(4)]
    backend = FakeBackend(tracks=songs)
    backend.years = {"s0": 1985, "s2": 1999}
    engine = QuizEngine(backend, lambda: None, rng=random.Random(1))
    await engine.create(
        GameConfig(mode=GameMode.YEAR_GUESS, source_uris=["x"], player_id="p", round_count=2)
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    assert engine.game.error is None
    assert sorted(r.track.year for r in engine.game.rounds) == [1985, 1999]


async def test_year_guess_without_any_year_says_so() -> None:
    """Without any year the game names that problem, and an empty source its own."""
    backend = FakeBackend(tracks=[TrackInfo(uri="s", title="Song", artist="A")])
    engine = QuizEngine(backend, lambda: None, rng=random.Random(1))
    await engine.create(GameConfig(mode=GameMode.YEAR_GUESS, source_uris=["x"], player_id="p"))
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    assert "Erscheinungsjahr" in (engine.game.error or "")
    engine = QuizEngine(FakeBackend(tracks=[]), lambda: None, rng=random.Random(1))
    await engine.create(GameConfig(mode=GameMode.YEAR_GUESS, source_uris=["x"], player_id="p"))
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    assert "keine Songs" in (engine.game.error or "")


async def test_who_sings_names_a_failing_ai() -> None:
    """When the AI fails, the game says so instead of blaming the songs."""

    class Broken(FakeBackend):
        async def ai_query(self, prompt: str) -> str:
            raise RuntimeError("Kein KI-Anbieter erreichbar")

    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"A{i}") for i in range(4)]
    engine = QuizEngine(Broken(tracks=songs), lambda: None, rng=random.Random(1))
    await engine.create(GameConfig(mode=GameMode.WHO_SINGS, source_uris=["x"], player_id="p"))
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    assert "Kein KI-Anbieter erreichbar" in (engine.game.error or "")


async def test_next_round_starts_when_everyone_is_ready() -> None:
    """After the reveal, the next round starts once every player tapped ready."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist="A", year=1980 + i) for i in range(4)]
    engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(1))
    await engine.create(
        GameConfig(
            mode=GameMode.YEAR_GUESS,
            source_uris=["x"],
            player_id="p",
            round_count=2,
            auto_advance_seconds=0,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    anna, ben = engine.join("Anna"), engine.join("Ben")
    await engine.start()
    await engine.reveal()
    await engine.ready(anna)
    assert engine.game.current == 0
    assert engine.player_state(anna)["you"]["ready"] is True
    assert [p["ready"] for p in engine.public_state()["players"]] == [True, False]
    await engine.ready(ben)
    assert engine.game.current == 1


async def test_title_and_artist_rounds_take_typed_answers() -> None:
    """Title and artist rounds score typed answers with small typos."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song Nummer {i}", artist=f"Band {i}") for i in range(3)]
    for mode, right in ((GameMode.TITLE, "song numer {}"), (GameMode.ARTIST, "band {}")):
        engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(2))
        await engine.create(
            GameConfig(
                mode=mode,
                source_uris=["x"],
                player_id="p",
                round_count=1,
                auto_advance_seconds=0,
                answer_style=AnswerStyle.TYPE,
                hint_speed=HintSpeed.SLOW,
            )
        )
        while engine.game.preparing:
            await asyncio.sleep(0.01)
        anna, ben = engine.join("Anna"), engine.join("Ben")
        await engine.start()
        track = engine.game.rounds[0].track
        await engine.answer(anna, right.format(track.uri[1:]))
        await engine.answer(ben, "keine Ahnung")
        await engine.reveal()
        state = engine.public_state()
        assert state["quiz_type"] == mode.value
        assert state["current_round"]["text_answer"] in (track.title, track.artist)
        points = {p["name"]: p["points"] for p in state["players"]}
        assert points["Anna"] > 0 and points["Ben"] == 0


async def test_mixed_game_changes_the_mode_each_round() -> None:
    """A mixed game uses several modes and falls back when a song lacks a year or lyrics."""
    songs = [
        TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}", year=1980 + i)
        for i in range(12)
    ]
    engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(3))
    await engine.create(
        GameConfig(
            mode=GameMode.MIXED,
            source_uris=["x"],
            player_id="p",
            round_count=6,
            auto_advance_seconds=0,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    modes = [r.mode for r in engine.game.rounds]
    assert len(modes) == 6
    assert GameMode.LYRICS not in modes  # the fake songs have no lyrics
    assert {GameMode.TITLE, GameMode.ARTIST, GameMode.YEAR_GUESS} <= set(modes)
    engine.join("Anna")
    await engine.start()
    state = engine.public_state()
    assert state["mode_label"] == "Gemischt"
    assert state["quiz_type"] == modes[0].value


async def test_mixed_game_never_repeats_a_mode_back_to_back() -> None:
    """Songs without year or lyrics still never give two rounds of one mode in a row."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}") for i in range(30)]
    for seed in range(8):
        engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(seed))
        await engine.create(
            GameConfig(
                mode=GameMode.MIXED,
                source_uris=["x"],
                player_id="p",
                round_count=10,
                auto_advance_seconds=0,
            )
        )
        while engine.game.preparing:
            await asyncio.sleep(0.01)
        modes = [r.mode for r in engine.game.rounds]
        assert len(modes) == 10
        assert all(a != b for a, b in zip(modes, modes[1:])), modes


async def test_ready_players_wait_for_a_round_still_being_prepared() -> None:
    """When all are ready before the next round is prepared, it starts once it is."""
    gate = asyncio.Event()

    class Slow(FakeBackend):
        async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
            if track.uri != "s0":
                await gate.wait()
            return 0.0

    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist="A") for i in range(2)]
    engine = QuizEngine(Slow(tracks=songs), lambda: None, rng=random.Random(0))
    engine._rng.shuffle = lambda items: None  # keep s0 first
    await engine.create(
        GameConfig(
            mode=GameMode.TITLE,
            source_uris=["x"],
            player_id="p",
            round_count=2,
            auto_advance_seconds=0,
        )
    )
    for _ in range(50):
        if engine.game.rounds:
            break
        await asyncio.sleep(0.01)
    anna = engine.join("Anna")
    await engine.start()
    await engine.reveal()
    await engine.ready(anna)
    assert engine.game.current == 0 and engine.public_state()["waiting_next"] is True
    gate.set()
    for _ in range(50):
        if engine.game.current == 1:
            break
        await asyncio.sleep(0.01)
    assert engine.game.current == 1
    assert engine.game.error is None


async def test_final_state_has_each_players_record() -> None:
    """At the end every player has right answers, rounds and the fastest right answer."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist="A", year=1990) for i in range(2)]
    engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(0))
    await engine.create(
        GameConfig(
            mode=GameMode.YEAR_GUESS,
            source_uris=["x"],
            player_id="p",
            round_count=2,
            auto_advance_seconds=0,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    anna, ben = engine.join("Anna"), engine.join("Ben")
    await engine.start()
    for _ in range(2):
        await engine._open_question() if engine.game.phase == Phase.LISTENING else None
        await engine.answer(anna, 1990)
        await engine.answer(ben, 1900)
        await engine.next()
    state = engine.public_state()
    assert state["phase"] == "finished"
    anna_state, ben_state = state["players"]
    assert (anna_state["right"], anna_state["rounds"]) == (2, 2) and "fastest" in anna_state
    assert ben_state["right"] == 0 and "fastest" not in ben_state


async def test_title_and_artist_offer_the_chosen_number_of_options() -> None:
    """The host chooses how many options show; the right one scores."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}") for i in range(10)]
    for difficulty, count in (
        (Difficulty.EASY, 4),
        (Difficulty("medium"), 6),
        (Difficulty.HARD, 2),
    ):
        engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, rng=random.Random(5))
        await engine.create(
            GameConfig(
                mode=GameMode.ARTIST,
                source_uris=["x"],
                player_id="p",
                round_count=1,
                auto_advance_seconds=0,
                difficulty=difficulty,
                option_count=count,
            )
        )
        while engine.game.preparing:
            await asyncio.sleep(0.01)
        anna = engine.join("Anna")
        await engine.start()
        game_round = engine.game.rounds[0]
        options = engine.public_state()["current_round"]["options"]
        assert len(options) == count and game_round.track.artist in options
        await engine.answer(anna, game_round.question.correct_index)
        assert engine.public_state()["players"][0]["points"] > 0


async def test_hard_title_options_come_from_similar_songs() -> None:
    """On hard the wrong titles are similar songs first; on easy no lookup is made."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}") for i in range(10)]
    similar = [TrackInfo(uri=f"x{i}", title=f"Ähnlich {i}", artist="Andere") for i in range(3)]
    for difficulty in (Difficulty.HARD, Difficulty.EASY):
        backend = FakeBackend(tracks=songs)
        backend.related = similar
        engine = QuizEngine(backend, lambda: None, rng=random.Random(1))
        await engine.create(
            GameConfig(
                mode=GameMode.TITLE,
                source_uris=["x"],
                player_id="p",
                round_count=1,
                auto_advance_seconds=0,
                difficulty=difficulty,
                option_count=4,
            )
        )
        while engine.game.preparing:
            await asyncio.sleep(0.01)
        options = set(engine.game.rounds[0].question.options)
        if difficulty == Difficulty.HARD:
            assert backend.related_asked == [True]
            assert {t.title for t in similar} <= options
        else:
            assert backend.related_asked == []
            assert not {t.title for t in similar} & options


async def test_typed_titles_uncover_letters_and_allow_retries() -> None:
    """A typed round shows a mask, takes several tries and ends when all found it."""
    now = [1000.0]
    songs = [
        TrackInfo(uri=f"s{i}", title=f"Wonderful Day {i}", artist=f"Band {i}") for i in range(3)
    ]
    engine = QuizEngine(
        FakeBackend(tracks=songs), lambda: None, clock=lambda: now[0], rng=random.Random(4)
    )
    await engine.create(
        GameConfig(
            mode=GameMode.TITLE,
            source_uris=["x"],
            player_id="p",
            round_count=1,
            answer_seconds=30,
            auto_advance_seconds=0,
            answer_style=AnswerStyle.TYPE,
            typo_tolerance=TypoTolerance.STRICT,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    anna, ben = engine.join("Anna"), engine.join("Ben")
    await engine.start()
    game_round = engine.game.rounds[0]
    title = game_round.track.title
    mask = engine.public_state()["current_round"]["mask"]
    assert len(mask) == len(title) and all(c is None for c, t in zip(mask, title) if t.isalnum())
    now[0] += 20
    shown = engine.public_state()["current_round"]["mask"]
    assert 0 < sum(1 for c in shown if c) < sum(1 for t in title if t.isalnum())
    await engine.answer(anna, "Wonderfull Dey " + title[-1])
    you = engine.player_state(anna)["you"]
    assert you["attempts"][0]["close"] is True and not you["solved"]
    await engine.answer(anna, title.lower())
    assert engine.player_state(anna)["you"]["solved"]
    await engine.answer(ben, "Yesterday")
    assert engine.public_state()["phase"] == "answering"
    await engine.reveal()
    state = engine.public_state()
    points = {p["name"]: p["points"] for p in state["players"]}
    assert points["Anna"] > 0 and points["Ben"] == 0
    assert "".join(state["current_round"]["mask"]) == title
    assert {g["text"] for g in state["current_round"]["guesses"]} == {title.lower(), "Yesterday"}


async def test_right_answers_score_by_their_order() -> None:
    """The first right answer gets 1000, then 750, 500 and 250 with four right answers."""
    clock = Clock()
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}") for i in range(8)]
    engine = QuizEngine(FakeBackend(tracks=songs), lambda: None, clock=clock, rng=random.Random(2))
    await engine.create(
        GameConfig(
            mode=GameMode.TITLE,
            source_uris=["x"],
            player_id="p",
            round_count=1,
            auto_advance_seconds=0,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    tokens = [engine.join(name) for name in ("Anna", "Ben", "Cleo", "Dora", "Emil")]
    await engine.start()
    question = engine.game.rounds[0].question
    wrong = (question.correct_index + 1) % len(question.options)
    for index, token in enumerate(tokens):
        clock.now += 1
        await engine.answer(token, wrong if index == 2 else question.correct_index)
    points = [engine.game.rounds[0].points[t] for t in tokens]
    assert points == [1000, 750, 0, 500, 250]


async def test_songs_that_do_not_play_are_left_out() -> None:
    """Songs without a stream are skipped when preparing; a clip failing at the start too."""
    songs = [TrackInfo(uri=f"s{i}", title=f"Song {i}", artist=f"Band {i}") for i in range(10)]
    backend = FakeBackend(tracks=songs)
    backend.unplayable = {"s0", "s1"}
    engine = QuizEngine(backend, lambda: None, rng=random.Random(1))
    await engine.create(
        GameConfig(
            mode=GameMode.INTRO,
            source_uris=["x"],
            player_id="p",
            round_count=3,
            auto_advance_seconds=0,
        )
    )
    while engine.game.preparing:
        await asyncio.sleep(0.01)
    uris = [r.track.uri for r in engine.game.rounds]
    assert len(uris) == 3 and not {"s0", "s1"} & set(uris)
    backend.clip_fails_for = {uris[0]}
    engine.join("Anna")
    await engine.start()
    game = engine.game
    assert game.phase == Phase.ANSWERING
    assert game.rounds[game.current].track.uri == uris[1]
    assert len(game.rounds) == 2
    await engine.end()
