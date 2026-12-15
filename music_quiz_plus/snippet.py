"""
Pick where a quiz round starts playing a song: a recognisable part instead of the intro.

Music Assistant's audio analysis (providers such as Sonic Analysis and Smart Fades) stores per
track an RMS energy envelope and a vocal activity envelope (each a fixed number of bins over
the whole track) and the times of the downbeats. From these the start is chosen so that the
heard window is loud relative to the song, has vocals, begins where a new section begins (a
jump in energy, typical for a chorus) and lies early rather than late (the first chorus rather
than the last). The start is then moved back to the downbeat before it, so the song comes in on
the bar.

Without an analysis the start is a fixed share of the song. Short songs start at the beginning.

Pure Python without Music Assistant imports, so it can be tested on its own.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from enum import StrEnum
from typing import Final


class SnippetMode(StrEnum):
    """Where a round starts playing."""

    START = "start"  # the beginning of the song, as the built-in quiz does
    MIDDLE = "middle"  # a fixed share of the song
    SMART = "smart"  # the analysis decides, fixed share as fallback


@dataclass(frozen=True)
class SongAnalysis:
    """The part of an audio analysis the start is chosen from."""

    duration: float
    rms_energy: Sequence[float] | None = None
    vocal_activity: Sequence[float] | None = None
    downbeats: Sequence[float] | None = None


# never start in the first or last part of a song: intro and outro
EDGE_SHARE: Final = 0.12
MIN_INTRO_SECONDS: Final = 10.0
# keep this much of the song after the heard window
OUTRO_RESERVE_SECONDS: Final = 5.0
# the fixed share used by MIDDLE and as fallback
MIDDLE_SHARE: Final = 0.33
MIN_MIDDLE_SECONDS: Final = 30.0
# how far back the start may move to reach a downbeat
MAX_DOWNBEAT_SNAP: Final = 4.0
# the start must keep this much of the window before the song ends
MIN_WINDOW_SECONDS: Final = 10.0
# a section start: energy of the first seconds of the window against the seconds before it
ONSET_SECONDS: Final = 4.0
# weights of the score of a candidate start
WEIGHT_ENERGY: Final = 1.0
WEIGHT_VOCALS: Final = 0.5
WEIGHT_ONSET: Final = 0.6
WEIGHT_LATENESS: Final = 0.35


def choose_start(
    analysis: SongAnalysis | None,
    *,
    duration: float | None,
    window: float,
    mode: SnippetMode = SnippetMode.SMART,
) -> float:
    """
    Return the position in seconds where a round starts playing the song.

    :param analysis: The audio analysis of the song, None when there is none.
    :param duration: The length of the song in seconds, None when unknown.
    :param window: How long the round lets the song play, in seconds.
    :param mode: Where to start.
    """
    duration = duration or (analysis.duration if analysis else None)
    if mode == SnippetMode.START or not duration or duration <= 0:
        return 0.0
    window = max(window, MIN_WINDOW_SECONDS)
    latest = duration - window - OUTRO_RESERVE_SECONDS
    earliest = max(duration * EDGE_SHARE, MIN_INTRO_SECONDS)
    if latest <= earliest:
        # too short to skip anything without running into the outro
        return 0.0
    fallback = _clamp(max(duration * MIDDLE_SHARE, MIN_MIDDLE_SECONDS), earliest, latest)
    if mode == SnippetMode.MIDDLE or analysis is None or not analysis.rms_energy:
        return round(fallback, 1)
    best = _best_start(analysis, duration, window, earliest, latest)
    if best is None:
        return round(fallback, 1)
    return round(_snap_to_downbeat(best, analysis.downbeats, earliest), 1)


def _best_start(
    analysis: SongAnalysis, duration: float, window: float, earliest: float, latest: float
) -> float | None:
    """Return the start with the best score, None when the envelope says nothing."""
    energy = list(analysis.rms_energy or ())
    vocals = list(analysis.vocal_activity or ())
    bins_per_second = len(energy) / duration
    song_mean = sum(energy) / len(energy)
    if song_mean <= 0:
        return None
    best_score: float | None = None
    best_start: float | None = None
    start = earliest
    while start <= latest:
        window_energy = _mean(energy, start, start + window, bins_per_second)
        onset = _mean(energy, start, start + ONSET_SECONDS, bins_per_second) - _mean(
            energy, start - ONSET_SECONDS, start, bins_per_second
        )
        score = (
            WEIGHT_ENERGY * (window_energy / song_mean)
            + WEIGHT_ONSET * max(onset, 0.0) / song_mean
            - WEIGHT_LATENESS * (start / duration)
        )
        if vocals:
            vocal_bins = len(vocals) / duration
            score += WEIGHT_VOCALS * _mean(vocals, start, start + window / 2, vocal_bins)
        if best_score is None or score > best_score:
            best_score, best_start = score, start
        start += 1.0
    return best_start


def _snap_to_downbeat(start: float, downbeats: Sequence[float] | None, earliest: float) -> float:
    """Move the start back to the downbeat before it, when one is close enough."""
    if not downbeats:
        return start
    before = [beat for beat in downbeats if start - MAX_DOWNBEAT_SNAP <= beat <= start]
    if not before:
        return start
    return max(max(before), earliest - MAX_DOWNBEAT_SNAP, 0.0)


def _mean(values: Sequence[float], start: float, end: float, bins_per_second: float) -> float:
    """Return the mean of the bins between two times, 0 for an empty range."""
    first = max(int(start * bins_per_second), 0)
    last = min(int(end * bins_per_second), len(values))
    if last <= first:
        return 0.0
    return sum(values[first:last]) / (last - first)


def _clamp(value: float, low: float, high: float) -> float:
    """Return the value within the bounds."""
    return max(low, min(value, high))
