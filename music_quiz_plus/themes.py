"""
Theme rounds: songs of the library picked by a theme instead of a playlist.

A theme is a source of the form ``quizplus://theme/<theme>``:

- ``decade/1980``: songs released in the 1980s
- ``favorites`` or ``favorites/<user id>``: the liked songs of the host or of another user
- ``most_played``: the songs played most often
- ``one_hit_wonders``: songs the AI knows as the one big hit of their artist

Genres need no theme: the host picks a genre of the library as a source.
"""

from __future__ import annotations

import contextlib
import random
import time
from typing import TYPE_CHECKING, Any, Final

from music_assistant.controllers.webserver.helpers.auth_middleware import current_user
from music_assistant_models.enums import SortDirection, SortField
from music_assistant_models.media_items import Track

from .ai_questions import SongFacts, build_one_hit_prompt, parse_one_hit

if TYPE_CHECKING:
    from music_assistant.mass import MusicAssistant

THEME_PREFIX: Final = "quizplus://theme/"
PAGE_SIZE: Final = 500
# the most library songs looked through for a decade
MAX_SCANNED: Final = 10000
THEME_LIMIT: Final = 300
ONE_HIT_CANDIDATES: Final = 300
ONE_HIT_BATCH: Final = 50
FIRST_DECADE: Final = 1950


async def theme_options(mass: MusicAssistant) -> list[dict[str, str]]:
    """Return the themes the host can pick, with their labels."""
    options = [
        {"uri": f"{THEME_PREFIX}decade/{decade}", "name": f"{str(decade)[2:]}er"}
        for decade in range(FIRST_DECADE, time.gmtime().tm_year + 1, 10)
    ]
    options.append({"uri": f"{THEME_PREFIX}favorites", "name": "Meine Lieblingssongs"})
    users: list[Any] = []
    with contextlib.suppress(Exception):
        users = await mass.webserver.auth.list_users()
    host = current_user.get()
    for user in users:
        if host is not None and user.user_id == host.user_id or not user.enabled:
            continue
        name = user.display_name or user.username
        options.append(
            {"uri": f"{THEME_PREFIX}favorites/{user.user_id}", "name": f"Lieblingssongs {name}"}
        )
    options.append({"uri": f"{THEME_PREFIX}most_played", "name": "Meistgespielt"})
    options.append({"uri": f"{THEME_PREFIX}one_hit_wonders", "name": "One-Hit-Wonder (KI)"})
    return options


class ThemeLoader:
    """Loads the songs of a theme from the library."""

    def __init__(self, provider: Any) -> None:
        """
        Initialize the loader.

        :param provider: The Musikquiz Plus provider, for Music Assistant and its AI.
        """
        self._provider = provider

    @property
    def _mass(self) -> MusicAssistant:
        return self._provider.mass

    async def tracks(self, theme: str) -> list[Track]:
        """Return the songs of a theme."""
        kind, _, argument = theme.partition("/")
        if kind == "decade" and argument.isdigit():
            return await self._decade(int(argument))
        if kind == "favorites":
            return await self._favorites(argument or None)
        if kind == "most_played":
            return await self._library(
                limit=THEME_LIMIT,
                played_only=True,
                sort_field=SortField.PLAY_COUNT,
                sort_direction=SortDirection.DESC,
            )
        if kind == "one_hit_wonders":
            return await self._one_hit_wonders()
        raise ValueError(f"unknown theme {theme}")

    async def _library(self, **kwargs: Any) -> list[Track]:
        """Return library tracks with all their details."""
        items = await self._mass.music.tracks.library_items(summary=False, **kwargs)
        return [item for item in items if isinstance(item, Track)]

    async def _decade(self, decade: int) -> list[Track]:
        """Return the songs released in a decade."""
        from . import release_year  # noqa: PLC0415 - the provider module imports this one

        found: list[Track] = []
        seed = random.randrange(1, 1_000_000)
        # the library can not sort tracks by year: look through it in a random order
        for offset in range(0, MAX_SCANNED, PAGE_SIZE):
            page = await self._library(
                limit=PAGE_SIZE, offset=offset, sort_field=SortField.RANDOM, random_seed=seed
            )
            for track in page:
                year = release_year(track)
                if year is not None and decade <= year < decade + 10:
                    found.append(track)
            if len(page) < PAGE_SIZE or len(found) >= THEME_LIMIT:
                break
        return found

    async def _favorites(self, user_id: str | None) -> list[Track]:
        """Return the liked songs of the host, or of another user."""
        if user_id is None:
            return await self._library(favorite=True, limit=THEME_LIMIT)
        user = await self._mass.webserver.auth.get_user(user_id)
        if user is None:
            raise ValueError("unknown user")
        token = current_user.set(user)
        try:
            return await self._library(favorite=True, limit=THEME_LIMIT)
        finally:
            current_user.reset(token)

    async def _one_hit_wonders(self) -> list[Track]:
        """Return random library songs the AI knows as one-hit wonders."""
        candidates = await self._library(limit=ONE_HIT_CANDIDATES, sort_field=SortField.RANDOM)
        found: list[Track] = []
        for offset in range(0, len(candidates), ONE_HIT_BATCH):
            batch = candidates[offset : offset + ONE_HIT_BATCH]
            songs = [SongFacts(title=t.name, artist=t.artist_str) for t in batch]
            try:
                numbers = parse_one_hit(
                    await self._provider.ai_query(build_one_hit_prompt(songs)), len(songs)
                )
            except Exception as err:  # a failure of the AI only drops this batch
                self._provider.logger.debug("No one-hit wonders found: %s", err)
                continue
            found.extend(batch[number] for number in numbers)
        return found
