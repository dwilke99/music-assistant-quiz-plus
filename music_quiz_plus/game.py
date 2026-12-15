"""
The game engine of Musikquiz Plus: its own quiz next to the built-in Music Quiz.

Two modes:

- **Jahr raten** (``year_guess``): a song plays from a recognisable part, every player picks
  its release year on the phone, the points go by how far off the guess is.
- **Hintergrundfragen** (``facts``): a song plays for a while, then an AI written question
  about the song or its artist shows up with four options.

The engine talks to Music Assistant only through a ``Backend``, so it can be tested with a fake
one. ``on_change`` is called after every change of the state, e.g. to push it to the screens.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import random
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final, Protocol

from .ai_questions import BackgroundQuestion, SongFacts, build_prompt, parse_question
from .scoring import question_points, year_points
from .snippet import SnippetMode

LOGGER = logging.getLogger(__name__)

MAX_PLAYERS: Final = 30
MAX_NAME_LENGTH: Final = 20
MIN_YEAR: Final = 1900
AI_ATTEMPTS_PER_SONG: Final = 2
# how many songs more than rounds are tried, for songs the AI has no sure question for
SPARE_SONG_FACTOR: Final = 3


class GameMode(StrEnum):
    """What the players answer."""

    YEAR_GUESS = "year_guess"
    FACTS = "facts"


class Phase(StrEnum):
    """Where the game is."""

    LOBBY = "lobby"
    LISTENING = "listening"  # facts: the song plays, the question is not shown yet
    ANSWERING = "answering"
    REVEAL = "reveal"
    FINISHED = "finished"


class GameError(Exception):
    """A request the game can not take, with a message for the player or host."""


@dataclass(frozen=True)
class TrackInfo:
    """A song as the game needs it."""

    uri: str
    title: str
    artist: str
    album: str | None = None
    year: int | None = None
    image_url: str | None = None
    duration: float | None = None

    @property
    def label(self) -> str:
        """Return 'Title – Artist'."""
        return f"{self.title} – {self.artist}" if self.artist else self.title


@dataclass
class GameConfig:
    """The settings of one game, as the host chose them."""

    mode: GameMode
    source_uris: list[str]
    player_id: str
    name: str = "Musikquiz Plus"
    round_count: int = 10
    answer_seconds: int = 30
    listen_seconds: int = 20
    snippet_mode: SnippetMode = SnippetMode.SMART
    auto_advance_seconds: int = 15
    language: str = "Deutsch"

    def validate(self) -> None:
        """Raise GameError for settings out of range."""
        if not self.source_uris:
            raise GameError("Bitte mindestens eine Quelle (z. B. eine Playlist) wählen.")
        if not self.player_id:
            raise GameError("Bitte einen Player für die Musik wählen.")
        if not 1 <= self.round_count <= 50:
            raise GameError("Es gehen 1 bis 50 Runden.")
        if not 5 <= self.answer_seconds <= 120:
            raise GameError("Die Antwortzeit muss zwischen 5 und 120 Sekunden liegen.")
        if not 5 <= self.listen_seconds <= 90:
            raise GameError("Die Hörzeit muss zwischen 5 und 90 Sekunden liegen.")
        if not 0 <= self.auto_advance_seconds <= 120:
            raise GameError("Das automatische Weiter muss zwischen 0 und 120 Sekunden liegen.")


@dataclass
class Round:
    """One song of the game."""

    track: TrackInfo
    start_position: float = 0.0
    question: BackgroundQuestion | None = None
    started_at: float | None = None
    listen_until: float | None = None
    deadline: float | None = None
    # player token -> (answer, answered at)
    answers: dict[str, tuple[int, float]] = field(default_factory=dict)
    points: dict[str, int] = field(default_factory=dict)


@dataclass
class Player:
    """A player who joined with a phone."""

    token: str
    name: str
    joined_at: float
    score: int = 0


class Backend(Protocol):
    """What the engine needs from Music Assistant."""

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        """Return the songs of the sources."""

    async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
        """Return where a round starts playing the song."""

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        """Play the song on the player from the position."""

    async def stop(self, player_id: str) -> None:
        """Stop the player."""

    async def ai_query(self, prompt: str) -> str:
        """Return the answer of the AI engine."""


@dataclass
class Game:
    """The state of a running game."""

    config: GameConfig
    phase: Phase = Phase.LOBBY
    players: dict[str, Player] = field(default_factory=dict)
    rounds: list[Round] = field(default_factory=list)
    current: int | None = None
    preparing: bool = True
    error: str | None = None
    auto_advance_at: float | None = None


class QuizEngine:
    """Runs one game at a time."""

    def __init__(
        self,
        backend: Backend,
        on_change: Callable[[], None],
        *,
        clock: Callable[[], float] = time.time,
        rng: random.Random | None = None,
    ) -> None:
        """
        Initialize the engine.

        :param backend: The connection to Music Assistant.
        :param on_change: Called after every change of the state.
        :param clock: Returns the time in epoch seconds.
        :param rng: Random source for picking songs and ordering options.
        """
        self._backend = backend
        self._on_change = on_change
        self._clock = clock
        self._rng = rng or random.Random()
        self.game: Game | None = None
        self._prepare_task: asyncio.Task[None] | None = None
        self._timer: asyncio.Task[None] | None = None
        self._lock = asyncio.Lock()
        # questions already written for a song in this server run
        self._question_cache: dict[str, BackgroundQuestion] = {}

    # ---- host ----

    async def create(self, config: GameConfig) -> None:
        """Start a new game in the lobby and prepare its rounds in the background."""
        config.validate()
        await self.end()
        self.game = Game(config=config)
        self._prepare_task = asyncio.create_task(self._prepare_rounds(self.game))
        self._changed()

    async def start(self) -> None:
        """Start the first round."""
        game = self._require_game()
        if game.phase != Phase.LOBBY:
            raise GameError("Das Spiel läuft schon.")
        if not game.rounds:
            raise GameError("Die erste Runde wird noch vorbereitet.")
        await self._start_round(0)

    async def reveal(self) -> None:
        """End the answering of the current round now."""
        game = self._require_game()
        if game.phase not in (Phase.LISTENING, Phase.ANSWERING):
            raise GameError("Gerade läuft keine Runde.")
        await self._reveal()

    async def next(self) -> None:
        """Go to the next round, or to the end after the last one."""
        game = self._require_game()
        if game.phase != Phase.REVEAL or game.current is None:
            raise GameError("Erst die Runde auflösen.")
        await self._advance()

    async def end(self) -> None:
        """End the game and stop the music."""
        self._cancel_timer()
        if self._prepare_task is not None:
            self._prepare_task.cancel()
            self._prepare_task = None
        game, self.game = self.game, None
        if game is not None:
            with contextlib.suppress(Exception):
                await self._backend.stop(game.config.player_id)
            self._changed()

    # ---- players ----

    def join(self, name: str, token: str | None = None) -> str:
        """
        Add a player, or welcome back one with a token; return the player's token.

        :param name: The name the player chose.
        :param token: The token of a player that joined before, e.g. after a reload.
        """
        game = self._require_game()
        if token and token in game.players:
            return token
        name = " ".join(name.split())[:MAX_NAME_LENGTH]
        if not name:
            raise GameError("Bitte einen Namen eingeben.")
        if any(p.name.casefold() == name.casefold() for p in game.players.values()):
            raise GameError("Der Name ist schon vergeben.")
        if len(game.players) >= MAX_PLAYERS:
            raise GameError("Das Spiel ist voll.")
        token = secrets.token_urlsafe(16)
        game.players[token] = Player(token=token, name=name, joined_at=self._clock())
        self._changed()
        return token

    async def answer(self, token: str, value: int) -> None:
        """
        Take the answer of a player: a year, or the index of an option.

        :param token: The player's token.
        :param value: The guessed year, or the index of the chosen option.
        """
        game = self._require_game()
        if token not in game.players:
            raise GameError("Unbekannter Spieler, bitte neu beitreten.")
        if game.phase != Phase.ANSWERING or game.current is None:
            raise GameError("Gerade kann nicht geantwortet werden.")
        game_round = game.rounds[game.current]
        if token in game_round.answers:
            raise GameError("Du hast schon geantwortet.")
        if game.config.mode == GameMode.YEAR_GUESS:
            if not MIN_YEAR <= value <= time.gmtime().tm_year:
                raise GameError("Bitte ein gültiges Jahr wählen.")
        elif game_round.question is None or not 0 <= value < len(game_round.question.options):
            raise GameError("Bitte eine der Antworten wählen.")
        game_round.answers[token] = (value, self._clock())
        self._changed()
        if len(game_round.answers) >= len(game.players):
            await self._reveal()

    # ---- states ----

    def public_state(self, join_url: str | None = None) -> dict[str, Any] | None:
        """Return what every screen may see, None without a game."""
        game = self.game
        if game is None:
            return None
        game_round = game.rounds[game.current] if game.current is not None else None
        revealed = game.phase in (Phase.REVEAL, Phase.FINISHED)
        players = []
        for player in sorted(game.players.values(), key=lambda p: p.joined_at):
            entry: dict[str, Any] = {
                "name": player.name,
                "score": player.score,
                "answered": bool(game_round and player.token in game_round.answers),
            }
            if revealed and game_round is not None and game.phase == Phase.REVEAL:
                entry["points"] = game_round.points.get(player.token, 0)
                entry["correct"] = entry["points"] > 0
            players.append(entry)
        state: dict[str, Any] = {
            "source": "plus",
            "phase": game.phase.value,
            "name": game.config.name,
            "quiz_type": game.config.mode.value,
            "round_count": self._round_target(game),
            "prepared": len(game.rounds),
            "preparing": game.preparing,
            "error": game.error,
            "players": players,
            "current_round": self._public_round(game, game_round, revealed),
        }
        if join_url:
            state["join_url"] = join_url
        return state

    def player_state(self, token: str, join_url: str | None = None) -> dict[str, Any]:
        """Return what one player's phone shows."""
        state = self.public_state(join_url) or {"phase": "idle"}
        game = self.game
        if game is None or token not in game.players:
            state["you"] = None
            return state
        player = game.players[token]
        game_round = game.rounds[game.current] if game.current is not None else None
        you: dict[str, Any] = {"name": player.name, "score": player.score}
        if game_round is not None and token in game_round.answers:
            you["answer"] = game_round.answers[token][0]
        if game_round is not None and game.phase == Phase.REVEAL:
            you["points"] = game_round.points.get(token, 0)
        state["you"] = you
        return state

    def host_state(self, join_url: str | None = None) -> dict[str, Any] | None:
        """Return the state for the host, with the upcoming song and the settings."""
        state = self.public_state(join_url)
        game = self.game
        if state is None or game is None:
            return None
        state["config"] = {
            "mode": game.config.mode.value,
            "round_count": game.config.round_count,
            "answer_seconds": game.config.answer_seconds,
            "listen_seconds": game.config.listen_seconds,
            "snippet_mode": game.config.snippet_mode.value,
            "auto_advance_seconds": game.config.auto_advance_seconds,
            "player_id": game.config.player_id,
        }
        state["auto_advance_at"] = game.auto_advance_at
        return state

    # ---- internals ----

    def _public_round(
        self, game: Game, game_round: Round | None, revealed: bool
    ) -> dict[str, Any] | None:
        """Return the round as every screen may see it."""
        if game_round is None or game.current is None:
            return None
        state: dict[str, Any] = {
            "round_index": game.current,
            "started_at": game_round.listen_until or game_round.started_at,
            "listen_started_at": game_round.started_at,
            "listen_until": game_round.listen_until,
            "deadline": game_round.deadline,
            "auto_advance_at": game.auto_advance_at,
        }
        question = game_round.question
        if question is not None and game.phase != Phase.LISTENING:
            state["question"] = question.question
            state["options"] = list(question.options)
        if not revealed:
            return state
        track = game_round.track
        state["answer_label"] = track.label
        state["image_url"] = track.image_url
        state["year"] = track.year
        names = {p.token: p.name for p in game.players.values()}
        if game.config.mode == GameMode.YEAR_GUESS:
            state["guesses"] = sorted(
                (
                    {
                        "name": names.get(token, "?"),
                        "year": value,
                        "points": game_round.points.get(token, 0),
                    }
                    for token, (value, _at) in game_round.answers.items()
                ),
                key=lambda guess: guess["year"],
            )
        if question is not None:
            state["correct_option"] = question.options[question.correct_index]
            state["explanation"] = question.explanation
        state["result"] = {
            "correct": sum(1 for points in game_round.points.values() if points > 0),
            "total": len(game.players),
        }
        return state

    def _round_target(self, game: Game) -> int:
        """Return how many rounds the game has: as asked, or fewer when songs ran out."""
        if game.preparing:
            return game.config.round_count
        return len(game.rounds)

    async def _prepare_rounds(self, game: Game) -> None:
        """Pick the songs, write the questions and choose the starts, one round at a time."""
        config = game.config
        try:
            tracks = await self._backend.load_tracks(config.source_uris)
            if config.mode == GameMode.YEAR_GUESS:
                tracks = [t for t in tracks if t.year]
            if not tracks:
                raise GameError(
                    "In den Quellen sind keine passenden Songs"
                    + (" mit Erscheinungsjahr." if config.mode == GameMode.YEAR_GUESS else ".")
                )
            self._rng.shuffle(tracks)
            window = config.answer_seconds + (
                config.listen_seconds if config.mode == GameMode.FACTS else 0
            )
            candidates = tracks[: config.round_count * SPARE_SONG_FACTOR]
            last_category: str | None = None
            for track in candidates:
                if len(game.rounds) >= config.round_count or self.game is not game:
                    break
                question = None
                if config.mode == GameMode.FACTS:
                    question = await self._write_question(track, config.language, last_category)
                    if question is None:
                        continue
                    last_category = question.category
                start = await self._backend.snippet_start(track, window, config.snippet_mode)
                game.rounds.append(Round(track=track, start_position=start, question=question))
                self._changed()
            if not game.rounds:
                raise GameError(
                    "Die KI hat zu keinem Song eine sichere Frage gefunden. "
                    "Probier bekanntere Songs oder prüfe die KI-Einstellung."
                )
        except GameError as err:
            game.error = str(err)
        except asyncio.CancelledError:
            raise
        except Exception as err:
            LOGGER.exception("Preparing the rounds failed")
            game.error = f"Vorbereitung fehlgeschlagen: {err}"
        finally:
            game.preparing = False
            if self.game is game:
                self._changed()

    async def _write_question(
        self, track: TrackInfo, language: str, avoid: str | None
    ) -> BackgroundQuestion | None:
        """Return a checked question about a song, None when the AI has no sure one."""
        if cached := self._question_cache.get(track.uri):
            return cached
        prompt = build_prompt(
            SongFacts(title=track.title, artist=track.artist, album=track.album, year=track.year),
            language=language,
            avoid=avoid,
        )
        for _attempt in range(AI_ATTEMPTS_PER_SONG):
            try:
                response = await self._backend.ai_query(prompt)
                question = parse_question(response, rng=self._rng)
            except Exception as err:  # any failure of the AI only drops this song
                LOGGER.debug("No question for %s: %s", track.uri, err)
                continue
            self._question_cache[track.uri] = question
            return question
        return None

    async def _start_round(self, index: int) -> None:
        """Play the song of a round and open it."""
        game = self._require_game()
        self._cancel_timer()
        game_round = game.rounds[index]
        game.current = index
        game.auto_advance_at = None
        try:
            await self._backend.play(
                game.config.player_id, game_round.track, game_round.start_position
            )
        except Exception as err:
            LOGGER.warning("Could not play %s: %s", game_round.track.uri, err)
            game.error = f"Abspielen fehlgeschlagen: {err}"
        now = self._clock()
        game_round.started_at = now
        if game.config.mode == GameMode.FACTS:
            game_round.listen_until = now + game.config.listen_seconds
            game_round.deadline = game_round.listen_until + game.config.answer_seconds
            game.phase = Phase.LISTENING
            self._set_timer(game.config.listen_seconds, self._open_question)
        else:
            game_round.deadline = now + game.config.answer_seconds
            game.phase = Phase.ANSWERING
            self._set_timer(game.config.answer_seconds, self._reveal)
        self._changed()

    async def _open_question(self) -> None:
        """Show the question after the listening time."""
        game = self.game
        if game is None or game.phase != Phase.LISTENING:
            return
        game.phase = Phase.ANSWERING
        self._set_timer(game.config.answer_seconds, self._reveal)
        self._changed()

    async def _reveal(self) -> None:
        """Score the round and show the answer."""
        async with self._lock:
            game = self.game
            if game is None or game.current is None:
                return
            if game.phase not in (Phase.LISTENING, Phase.ANSWERING):
                return
            self._cancel_timer()
            game_round = game.rounds[game.current]
            for token, (value, at) in game_round.answers.items():
                if game.config.mode == GameMode.YEAR_GUESS:
                    points = year_points(value, game_round.track.year or 0)
                else:
                    assert game_round.question is not None
                    points = question_points(
                        value == game_round.question.correct_index,
                        at - (game_round.listen_until or game_round.started_at or at),
                        game.config.answer_seconds,
                    )
                game_round.points[token] = points
                if (player := game.players.get(token)) is not None:
                    player.score += points
            game.phase = Phase.REVEAL
            if game.config.auto_advance_seconds:
                game.auto_advance_at = self._clock() + game.config.auto_advance_seconds
                self._set_timer(game.config.auto_advance_seconds, self._advance)
            self._changed()

    async def _advance(self) -> None:
        """Start the next round, or finish after the last."""
        game = self.game
        if game is None or game.current is None or game.phase != Phase.REVEAL:
            return
        following = game.current + 1
        if following < len(game.rounds):
            await self._start_round(following)
            return
        if game.preparing and following < game.config.round_count:
            game.error = "Die nächste Runde wird noch vorbereitet, gleich nochmal „Weiter“."
            self._changed()
            return
        self._cancel_timer()
        game.phase = Phase.FINISHED
        game.auto_advance_at = None
        with contextlib.suppress(Exception):
            await self._backend.stop(game.config.player_id)
        self._changed()

    def _set_timer(self, seconds: float, action: Callable[[], Any]) -> None:
        """Run an action after some seconds, replacing the pending one."""
        self._cancel_timer()

        async def _run() -> None:
            await asyncio.sleep(seconds)
            self._timer = None
            await action()

        self._timer = asyncio.create_task(_run())

    def _cancel_timer(self) -> None:
        """Cancel the pending timed action, unless it is the one running now."""
        timer, self._timer = self._timer, None
        if timer is not None and timer is not asyncio.current_task():
            timer.cancel()

    def _require_game(self) -> Game:
        """Return the running game, or raise."""
        if self.game is None:
            raise GameError("Es läuft kein Spiel.")
        return self.game

    def _changed(self) -> None:
        """Tell the screens about a change."""
        try:
            self._on_change()
        except Exception:
            LOGGER.exception("Pushing the game state failed")
