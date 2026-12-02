"""Tiny server-side SVG chart geometry (no chart library, works offline)."""

from dataclasses import dataclass


@dataclass(frozen=True)
class ChartPoint:
    x: float
    y: float
    label: str
    value: int


@dataclass(frozen=True)
class ChartGeometry:
    width: int
    height: int
    points: list[ChartPoint]
    line_path: str
    area_path: str
    bars: list[tuple[float, float, float, float]]  # x, y, w, h
    peak: int


def build_chart(
    series: list[tuple[str, int]], width: int = 600, height: int = 220, pad_top: int = 24, peak: int = 0
) -> ChartGeometry:
    """Turn [(label, value), ...] into SVG coordinates for a line/area and a bar chart.

    Pass ``peak`` to draw several series on one scale (it is raised to the series' own peak if lower)."""
    n = len(series)
    peak = max(peak, max((v for _, v in series), default=0))
    scale = (height - pad_top) / peak if peak else 0
    step = width / (n - 1) if n > 1 else 0
    points = [
        ChartPoint(x=round(i * step, 2), y=round(height - v * scale, 2), label=label, value=v)
        for i, (label, v) in enumerate(series)
    ]
    line = " ".join(f"{'M' if i == 0 else 'L'}{p.x},{p.y}" for i, p in enumerate(points))
    area = f"{line} L{width},{height} L0,{height} Z" if points else ""
    slot = width / n if n else 0
    bars = [
        (round(i * slot + slot * 0.15, 2), p.y, round(slot * 0.7, 2), round(height - p.y, 2))
        for i, p in enumerate(points)
    ]
    return ChartGeometry(width, height, points, line, area, bars, peak)
