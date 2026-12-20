"""
The game engine of Musikquiz Plus: its own quiz next to the built-in Music Quiz.

Game modes:

- **Jahr raten** (``year_guess``): a song plays from a recognisable part, every player picks
  its release year on the phone, the points go by how far off the guess is.
- **Hintergrundfragen** (``facts``): a song plays for a while, then an AI written question
  about the song or its artist shows up with four options.
- **Wer singt das?** (``who_sings``): a cover version plays, the players pick the artist of the
  original. The AI finds the covers among the songs of the sources.
- **Intro-Blitz** (``intro_blitz``): first 2, then 5, then 10 seconds of the start of a song.
  Who picks the right song earlier gets more points.
- **Verfremdet** (``effects``): the song plays backwards, faster, as Mickey Mouse or only its
  bass, the players pick the song.
- **Lyrics ergänzen** (``lyrics``): the music stops in the middle of a line, the players type
  the words that come next.

Every mode can be played in teams: the points of the members add up to the team's score.

The engine talks to Music Assistant only through a ``Backend``, so it can be tested with a fake
one. ``on_change`` is called after every change of the state, e.g. to push it to the screens.
"""

from __future__ import annotations

import asyncio
import contextlib
import dataclasses
import itertools
import logging
import random
import secrets
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from enum import StrEnum
from typing import Any, Final, Protocol

from .ai_questions import (
    BackgroundQuestion,
    CoverInfo,
    SongFacts,
    build_cover_prompt,
    build_prompt,
    choice_question,
    parse_cover,
    parse_question,
)
from .effects import DEFAULT_EFFECTS, EFFECTS, Effect, clip_filters
from .guessing import TypoTolerance, artist_variants, check_guess, title_variants
from .hints import HintSpeed, HintTask, hint_artist, hint_title, make_hint
from .lyrics import MAX_POINTS as LYRIC_MAX_POINTS
from .lyrics import LyricTask, lyric_points, parse_lrc, pick_task
from .scoring import MAX_POINTS, order_points, year_points
from .snippet import SnippetMode

LOGGER = logging.getLogger(__name__)

MAX_PLAYERS: Final = 30
MAX_NAME_LENGTH: Final = 20
MAX_TEXT_ANSWER: Final = 120
MIN_YEAR: Final = 1900
AI_ATTEMPTS_PER_SONG: Final = 2
# how many songs more than rounds are tried, for songs that do not fit the mode
SPARE_SONG_FACTOR: Final = 3
# songs without a year to look up per round wanted, before the game makes do with fewer
YEAR_LOOKUP_FACTOR: Final = 3
# seconds a clip fades in and out, so it does not start or stop hard; short at a cut
FADE_IN: Final = 1.5
FADE_OUT: Final = 2.5
SHORT_FADE: Final = 0.3
# how long to wait for songs of the same or similar artists, for wrong answers
RELATED_SECONDS: Final = 8.0
# how long to wait for the check whether a song streams
PLAYABLE_SECONDS: Final = 10.0
# how long a song may take to find its synced lyrics
LYRICS_TIMEOUT: Final = 10
# songs per AI request when looking for cover versions
COVER_BATCH: Final = 25
# Intro-Blitz: seconds of the song per stage, points for a right answer in it, pause after it
INTRO_STAGES: Final = (2, 5, 10)
INTRO_POINTS: Final = (1000, 600, 300)
INTRO_GAP: Final = 4.0
# seconds the clip of a round plays longer than the answering time, for slow players
CLIP_SLACK: Final = 10.0
# how long a clip plays on after the reveal, so the song goes on without a break
REVEAL_TAIL: Final = 60.0
# the least clip left at the reveal to keep playing it rather than the song itself
PLAY_ON_MIN: Final = 15.0
# seconds a player needs to start a clip, added to the listening time of 'Lyrics ergänzen'
START_DELAY: Final = 1.5
TEAMS: Final = (
    ("Rot", "#ef4444"),
    ("Blau", "#3b82f6"),
    ("Grün", "#22c55e"),
    ("Gelb", "#eab308"),
)


class GameMode(StrEnum):
    """What the players answer."""

    YEAR_GUESS = "year_guess"
    FACTS = "facts"
    WHO_SINGS = "who_sings"
    INTRO = "intro_blitz"
    EFFECTS = "effects"
    LYRICS = "lyrics"
    TITLE = "title_guess"
    ARTIST = "artist_guess"
    MIXED = "mixed"


MODE_LABELS: Final = {
    GameMode.YEAR_GUESS: "Jahr raten",
    GameMode.FACTS: "Hintergrundfragen",
    GameMode.WHO_SINGS: "Wer singt das?",
    GameMode.INTRO: "Intro-Blitz",
    GameMode.EFFECTS: "Verfremdet",
    GameMode.LYRICS: "Lyrics ergänzen",
    GameMode.TITLE: "Titel raten",
    GameMode.ARTIST: "Interpret raten",
    GameMode.MIXED: "Gemischt",
}
# modes with four options to pick from
CHOICE_MODES: Final = frozenset(
    {GameMode.FACTS, GameMode.WHO_SINGS, GameMode.INTRO, GameMode.EFFECTS}
)
# modes that need the AI engine
AI_MODES: Final = frozenset({GameMode.FACTS, GameMode.WHO_SINGS})
# modes whose clip is the song itself from its start position, so it can play on at the reveal
PLAY_ON_MODES: Final = frozenset(
    {GameMode.YEAR_GUESS, GameMode.FACTS, GameMode.WHO_SINGS, GameMode.TITLE, GameMode.ARTIST}
)
# modes where the players type the answer
TEXT_MODES: Final = frozenset({GameMode.LYRICS, GameMode.TITLE, GameMode.ARTIST})
# the modes a mixed game picks from, round by round; the AI modes stay out, as they are slow
MIXED_MODES: Final = (
    GameMode.TITLE,
    GameMode.ARTIST,
    GameMode.YEAR_GUESS,
    GameMode.INTRO,
    GameMode.EFFECTS,
    GameMode.LYRICS,
)


class Difficulty(StrEnum):
    """How close the wrong answers come to the right one."""

    EASY = "easy"  # other songs of the sources
    NORMAL = "normal"  # songs of the same artist first
    HARD = "hard"  # similar songs and artists first

    @classmethod
    def _missing_(cls, value: object) -> Difficulty | None:
        """Take the name of version 0.5.0 for normal."""
        return cls.NORMAL if value == "medium" else None


class AnswerStyle(StrEnum):
    """How titles and artists are answered."""

    CHOICE = "choice"  # pick one of the options
    TYPE = "type"  # type it while letters are uncovered


MIN_OPTIONS: Final = 2
MAX_OPTIONS: Final = 8
# most attempts a player has to type a title or artist in one round
MAX_ATTEMPTS: Final = 10


class Phase(StrEnum):
    """Where the game is."""

    LOBBY = "lobby"
    LISTENING = "listening"  # the song plays, the question is not shown yet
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


@dataclass(frozen=True)
class Clip:
    """A part of a song as the players hear it."""

    start: float
    duration: float | None
    filters: tuple[str, ...] = ()
    # seconds the clip fades in at its start and out at its end
    fade_in: float = 0.0
    fade_out: float = 0.0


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
    teams: int = 0
    effects: tuple[str, ...] = DEFAULT_EFFECTS
    difficulty: Difficulty = Difficulty.NORMAL
    answer_style: AnswerStyle = AnswerStyle.CHOICE
    option_count: int = 4
    hint_speed: HintSpeed = HintSpeed.NORMAL
    typo_tolerance: TypoTolerance = TypoTolerance.NORMAL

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
        if not MIN_OPTIONS <= self.option_count <= MAX_OPTIONS:
            raise GameError(f"Es gehen {MIN_OPTIONS} bis {MAX_OPTIONS} Antwortmöglichkeiten.")
        if self.teams not in (0, 2, 3, 4):
            raise GameError("Es gehen 2, 3 oder 4 Teams.")
        if self.mode in (GameMode.EFFECTS, GameMode.MIXED):
            self.effects = tuple(key for key in self.effects if key in EFFECTS)
            if not self.effects:
                raise GameError("Bitte mindestens einen Effekt wählen.")


@dataclass
class Answer:
    """A player's answer in a round."""

    value: int | str
    at: float
    stage: int = 0


@dataclass
class Round:
    """One song of the game."""

    track: TrackInfo
    mode: GameMode = GameMode.YEAR_GUESS
    start_position: float = 0.0
    question: BackgroundQuestion | None = None
    effect: Effect | None = None
    lyric: LyricTask | None = None
    stage: int = 0
    stage_until: float | None = None
    started_at: float | None = None
    listen_until: float | None = None
    deadline: float | None = None
    answers: dict[str, Answer] = field(default_factory=dict)
    points: dict[str, int] = field(default_factory=dict)
    ready: set[str] = field(default_factory=set)
    # until when the clip of the round plays, None when the song itself plays
    clip_until: float | None = None
    # the typed title or artist with its letters uncovered over the round
    hint: HintTask | None = None
    # wrong typed guesses per player, with whether they came close
    attempts: dict[str, list[tuple[str, bool]]] = field(default_factory=dict)


@dataclass
class Player:
    """A player who joined with a phone."""

    token: str
    name: str
    joined_at: float
    score: int = 0
    team: int | None = None


class Backend(Protocol):
    """What the engine needs from Music Assistant."""

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        """Return the songs of the sources."""

    async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
        """Return where a round starts playing the song."""

    async def play_clip(self, player_id: str, track: TrackInfo, clip: Clip) -> None:
        """Play a part of the song, without its title showing on the player."""

    async def prepare_clip(self, track: TrackInfo, clip: Clip) -> None:
        """Make a clip ready ahead of its round, so it starts without delay."""

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        """Play the song itself on the player from the position."""

    async def stop(self, player_id: str) -> None:
        """Stop the player."""

    async def ai_query(self, prompt: str) -> str:
        """Return the answer of the AI engine."""

    async def get_lyrics(self, track: TrackInfo) -> str | None:
        """Return the synced lyrics (LRC) of the song, None without."""

    async def find_year(self, track: TrackInfo) -> int | None:
        """Look up the release year of a song that came without one, None when unknown."""

    async def playable(self, track: TrackInfo) -> bool:
        """Return whether the music service gives a stream of the song right now."""

    async def related_tracks(self, track: TrackInfo, similar: bool) -> list[TrackInfo]:
        """Return songs of the same artist, or similar songs and artists when similar is true."""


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
    # the next round was asked for while it was still being prepared
    advance_waiting: bool = False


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
        self._hint_task: asyncio.Task[None] | None = None
        self._background: set[asyncio.Task[None]] = set()
        self._lock = asyncio.Lock()
        # what the AI said about a song in this server run
        self._question_cache: dict[str, BackgroundQuestion] = {}
        self._cover_cache: dict[str, CoverInfo | None] = {}
        # the last error of the AI while preparing, shown when no round came of it
        self._ai_error: str | None = None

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

    async def proceed(self) -> None:
        """Do the next step, whatever it is: for a single button, such as on a speaker."""
        game = self._require_game()
        if game.phase == Phase.LOBBY:
            await self.start()
        elif game.phase in (Phase.LISTENING, Phase.ANSWERING):
            await self.reveal()
        elif game.phase == Phase.REVEAL:
            await self.next()

    async def end(self) -> None:
        """End the game and stop the music."""
        self._cancel_timer()
        self._stop_hints()
        if self._prepare_task is not None:
            self._prepare_task.cancel()
            self._prepare_task = None
        game, self.game = self.game, None
        if game is not None:
            with contextlib.suppress(Exception):
                await self._backend.stop(game.config.player_id)
            self._changed()

    # ---- players ----

    async def ready(self, token: str) -> None:
        """
        Mark a player ready for the next round; when all are, go on.

        :param token: The player's token.
        """
        game = self._require_game()
        if token not in game.players:
            raise GameError("Du bist nicht im Spiel.")
        if game.phase != Phase.REVEAL or game.current is None:
            return
        game_round = game.rounds[game.current]
        game_round.ready.add(token)
        if game_round.ready >= set(game.players):
            await self._advance()
            return
        self._changed()

    def join(self, name: str, token: str | None = None, team: int | None = None) -> str:
        """
        Add a player, or welcome back one with a token; return the player's token.

        :param name: The name the player chose.
        :param token: The token of a player that joined before, e.g. after a reload.
        :param team: The team the player chose, None to join the smallest one.
        """
        game = self._require_game()
        if token and token in game.players:
            player = game.players[token]
            if team is not None and game.config.teams and 0 <= team < game.config.teams:
                if game.phase == Phase.LOBBY and player.team != team:
                    player.team = team
                    self._changed()
            return token
        name = " ".join(name.split())[:MAX_NAME_LENGTH]
        if not name:
            raise GameError("Bitte einen Namen eingeben.")
        if any(p.name.casefold() == name.casefold() for p in game.players.values()):
            raise GameError("Der Name ist schon vergeben.")
        if len(game.players) >= MAX_PLAYERS:
            raise GameError("Das Spiel ist voll.")
        token = secrets.token_urlsafe(16)
        game.players[token] = Player(
            token=token, name=name, joined_at=self._clock(), team=self._team_for(game, team)
        )
        self._changed()
        return token

    async def answer(self, token: str, value: Any) -> None:
        """
        Take the answer of a player: a year, the index of an option, or the typed words.

        :param token: The player's token.
        :param value: The guessed year, the index of the chosen option, or the words.
        """
        game = self._require_game()
        if token not in game.players:
            raise GameError("Unbekannter Spieler, bitte neu beitreten.")
        if game.phase != Phase.ANSWERING or game.current is None:
            raise GameError("Gerade kann nicht geantwortet werden.")
        game_round = game.rounds[game.current]
        if token in game_round.answers:
            raise GameError("Du hast schon geantwortet.")
        mode = game_round.mode
        if game_round.hint is not None:
            await self._guess(game, game_round, token, value)
            return
        checked: int | str
        if mode in TEXT_MODES and game_round.question is None:
            checked = " ".join(str(value or "").split())[:MAX_TEXT_ANSWER]
            if not checked:
                raise GameError("Bitte eine Antwort eintippen.")
        else:
            try:
                checked = int(value)
            except (TypeError, ValueError) as err:
                raise GameError("Ungültige Antwort.") from err
            if mode == GameMode.YEAR_GUESS:
                if not MIN_YEAR <= checked <= time.gmtime().tm_year:
                    raise GameError("Bitte ein gültiges Jahr wählen.")
            elif game_round.question is None or not 0 <= checked < len(game_round.question.options):
                raise GameError("Bitte eine der Antworten wählen.")
        game_round.answers[token] = Answer(checked, self._clock(), game_round.stage)
        self._changed()
        if len(game_round.answers) >= len(game.players):
            await self._reveal()

    async def _guess(self, game: Game, game_round: Round, token: str, value: Any) -> None:
        """Check a typed title or artist: right ends the round for the player, wrong may retry."""
        assert game_round.hint is not None
        text = " ".join(str(value or "").split())[:MAX_TEXT_ANSWER]
        if not text:
            raise GameError("Bitte eine Antwort eintippen.")
        attempts = game_round.attempts.setdefault(token, [])
        if len(attempts) >= MAX_ATTEMPTS:
            raise GameError("Keine Versuche mehr in dieser Runde.")
        elapsed = self._clock() - (game_round.started_at or self._clock())
        track = game_round.track
        accepted = (
            [game_round.hint.answer, *title_variants(track.title)]
            if game_round.mode == GameMode.TITLE
            else [game_round.hint.answer, *artist_variants(track.artist)]
        )
        right, close = check_guess(
            text,
            accepted,
            game.config.typo_tolerance,
            # typing only the shown letters must never be enough
            max_typos=game_round.hint.hidden(elapsed) - 1,
        )
        if right:
            game_round.answers[token] = Answer(text, self._clock(), game_round.stage)
        else:
            attempts.append((text, close))
        self._changed()
        if len(game_round.answers) >= len(game.players):
            await self._reveal()

    def _start_hints(self, game: Game, game_round: Round) -> None:
        """Tell the screens each time a letter shows."""
        self._stop_hints()
        hint = game_round.hint
        started = game_round.started_at
        if hint is None or started is None or not hint.times:
            return

        async def _run() -> None:
            for at in hint.times:
                await asyncio.sleep(max(started + at - self._clock(), 0))
                if self.game is not game or game.phase != Phase.ANSWERING:
                    return
                self._changed()

        self._hint_task = asyncio.create_task(_run())

    def _stop_hints(self) -> None:
        """Stop telling the screens about letters."""
        task, self._hint_task = self._hint_task, None
        if task is not None and task is not asyncio.current_task():
            task.cancel()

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
            if player.team is not None:
                entry["team"] = player.team
            if revealed and game_round is not None and game.phase == Phase.REVEAL:
                entry["points"] = game_round.points.get(player.token, 0)
                entry["correct"] = entry["points"] > 0
                entry["ready"] = player.token in game_round.ready
            if game.phase == Phase.FINISHED:
                entry.update(self._player_stats(game, player.token))
            players.append(entry)
        state: dict[str, Any] = {
            "source": "plus",
            "phase": game.phase.value,
            "name": game.config.name,
            "quiz_type": self._shown_mode(game, game_round).value,
            "mode_label": MODE_LABELS[game.config.mode],
            "round_mode_label": MODE_LABELS[self._shown_mode(game, game_round)],
            "round_count": self._round_target(game),
            "prepared": len(game.rounds),
            "preparing": game.preparing,
            "waiting_next": game.advance_waiting,
            "error": game.error,
            "players": players,
            "teams": self._team_state(game),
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
        you: dict[str, Any] = {"name": player.name, "score": player.score, "team": player.team}
        if game_round is not None and token in game_round.answers:
            you["answer"] = game_round.answers[token].value
        if game_round is not None and game_round.hint is not None:
            attempts = game_round.attempts.get(token, [])
            you["attempts"] = [{"text": text, "close": close} for text, close in attempts]
            you["attempts_left"] = max(MAX_ATTEMPTS - len(attempts), 0)
            you["solved"] = (
                token in game_round.answers and game.phase == Phase.ANSWERING
            ) or game_round.points.get(token, 0) > 0
        if game_round is not None and game.phase == Phase.REVEAL:
            you["points"] = game_round.points.get(token, 0)
            you["ready"] = token in game_round.ready
        state["you"] = you
        return state

    def host_state(self, join_url: str | None = None) -> dict[str, Any] | None:
        """Return the state for the host, with the settings."""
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
            "teams": game.config.teams,
            "difficulty": game.config.difficulty.value,
            "answer_style": game.config.answer_style.value,
            "option_count": game.config.option_count,
            "hint_speed": game.config.hint_speed.value,
            "typo_tolerance": game.config.typo_tolerance.value,
        }
        state["auto_advance_at"] = game.auto_advance_at
        return state

    # ---- internals: states ----

    def _team_for(self, game: Game, wanted: int | None) -> int | None:
        """Return the team of a new player: the chosen one, else the smallest."""
        count = game.config.teams
        if not count:
            return None
        if wanted is not None and 0 <= wanted < count:
            return wanted
        sizes = [sum(1 for p in game.players.values() if p.team == i) for i in range(count)]
        return sizes.index(min(sizes))

    def _team_state(self, game: Game) -> list[dict[str, Any]]:
        """Return the teams with their scores, empty without teams."""
        teams = []
        for index in range(game.config.teams):
            name, color = TEAMS[index]
            members = [p for p in game.players.values() if p.team == index]
            teams.append(
                {
                    "index": index,
                    "name": name,
                    "color": color,
                    "score": sum(p.score for p in members),
                    "members": [p.name for p in sorted(members, key=lambda p: p.joined_at)],
                }
            )
        return teams

    @staticmethod
    def _player_stats(game: Game, token: str) -> dict[str, Any]:
        """Return how a player did over the game: right answers and the fastest right one."""
        played = [r for r in game.rounds if r.started_at is not None]
        right = [r for r in played if r.points.get(token, 0) > 0]
        times = [
            r.answers[token].at - (r.listen_until or r.started_at or r.answers[token].at)
            for r in right
            if token in r.answers
        ]
        stats: dict[str, Any] = {"right": len(right), "rounds": len(played)}
        if times:
            stats["fastest"] = round(max(min(times), 0.0), 1)
        return stats

    @staticmethod
    def _shown_mode(game: Game, game_round: Round | None) -> GameMode:
        """Return the mode the screens show: of the round, or of the game before any round."""
        if game_round is not None and game.phase != Phase.LOBBY:
            return game_round.mode
        return game.config.mode

    def _public_round(
        self, game: Game, game_round: Round | None, revealed: bool
    ) -> dict[str, Any] | None:
        """Return the round as every screen may see it."""
        if game_round is None or game.current is None:
            return None
        mode = game_round.mode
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
        if mode == GameMode.INTRO:
            stage = min(game_round.stage, len(INTRO_STAGES) - 1)
            state["stage"] = {
                "index": stage,
                "count": len(INTRO_STAGES),
                "seconds": INTRO_STAGES[stage],
                "points": INTRO_POINTS[stage],
                "until": game_round.stage_until,
            }
        if game_round.effect is not None:
            state["effect"] = game_round.effect.label
        if game_round.lyric is not None and game.phase != Phase.LISTENING:
            state["lead_in"] = game_round.lyric.lead_in
            state["answer_words"] = len(game_round.lyric.answer.split())
        if game_round.hint is not None:
            state["question"] = (
                "Wie heißt der Song?" if mode == GameMode.TITLE else "Wer singt das?"
            )
            elapsed = None if revealed else self._clock() - (game_round.started_at or 0)
            state["mask"] = game_round.hint.mask(elapsed)
            state["hints"] = {
                "shown": len(game_round.hint.times)
                if elapsed is None
                else game_round.hint.shown(elapsed),
                "count": len(game_round.hint.times),
            }
        if not revealed:
            return state
        track = game_round.track
        state["answer_label"] = track.label
        state["image_url"] = track.image_url
        state["year"] = track.year
        names = {p.token: p.name for p in game.players.values()}
        if mode == GameMode.YEAR_GUESS or (mode in TEXT_MODES and question is None):
            guesses = [
                {
                    "name": names.get(token, "?"),
                    "points": game_round.points.get(token, 0),
                    ("year" if mode == GameMode.YEAR_GUESS else "text"): answer.value,
                }
                for token, answer in game_round.answers.items()
            ]
            if mode == GameMode.YEAR_GUESS:
                guesses.sort(key=lambda guess: guess["year"])
            else:
                guesses.sort(key=lambda guess: -guess["points"])
            state["guesses"] = guesses
        if game_round.lyric is not None:
            state["lyric_answer"] = game_round.lyric.answer
        if mode == GameMode.TITLE:
            state["text_answer"] = track.title
        if mode == GameMode.ARTIST:
            state["text_answer"] = track.artist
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

    # ---- internals: preparing ----

    async def _prepare_rounds(self, game: Game) -> None:
        """Pick the songs and make each round ready, one round at a time."""
        config = game.config
        try:
            self._ai_error = None
            tracks = await self._backend.load_tracks(config.source_uris)
            if not tracks:
                raise GameError(
                    "In den Quellen wurden keine Songs gefunden. Prüfe, ob die Playlist,"
                    " das Album oder der Künstler Titel enthält."
                )
            if config.mode == GameMode.YEAR_GUESS:
                tracks = await self._dated_tracks(tracks, config.round_count)
                if not tracks:
                    raise GameError(
                        "Für keinen Song der Quellen ließ sich ein Erscheinungsjahr finden."
                    )
            if (
                config.mode in (GameMode.INTRO, GameMode.EFFECTS, GameMode.MIXED)
                and len(tracks) < 2
            ):
                raise GameError("Für diesen Modus braucht es mindestens zwei Songs.")
            self._rng.shuffle(tracks)
            if config.mode == GameMode.WHO_SINGS:
                await self._prepare_covers(game, tracks)
            else:
                await self._prepare_each(game, tracks)
            if not game.rounds:
                message = self._no_round_message(config.mode)
                if self._ai_error and config.mode in AI_MODES:
                    message = f"Die KI-Abfrage ist fehlgeschlagen: {self._ai_error}"
                raise GameError(message)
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
                await self._round_ready(game)

    @staticmethod
    def _no_round_message(mode: GameMode) -> str:
        """Return why a game got no round at all."""
        if mode == GameMode.FACTS:
            return (
                "Die KI hat zu keinem Song eine sichere Frage gefunden. "
                "Probier bekanntere Songs oder prüfe die KI-Einstellung."
            )
        if mode == GameMode.WHO_SINGS:
            return (
                "In den Quellen hat die KI keine sichere Coverversion gefunden. "
                "Nimm z. B. eine Playlist mit Coversongs."
            )
        if mode == GameMode.LYRICS:
            return (
                "Zu keinem Song gibt es synchronisierte Liedtexte. Prüfe, ob in Music "
                "Assistant ein Lyrics-Anbieter (z. B. LRCLIB) aktiv ist."
            )
        return "Es ließ sich keine Runde vorbereiten."

    async def _dated_tracks(self, tracks: list[TrackInfo], wanted: int) -> list[TrackInfo]:
        """Return the songs with a release year, looking up the year where it is missing."""
        dated = [t for t in tracks if t.year]
        undated = [t for t in tracks if not t.year]
        self._rng.shuffle(undated)
        tries = 0
        for track in undated:
            if len(dated) >= wanted * SPARE_SONG_FACTOR or tries >= wanted * YEAR_LOOKUP_FACTOR:
                break
            tries += 1
            try:
                year = await self._backend.find_year(track)
            except Exception as err:  # a failed lookup only costs this song
                LOGGER.debug("No year for %s: %s", track.uri, err)
                continue
            if year:
                dated.append(dataclasses.replace(track, year=year))
        return dated

    async def _prepare_each(self, game: Game, tracks: list[TrackInfo]) -> None:
        """Make rounds of the songs one by one, skipping songs that do not fit the mode."""
        config = game.config
        effects = itertools.cycle(self._rng.sample(config.effects, len(config.effects)))
        # the modes of a mixed game still to come in this pass, in random order
        pending: list[GameMode] = []
        last_category: str | None = None
        for track in tracks[: config.round_count * SPARE_SONG_FACTOR]:
            if len(game.rounds) >= config.round_count or self.game is not game:
                break
            # a song the music service does not stream (any more, or in this country)
            # would make a silent round: leave it out
            if not await self._playable(track):
                continue
            if config.mode == GameMode.MIXED:
                # every mode once per pass, in random order; a song that does not fit a mode
                # (no year, no lyrics) takes the next one, and never the mode of the last round
                if not pending:
                    pending = self._rng.sample(MIXED_MODES, len(MIXED_MODES))
                last = game.rounds[-1].mode if game.rounds else None
                modes = [m for m in pending if m != last]
                modes += [m for m in MIXED_MODES if m not in modes and m != last]
            else:
                modes = [config.mode]
            for mode in modes:
                game_round = Round(track=track, mode=mode)
                if mode == GameMode.FACTS:
                    question = await self._write_question(track, config.language, last_category)
                    if question is None:
                        continue
                    last_category = question.category
                    game_round.question = question
                elif mode in (GameMode.INTRO, GameMode.EFFECTS):
                    game_round.question = await self._song_question(
                        config, track, tracks, mode, "Welcher Song ist das?"
                    )
                    if game_round.question is None:
                        continue
                    if mode == GameMode.EFFECTS:
                        game_round.effect = EFFECTS[next(effects)]
                elif mode == GameMode.LYRICS:
                    game_round.lyric = await self._lyric_task(track)
                    if game_round.lyric is None:
                        continue
                    game_round.start_position = game_round.lyric.clip_start
                elif mode == GameMode.YEAR_GUESS and not track.year:
                    continue
                elif mode in (GameMode.TITLE, GameMode.ARTIST):
                    if config.answer_style == AnswerStyle.CHOICE:
                        game_round.question = await self._song_question(
                            config,
                            track,
                            tracks,
                            mode,
                            "Wie heißt der Song?" if mode == GameMode.TITLE else "Wer singt das?",
                        )
                    # typed, or with too few other songs for options: letters show over time
                    if game_round.question is None:
                        game_round.hint = make_hint(
                            hint_title(track.title)
                            if mode == GameMode.TITLE
                            else hint_artist(track.artist),
                            config.answer_seconds,
                            config.hint_speed,
                            self._rng,
                        )
                        if game_round.hint is None:
                            continue
                if mode not in (GameMode.INTRO, GameMode.LYRICS):
                    game_round.start_position = await self._backend.snippet_start(
                        track, self._window(config, mode), config.snippet_mode
                    )
                game.rounds.append(game_round)
                await self._round_ready(game)
                if mode in pending:
                    pending.remove(mode)
                self._changed()
                break

    async def _playable(self, track: TrackInfo) -> bool:
        """Return whether a song can be played; True when the check itself fails."""
        try:
            return await asyncio.wait_for(self._backend.playable(track), PLAYABLE_SECONDS)
        except TimeoutError:
            LOGGER.debug("No answer whether %s plays, trying it anyway", track.uri)
            return True
        except Exception as err:  # noqa: BLE001 - a broken check must not drop songs
            LOGGER.debug("Could not check %s: %s", track.uri, err)
            return True

    async def _song_question(
        self,
        config: GameConfig,
        track: TrackInfo,
        tracks: list[TrackInfo],
        mode: GameMode,
        question: str,
    ) -> BackgroundQuestion | None:
        """
        Return a multiple-choice question on a song, its title or its artist.

        The difficulty sets which wrong answers come first: other songs of the sources on
        easy, songs of the same artist on normal, similar songs and artists on hard.
        """
        others = [t for t in tracks if t.uri != track.uri]
        self._rng.shuffle(others)
        same_artist = [t for t in others if t.artist == track.artist]
        related: list[TrackInfo] = []
        if config.difficulty != Difficulty.EASY:
            try:
                related = await asyncio.wait_for(
                    self._backend.related_tracks(
                        track, config.difficulty == Difficulty.HARD or mode == GameMode.ARTIST
                    ),
                    RELATED_SECONDS,
                )
            except Exception as err:  # noqa: BLE001 - the sources still give wrong answers
                LOGGER.debug("No related songs for %s: %s", track.uri, err)
        if mode == GameMode.ARTIST:
            correct = track.artist
            near = [t.artist for t in related]
            far = [t.artist for t in others]
            if config.difficulty == Difficulty.NORMAL:
                # half of the wrong artists similar, half from the sources
                near = [a for pair in itertools.zip_longest(far, near) for a in pair if a]
            pool = [*near, *far]
        else:
            if config.difficulty == Difficulty.EASY:
                # other artists first, so the right song stands out more
                ordered = [t for t in others if t.artist != track.artist] + same_artist
            elif config.difficulty == Difficulty.NORMAL:
                ordered = [*same_artist, *related, *others]
            else:
                ordered = [*related, *same_artist, *others]
            if mode == GameMode.TITLE:
                correct = track.title
                pool = [t.title for t in ordered]
            else:
                correct = track.label
                pool = [t.label for t in ordered]
        return choice_question(
            question,
            correct,
            pool,
            rng=self._rng,
            option_count=config.option_count,
            keep_order=config.difficulty != Difficulty.EASY,
        )

    async def _prepare_covers(self, game: Game, tracks: list[TrackInfo]) -> None:
        """Make rounds of the songs the AI knows as cover versions."""
        config = game.config
        artists = sorted({t.artist for t in tracks if t.artist})
        for offset in range(0, len(tracks), COVER_BATCH):
            if len(game.rounds) >= config.round_count or self.game is not game:
                break
            batch = tracks[offset : offset + COVER_BATCH]
            covers = await self._find_covers(batch)
            for track in batch:
                cover = covers.get(track.uri)
                if cover is None or len(game.rounds) >= config.round_count:
                    continue
                explanation = f"Original: {cover.original_artist}" + (
                    f" ({cover.original_year})" if cover.original_year else ""
                )
                question = choice_question(
                    "Wer hat das Original gesungen?",
                    cover.original_artist,
                    [track.artist, *(a for a in artists if a != track.artist)],
                    rng=self._rng,
                    explanation=f"{explanation}. Hier gehört: {track.artist}.",
                )
                if question is None:
                    continue
                start = await self._backend.snippet_start(
                    track, self._window(config, GameMode.WHO_SINGS), config.snippet_mode
                )
                game.rounds.append(
                    Round(
                        track=track,
                        mode=GameMode.WHO_SINGS,
                        start_position=start,
                        question=question,
                    )
                )
                await self._round_ready(game)
                self._changed()

    async def _find_covers(self, tracks: list[TrackInfo]) -> dict[str, CoverInfo]:
        """Return the cover versions among songs, by uri, asking the AI only once per song."""
        unknown = [t for t in tracks if t.uri not in self._cover_cache]
        if unknown:
            songs = [SongFacts(title=t.title, artist=t.artist, year=t.year) for t in unknown]
            try:
                found = parse_cover(await self._backend.ai_query(build_cover_prompt(songs)), songs)
            except Exception as err:  # a failure of the AI only drops these songs
                LOGGER.warning("The AI found no covers: %s", err)
                self._ai_error = str(err) or type(err).__name__
                found = {}
            for index, track in enumerate(unknown):
                self._cover_cache[track.uri] = found.get(index)
        return {t.uri: cover for t in tracks if (cover := self._cover_cache.get(t.uri))}

    async def _lyric_task(self, track: TrackInfo) -> LyricTask | None:
        """Return where to stop a song for 'Lyrics ergänzen', None without synced lyrics."""
        try:
            async with asyncio.timeout(LYRICS_TIMEOUT):
                lrc = await self._backend.get_lyrics(track)
        except Exception as err:
            LOGGER.debug("No lyrics for %s: %s", track.uri, err)
            return None
        if not lrc:
            return None
        return pick_task(parse_lrc(lrc), track.duration, self._rng)

    @staticmethod
    def _window(config: GameConfig, mode: GameMode) -> float:
        """Return how long a round plays the song before the reveal."""
        if mode == GameMode.FACTS:
            return config.listen_seconds + config.answer_seconds
        return config.answer_seconds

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
                if not isinstance(err, ValueError):  # not an unsure answer, the AI failed
                    self._ai_error = str(err) or type(err).__name__
                continue
            self._question_cache[track.uri] = question
            return question
        return None

    # ---- internals: playing ----

    def _clip(self, config: GameConfig, game_round: Round) -> Clip:
        """Return the clip a round plays while the players guess."""
        mode = game_round.mode
        if mode == GameMode.INTRO:
            # the song starts from its very beginning; only its cut is softened
            seconds = float(INTRO_STAGES[min(game_round.stage, len(INTRO_STAGES) - 1)])
            return Clip(0.0, seconds, fade_out=SHORT_FADE)
        if mode == GameMode.LYRICS and game_round.lyric is not None:
            task = game_round.lyric
            # the last words before the cut must stay clear
            return Clip(
                task.clip_start,
                round(task.cut_at - task.clip_start, 2),
                fade_in=FADE_IN,
                fade_out=SHORT_FADE,
            )
        duration = self._window(config, mode) + CLIP_SLACK
        if mode in PLAY_ON_MODES and game_round.effect is None:
            duration += REVEAL_TAIL
        if game_round.effect is not None:
            return Clip(
                game_round.start_position,
                duration * _tempo(game_round.effect),
                tuple(clip_filters(None, game_round.effect)),
                fade_in=FADE_IN,
                fade_out=FADE_OUT,
            )
        return Clip(game_round.start_position, duration, fade_in=FADE_IN, fade_out=FADE_OUT)

    async def _start_round(self, index: int) -> None:
        """Play the song of a round and open it."""
        game = self._require_game()
        self._cancel_timer()
        game_round = game.rounds[index]
        game.current = index
        game.auto_advance_at = None
        game.error = None
        config = game.config
        if not await self._play_clip(game, game_round):
            # a silent round helps nobody: the next song takes its place
            LOGGER.warning("Skipping %s, it does not play", game_round.track.uri)
            del game.rounds[index]
            if index < len(game.rounds):
                await self._start_round(index)
                return
            if game.preparing:
                game.current = index - 1 if index else None
                game.advance_waiting = index > 0
                self._changed()
                return
            game.phase = Phase.FINISHED if index else Phase.LOBBY
            game.current = index - 1 if index else None
            self._changed()
            return
        now = self._clock()
        game_round.started_at = now
        if game_round.mode == GameMode.FACTS:
            game_round.listen_until = now + config.listen_seconds
            game_round.deadline = game_round.listen_until + config.answer_seconds
            game.phase = Phase.LISTENING
            self._set_timer(config.listen_seconds, self._open_question)
        elif game_round.mode == GameMode.LYRICS:
            clip = self._clip(config, game_round)
            listen = (clip.duration or 0) + START_DELAY
            game_round.listen_until = now + listen
            game_round.deadline = game_round.listen_until + config.answer_seconds
            game.phase = Phase.LISTENING
            self._set_timer(listen, self._open_question)
        elif game_round.mode == GameMode.INTRO:
            game.phase = Phase.ANSWERING
            self._schedule_stage(game_round, now)
        else:
            game_round.deadline = now + config.answer_seconds
            game.phase = Phase.ANSWERING
            self._set_timer(config.answer_seconds, self._reveal)
            self._start_hints(game, game_round)
        self._changed()
        if index + 1 < len(game.rounds):
            self._prepare_next(game, game.rounds[index + 1])

    def _schedule_stage(self, game_round: Round, now: float) -> None:
        """Set the end of the running stage of 'Intro-Blitz' and what follows it."""
        seconds = INTRO_STAGES[game_round.stage] + INTRO_GAP
        game_round.stage_until = now + seconds
        game_round.deadline = now + sum(
            stage + INTRO_GAP for stage in INTRO_STAGES[game_round.stage :]
        )
        last = game_round.stage >= len(INTRO_STAGES) - 1
        self._set_timer(seconds, self._reveal if last else self._next_stage)

    async def _next_stage(self) -> None:
        """Play the next, longer part of the intro."""
        game = self.game
        if game is None or game.current is None or game.phase != Phase.ANSWERING:
            return
        game_round = game.rounds[game.current]
        game_round.stage += 1
        await self._play_clip(game, game_round)
        self._schedule_stage(game_round, self._clock())
        self._changed()

    async def _play_clip(self, game: Game, game_round: Round) -> bool:
        """
        Play the clip of a round; play the song itself when no clip can be made.

        Return False when nothing plays.
        """
        config = game.config
        clip = self._clip(config, game_round)
        try:
            await self._backend.play_clip(config.player_id, game_round.track, clip)
            game_round.clip_until = self._clock() + clip.duration if clip.duration else None
            return True
        except Exception as err:
            LOGGER.warning("Could not play a clip of %s: %s", game_round.track.uri, err)
            game.error = f"Abspielen fehlgeschlagen: {err}"
            if game_round.mode in (GameMode.INTRO, GameMode.EFFECTS, GameMode.LYRICS):
                return False
        try:
            await self._backend.play(config.player_id, game_round.track, clip.start)
            game.error = None
            return True
        except Exception as err:
            LOGGER.warning("Could not play %s: %s", game_round.track.uri, err)
            game.error = f"Abspielen fehlgeschlagen: {err}"
            return False

    def _prepare_next(self, game: Game, game_round: Round) -> None:
        """Make the clip of the next round ready while this one runs."""

        async def _prepare() -> None:
            with contextlib.suppress(Exception):
                await self._backend.prepare_clip(
                    game_round.track, self._clip(game.config, game_round)
                )

        task = asyncio.create_task(_prepare())
        self._background.add(task)
        task.add_done_callback(self._background.discard)

    async def _open_question(self) -> None:
        """Show the question after the listening time."""
        game = self.game
        if game is None or game.phase != Phase.LISTENING:
            return
        game.phase = Phase.ANSWERING
        self._set_timer(game.config.answer_seconds, self._reveal)
        self._changed()

    def _round_points(self, game_round: Round) -> dict[str, int]:
        """
        Return the points of every answer of a round.

        A year counts by how far off it is, lyrics by how many words are right; in every
        other mode the order of the right answers counts, as in the built-in Music Quiz.
        """
        mode = game_round.mode
        answers = game_round.answers
        if mode == GameMode.YEAR_GUESS:
            year = game_round.track.year or 0
            return {t: year_points(int(a.value), year) for t, a in answers.items()}
        if mode == GameMode.LYRICS:
            assert game_round.lyric is not None
            share = MAX_POINTS // LYRIC_MAX_POINTS
            return {
                t: lyric_points(str(a.value), game_round.lyric.answer) * share
                for t, a in answers.items()
            }
        if game_round.hint is not None:
            # only right guesses are kept as answers before the reveal
            right = list(answers)
        else:
            assert game_round.question is not None
            correct = game_round.question.correct_index
            right = [t for t, a in answers.items() if a.value == correct]
        right.sort(key=lambda token: answers[token].at)
        points = {token: 0 for token in answers}
        for token, value in order_points(right).items():
            if mode == GameMode.INTRO:
                # a later stage of the intro gives a share of the points
                stage = min(answers[token].stage, len(INTRO_POINTS) - 1)
                value = round(value * INTRO_POINTS[stage] / MAX_POINTS)
            points[token] = value
        return points

    def _reveal_position(self, game: Game, game_round: Round) -> float:
        """Return where the song itself plays on at the reveal."""
        mode = game_round.mode
        if mode == GameMode.INTRO:
            return 0.0
        if mode == GameMode.LYRICS and game_round.lyric is not None:
            return max(game_round.lyric.cut_at - 1.0, 0.0)
        if mode == GameMode.EFFECTS:
            return game_round.start_position
        elapsed = self._clock() - (game_round.started_at or self._clock())
        return game_round.start_position + max(elapsed, 0.0)

    async def _reveal(self) -> None:
        """Score the round, show the answer and play the song itself."""
        async with self._lock:
            game = self.game
            if game is None or game.current is None:
                return
            if game.phase not in (Phase.LISTENING, Phase.ANSWERING):
                return
            self._cancel_timer()
            self._stop_hints()
            game_round = game.rounds[game.current]
            for token, points in self._round_points(game_round).items():
                game_round.points[token] = points
                if (player := game.players.get(token)) is not None:
                    player.score += points
            # who did not find the typed answer shows with the last try
            for token, attempts in game_round.attempts.items():
                if token not in game_round.answers and attempts:
                    game_round.answers[token] = Answer(attempts[-1][0], self._clock())
                    game_round.points[token] = 0
            game.phase = Phase.REVEAL
            if game.config.auto_advance_seconds:
                game.auto_advance_at = self._clock() + game.config.auto_advance_seconds
                self._set_timer(game.config.auto_advance_seconds, self._advance)
            self._changed()
            if (
                game_round.mode in PLAY_ON_MODES
                and game_round.effect is None
                and game_round.clip_until is not None
                and game_round.clip_until - self._clock() > PLAY_ON_MIN
            ):
                # the clip goes on with the song itself: no break as switching would make
                return
            try:
                await self._backend.play(
                    game.config.player_id,
                    game_round.track,
                    self._reveal_position(game, game_round),
                )
            except Exception as err:
                LOGGER.warning("Could not play %s: %s", game_round.track.uri, err)

    async def _round_ready(self, game: Game) -> None:
        """Go on when the next round was asked for and is ready, or no more will come."""
        if not game.advance_waiting or self.game is not game or game.current is None:
            return
        if game.current + 1 < len(game.rounds) or not game.preparing:
            game.advance_waiting = False
            await self._advance()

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
            # it starts as soon as it is ready, see _round_ready
            game.advance_waiting = True
            game.error = None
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


def _tempo(effect: Effect) -> float:
    """Return how much faster an effect plays the song, to fill the same time."""
    for item in effect.filters:
        if item.startswith("atempo="):
            return float(item.removeprefix("atempo="))
        if item.startswith("asetrate=") and "*" in item:
            return float(item.rsplit("*", 1)[1])
    return 1.0
