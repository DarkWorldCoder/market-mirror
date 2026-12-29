"""Wilson score intervals for the offline CLI (stdlib only)."""

import math
from typing import NamedTuple


class WilsonInterval(NamedTuple):
    center: float
    half_width: float

    @property
    def low(self) -> float:
        return max(0.0, self.center - self.half_width)

    @property
    def high(self) -> float:
        return min(1.0, self.center + self.half_width)


def wilson_half_width(p: float, n: int, z: float, *, scale: float = 1.0) -> float:
    """Scale before division to retain the exact percentage-point stopping thresholds."""
    return scale * z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / (1 + z * z / n)


def wilson_interval(p: float, n: int, z: float = 1.96) -> WilsonInterval:
    """Unrounded bounds for a proportion in [0, 1]. Callers handle empty samples."""
    denominator = 1 + z * z / n
    center = (p + z * z / (2 * n)) / denominator
    return WilsonInterval(center, wilson_half_width(p, n, z))
