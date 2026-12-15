"""The provider serves the companion screen from a real Music Assistant."""

from __future__ import annotations

import asyncio
import json
from typing import TYPE_CHECKING

import aiohttp
from music_assistant_models.enums import EventType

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
            assert "<svg" in await response.text()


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
