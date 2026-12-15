"""Independent distribution axes; never clip or mutate a stored map."""
from __future__ import annotations

import csv
import math
from pathlib import Path

import numpy as np

from . import exports
from .analysis import _int


def _number(value, label):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{label}需要有限数值。")
    if not math.isfinite(value):
        raise ValueError(f"{label}需要有限数值。")
    return float(value)


def distribution(values, spec=None, *, display_normalized=False, bins=64, units=""):
    """Compute pixel stats within a numerical interval and normalized heights.

    Normalized X uses the global finite min/max, before the range filter.
    Probability and density are conditional on retained pixels (not all YX).
    """
    spec = spec or {}
    if not isinstance(spec, dict):
        raise ValueError("直方图参数应为对象。")
    bins = _int(spec.get("bins", bins), 4, 2048, "柱数")
    xmode, ymode = spec.get("xmode", "display"), spec.get("ymode", "count")
    if xmode not in ("original", "normalized", "display"):
        raise ValueError("请选择直方图横轴单位。")
    if ymode not in ("count", "probability", "density"):
        raise ValueError("请选择频数、概率或概率密度。")
    normalized = xmode == "normalized" or (xmode == "display" and display_normalized)
    source = np.asarray(values)
    full = source[np.isfinite(source)]
    source_lo = float(np.min(full)) if full.size else None
    source_hi = float(np.max(full)) if full.size else None
    a = exports.normalize_map(source) if normalized else np.asarray(source, dtype=np.float64)
    v = a[np.isfinite(a)]
    selected = v
    bounds = spec.get("range")
    outside_low = outside_high = 0
    if bounds is None:
        data = exports.histogram(a, bins=bins)
    else:
        if not isinstance(bounds, list) or len(bounds) != 2:
            raise ValueError("直方图绘图范围需包含最小值和最大值。")
        lo, hi = [_number(v, "直方图范围") for v in bounds]
        if lo >= hi or not math.isfinite(hi - lo):
            raise ValueError("直方图范围应满足最大值大于最小值。")
        edges = np.linspace(lo, hi, bins+1, dtype=np.float64)
        widths = np.diff(edges)
        if not (widths > 0).all():
            raise ValueError("区间过窄或柱数过大，无法区分相邻边界。")
        outside_low, outside_high = int(np.count_nonzero(v < lo)), int(np.count_nonzero(v > hi))
        selected = v[(v >= lo) & (v <= hi)]
        data = exports.histogram(selected.reshape(1, -1), bins=bins) if selected.size else {}
        if not selected.size:
            data = dict.fromkeys(("min", "max", "mean", "std", "median", "p01", "p99"))
        counts, unused = np.histogram(selected, bins=edges)
        data.update(edges=edges.tolist(), counts=counts.tolist())
    population = int(selected.size)
    heights = np.asarray(data["counts"], dtype=float)
    if ymode != "count" and population:
        heights /= population
        if ymode == "density":
            with np.errstate(over="ignore"):
                heights /= np.diff(np.asarray(data["edges"], dtype=float))
            if not np.isfinite(heights).all():
                raise ValueError("该区间内的概率密度过大，请扩大范围。")
    ymax = None if spec.get("ymax") is None else _number(spec["ymax"], "直方图纵轴上限")
    if ymax is not None and ymax <= 0:
        raise ValueError("直方图纵轴上限应大于零。")
    data.update(n=population, n_total=int(a.size), n_invalid=int(a.size-v.size),
                n_under=outside_low, n_over=outside_high, n_finite=int(v.size),
                values=heights.tolist(), xmode=xmode, ymode=ymode, normalized=normalized,
                source_min=source_lo, source_max=source_hi, units="0–1" if normalized else units,
                ymax=ymax)
    return data


def export_distribution(path: Path, result):
    """Numerical bins plus frequency, probability, and density columns."""
    edges = result["edges"]
    counts = result["counts"]
    population = result["n"]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["left", "right", "count", "probability_in_range", "density_in_range",
                      "display_height", "selected_pixels", "excluded_below", "excluded_above",
                      "nonfinite_pixels", "x_normalized", "unit"])
        for lo, hi, n, height in zip(edges, edges[1:], counts, result["values"]):
            prob = n / population if population else 0.0
            density = prob / (hi - lo) if population else 0.0
            out.writerow([lo, hi, n, prob, density if math.isfinite(density) else "",
                          height, population, result["n_under"], result["n_over"],
                          result["n_invalid"], result["normalized"], result["units"]])
    return path
