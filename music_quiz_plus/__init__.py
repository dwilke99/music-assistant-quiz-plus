"""
Musikquiz Plus: additions to the Music Quiz of Music Assistant.

A community provider that runs next to the built-in ``music_quiz`` plugin:

- **Begleitbildschirm** (companion screen) for a TV. It follows the running quiz, the built-in
  one or one of this plugin, and never shows the song or the answer options of the built-in
  quiz before the reveal. See ``companion.py``.
- **Intelligenter Ausschnitt** (smart snippet): a round starts at a recognisable part of the
  song, chosen from Music Assistant's audio analysis. See ``snippet.py``. It is used by the
  games of this plugin and, optionally, moves the built-in quiz to that part as well.
- **Own games** (``game.py``): *Jahr raten*, *Hintergrundfragen*, *Wer singt das?*,
  *Intro-Blitz*, *Verfremdet* and *Lyrics ergänzen*, also in teams, with songs of playlists,
  genres or themes of the library (``themes.py``).
- **Clips**: the games play the part of a song the players guess as a short audio file of this
  plugin, so a TV or receiver shows no title. Effects are applied to it by ffmpeg.
- **Echo Dots** (optional, through the Home Assistant provider): ring lights show the phase of
  the game, a button entity does the next step.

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
      /quizplus/<code>/play/ready   POST {token}, ready for the next round
      /quizplus/<code>/clip/<id>/Musikquiz.wav   a clip the player plays
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import hmac
import io
import json
import secrets
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from music_assistant.controllers.webserver.helpers.auth_middleware import (
    current_user,
    impersonated_user,
)
from music_assistant.helpers.audio import create_streaming_wave_header
from music_assistant.helpers.plugin_engines import (
    create_ai_engine_config_entries,
    resolve_ai_engine_setting,
)
from music_assistant.helpers.uri import parse_uri
from music_assistant.models.music_provider import MusicProvider
from music_assistant.models.plugin import PluginProvider
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import (
    AlbumType,
    ConfigEntryType,
    ContentType,
    EventType,
    ExternalID,
    MediaType,
    PlaybackState,
    QueueOption,
)
from music_assistant_models.media_items import (
    Album,
    Artist,
    AudioFormat,
    Genre,
    Playlist,
    Track,
)

from .companion import build_companion_state
from .effects import EFFECTS
from .game import (
    AI_MODES,
    MODE_LABELS,
    AnswerStyle,
    Clip,
    Difficulty,
    GameConfig,
    GameError,
    GameMode,
    QuizEngine,
    TrackInfo,
)
from .guessing import TypoTolerance
from .hints import HintSpeed
from .snippet import SnippetMode, SongAnalysis, choose_start
from .themes import THEME_PREFIX, ThemeLoader, theme_options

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
CONF_RING_LIGHTS: Final = "ring_lights"
CONF_BUTTON_ENTITIES: Final = "button_entities"
HASS_DOMAIN: Final = "hass"
# ring light color per phase of a game
RING_COLORS: Final = {
    "lobby": (0, 90, 255),
    "listening": (150, 0, 255),
    "answering": (255, 150, 0),
    "reveal": (0, 210, 90),
    "finished": (255, 255, 255),
}
RING_BRIGHTNESS: Final = 180
BUTTON_DEBOUNCE: Final = 1.5
CLIP_FORMAT: Final = AudioFormat(
    content_type=ContentType.PCM_S16LE, sample_rate=44100, bit_depth=16, channels=2
)
# the loudness of every clip in LUFS, the default target of Music Assistant
CLIP_LOUDNESS: Final = -14
# how long to wait for the player to start a clip, and how often to look
START_CHECK_SECONDS: Final = 8.0
START_CHECK_STEP: Final = 0.5
# clips kept in memory: the running round's, the next one's and a few before
MAX_CLIPS: Final = 4
CLIP_FILE: Final = "Musikquiz.wav"
NO_CODE_SEGMENT: Final = "tv"
KEEPALIVE_SECONDS: Final = 15.0
SEARCH_LIMIT: Final = 8
# how long one song may take to find its release year
YEAR_LOOKUP_SECONDS: Final = 8
# wrong answers from the music providers: how long to wait, how many songs and artists
RELATED_LOOKUP_SECONDS: Final = 6
RELATED_LIMIT: Final = 24
RELATED_ARTISTS: Final = 6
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
        # clips by id, and the task making each clip by (uri, clip)
        self._clip_data: dict[str, bytes] = {}
        self._clip_tasks: dict[tuple[str, Clip], asyncio.Task[str]] = {}
        self._ring_phase: str | None = None
        self._button_unsubscribe: Callable[[], None] | None = None
        self._button_pressed_at = 0.0
        self.themes = ThemeLoader(self)
        self.engine = QuizEngine(MassBackend(self), self._on_game_change)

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
            ConfigEntry(
                key=CONF_RING_LIGHTS,
                type=ConfigEntryType.STRING,
                required=False,
                default_value="",
                advanced=True,
            ),
            ConfigEntry(
                key=CONF_BUTTON_ENTITIES,
                type=ConfigEntryType.STRING,
                required=False,
                default_value="",
                advanced=True,
            ),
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
        self.mass.create_task(self._ensure_button())
        self.logger.info("Begleitbildschirm: %s", self.companion_url)

    async def unload(self, is_removed: bool = False) -> None:
        """Stop serving, end a running game and close the open event streams."""
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        if self._button_unsubscribe is not None:
            with contextlib.suppress(Exception):
                self._button_unsubscribe()
            self._button_unsubscribe = None
        await self.engine.end()
        for task in self._clip_tasks.values():
            task.cancel()
        self._clip_tasks.clear()
        self._clip_data.clear()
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
                if source_uri.startswith(THEME_PREFIX):
                    tracks = await self.themes.tracks(source_uri.removeprefix(THEME_PREFIX))
                else:
                    media_type, provider, item_id = await parse_uri(source_uri)
                    item = await self.mass.music.get_item(
                        media_type=media_type,
                        item_id=item_id,
                        provider_instance_id_or_domain=provider,
                        allow_update_metadata=False,
                    )
                    tracks = [track async for track in self._iter_tracks(item)]
                for track in tracks:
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

    async def find_year(self, track: Track) -> int | None:
        """
        Look up the release year of a track that came without one.

        First the full track with its album, as a playlist of a music service often lists its
        tracks without album years; then MusicBrainz by ISRC and by artist and title, like the
        built-in Music Quiz does.
        """
        with contextlib.suppress(Exception):
            async with asyncio.timeout(YEAR_LOOKUP_SECONDS):
                full = await self.mass.music.tracks.get(
                    track.item_id, track.provider, allow_update_metadata=False
                )
                if year := release_year(full):
                    return year
                track = full
        musicbrainz = self.mass.metadata.musicbrainz
        if musicbrainz is None:
            return None
        years: list[int] = []
        with contextlib.suppress(Exception):
            async with asyncio.timeout(YEAR_LOOKUP_SECONDS):
                if isrc := track.get_external_id(ExternalID.ISRC):
                    if year := await musicbrainz.get_release_year_by_isrc(isrc):
                        years.append(year)
                if not years and track.artists and track.name:
                    name = track.artists[0].name
                    if year := await musicbrainz.get_release_year_by_track_name(name, track.name):
                        years.append(year)
        current_year = time.gmtime().tm_year
        valid = [year for year in years if 1900 <= year <= current_year]
        return min(valid) if valid else None

    async def related_tracks(self, track: Track, similar: bool) -> list[TrackInfo]:
        """
        Return songs for wrong answers: of the same artist, or similar songs and artists.

        Like the built-in Music Quiz, hard games take similar tracks and the top tracks of
        similar artists, which the music providers know; others search the artist's name.
        """
        found: list[Track] = []
        if similar:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(RELATED_LOOKUP_SECONDS):
                    found += await self.mass.music.tracks.similar_tracks(
                        item_id=track.item_id,
                        provider_instance_id_or_domain=track.provider,
                        limit=RELATED_LIMIT,
                    )
            if track.artists:
                artist = track.artists[0]
                with contextlib.suppress(Exception):
                    async with asyncio.timeout(RELATED_LOOKUP_SECONDS):
                        artists = await self.mass.music.artists.similar_artists(
                            item_id=artist.item_id,
                            provider_instance_id_or_domain=artist.provider,
                            limit=RELATED_ARTISTS,
                        )
                        for other in artists:
                            top = await self.mass.music.artists.top_tracks(
                                item_id=other.item_id,
                                provider_instance_id_or_domain=other.provider,
                                limit=None,
                            )
                            if top:
                                found.append(top[0])
        elif track.artists:
            with contextlib.suppress(Exception):
                async with asyncio.timeout(RELATED_LOOKUP_SECONDS):
                    result = await self.mass.music.search(
                        track.artists[0].name, [MediaType.TRACK], limit=RELATED_LIMIT
                    )
                    found += [
                        item
                        for item in result.tracks
                        if isinstance(item, Track) and item.artist_str == track.artist_str
                    ]
        return [
            TrackInfo(uri=item.uri or "", title=item.name, artist=item.artist_str)
            for item in found
            if item.name and item.uri != track.uri
        ]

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

    async def play_clip(self, player_id: str, uri: str, clip: Clip) -> None:
        """Play a clip of a track on a player, as an audio file without the track's title."""
        clip_id = await self.clip_id(uri, clip)
        url = f"{self.companion_url}/clip/{clip_id}/{CLIP_FILE}"
        with system_auth_context():
            await self._start_and_check(player_id, url)

    async def _start_and_check(self, player_id: str, url: str) -> None:
        """Play a URL and make sure the player started; try once more when it did not."""
        queues = self.mass.player_queues
        for attempt in range(2):
            queue = queues.get_active_queue(player_id)
            await queues.play_media(
                queue.queue_id if queue else player_id, url, option=QueueOption.REPLACE
            )
            for _ in range(int(START_CHECK_SECONDS / START_CHECK_STEP)):
                await asyncio.sleep(START_CHECK_STEP)
                player = self.mass.players.get_player(player_id)
                if player is None or player.playback_state == PlaybackState.PLAYING:
                    return
            self.logger.warning(
                "%s did not start playing the clip (try %s)", player_id, attempt + 1
            )
        raise GameError("Der Player startet die Wiedergabe nicht.")

    async def playable(self, uri: str) -> bool:
        """Return whether a music service gives a stream of a track right now."""
        with system_auth_context():
            track = self._tracks.get(uri) or await self.mass.music.get_item_by_uri(uri)
            if not isinstance(track, Track):
                return False
            for mapping in track.provider_mappings:
                provider = self.mass.get_provider(mapping.provider_instance)
                if not mapping.available or not isinstance(provider, MusicProvider):
                    continue
                if not provider.available:
                    continue
                try:
                    await provider.get_stream_details(mapping.item_id, MediaType.TRACK)
                    return True
                except Exception as err:  # noqa: BLE001 - the next service may stream it
                    self.logger.debug("No stream of %s at %s: %s", uri, provider.domain, err)
        return False

    async def clip_id(self, uri: str, clip: Clip) -> str:
        """Return the id of a clip, making it when it is not made or being made yet."""
        key = (uri, clip)
        task = self._clip_tasks.get(key)
        if task is None or (task.done() and (task.cancelled() or task.exception())):
            task = asyncio.create_task(self._render_clip(uri, clip))
            self._clip_tasks[key] = task
            while len(self._clip_tasks) > MAX_CLIPS:
                old_key = next(iter(self._clip_tasks))
                old = self._clip_tasks.pop(old_key)
                if old.done() and not old.cancelled() and not old.exception():
                    self._clip_data.pop(old.result(), None)
                else:
                    old.cancel()
        return await asyncio.shield(task)

    async def _render_clip(self, uri: str, clip: Clip) -> str:
        """Make a clip of a track as a WAV file in memory; return its id."""
        with system_auth_context():
            track = self._tracks.get(uri) or await self.mass.music.get_item_by_uri(uri)
            if not isinstance(track, Track):
                raise GameError("Kein Song.")
            streamdetails = None
            for mapping in sorted(
                track.provider_mappings, key=lambda m: m.quality or 0, reverse=True
            ):
                provider = self.mass.get_provider(mapping.provider_instance)
                if not mapping.available or not isinstance(provider, MusicProvider):
                    continue
                if not provider.available:
                    continue
                try:
                    streamdetails = await provider.get_stream_details(
                        mapping.item_id, MediaType.TRACK
                    )
                    break
                except Exception as err:
                    self.logger.debug("No stream of %s at %s: %s", uri, provider.domain, err)
            if streamdetails is None:
                raise GameError("Der Song lässt sich nicht abspielen.")
            seek = int(clip.start)
            trim = [f"start={clip.start - seek:.2f}"] if clip.start - seek >= 0.01 else []
            if clip.duration:
                trim.append(f"duration={clip.duration:.2f}")
            filters = [f"atrim={':'.join(trim)}", "asetpts=PTS-STARTPTS"] if trim else []
            chunks = [
                chunk
                async for chunk in self.mass.streams.audio.get_media_stream(
                    streamdetails, CLIP_FORMAT, seek_position=seek, filter_params=filters
                )
            ]
        pcm = b"".join(chunks)
        if not pcm:
            raise GameError("Der Ausschnitt ist leer.")
        # the effect and the fades go on the cut PCM in a pass of their own, so they work
        # alike whatever rate and format the music service streams in
        pcm = await shape_clip(pcm, clip)
        if not pcm:
            raise GameError("Der Ausschnitt ist leer.")
        clip_id = secrets.token_urlsafe(12)
        self._clip_data[clip_id] = create_streaming_wave_header(CLIP_FORMAT, len(pcm)) + pcm
        return clip_id

    async def get_lyrics(self, uri: str) -> str | None:
        """Return the synced lyrics (LRC) of a track, None without."""
        track = self._tracks.get(uri)
        if track is None:
            return None
        with system_auth_context():
            _lyrics, lrc = await self.mass.metadata.get_track_lyrics(track)
        return lrc or None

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

    def _on_game_change(self) -> None:
        """Push a change of a game of this plugin to the screens and the ring lights."""
        self._broadcast()
        game = self.engine.game
        phase = game.phase.value if game is not None else None
        if phase != self._ring_phase:
            self._ring_phase = phase
            self.mass.create_task(self._set_ring_lights(phase))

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
            ("POST", "play/ready"): self._post_ready,
        }
        if request.method in ("GET", "HEAD") and sub_path.startswith("clip/"):
            return self._get_clip(sub_path.split("/")[1] if sub_path.count("/") else "")
        handler = handlers.get((request.method, sub_path))
        if handler is None:
            return web.Response(status=404)
        return await handler(request)

    def _get_clip(self, clip_id: str) -> web.StreamResponse:
        """Return a clip as a WAV file."""
        data = self._clip_data.get(clip_id)
        if data is None:
            return web.Response(status=404)
        return web.Response(
            body=data, content_type="audio/wav", headers={"Cache-Control": "no-store"}
        )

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
            team = body.get("team")
            token = self.engine.join(
                str(body.get("name") or ""),
                body.get("token") or None,
                int(team) if isinstance(team, int | str) and str(team).isdigit() else None,
            )
        except GameError as err:
            return _json({"error": str(err)}, status=400)
        return _json({"token": token})

    async def _post_answer(self, request: web.Request) -> web.StreamResponse:
        """Take a player's answer."""
        body = await _read_json(request)
        try:
            await self.engine.answer(str(body.get("token") or ""), body.get("value"))
        except GameError as err:
            return _json({"error": str(err) or "Ungültige Antwort."}, status=400)
        return _json({"ok": True})

    async def _post_ready(self, request: web.Request) -> web.StreamResponse:
        """Mark a player ready for the next round."""
        body = await _read_json(request)
        try:
            await self.engine.ready(str(body.get("token") or ""))
        except GameError as err:
            return _json({"error": str(err)}, status=400)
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

    # ---- Echo Dots (through Home Assistant) ----

    def _hass(self) -> Any | None:
        """Return the client of the loaded Home Assistant provider, if any."""
        provider = self.mass.get_provider(HASS_DOMAIN)
        client = getattr(provider, "hass", None)
        return client if client is not None and getattr(client, "connected", False) else None

    def _entities(self, key: str, domain: str | None = None) -> list[str]:
        """Return the entity ids of a setting, a list separated by commas or spaces."""
        raw = str(self.config.get_value(key) or "")
        ids = [part.strip() for part in raw.replace(",", " ").split() if "." in part]
        return [e for e in ids if domain is None or e.startswith(f"{domain}.")]

    async def _set_ring_lights(self, phase: str | None) -> None:
        """Show the phase of the game on the ring lights, off without a game."""
        lights = self._entities(CONF_RING_LIGHTS, "light")
        hass = self._hass() if lights else None
        if hass is None:
            return
        try:
            if phase is None or phase not in RING_COLORS:
                await hass.call_service("light", "turn_off", target={"entity_id": lights})
            else:
                await hass.call_service(
                    "light",
                    "turn_on",
                    {"rgb_color": list(RING_COLORS[phase]), "brightness": RING_BRIGHTNESS},
                    target={"entity_id": lights},
                )
        except Exception as err:
            self.logger.debug("Could not set the ring lights: %s", err)

    async def _ensure_button(self) -> None:
        """Follow the button entities of the settings, once Home Assistant is there."""
        if self._button_unsubscribe is not None:
            return
        buttons = self._entities(CONF_BUTTON_ENTITIES)
        hass = self._hass() if buttons else None
        if hass is None:
            return
        try:
            self._button_unsubscribe = await hass.subscribe_entities(self._on_button, buttons)
        except Exception as err:
            self.logger.debug("Could not follow the buttons: %s", err)

    def _on_button(self, event: dict[str, Any]) -> None:
        """Do the next step of the game when a button entity changes its state."""
        changes = event.get("c") if isinstance(event, dict) else None
        if not isinstance(changes, dict):
            return
        pressed = any(
            isinstance(change, dict) and "s" in (change.get("+") or {})
            for change in changes.values()
        )
        now = time.monotonic()
        if not pressed or now - self._button_pressed_at < BUTTON_DEBOUNCE:
            return
        self._button_pressed_at = now
        self.mass.create_task(self._proceed())

    async def _proceed(self) -> None:
        """Do the next step of the game, if one is running."""
        with contextlib.suppress(GameError):
            await self.engine.proceed()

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
        if request.method == "GET" and path == "api/search":
            return _json(await self._search_sources(request.query.get("q", "")))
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
        genres = []
        with contextlib.suppress(Exception):
            genres = [
                {"uri": genre.uri, "name": genre.name}
                for genre in await self.mass.music.genres.library_items(limit=500)
            ]
        engine = await resolve_ai_engine_setting(self.mass, self.config.get_value(CONF_AI_ENGINE))
        return {
            "players": sorted(players, key=lambda p: p["name"].casefold()),
            "playlists": sorted(playlists, key=lambda p: p["name"].casefold()),
            "genres": sorted(genres, key=lambda g: g["name"].casefold()),
            "themes": await theme_options(),
            "modes": [
                {"key": mode.value, "label": label, "needs_ai": mode in AI_MODES}
                for mode, label in MODE_LABELS.items()
            ],
            "effects": [{"key": e.key, "label": e.label} for e in EFFECTS.values()],
            "ai_available": engine is not None,
        }

    async def _search_sources(self, query: str) -> dict[str, Any]:
        """Return playlists, albums and artists of the library and the music services."""
        query = query.strip()[:100]
        if len(query) < 2:
            return {"items": []}
        results = await self.mass.music.search(
            query,
            [MediaType.PLAYLIST, MediaType.ALBUM, MediaType.ARTIST],
            limit=SEARCH_LIMIT,
        )
        items: list[dict[str, str]] = []
        for kind, found in (
            ("playlist", results.playlists),
            ("album", results.albums),
            ("artist", results.artists),
        ):
            for item in found:
                if not item.uri:
                    continue
                artists = getattr(item, "artists", None) or []
                subtitle = ", ".join(a.name for a in artists if getattr(a, "name", None))
                if kind == "playlist":
                    subtitle = getattr(item, "owner", None) or ""
                items.append(
                    {"uri": item.uri, "name": item.name, "kind": kind, "subtitle": subtitle}
                )
        return {"items": items}

    async def _host_action(self, action: str, body: dict[str, Any]) -> None:
        """Run an action of the host."""
        if action == "create":
            await self.engine.create(await self._game_config(body))
            await self._ensure_button()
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
        needs_ai = mode in AI_MODES or any("one_hit" in uri for uri in sources)
        if needs_ai:
            engine = await resolve_ai_engine_setting(
                self.mass, self.config.get_value(CONF_AI_ENGINE)
            )
            if engine is None:
                raise GameError(
                    f"Für „{MODE_LABELS[mode] if mode in AI_MODES else 'One-Hit-Wonder'}“ "
                    "zuerst in den Plugin-Einstellungen eine KI wählen."
                )
        effects = body.get("effects")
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
            teams=int(body.get("teams") or 0),
            difficulty=Difficulty(str(body.get("difficulty") or Difficulty.NORMAL)),
            answer_style=AnswerStyle(str(body.get("answer_style") or AnswerStyle.CHOICE)),
            option_count=int(body.get("option_count") or 4),
            hint_speed=HintSpeed(str(body.get("hint_speed") or HintSpeed.NORMAL)),
            typo_tolerance=TypoTolerance(str(body.get("typo_tolerance") or TypoTolerance.NORMAL)),
            **(
                {"effects": tuple(str(e) for e in effects)}
                if isinstance(effects, list) and effects
                else {}
            ),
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

    async def play_clip(self, player_id: str, track: TrackInfo, clip: Clip) -> None:
        """Play a part of the song, without its title showing on the player."""
        await self._provider.play_clip(player_id, track.uri, clip)

    async def prepare_clip(self, track: TrackInfo, clip: Clip) -> None:
        """Make a clip ready ahead of its round."""
        await self._provider.clip_id(track.uri, clip)

    async def play(self, player_id: str, track: TrackInfo, start_position: float) -> None:
        """Play the song on the player from the position."""
        await self._provider.play_track(player_id, track.uri, start_position)

    async def get_lyrics(self, track: TrackInfo) -> str | None:
        """Return the synced lyrics of the song."""
        return await self._provider.get_lyrics(track.uri)

    async def stop(self, player_id: str) -> None:
        """Stop the player."""
        await self._provider.stop_player(player_id)

    async def playable(self, track: TrackInfo) -> bool:
        """Return whether the music service gives a stream of the song right now."""
        return await self._provider.playable(track.uri)

    async def related_tracks(self, track: TrackInfo, similar: bool) -> list[TrackInfo]:
        """Return songs of the same artist, or similar songs and artists when similar is true."""
        full_track = self._provider._tracks.get(track.uri)
        if full_track is None:
            return []
        return await self._provider.related_tracks(full_track, similar)

    async def find_year(self, track: TrackInfo) -> int | None:
        """Look up the release year of a song that came without one."""
        full_track = self._provider._tracks.get(track.uri)
        if full_track is None:
            return None
        return await self._provider.find_year(full_track)

    async def ai_query(self, prompt: str) -> str:
        """Return the answer of the AI engine."""
        return await self._provider.ai_query(prompt)


def clip_shaping_filters(clip: Clip) -> list[str]:
    """Return the ffmpeg filters that put the effect, the loudness and the fades on a clip."""
    # every clip as loud as the others, at the loudness Music Assistant normalizes songs to
    filters = [*clip.filters, f"loudnorm=I={CLIP_LOUDNESS}:TP=-1.5:LRA=11"]
    if clip.fade_in > 0:
        filters.append(f"afade=t=in:d={clip.fade_in:.2f}")
    if clip.fade_out > 0:
        # a fade at the end without knowing the length: reversed, faded in, reversed back
        filters.extend(["areverse", f"afade=t=in:d={clip.fade_out:.2f}", "areverse"])
    return filters


async def shape_clip(pcm: bytes, clip: Clip) -> bytes:
    """Return the PCM of a clip with its effect and fades, through ffmpeg."""
    filters = clip_shaping_filters(clip)
    if not filters:
        return pcm
    raw = ["-f", "s16le", "-ar", str(CLIP_FORMAT.sample_rate), "-ac", "2"]
    process = await asyncio.create_subprocess_exec(
        "ffmpeg",
        "-hide_banner",
        "-loglevel",
        "error",
        *raw,
        "-i",
        "pipe:0",
        "-af",
        ",".join(filters),
        *raw,
        "pipe:1",
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    out, err = await process.communicate(pcm)
    if process.returncode != 0:
        raise GameError(
            f"Der Effekt ließ sich nicht anwenden: {err.decode(errors='replace')[:200]}"
        )
    return out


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


@functools.cache
def _page(name: str) -> str:
    """Return a page of the web folder with the shared style and script put in."""
    page = (WEB_DIR / name).read_text(encoding="utf-8")
    style = (WEB_DIR / "quiz.css").read_text(encoding="utf-8")
    script = (WEB_DIR / "common.js").read_text(encoding="utf-8")
    return page.replace("<!--QUIZ_CSS-->", f"<style>\n{style}</style>").replace(
        "<!--COMMON_JS-->", f"<script>\n{script}</script>"
    )


async def _file(name: str) -> web.StreamResponse:
    """Return a page of the web folder."""
    page = await asyncio.to_thread(_page, name)
    return web.Response(text=page, content_type="text/html", headers={"Cache-Control": "no-cache"})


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

    # served as a file for <img>: it needs the SVG namespace, which svg_inline() leaves out
    out = io.BytesIO()
    segno.make(text, error="m").save(
        out, kind="svg", scale=scale, dark="#111", light="#fff", xmldecl=False
    )
    return out.getvalue().decode()


async def _send_event(response: web.StreamResponse, state: dict[str, Any]) -> None:
    """Write one server-sent event holding the state."""
    payload = json.dumps(state, separators=(",", ":"))
    await response.write(f"data: {payload}\n\n".encode())
