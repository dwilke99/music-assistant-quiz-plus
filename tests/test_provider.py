"""The provider serves the companion screen from a real Music Assistant."""

from __future__ import annotations

import asyncio
import json
import sys
from types import SimpleNamespace
from typing import TYPE_CHECKING, Any
from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import make_mocked_request
from music_assistant_models.enums import EventType
from music_assistant_models.media_items import Album, Artist, SearchResults, Track

from music_quiz_plus.game import TrackInfo

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant

TITLE = "Bohemian Rhapsody"


async def _setup(mass: MusicAssistant) -> tuple[str, str]:
    """Load the built-in quiz and this provider; return the quiz instance and the page url."""
    quiz = (await mass.config.setup_provider("music_quiz")).result["instance_id"]
    plus = (await mass.config.setup_provider("music_quiz_plus")).result["instance_id"]
    assert mass.get_provider(quiz) is not None
    assert mass.get_provider(plus) is not None
    return quiz, f"{mass.streams.base_url}/quizplus/tv"


def _answering_state() -> dict[str, object]:
    """Return a public quiz state with a Guess the Song round being answered."""
    return {
        "phase": "answering",
        "quiz_type": "guess_the_song",
        "round_count": 5,
        "join_url": "http://ma.local/join?code=123",
        "players": [{"name": "Dirk", "score": 0, "answered": False}],
        "current_round": {
            "round_index": 0,
            "started_at": 1.0,
            "deadline": 31.0,
            "suggestions": [{"suggestion_id": "a", "label": TITLE}],
        },
    }


async def test_page_and_state(mass: MusicAssistant) -> None:
    """The page loads and the state follows the quiz without giving the title away."""
    quiz_instance, url = await _setup(mass)
    async with aiohttp.ClientSession() as session:
        async with session.get(url) as response:
            assert response.status == 200
            assert "Begleitbildschirm" in await response.text()
        async with session.get(f"{url}/state") as response:
            assert (await response.json())["phase"] == "idle"

        mass.signal_event(
            EventType.PROVIDER_EVENT,
            object_id=quiz_instance,
            data={"event": "game_updated", "state": _answering_state()},
        )
        await asyncio.sleep(0.2)
        async with session.get(f"{url}/state") as response:
            body = await response.text()
        assert json.loads(body)["phase"] == "answering"
        assert TITLE not in body
        async with session.get(f"{url}/join.svg") as response:
            assert response.status == 200
            svg = await response.text()
            # an <img> only shows an SVG file that declares its namespace
            assert svg.startswith("<svg") and 'xmlns="http://www.w3.org/2000/svg"' in svg


async def test_events_stream(mass: MusicAssistant) -> None:
    """The event stream sends the current state and every update of the quiz."""
    quiz_instance, url = await _setup(mass)
    async with aiohttp.ClientSession() as session, session.get(f"{url}/events") as response:
        first = await response.content.readline()
        assert json.loads(first.removeprefix(b"data: "))["phase"] == "idle"
        await response.content.readline()  # blank line ending the event
        mass.signal_event(
            EventType.PROVIDER_EVENT,
            object_id=quiz_instance,
            data={"event": "game_updated", "state": _answering_state()},
        )
        update = await asyncio.wait_for(response.content.readline(), 5)
        assert json.loads(update.removeprefix(b"data: "))["phase"] == "answering"
        assert TITLE.encode() not in update


async def test_wrong_code_is_not_served(mass: MusicAssistant) -> None:
    """Without the right access code the screen is not found."""
    quiz_instance, url = await _setup(mass)
    plus = mass.get_provider("music_quiz_plus")
    assert plus is not None
    await mass.config.save_provider_config(
        "music_quiz_plus", {"access_code": "geheim42"}, instance_id=plus.instance_id
    )
    await asyncio.sleep(0.5)
    base = url.removesuffix("/tv")
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{base}/tv/state") as response:
            assert response.status == 404
        async with session.get(f"{base}/geheim42/state") as response:
            assert response.status == 200


# ---- the games of this plugin ----

SONG = TrackInfo(uri="library://track/1", title="Take On Me", artist="a-ha", year=1985)


def _plus(mass: MusicAssistant) -> Any:
    """Return the loaded provider (the server imports it under its own package)."""
    provider = mass.get_provider("music_quiz_plus")
    assert provider is not None
    return provider


async def test_phone_players_join_and_guess_the_year(mass: MusicAssistant) -> None:
    """A host creates a year game, phones join and answer, the TV follows."""
    _quiz, url = await _setup(mass)
    plus = _plus(mass)
    played: list[tuple[str, str, float]] = []

    async def load_tracks(_uris: list[str]) -> list[TrackInfo]:
        return [SONG]

    async def play_track(player_id: str, uri: str, start: float) -> None:
        played.append((player_id, uri, start))

    with (
        patch.object(plus, "load_tracks", load_tracks),
        patch.object(plus, "play_track", play_track),
        patch.object(plus, "stop_player", AsyncMock()),
    ):
        await plus._host_action(
            "create",
            {
                "mode": "year_guess",
                "sources": ["library://playlist/1"],
                "player_id": "receiver",
                "round_count": 1,
                "auto_advance_seconds": 0,
            },
        )
        for _ in range(50):
            if plus.engine.game and not plus.engine.game.preparing:
                break
            await asyncio.sleep(0.05)
        async with aiohttp.ClientSession() as session:
            async with session.get(f"{url}/play") as response:
                page = await response.text()
                assert "Quiz beitreten" in page
                assert "<!--COMMON_JS-->" not in page
                assert "const ICONS" in page
            async with session.post(f"{url}/play/join", json={"name": "Dirk"}) as response:
                token = (await response.json())["token"]
            await plus._host_action("start", {})
            assert played == [("receiver", SONG.uri, 0.0)]  # no duration: from the start
            async with session.get(f"{url}/state") as response:
                tv = await response.json()
            assert tv["quiz_type"] == "year_guess" and tv["phase"] == "answering"
            assert "Take On Me" not in json.dumps(tv)
            async with session.post(
                f"{url}/play/answer", json={"token": token, "value": 1984}
            ) as response:
                assert response.status == 200
            async with session.get(f"{url}/play/state", params={"token": token}) as response:
                phone = await response.json()
        assert phone["phase"] == "reveal"
        assert phone["you"]["points"] == 700
        assert phone["current_round"]["answer_label"] == "Take On Me – a-ha"
        await plus._host_action("end", {})


async def test_host_page_serves_form_and_options(mass: MusicAssistant) -> None:
    """The page in the app serves the host form and what it can choose from."""
    await _setup(mass)
    plus = _plus(mass)
    page = await plus.handle_page_request(make_mocked_request("GET", "/"), "")
    assert isinstance(page, web.Response)
    assert "Neues Spiel" in page.text
    assert "--primary: #03a9f4" in page.text
    album = Album(item_id="a1", provider="library", name="Test tones", provider_mappings=set())
    album.artists = [
        Artist(item_id="r1", provider="library", name="Tester", provider_mappings=set())
    ]
    with patch.object(mass.music, "search", AsyncMock(return_value=SearchResults(albums=[album]))):
        found = await plus.handle_page_request(
            make_mocked_request("GET", "/api/search?q=Test"), "api/search"
        )
    items = json.loads(found.body)["items"]  # type: ignore[attr-defined]
    assert items == [
        {"uri": "library://album/a1", "name": "Test tones", "kind": "album", "subtitle": "Tester"}
    ]
    qr = await plus.handle_page_request(make_mocked_request("GET", "/tv.svg"), "tv.svg")
    assert 'xmlns="http://www.w3.org/2000/svg"' in qr.text  # type: ignore[attr-defined]
    options = await plus.handle_page_request(
        make_mocked_request("GET", "/api/options"), "api/options"
    )
    data = json.loads(options.body)  # type: ignore[attr-defined]
    assert set(data) == {
        "players",
        "playlists",
        "genres",
        "themes",
        "modes",
        "effects",
        "ai_available",
    }
    assert {m["key"] for m in data["modes"]} >= {"intro_blitz", "lyrics", "who_sings"}
    assert any(t["uri"].endswith("decade/1980") for t in data["themes"])
    state = await plus.handle_page_request(make_mocked_request("GET", "/api/state"), "api/state")
    assert json.loads(state.body)["companion_url"].endswith("/quizplus/tv")  # type: ignore[attr-defined]


async def test_facts_game_needs_an_ai(mass: MusicAssistant) -> None:
    """Without an AI engine the host is told to pick one first."""
    await _setup(mass)
    plus = _plus(mass)
    with pytest.raises(Exception, match="KI"):
        await plus._host_action(
            "create", {"mode": "facts", "sources": ["x"], "player_id": "receiver"}
        )


async def test_builtin_round_moves_to_the_smart_start(mass: MusicAssistant) -> None:
    """A new round of the built-in quiz is moved to the smart start of its song."""
    await _setup(mass)
    plus = _plus(mass)
    track = Track(item_id="1", provider="library", name="Song", provider_mappings=set())
    queue = SimpleNamespace(current_item=SimpleNamespace(media_item=track))
    quiz = SimpleNamespace(_playback_session=SimpleNamespace(queue_id="venue"))
    seek = AsyncMock()
    state = {
        "phase": "answering",
        "answer_duration": 30,
        "current_round": {"round_index": 0, "started_at": 5.0},
    }
    with (
        patch.object(mass.player_queues, "get", return_value=queue),
        patch.object(mass.player_queues, "seek", seek),
        patch.object(plus, "snippet_start_for", AsyncMock(return_value=61.5)),
        patch.object(sys.modules[type(plus).__module__], "BUILTIN_SEEK_DELAY", 0),
    ):
        plus._maybe_move_builtin_round(quiz, state)
        plus._maybe_move_builtin_round(quiz, state)  # the same round only once
        await asyncio.sleep(0.1)
    seek.assert_awaited_once_with("venue", 61)


async def test_clips_are_served_and_themes_load(mass: MusicAssistant) -> None:
    """A made clip is served as WAV under the access code; themes load from the library."""
    _quiz, url = await _setup(mass)
    plus = _plus(mass)
    plus._clip_data["abc"] = b"RIFF0000WAVE"
    async with aiohttp.ClientSession() as session:
        async with session.get(f"{url}/clip/abc/Musikquiz.wav") as response:
            assert response.status == 200
            assert response.content_type == "audio/wav"
            assert await response.read() == b"RIFF0000WAVE"
        async with session.get(f"{url}/clip/nope/Musikquiz.wav") as response:
            assert response.status == 404
    for theme in ("decade/1980", "favorites", "most_played"):
        assert await plus.themes.tracks(theme) == []  # an empty library


async def test_echo_dot_ring_and_button(mass: MusicAssistant) -> None:
    """The ring lights follow the phase, a button press does the next step."""
    await _setup(mass)
    plus = _plus(mass)
    calls: list[tuple[str, str, Any]] = []
    callbacks: list[Any] = []

    async def call_service(domain: str, service: str, data: Any = None, target: Any = None) -> None:
        calls.append((service, (data or {}).get("rgb_color"), target))

    async def subscribe_entities(callback: Any, entity_ids: list[str]) -> Any:
        callbacks.append(callback)
        return lambda: None

    hass = SimpleNamespace(call_service=call_service, subscribe_entities=subscribe_entities)
    settings = {
        "ring_lights": "light.echo_ring, light.other_ring",
        "button_entities": "event.echo_button",
    }
    get_value = plus.config.get_value

    async def load_tracks(_uris: list[str]) -> list[TrackInfo]:
        return [SONG]

    with (
        patch.object(plus, "_hass", return_value=hass),
        patch.object(
            type(plus.config),
            "get_value",
            lambda _self, key, *a: settings.get(key) or get_value(key),
        ),
        patch.object(plus, "load_tracks", load_tracks),
        patch.object(plus, "play_clip", AsyncMock()),
        patch.object(plus, "play_track", AsyncMock()),
        patch.object(plus, "stop_player", AsyncMock()),
    ):
        await plus._host_action(
            "create",
            {"mode": "year_guess", "sources": ["x"], "player_id": "p", "auto_advance_seconds": 0},
        )
        for _ in range(50):
            if plus.engine.game and not plus.engine.game.preparing:
                break
            await asyncio.sleep(0.05)
        await asyncio.sleep(0.05)
        assert calls[-1] == (
            "turn_on",
            [0, 90, 255],
            {"entity_id": ["light.echo_ring", "light.other_ring"]},
        )
        assert len(callbacks) == 1
        plus.engine.join("Dirk")
        callbacks[0]({"c": {"event.echo_button": {"+": {"s": "2026-12-15T12:00:00"}}}})
        await asyncio.sleep(0.05)
        assert plus.engine.game.phase == "answering"
        assert calls[-1][1] == [255, 150, 0]
        callbacks[0]({"c": {"event.echo_button": {"+": {"s": "again"}}}})  # bounces
        await asyncio.sleep(0.05)
        assert plus.engine.game.phase == "answering"
        await plus._host_action("end", {})
        await asyncio.sleep(0.05)
        assert calls[-1][0] == "turn_off"
