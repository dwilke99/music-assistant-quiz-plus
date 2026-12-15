"""
Musikquiz Plus: additions to the Music Quiz of Music Assistant.

A community provider that runs next to the built-in ``music_quiz`` plugin. Its first part is
the companion screen (Begleitbildschirm): a page for a TV that follows the running quiz and
shows the round, the countdown, who has answered and the scores, but never the song title or
the answer options while a round is answered. It is meant to run on a TV whose own player
would give the song away, while the audio plays on another player (e.g. an AV receiver).

The screen is served by the stream server of Music Assistant (port 8097 by default), which
the devices on the network can reach without signing in, because a TV browser can not sign in
to Music Assistant. It only serves the whitelisted state of ``companion.py``. An optional
access code keeps it to those who know it.

Routes (``<code>`` is the access code, or ``tv`` when none is set)::

    /quizplus/<code>            the companion page
    /quizplus/<code>/state      the current companion state (JSON)
    /quizplus/<code>/events     the companion state as server-sent events
    /quizplus/<code>/join.svg   the QR code of the quiz's join link
"""

from __future__ import annotations

import asyncio
import contextlib
import hmac
import html
import json
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Final

from aiohttp import web
from music_assistant_models.config_entries import ConfigEntry
from music_assistant_models.enums import ConfigEntryType, EventType

from music_assistant.models.plugin import PluginProvider

from .companion import build_companion_state

if TYPE_CHECKING:
    from collections.abc import Callable

    from music_assistant_models.config_entries import ProviderConfig
    from music_assistant_models.enums import ProviderFeature
    from music_assistant_models.event import MassEvent
    from music_assistant_models.provider import ProviderManifest

    from music_assistant.mass import MusicAssistant
    from music_assistant.models import ProviderInstanceType

QUIZ_DOMAIN: Final = "music_quiz"
ROUTE_ROOT: Final = "/quizplus"
CONF_ACCESS_CODE: Final = "access_code"
CONF_SHOW_OPTIONS: Final = "show_options"
NO_CODE_SEGMENT: Final = "tv"
KEEPALIVE_SECONDS: Final = 15.0
WEB_DIR: Final = Path(__file__).parent / "web"

SUPPORTED_FEATURES: set[ProviderFeature] = set()


async def setup(
    mass: MusicAssistant, manifest: ProviderManifest, config: ProviderConfig
) -> ProviderInstanceType:
    """Initialize the provider instance with the given configuration."""
    return MusicQuizPlus(mass, manifest, config, SUPPORTED_FEATURES)


class MusicQuizPlus(PluginProvider):
    """Companion screen and further additions for the built-in Music Quiz."""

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
        self._listeners: set[asyncio.Queue[dict[str, Any]]] = set()
        # the last public state of the built-in quiz, None without a game
        self._public_state: dict[str, Any] | None = None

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
        )

    @property
    def route_segment(self) -> str:
        """Return the path segment of the companion page: the access code, or 'tv'."""
        code = str(self.config.get_value(CONF_ACCESS_CODE) or "").strip()
        return code if code.isalnum() else NO_CODE_SEGMENT

    @property
    def companion_url(self) -> str:
        """Return the address of the companion page on the stream server."""
        return f"{self.mass.streams.base_url}{ROUTE_ROOT}/{self.route_segment}"

    async def loaded_in_mass(self) -> None:
        """Start following the quiz and serve the companion page."""
        self._unsubscribers.append(
            self.mass.subscribe(self._on_provider_event, EventType.PROVIDER_EVENT)
        )
        self._unsubscribers.append(
            self.mass.streams.register_dynamic_route(f"{ROUTE_ROOT}/*", self._handle_request)
        )
        await self._refresh_public_state()
        self.logger.info("Begleitbildschirm: %s", self.companion_url)

    async def unload(self, is_removed: bool = False) -> None:
        """Stop serving the page and close the open event streams."""
        for unsubscribe in self._unsubscribers:
            unsubscribe()
        self._unsubscribers.clear()
        for listener in list(self._listeners):
            listener.put_nowait({"phase": "closed"})
        await super().unload(is_removed)

    # ---- following the built-in quiz ----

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
        elif data.get("event") == "game_removed":
            self._public_state = None
        else:
            return
        self._broadcast()

    def companion_state(self) -> dict[str, Any]:
        """Return the state the companion screen shows now."""
        return build_companion_state(
            self._public_state,
            now=time.time(),
            show_options=bool(self.config.get_value(CONF_SHOW_OPTIONS)),
        )

    def _broadcast(self) -> None:
        """Send the current companion state to every open event stream."""
        state = self.companion_state()
        for listener in list(self._listeners):
            if listener.full():
                with contextlib.suppress(asyncio.QueueEmpty):
                    listener.get_nowait()
            listener.put_nowait(state)

    async def handle_page_request(self, request: web.Request, path: str) -> web.StreamResponse:
        """Serve the page in the app's menu: where to open the companion screen."""
        url = self.companion_url
        import segno  # noqa: PLC0415

        qr = segno.make(url, error="m").svg_inline(scale=6, dark="#111", light="#fff")
        safe_url = html.escape(url)
        return web.Response(
            text=(
                "<!doctype html><html lang='de'><meta charset='utf-8'>"
                "<meta name='viewport' content='width=device-width,initial-scale=1'>"
                "<title>Musikquiz Plus</title>"
                "<body style='font-family:system-ui;max-width:40rem;margin:2rem auto;padding:0 1rem'>"
                "<h1>Musikquiz Plus</h1>"
                "<p>Öffne diese Adresse im Browser des Fernsehers, am besten als Lesezeichen. "
                "Der Bildschirm folgt dann automatisch jedem laufenden Musikquiz.</p>"
                f"<p style='font-size:1.4rem'><a href='{safe_url}' target='_blank'>{safe_url}</a></p>"
                f"<div style='width:14rem'>{qr}</div>"
                "<p>Damit der Fernseher den Titel nicht selbst einblendet, spielt die Musik "
                "über einen anderen Player, zum Beispiel den Receiver (Venue-Modus).</p>"
                "</body></html>"
            ),
            content_type="text/html",
        )

    # ---- web ----

    async def _handle_request(self, request: web.Request) -> web.StreamResponse:
        """Serve the routes under /quizplus/<code>/."""
        parts = request.path.removeprefix(ROUTE_ROOT).strip("/").split("/")
        if not parts or not hmac.compare_digest(parts[0], self.route_segment):
            return web.Response(status=404)
        sub_path = "/".join(parts[1:])
        if request.method != "GET":
            return web.Response(status=405)
        if sub_path == "":
            return web.FileResponse(
                WEB_DIR / "companion.html", headers={"Cache-Control": "no-cache"}
            )
        if sub_path == "state":
            if self._public_state is None:
                await self._refresh_public_state()
            return web.json_response(self.companion_state(), headers={"Cache-Control": "no-store"})
        if sub_path == "events":
            return await self._serve_events(request)
        if sub_path == "join.svg":
            return self._serve_join_qr()
        return web.Response(status=404)

    async def _serve_events(self, request: web.Request) -> web.StreamResponse:
        """Stream the companion state as server-sent events until the screen goes away."""
        response = web.StreamResponse(
            headers={
                "Content-Type": "text/event-stream",
                "Cache-Control": "no-store",
                "X-Accel-Buffering": "no",
            }
        )
        await response.prepare(request)
        listener: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=1)
        self._listeners.add(listener)
        try:
            await _send_event(response, self.companion_state())
            while True:
                try:
                    state = await asyncio.wait_for(listener.get(), KEEPALIVE_SECONDS)
                except TimeoutError:
                    await response.write(b": keepalive\n\n")
                    continue
                if state.get("phase") == "closed":
                    break
                await _send_event(response, state)
        except (ConnectionResetError, asyncio.CancelledError):
            pass
        finally:
            self._listeners.discard(listener)
        return response

    def _serve_join_qr(self) -> web.Response:
        """Return the join link of the running quiz as a QR code."""
        join_url = (self._public_state or {}).get("join_url")
        if not join_url:
            return web.Response(status=404)
        import segno  # noqa: PLC0415 - only needed for the lobby

        svg = segno.make(join_url, error="m").svg_inline(scale=10, dark="#111", light="#fff")
        return web.Response(text=svg, content_type="image/svg+xml")


async def _send_event(response: web.StreamResponse, state: dict[str, Any]) -> None:
    """Write one server-sent event holding the state."""
    payload = json.dumps(state, separators=(",", ":"))
    await response.write(f"data: {payload}\n\n".encode())
