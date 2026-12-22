"""Server-side pricing for Video Clipper."""

import math

from app.platform.config import Settings, get_settings
from app.tools.clipper.contracts.schemas import OutputResolution


def analysis_cost(duration_sec: float, settings: Settings | None = None) -> int:
    """Charge for every started minute of measured video."""
    if isinstance(duration_sec, bool) or not isinstance(duration_sec, (int, float)):
        raise ValueError("01_meta.json requires a positive, finite duration_sec")
    if not math.isfinite(duration_sec) or duration_sec <= 0:
        raise ValueError("01_meta.json requires a positive, finite duration_sec")
    return max(1, math.ceil(duration_sec / 60)) * (settings or get_settings()).credit_analysis_per_minute


def render_cost(resolution: OutputResolution, settings: Settings | None = None) -> int:
    cfg = settings or get_settings()
    return {"720p": cfg.credit_render_720p, "1080p": cfg.credit_render_1080p}[resolution]


def rerender_cost(resolution: OutputResolution, settings: Settings | None = None) -> int:
    return render_cost(resolution, settings)
