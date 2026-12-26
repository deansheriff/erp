"""The cash forecast's line, as points for an SVG drawn by the page (ADR 0043, 20b)."""

from dataclasses import dataclass
from decimal import Decimal

from app.modules.forecasts.cash import Forecast

WIDTH, HEIGHT = 1000, 290
LEFT, RIGHT, TOP, BOTTOM = 70, 975, 20, 240
STEPS = (1, 2, 2.5, 5, 10)
SCALES = ((1_000_000_000, "billions"), (1_000_000, "millions"), (1_000, "thousands"), (1, ""))


@dataclass(frozen=True, slots=True)
class Point:
    x: float
    y: float
    label: str
    amount: Decimal
    low: bool  # below zero


@dataclass(frozen=True, slots=True)
class Chart:
    points: list[Point]
    ticks: list[tuple[float, str, bool]]  # y, label, whether it's zero
    floor: float | None
    unit: str

    @property
    def floor_at_start(self) -> bool:
        """Its label goes at the end where the line is further from it."""
        if self.floor is None:
            return False
        floor = self.floor
        first, last = (min(abs(p.y - floor) for p in ps) for ps in self._ends)
        return first > last

    @property
    def _ends(self) -> tuple[list[Point], list[Point]]:
        return self.points[:3], self.points[-3:]

    @property
    def line(self) -> str:
        return " ".join(f"{p.x},{p.y}" for p in self.points)


def _step(span: float) -> float:
    """A round step that gives about five lines."""
    size = 1.0
    while size * 10 <= span / 5:
        size *= 10
    return next(size * s for s in STEPS if size * s >= span / 5)


def draw(f: Forecast) -> Chart:
    amounts = [float(w.closing) for w in f.weeks]
    floor = float(f.floor) if f.floor else None
    top = max([*amounts, floor or 0, 0])
    bottom = min([*amounts, 0])
    step = _step(max(top - bottom, 1000))
    low, high = int(bottom // step), int(-(-top // step))
    high = max(high, low + 1)
    unit, words = next((u for u in SCALES if u[0] <= max(abs(low), abs(high)) * step), SCALES[-1])

    def y(amount: float) -> float:
        share = (amount - low * step) / ((high - low) * step)
        return round(BOTTOM - share * (BOTTOM - TOP), 1)

    gap = (RIGHT - LEFT - 40) / (len(f.weeks) - 1)
    return Chart(
        [
            Point(
                round(LEFT + 20 + gap * n, 1),
                y(amounts[n]),
                f"{w.start.day} {w.start:%b}",
                w.closing,
                w.closing < 0,
            )
            for n, w in enumerate(f.weeks)
        ],
        [(y(n * step), f"{n * step / unit:,g}", n == 0) for n in range(low, high + 1)],
        y(floor) if floor else None,
        f"₦ {words}".strip(),
    )
