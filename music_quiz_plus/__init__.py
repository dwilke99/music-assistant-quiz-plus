"""
Musikquiz Plus: additions to the Music Quiz of Music Assistant.

A community provider that runs next to the built-in ``music_quiz`` plugin:

- **Begleitbildschirm** (companion screen) for a TV. It follows the running quiz, the built-in
  one or one of this plugin, and never shows the song or the answer options of the built-in
  quiz before the reveal. See ``companion.py``.
- **Intelligenter Ausschnitt** (smart snippet): a round starts at a recognisable part of the
  song, chosen from Music Assistant's audio analysis. See ``snippet.py``. It is used by the
  games of this plugin and, optionally, moves the built-in quiz to that part as well.
- **Own games** (``game.py``): *Jahr raten*, guessing the release year, and
  *Hintergrundfragen*, AI written questions about the song or its artist.

Where it is served:

- The host page is the plugin's page in the Music Assistant app (menu "Musikquiz Plus"), so
  only signed-in users with access can create and run a game.
- Screens and phones use the stream server (port 8097 by default), which devices on the network
  reach without signing in. ``<code>`` is the access code of the settings, or ``tv``::

      /quizplus/<code>              companion screen (TV)
      /quizplus/<code>/state        its state (JSON)
      /quizplus/<code>/events       its state as server-sent events
      /quizplus/<code>/join.svg     QR code of the join link
      /quizplus/<code>/play         phone page of the games of this plugin
      /quizplus/<code>/play/state   a player's state (?token=)
      /quizplus/<code>/play/events  a player's state as server-sent events (?token=)
      /quizplus/<code>/play/join    POST {name, token?} -> {token}
      /quizplus/<code>/play/answer  POST {token, value}
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import json
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from music_assistant.controllers.webserver.helpers.auth_middleware import (
    current_user,
    impersonated_user,
)
from music_assistant.helpers.plugin_engines import (
    create_ai_engine_config_entries,
    resolve_ai_engine_setting,
)
from music_assistant.helpers.uri import parse_uri
from music_assistant.models.plugin import PluginProvider
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import AlbumType, ConfigEntryType, EventType, QueueOption
from music_assistant_models.media_items import Album, Artist, Genre, Playlist, Track

from .companion import build_companion_state
from .game import GameConfig, GameError, GameMode, QuizEngine, TrackInfo
from .snippet import SnippetMode, SongAnalysis, choose_start

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType
    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.enums import ProviderFeature
    from music_assistant_models.event import MassEvent
    from music_assistant_models.provider import ProviderManifest

QUIZ_DOMAIN: Final = "music_quiz"
ROUTE_ROOT: Final = "/quizplus"
CONF_ACCESS_CODE: Final = "access_code"
CONF_SHOW_OPTIONS: Final = "show_options"
CONF_SMART_START_BUILTIN: Final = "smart_start_builtin"
CONF_AI_ENGINE: Final = "ai_engine"
NO_CODE_SEGMENT: Final = "tv"
KEEPALIVE_SECONDS: Final = 15.0
WEB_DIR: Final = Path(__file__).parent / "web"
MAX_SOURCE_TRACKS: Final = 2000
# how long after a round of the built-in quiz starts its track before moving it
BUILTIN_SEEK_DELAY: Final = 0.4
VARIOUS_ARTISTS: Final = "various artists"
UNTRUSTED_YEAR_ALBUM_TYPES: Final = frozenset(
    {AlbumType.COMPILATION, AlbumType.LIVE, AlbumType.SOUNDTRACK}
)

SUPPORTED_FEATURES: set[ProviderFeature] = set()


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize the provider instance with the given configuration."""
    return MusicQuizPlus(mass, manifest, config, SUPPORTED_FEATURES)


@contextlib.contextmanager
def system_auth_context() -> Iterator[None]:
    """Run work of the plugin itself, without the user of the request that led to it."""
    user_token = current_user.set(None)
    impersonated_token = impersonated_user.set(None)
    try:
        yield
    finally:
        impersonated_user.reset(impersonated_token)
        current_user.reset(user_token)


class MusicQuizPlus(PluginProvider):
    """Companion screen, smart snippets and own games for the Music Quiz."""

    def __init__(
        self,
        mass: MusicAssistant,
        manifest: ProviderManifest,
        config: ProviderConfig,
        supported_features: set[ProviderFeature],
    ) -> None:
        """Initialize the provider."""
        super().__init__(mass, manifest, config, supported_features)
        self._unsubscribers: list[Callable[[], None]] = []
        # open event streams: their wake-up queue and the player token (None for a screen)
        self._listeners: dict[asyncio.Queue[str], str | None] = {}
        # the last public state of the built-in quiz, None without a game
        self._public_state: dict[str, Any] | None = None
        # (game start, round) of the built-in quiz last moved to its smart start
        self._builtin_seeked: tuple[Any, Any] | None = None
        self._tracks: dict[str, Track] = {}
        self.engine = QuizEngine(MassBackend(self), self._broadcast)

    async def get_config_entries(self) -> tuple[ConfigEntry, ...]:
        """Return the settings of this provider."""
        return (
            ConfigEntry(
                key=CONF_ACCESS_CODE,
                type=ConfigEntryType.STRING,
                required=False,
                default_value="",
            ),
            ConfigEntry(
                key=CONF_SHOW_OPTIONS,
                type=ConfigEntryType.BOOLEAN,
                required=False,
                default_value=False,
            ),
            ConfigEntry(
                key=CONF_SMART_START_BUILTIN,
                type=ConfigEntryType.BOOLEAN,
                required=False,
                default_value=True,
            ),
            *await create_ai_engine_config_entries(self.mass, CONF_AI_ENGINE),
        )

    @property
    def route_segment(self) -> str:
        """Return the path segment of the screens: the access code, or 'tv'."""
        code = str(self.config.get_value(CONF_ACCESS_CODE) or "").strip()
        return code if code.isalnum() else NO_CODE_SEGMENT

    @property
    def companion_url(self) -> str:
        """Return the address of the companion screen."""
        return f"{self.mass.streams.base_url}{ROUTE_ROOT}/{self.route_segment}"

    @property
    def play_url(self) -> str:
        """Return the address players open on their phones."""
        return f"{self.companion_url}/play"

    async def loaded_in_mass(self) -> None:
        """Start following the built-in quiz and serve the screens."""
        self._unsubscribers.append(
            self.mass.subscribe(self._on_provider_event, EventType.PROVIDER_EVENT)
        )
        self._unsubscribers.append(
            self.mass.streams.register_dynamic_route(f"{ROUTE_ROOT}/*", self._handle_request)
        )
        await self._refresh_public_state()
        self.logger.info("Begleitbildschirm: %s", self.companion_url)

    async def unload(self, is_removed: bool = False) -> None:
        """Stop serving, end a running game and close the open event streams."""
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        await self.engine.end()
        for listener in list(self._listeners):
            with contextlib.suppress(asyncio.QueueFull):
                listener.put_nowait("")
        await super().unload(is_removed)

    # ---- the built-in quiz ----

    def _quiz_provider(self) -> Any | None:
        """Return the loaded built-in Music Quiz provider, if any."""
        return self.mass.get_provider(QUIZ_DOMAIN)

    async def _refresh_public_state(self) -> None:
        """Fetch the public state of the built-in quiz, e.g. after a (re)start."""
        quiz = self._quiz_provider()
        if quiz is None or not hasattr(quiz, "get_public_state"):
            self._public_state = None
            return
        try:
            self._public_state = await quiz.get_public_state()
        except Exception as err:  # the quiz is not ours; never let it break this provider
            self.logger.debug("Could not read the Music Quiz state: %s", err)
            self._public_state = None

    def _on_provider_event(self, event: MassEvent) -> None:
        """Take the public state from a game event of the built-in quiz."""
        quiz = self._quiz_provider()
        if quiz is None or event.object_id != quiz.instance_id:
            return
        data = event.data if isinstance(event.data, dict) else {}
        if data.get("event") == "game_updated" and isinstance(data.get("state"), dict):
            self._public_state = data["state"]
            self._maybe_move_builtin_round(quiz, data["state"])
        elif data.get("event") == "game_removed":
            self._public_state = None
        else:
            return
        self._broadcast()

    def _maybe_move_builtin_round(self, quiz: Any, state: dict[str, Any]) -> None:
        """Move a new round of the built-in quiz to the smart start of its song."""
        if not self.config.get_value(CONF_SMART_START_BUILTIN):
            return
        current_round = state.get("current_round")
        if state.get("phase") != "answering" or not isinstance(current_round, dict):
            return
        key = (current_round.get("started_at"), current_round.get("round_index"))
        if key == self._builtin_seeked or key[0] is None:
            return
        self._builtin_seeked = key
        # the quiz keeps its playback queue to itself; read it defensively, it may change
        session = getattr(quiz, "_playback_session", None)
        queue_id = getattr(session, "queue_id", None)
        if not isinstance(queue_id, str):
            return
        window = float(state.get("answer_duration") or 30)
        self.mass.create_task(self._move_builtin_round(queue_id, window))

    async def _move_builtin_round(self, queue_id: str, window: float) -> None:
        """Seek the queue of the built-in quiz to the smart start of its current song."""
        await asyncio.sleep(BUILTIN_SEEK_DELAY)
        try:
            with system_auth_context():
                queue = self.mass.player_queues.get(queue_id)
                item = queue.current_item if queue else None
                track = getattr(item, "media_item", None)
                if not isinstance(track, Track):
                    return
                start = await self.snippet_start_for(track, window, SnippetMode.SMART)
                if start >= 1:
                    await self.mass.player_queues.seek(queue_id, int(start))
                    self.logger.debug("Moved built-in quiz round of %s to %ss", track.name, start)
        except Exception as err:
            self.logger.debug("Could not move the built-in quiz round: %s", err)

    # ---- music ----

    async def snippet_start_for(self, track: Track, window: float, mode: SnippetMode) -> float:
        """Return where to start playing a track for a round."""
        analysis = None
        if mode == SnippetMode.SMART:
            analysis = await self._song_analysis(track)
        return choose_start(analysis, duration=track.duration, window=window, mode=mode)

    async def _song_analysis(self, track: Track) -> SongAnalysis | None:
        """Return the stored audio analysis of a track; never start one."""
        candidates = [
            (mapping.item_id, mapping.provider_instance or mapping.provider_domain)
            for mapping in track.provider_mappings
        ]
        if track.item_id and track.provider:
            candidates.append((track.item_id, track.provider))
        for item_id, provider in candidates:
            try:
                analysis = await self.mass.streams.audio_analysis.get_audio_analysis(
                    item_id, provider
                )
            except Exception as err:
                self.logger.debug("No audio analysis for %s: %s", track.uri, err)
                continue
            if analysis is not None and analysis.rms_energy:
                return SongAnalysis(
                    duration=float(analysis.duration or track.duration or 0),
                    rms_energy=analysis.rms_energy,
                    vocal_activity=analysis.vocal_activity,
                    downbeats=analysis.downbeats,
                )
        return None

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        """Return the songs of playlists, albums, artists, genres or single tracks."""
        result: dict[str, TrackInfo] = {}
        for source_uri in source_uris:
            try:
                media_type, provider, item_id = await parse_uri(source_uri)
                item = await self.mass.music.get_item(
                    media_type=media_type,
                    item_id=item_id,
                    provider_instance_id_or_domain=provider,
                    allow_update_metadata=False,
                )
                async for track in self._iter_tracks(item):
                    if track.uri and track.uri not in result and len(result) < MAX_SOURCE_TRACKS:
                        self._tracks[track.uri] = track
                        result[track.uri] = await self._track_info(track)
            except Exception as err:  # one bad source must not stop the others
                self.logger.warning("Could not load source %s: %s", source_uri, err)
        return list(result.values())

    async def _iter_tracks(self, item: Any) -> AsyncIterator[Track]:
        """Yield the tracks of a source item."""
        music = self.mass.music
        if isinstance(item, Track):
            yield item
            return
        if isinstance(item, Playlist):
            async for track in music.playlists.iter_tracks(
                item_id=item.item_id, provider_instance_id_or_domain=item.provider
            ):
                if isinstance(track, Track):
                    yield track
            return
        tracks: list[Any] = []
        if isinstance(item, Album):
            tracks = await music.albums.tracks(
                item_id=item.item_id, provider_instance_id_or_domain=item.provider
            )
        elif isinstance(item, Artist):
            tracks = await music.artists.tracks(
                item_id=item.item_id, provider_instance_id_or_domain=item.provider
            ) or await music.artists.top_tracks(
                item_id=item.item_id, provider_instance_id_or_domain=item.provider
            )
        elif isinstance(item, Genre):
            tracks = await music.genres.tracks(item_id=item.item_id, limit=500)
        for track in tracks:
            if isinstance(track, Track):
                yield track

    async def _track_info(self, track: Track) -> TrackInfo:
        """Return what the game needs of a track."""
        image_url = None
        with contextlib.suppress(Exception):
            image_url = await self.mass.metadata.get_image_url_for_item(track)
        album = track.album
        return TrackInfo(
            uri=track.uri or "",
            title=track.name,
            artist=track.artist_str,
            album=album.name if album else None,
            year=release_year(track),
            image_url=image_url,
            duration=float(track.duration) if track.duration else None,
        )

    async def play_track(self, player_id: str, uri: str, start_position: float) -> None:
        """Play a track on a player from a position, replacing what the player had queued."""
        with system_auth_context():
            queues = self.mass.player_queues
            queue = queues.get_active_queue(player_id)
            queue_id = queue.queue_id if queue else player_id
            queues.clear(queue_id, skip_stop=True)
            await queues.play_media(queue_id, uri, option=QueueOption.ADD)
            items = queues.items(queue_id)
            if not items:
                raise GameError("Der Song ließ sich nicht in die Warteschlange legen.")
            await queues.play_index(
                queue_id, items[-1].queue_item_id, seek_position=int(start_position)
            )

    async def stop_player(self, player_id: str) -> None:
        """Stop the music of a game."""
        with system_auth_context():
            queue = self.mass.player_queues.get_active_queue(player_id)
            await self.mass.player_queues.stop(queue.queue_id if queue else player_id)

    async def ai_query(self, prompt: str) -> str:
        """Ask the AI engine of the settings."""
        engine = await resolve_ai_engine_setting(self.mass, self.config.get_value(CONF_AI_ENGINE))
        if engine is None:
            raise GameError("Für Hintergrundfragen ist keine KI eingerichtet.")
        return await engine.provider.ai_query(prompt, engine_id=engine.id)

    # ---- states ----

    def screen_state(self) -> dict[str, Any]:
        """Return what the TV shows: a game of this plugin, else the built-in quiz."""
        plus = self.engine.public_state(self.play_url)
        if plus is not None:
            plus["server_time"] = time.time()
            return plus
        return build_companion_state(
            self._public_state,
            now=time.time(),
            show_options=bool(self.config.get_value(CONF_SHOW_OPTIONS)),
        )

    def _player_state(self, token: str | None) -> dict[str, Any]:
        """Return what a player's phone shows."""
        state = self.engine.player_state(token or "", self.play_url)
        state["server_time"] = time.time()
        return state

    def _state_for(self, token: str | None) -> dict[str, Any]:
        """Return the state an event stream sends: the screen's, or a player's."""
        return self.screen_state() if token is None else self._player_state(token)

    def _broadcast(self) -> None:
        """Tell every open event stream that the state changed."""
        for listener in list(self._listeners):
            if listener.empty():
                listener.put_nowait("changed")

    # ---- screens and phones (stream server) ----

    async def _handle_request(self, request: web.Request) -> web.StreamResponse:
        """Serve the routes under /quizplus/<code>/."""
        parts = request.path.removeprefix(ROUTE_ROOT).strip("/").split("/")
        if not parts or not hmac.compare_digest(parts[0], self.route_segment):
            return web.Response(status=404)
        sub_path = "/".join(parts[1:])
        handlers: dict[tuple[str, str], Callable[[web.Request], Awaitable[web.StreamResponse]]] = {
            ("GET", ""): lambda _r: _file("companion.html"),
            ("GET", "state"): self._get_screen_state,
            ("GET", "events"): lambda r: self._serve_events(r, None),
            ("GET", "join.svg"): self._get_join_qr,
            ("GET", "play"): lambda _r: _file("play.html"),
            ("GET", "play/state"): self._get_player_state,
            ("GET", "play/events"): lambda r: self._serve_events(r, r.query.get("token", "")),
            ("POST", "play/join"): self._post_join,
            ("POST", "play/answer"): self._post_answer,
        }
        handler = handlers.get((request.method, sub_path))
        if handler is None:
            return web.Response(status=404)
        return await handler(request)

    async def _get_screen_state(self, _request: web.Request) -> web.StreamResponse:
        """Return the state of the TV screen."""
        if self._public_state is None:
            await self._refresh_public_state()
        return _json(self.screen_state())

    async def _get_player_state(self, request: web.Request) -> web.StreamResponse:
        """Return a player's state."""
        return _json(self._player_state(request.query.get("token")))

    async def _post_join(self, request: web.Request) -> web.StreamResponse:
        """Let a player join the game of this plugin."""
        body = await _read_json(request)
        try:
            token = self.engine.join(str(body.get("name") or ""), body.get("token") or None)
        except GameError as err:
            return _json({"error": str(err)}, status=400)
        return _json({"token": token})

    async def _post_answer(self, request: web.Request) -> web.StreamResponse:
        """Take a player's answer."""
        body = await _read_json(request)
        try:
            await self.engine.answer(str(body.get("token") or ""), int(body.get("value")))
        except (GameError, TypeError, ValueError) as err:
            return _json({"error": str(err) or "Ungültige Antwort."}, status=400)
        return _json({"ok": True})

    async def _serve_events(self, request: web.Request, token: str | None) -> web.StreamResponse:
        """Stream a state as server-sent events until the client goes away."""
        response = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            }
        )
        await response.prepare(request)
        listener: asyncio.Queue[str] = asyncio.Queue(maxsize=1)
        self._listeners[listener] = token
        try:
            await _send_event(response, self._state_for(token))
            while True:
                try:
                    signal = await asyncio.wait_for(listener.get(), KEEPALIVE_SECONDS)
                except TimeoutError:
                    await response.write(b": keepalive\n\n")
                    continue
                if not signal:
                    break
                await _send_event(response, self._state_for(token))
        except ConnectionResetError, asyncio.CancelledError:
            pass
        finally:
            self._listeners.pop(listener, None)
        return response

    async def _get_join_qr(self, _request: web.Request) -> web.StreamResponse:
        """Return the join link of the running quiz as a QR code."""
        join_url = self.screen_state().get("join_url")
        if not join_url:
            return web.Response(status=404)
        return web.Response(text=_qr_svg(join_url, 10), content_type="image/svg+xml")

    # ---- host page (in the Music Assistant app) ----

    async def handle_page_request(self, request: web.Request, path: str) -> web.StreamResponse:
        """Serve the host page and its API, for a signed-in user of the app."""
        path = path.strip("/")
        if request.method == "GET" and path == "":
            return await _file("host.html")
        if request.method == "GET" and path == "api/state":
            return _json(self._host_state())
        if request.method == "GET" and path == "api/options":
            return _json(await self._host_options())
        if request.method == "GET" and path == "tv.svg":
            return web.Response(text=_qr_svg(self.companion_url, 6), content_type="image/svg+xml")
        if request.method != "POST" or not path.startswith("api/"):
            return web.Response(status=404)
        body = await _read_json(request)
        try:
            await self._host_action(path.removeprefix("api/"), body)
        except GameError as err:
            return _json({"error": str(err)}, status=400)
        except (TypeError, ValueError) as err:
            return _json({"error": f"Ungültige Eingabe: {err}"}, status=400)
        return _json(self._host_state())

    def _host_state(self) -> dict[str, Any]:
        """Return the state of the host page."""
        return {
            "companion_url": self.companion_url,
            "play_url": self.play_url,
            "game": self.engine.host_state(self.play_url),
            "server_time": time.time(),
        }

    async def _host_options(self) -> dict[str, Any]:
        """Return the players and playlists the host can choose from."""
        players = [
            {"id": player.player_id, "name": player.name}
            for player in self.mass.players.all_players(False, False)
        ]
        playlists = [
            {"uri": playlist.uri, "name": playlist.name}
            for playlist in await self.mass.music.playlists.library_items(limit=500)
        ]
        engine = await resolve_ai_engine_setting(self.mass, self.config.get_value(CONF_AI_ENGINE))
        return {
            "players": sorted(players, key=lambda p: p["name"].casefold()),
            "playlists": sorted(playlists, key=lambda p: p["name"].casefold()),
            "ai_available": engine is not None,
        }

    async def _host_action(self, action: str, body: dict[str, Any]) -> None:
        """Run an action of the host."""
        if action == "create":
            await self.engine.create(await self._game_config(body))
        elif action == "start":
            await self.engine.start()
        elif action == "reveal":
            await self.engine.reveal()
        elif action == "next":
            await self.engine.next()
        elif action == "end":
            await self.engine.end()
        else:
            raise GameError("Unbekannte Aktion.")

    async def _game_config(self, body: dict[str, Any]) -> GameConfig:
        """Return the settings of a new game from the host's form."""
        sources = [str(uri) for uri in body.get("sources") or [] if uri]
        extra = str(body.get("extra_source") or "").strip()
        if extra:
            sources.append(extra)
        mode = GameMode(str(body.get("mode") or GameMode.YEAR_GUESS))
        if mode == GameMode.FACTS:
            engine = await resolve_ai_engine_setting(
                self.mass, self.config.get_value(CONF_AI_ENGINE)
            )
            if engine is None:
                raise GameError(
                    "Für Hintergrundfragen zuerst in den Plugin-Einstellungen eine KI wählen."
                )
        return GameConfig(
            mode=mode,
            source_uris=sources,
            player_id=str(body.get("player_id") or ""),
            name=str(body.get("name") or "").strip()[:40] or "Musikquiz Plus",
            round_count=int(body.get("round_count") or 10),
            answer_seconds=int(body.get("answer_seconds") or 30),
            listen_seconds=int(body.get("listen_seconds") or 20),
            snippet_mode=SnippetMode(str(body.get("snippet_mode") or SnippetMode.SMART)),
            auto_advance_seconds=int(body.get("auto_advance_seconds") or 0),
        )


class MassBackend:
    """The connection of the game engine to Music Assistant."""

    def __init__(self, provider: MusicQuizPlus) -> None:
        """Initialize the backend for the provider."""
        self._provider = provider

    async def load_tracks(self, source_uris: list[str]) -> list[TrackInfo]:
        """Return the songs of the sources."""
        return await self._provider.load_tracks(source_uris)

    async def snippet_start(self, track: TrackInfo, window: float, mode: SnippetMode) -> float:
        """Return where a round starts playing the song."""
        full_track = self._provider._tracks.get(track.uri)
        if full_track is None:
            return choose_start(None, duration=track.duration, window=window, mode=mode)
        return await self._provider.snippet_start_for(full_track, window, mode)

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        """Play the song on the player from the position."""
        await self._provider.play_track(player_id, track.uri, start_position)

    async def stop(self, player_id: str) -> None:
        """Stop the player."""
        await self._provider.stop_player(player_id)

    async def ai_query(self, prompt: str) -> str:
        """Return the answer of the AI engine."""
        return await self._provider.ai_query(prompt)


def release_year(track: Track) -> int | None:
    """Return a usable release year of a track: the earliest of track and trusted album."""
    years: list[int] = []
    if track.metadata.release_date is not None:
        years.append(track.metadata.release_date.year)
    album = track.album
    if isinstance(album, Album):
        trusted = album.album_type not in UNTRUSTED_YEAR_ALBUM_TYPES and not any(
            artist.name.casefold() == VARIOUS_ARTISTS for artist in album.artists
        )
        if trusted and album.year:
            years.append(album.year)
    elif album is not None and getattr(album, "year", None):
        years.append(album.year)
    current_year = time.gmtime().tm_year
    valid = [year for year in years if 1900 <= year <= current_year]
    return min(valid) if valid else None


async def _file(name: str) -> web.StreamResponse:
    """Return a file of the web folder."""
    return web.FileResponse(WEB_DIR / name, headers={"Cache-Control": "no-cache"})


def _json(data: Any, status: int = 200) -> web.Response:
    """Return a JSON response that is never cached."""
    return web.json_response(data, status=status, headers={"Cache-Control": "no-store"})


async def _read_json(request: web.Request) -> dict[str, Any]:
    """Return the JSON object of a request body, empty when there is none."""
    with contextlib.suppress(ValueError, json.JSONDecodeError):
        data = await request.json()
        if isinstance(data, dict):
            return data
    return {}


def _qr_svg(text: str, scale: int) -> str:
    """Return a QR code as inline SVG."""
    import segno  # noqa: PLC0415 - only needed for QR codes

    return str(segno.make(text, error="m").svg_inline(scale=scale, dark="#111", light="#fff"))


async def _send_event(response: web.StreamResponse, state: dict[str, Any]) -> None:
    """Write one server-sent event holding the state."""
    payload = json.dumps(state, separators=(",", ":"))
    await response.write(f"data: {payload}\n\n".encode())
