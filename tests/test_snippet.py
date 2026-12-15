"""Where a round starts playing a song."""

from __future__ import annotations

from music_quiz_plus.snippet import SnippetMode, SongAnalysis, choose_start

BINS = 1800


def _envelope(duration: float, sections: list[tuple[float, float, float]]) -> list[float]:
    """Return an envelope of BINS bins with the given (start, end, level) sections."""
    values = [0.1] * BINS
    for start, end, level in sections:
        for i in range(int(start / duration * BINS), int(end / duration * BINS)):
            values[i] = level
    return values


def test_start_mode_and_unknown_length_start_at_zero() -> None:
    """START mode and songs without length start at the beginning."""
    assert choose_start(None, duration=200, window=30, mode=SnippetMode.START) == 0
    assert choose_start(None, duration=None, window=30) == 0


def test_short_song_starts_at_zero() -> None:
    """A song too short to skip the intro starts at the beginning."""
    assert choose_start(None, duration=45, window=30) == 0


def test_fallback_is_a_third_of_the_song() -> None:
    """Without analysis the start is a third into the song, at least 30 seconds."""
    assert choose_start(None, duration=240, window=30) == 79.2
    assert choose_start(None, duration=100, window=30, mode=SnippetMode.MIDDLE) == 33


def test_smart_start_finds_the_first_chorus() -> None:
    """The loud part with vocals after a quiet verse wins, the first of two choruses."""
    duration = 240.0
    energy = _envelope(duration, [(20, 60, 0.4), (60, 90, 0.9), (90, 140, 0.4), (140, 170, 0.9)])
    vocals = _envelope(duration, [(30, 90, 0.8), (100, 170, 0.8)])
    analysis = SongAnalysis(duration=duration, rms_energy=energy, vocal_activity=vocals)

    start = choose_start(analysis, duration=duration, window=30)

    assert 56 <= start <= 61


def test_smart_start_snaps_to_the_downbeat_before() -> None:
    """The start moves back to the downbeat just before it."""
    duration = 240.0
    energy = _envelope(duration, [(60, 90, 0.9)])
    analysis = SongAnalysis(
        duration=duration, rms_energy=energy, downbeats=[50.0, 55.2, 57.6, 62.0]
    )

    assert choose_start(analysis, duration=duration, window=30) in (55.2, 57.6)


def test_smart_start_stays_clear_of_the_outro() -> None:
    """A loud ending is never chosen when it leaves less than the window."""
    duration = 200.0
    energy = _envelope(duration, [(180, 200, 1.0)])
    start = choose_start(
        SongAnalysis(duration=duration, rms_energy=energy), duration=duration, window=30
    )

    assert start <= duration - 30 - 5
