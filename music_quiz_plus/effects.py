"""Audio effects for the game mode 'Rückwärts und verfremdet', as ffmpeg filters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Final

# the PCM rate the clips are made in; the pitch effects rely on it
CLIP_SAMPLE_RATE: Final = 44100


@dataclass(frozen=True)
class Effect:
    """An effect: its name for the players and the ffmpeg filters that make it."""

    key: str
    label: str
    filters: tuple[str, ...]


EFFECTS: Final[dict[str, Effect]] = {
    effect.key: effect
    for effect in (
        Effect("reverse", "Rückwärts", ("areverse",)),
        Effect("fast", "Doppelt so schnell", ("atempo=2.0",)),
        Effect("slow", "Zeitlupe", ("atempo=0.65",)),
        Effect(
            "chipmunk",
            "Mickymaus",
            (f"asetrate={CLIP_SAMPLE_RATE}*1.4", f"aresample={CLIP_SAMPLE_RATE}"),
        ),
        Effect(
            "deep",
            "Tiefe Stimme",
            (f"asetrate={CLIP_SAMPLE_RATE}*0.75", f"aresample={CLIP_SAMPLE_RATE}"),
        ),
        Effect("bass", "Nur Bass", ("lowpass=f=160", "volume=3")),
        Effect("instrumental", "Ohne Gesang", ("pan=stereo|c0=c0-c1|c1=c1-c0",)),
    )
}
DEFAULT_EFFECTS: Final = ("reverse", "fast", "chipmunk", "bass")


def clip_filters(duration: float | None, effect: Effect | None = None) -> list[str]:
    """
    Return the ffmpeg filters of a clip: cut to its length, then the effect.

    :param duration: How many seconds of the song the clip holds, None for the rest of it.
    :param effect: The effect, None for the plain song.
    """
    filters = [f"atrim=duration={duration:.2f}"] if duration else []
    if effect is not None:
        filters.extend(effect.filters)
    return filters
