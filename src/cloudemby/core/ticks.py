""".NET Ticks conversion utilities (1 second = 10,000,000 ticks)."""

from __future__ import annotations

TICKS_PER_SECOND: int = 10_000_000
TICKS_PER_MILLISECOND: int = 10_000
TICKS_PER_MINUTE: int = 60 * TICKS_PER_SECOND


def seconds_to_ticks(seconds: int | float) -> int:
    """Convert seconds to integer .NET Ticks."""
    return int(round(seconds * TICKS_PER_SECOND))


def minutes_to_ticks(minutes: int | float) -> int:
    """Convert minutes to integer .NET Ticks."""
    return int(round(minutes * TICKS_PER_MINUTE))


def ticks_to_seconds(ticks: int | None) -> float:
    """Convert .NET Ticks to seconds."""
    if not ticks:
        return 0.0
    return ticks / TICKS_PER_SECOND


def played_percentage(position_ticks: int | None, runtime_ticks: int | None) -> float:
    """Compute playback percentage clamped to [0.0, 100.0]."""
    if not position_ticks or not runtime_ticks or runtime_ticks <= 0:
        return 0.0
    pct = (position_ticks / runtime_ticks) * 100.0
    return max(0.0, min(100.0, pct))
