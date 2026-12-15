"""Offline TXT distributions and single decays, isolated from the current map.

Only observed counts can enter the common TRPL solver. The original columns
(including plotting sentinels) are never overwritten with inferred values.
"""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
from hashlib import sha256
import json
from pathlib import Path
import re

import numpy as np

from . import __version__, gating
from .analysis import Analysis, make_settings
from .projection import export_projection
from .reader import Dataset

MAX_BYTES = 8 << 20
MAX_ROWS = 65536
_UNITS = {"ns": 1., "ps": .001, "us": 1000.}
_NUMBER = re.compile(r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_AXIS = re.compile(r"(x-value|time|lifetime)(?:\s*(?:\((ps|ns|us)\)|\[(ps|ns|us)\]|_(ps|ns|us)))?")
_VENDOR = ("Measured", "Fitted", "Residual", "IRF")


def read_bytes(path):
    with Path(path).open("rb") as stream:
        data = stream.read(MAX_BYTES + 1)
    if not 0 < len(data) <= MAX_BYTES:
        raise ValueError("TXT 不能为空，且不得超过 8 MiB。")
    return data


def _header(row):
    keys = [item.casefold().replace("μs", "us") for item in row]
    axis = _AXIS.fullmatch(keys[0])
    if axis:
        name, *units = axis.groups()
        unit = next((s for s in units if s), None)
        if name != "time" and keys[1:] == ["histogram"]:
            return "histogram", name, unit, ("Histogram",)
        if name != "lifetime":
            if keys[1:] == [s.casefold() for s in _VENDOR]:
                return "decay", name, unit, _VENDOR
            if keys[1:] in (["measured"], ["counts"], ["raw_counts"]):
                return "decay", name, unit, ("Measured",)
    raise ValueError("无法识别 TXT 表头。请保留 X-Value, Histogram，或 X-Value, Measured"
                     "（可再加 Fitted, Residual, IRF），也支持 Time (ns), Counts。")


def _rows(payload):
    if not 0 < len(payload) <= MAX_BYTES:
        raise ValueError("TXT 不能为空，且不得超过 8 MiB。")
    encoding = "utf-16" if payload.startswith((b"\xff\xfe", b"\xfe\xff")) else "utf-8-sig"
    try:
        text = payload.decode(encoding)
    except UnicodeDecodeError as exc:
        raise ValueError("请将 TXT 保存为 UTF-8 或带字节序标记的 UTF-16。") from exc
    if "\0" in text:
        raise ValueError("输入不是可识别的 TXT 数值表。")
    lines = ((i, row.strip(" ")) for i, row in enumerate(text.splitlines(), 1) if row.strip())
    first = next(lines, (0, ""))[1]
    if len(first) > 512:
        raise ValueError("TXT 表头过长。")
    delimiter = "," if "," in first else ";" if ";" in first else "\t"

    def fields(line):
        return [s.strip() for s in line.split(delimiter)]

    original = fields(first)
    kind, axis, unit, cols = _header(original)
    rows = []
    for i, line in lines:
        if len(rows) >= MAX_ROWS:
            raise ValueError(f"TXT 超过 {MAX_ROWS} 行数据。")
        if len(line) > 1024:
            raise ValueError(f"TXT 第 {i} 行过长。")
        parts = fields(line)
        if len(parts) != len(original):
            raise ValueError(f"TXT 第 {i} 行应有 {len(original)} 列，不能缺项或多列。")
        if not all(len(s) <= 64 and _NUMBER.fullmatch(s) for s in parts):
            raise ValueError(f"TXT 第 {i} 行包含空值或无效数字，请使用十进制小数点。")
        row = [float(s) for s in parts]
        # Exclude extreme scales and nonzero values that underflowed to zero;
        # neither can safely reach the chart axis or a statistical fit.
        if not all(1e-100 <= abs(v) <= 1e100 or (
                v == 0 and not re.search("[1-9]", s.lower().partition("e")[0]))
                   for s, v in zip(parts, row)):
            raise ValueError(f"TXT 第 {i} 行数字超出可处理范围。")
        if rows and row[0] <= rows[-1][0]:
            raise ValueError(f"TXT 第 {i} 行 X 必须严格递增，不能乱序或重复。")
        if row[1] < 0 or row[1] > 2**53 - 1:
            raise ValueError(f"TXT 第 {i} 行计数应为非负且不超过精确整数范围。")
        # Do not turn nearby fractional values into integers or display
        # sentinels just because they have the same binary64 rounding.
        try:
            if (row[1].is_integer() or row[1] == .1) and Decimal(parts[1]) != Decimal(str(row[1])):
                raise ValueError(f"TXT 第 {i} 行计数需要更高精度，未将小数取整。")
        except InvalidOperation as exc:
            raise ValueError(f"TXT 第 {i} 行计数超出可处理范围。") from exc
        if kind == "histogram" and not row[1].is_integer():
            raise ValueError(f"TXT 第 {i} 行 Histogram 应是整数频数，不能用归一化值当作计数。")
        rows.append(row)
    if len(rows) < 2:
        raise ValueError("TXT 至少需要两行数据。")
    return original, kind, axis, unit, cols, np.asarray(rows, dtype=float).T


def _span(v, sentinel):
    """Bounds of a possible display interval. Only edges are considered."""
    indexes = np.flatnonzero(v != sentinel)
    return [int(indexes[0]), int(indexes[-1]) + 1] if indexes.size else None


def _references(fitted, residual, y):
    # A deliberately narrow consistency check, NOT an assertion that this is
    # the vendor's definition. Zeros may include blanked boundary residuals.
    span = _span(fitted, .1)
    if (not span or span == [0, len(y)] or
            np.any(fitted[slice(*span)] == .1) or span[1] - span[0] < 3):
        span = None
    mask = (y >= 1) & (residual != 0)
    if span:
        mask[:span[0]] = mask[span[1]:] = False
    expected = (y[mask] - fitted[mask]) / np.sqrt(y[mask])
    same = np.isclose(expected, residual[mask], atol=1e-6, rtol=1e-5)
    peak_ratio = float(fitted.max() / y.max()) if y.max() > 0 else None
    return dict(display_span=span, tested=int(mask.sum()), matching=int(same.sum()),
                formula="(Measured-Fitted)/sqrt(Measured); Measured>=1, Residual!=0",
                match_atol=1e-6, match_rtol=1e-5, fitted_to_measured_peak=peak_ratio)


def parse_text(payload: bytes) -> dict:
    """Decode original columns plus explicitly labelled display statistics."""
    header, kind, axis, unit, names, values = _rows(payload)
    x, y = values[:2]
    n = len(x)
    span = float(x[-1] - x[0])
    step = span / (n - 1)
    uniform = bool(step > 0 and np.allclose(np.diff(x), step, rtol=1e-4, atol=0))
    data = dict(version=__version__, source_kind="txt", kind=kind, rows=n,
                header=header, sha256=sha256(payload).hexdigest(), axis=axis, unit=unit,
                x_span=[float(x[0]), float(x[-1])], uniform=uniform,
                step=step if uniform else None, warnings=[], derived={},
                columns=dict(zip(("X-Value", *names), values.tolist())))
    if kind == "histogram":
        total = sum(map(int, y))
        if not 0 < total <= 2**53 - 1:
            raise ValueError("直方图总频数须为正且不超过精确整数范围。")
        p = y / total
        data.update(total=total, weighted_x=float(p @ x), peak_x=float(x[np.argmax(y)]),
                    derived={"probability": p.tolist(), "cdf": (np.cumsum(y) / total).tolist()})
        data["warnings"].append("这是分布统计，不是光子随时间的衰减，不能还原像素位置、重拟合寿命或计算相量。")
        return data

    if names == _VENDOR:
        data["reference"] = check = _references(values[2], values[3], y)
        data["warnings"].append("设备的 Fitted、Residual 和 IRF 可能来自其他选点，只供对照。"
                                "重拟合只使用 Measured，不做 IRF 再卷积。")
        if check["matching"] < check["tested"]:
            data["warnings"].append("部分导出残差不符合当前实测列的加权残差；可能取点不同或定义不同。")
        if (ratio := check["fitted_to_measured_peak"]) is not None and ratio > 10:
            data["warnings"].append(f"Fitted 峰值达 Measured 峰值的 {ratio:.4g} 倍。即使原残差公式吻合，"
                                    "也请先核实曲线来源、标度和拟合质量。")
    lo, hi = (_span(y, .1) or [0, n]) if names == _VENDOR else [0, n]
    block = None
    if not uniform:
        block = "X 间距不均，只能查看和导出，不自动插值。"
    elif not np.all(y[lo:hi] == np.floor(y[lo:hi])):
        block = "实测区含非整数值。请使用未归一化的原始计数；没有将小数取整。"
    elif hi - lo < 4:
        block = "有效计数区不足 4 道。"
    elif sum(map(int, y[lo:hi])) > 2**53 - 1:
        block = "计数总量超出精确整数范围。"
    if lo or hi != n:
        data["warnings"].append(f"首尾出现连续 0.1，可能是绘图占位。请核实是否只使用 [{lo}, {hi})。")
    peak = None
    if not block:
        detected = int(gating.supported_peak(y, [lo, hi]))
        peak = detected if detected >= 0 else None
    data.update(measured_span=[lo, hi], peak=peak,
                measured_max=int(lo + y[lo:hi].argmax()) if y[lo:hi].max() > 0 else None,
                fit_block=block, tac_step=span / n if uniform else None)
    return data


def map_distribution(payload, values, *, metric, unit, origin):
    """One-way plot of a numeric layer on the exported X grid.

    Bins are anchored at the reported abscissae, not a second histogram
    over the histogram. Interior ends are open; the last X owns equality.
    Roundoff allowance is below 1e-14 relative and 1e-6 of a local step.
    """
    ref = parse_text(payload)
    if ref["kind"] != "histogram":
        raise ValueError("地图分布对照只适用于 Histogram 文件。")
    if (not unit or unit != metric["units"] or (ref["unit"] and unit != ref["unit"])
            or (ref["axis"] == "lifetime" and unit != "ns")):
        raise ValueError("请核对 TXT 横轴与地图原始单位，两者必须相同。")
    x = np.array(ref["columns"]["X-Value"])
    arr = np.asarray(values, dtype=float).ravel()
    hist = np.zeros(len(x), dtype=np.int64)
    tol = np.minimum(np.abs(x) * 8e-15, np.min(np.diff(x)) * 1e-6)
    # Accommodate conversion of float(32) → text (~15 significant digits).
    # Upper endpoint equality is handled separately from the lower cutoffs.
    edges = x - tol
    invalid = below = above = 0
    for first in range(0, arr.size, 262144):
        part = arr[first:first+262144]
        v = part[np.isfinite(part)]
        invalid += part.size - v.size
        under, over = v < edges[0], v > x[-1] + tol[-1]
        below += int(under.sum())
        above += int(over.sum())
        bins = np.searchsorted(edges, v[~(under | over)], side="right") - 1
        hist += np.bincount(bins, minlength=len(x))
    inside = int(hist.sum())
    p = hist / inside if inside else None
    return dict(source_kind="map", kind="histogram", rows=len(x), unit=unit,
                grid_sha256=ref["sha256"], x_span=ref["x_span"], axis=ref["axis"],
                step=ref["step"], uniform=ref["uniform"], total=inside,
                weighted_x=float(p @ x) if inside else None,
                peak_x=float(x[np.argmax(hist)]) if inside else None,
                columns={"X-Value": x.tolist(), "Histogram": hist.tolist()},
                derived={"probability": p.tolist() if inside else [None]*len(x),
                         "cdf": (np.cumsum(hist)/inside).tolist() if inside else [None]*len(x)},
                map=dict(layer=metric["key"], label=metric["label"], **origin,
                         pixels=arr.size, nonfinite=invalid, below=below, above=above,
                         binned=inside, units=unit,
                         binning="[X_i, X_(i+1)); final X is inclusive equality",
                         tolerance="min(8e-15 * abs(X_i), 1e-6 * min_step)",
                         normalization="conditional on binned pixels; no clipping"))


def refit(data: dict, spec: dict) -> dict:
    """Refit a parsed TXT only on explicit request, independently of map state."""
    if data["kind"] != "decay":
        raise ValueError("Histogram 是分布统计，不能用于 TRPL 重拟合。")
    if data["fit_block"]:
        raise ValueError(data["fit_block"])
    allowed = {"unit", "clock", "exclude_edges", "start", "stop", "components",
               "model_choice", "loss", "background", "background_start", "background_stop",
               "gate_mode", "min_counts", "max_iter"}
    if not isinstance(spec, dict) or set(spec) - allowed:
        raise ValueError("TXT 拟合参数不正确。")
    unit = spec.get("unit") or data["unit"]
    if unit not in _UNITS or (data["unit"] and data["unit"] != unit):
        raise ValueError("请确认 X 时间单位，不能覆盖已声明的单位。")
    clock = spec.get("clock")
    if clock not in ("spacing", "tac"):
        raise ValueError("请选择相邻时间差或完整 TAC 跨度。")
    dt = data["step" if clock == "spacing" else "tac_step"] * _UNITS[unit]
    if not 1e-12 <= dt <= 1e12:
        raise ValueError("时间道宽超出支持范围，请检查单位和刻度。")
    lo, hi = data["measured_span"]
    n = data["rows"]
    if (lo or hi != n) and spec.get("exclude_edges") is not True:
        raise ValueError("请先确认首尾 0.1 是显示占位。不会把它们当作实测计数或暗窗。")
    params = {k: v for k, v in spec.items() if k not in ("unit", "clock", "exclude_edges")}
    params.setdefault("gate_mode", "manual" if "start" in params else "local_after")
    params.setdefault("loss", "poisson")
    if params["gate_mode"] not in ("local_after", "local_peak", "manual"):
        raise ValueError("TXT 只支持本曲线的自动选峰或手动区间。")
    if ("start" in params) != (params["gate_mode"] == "manual"):
        raise ValueError("只有手动模式需要且必须填写起始道。")
    if params["loss"] not in ("poisson", "measured_wls"):
        raise ValueError("不支持的 TXT 拟合目标。")
    if params["loss"] == "measured_wls" and params.get("model_choice", "strict") != "strict":
        raise ValueError("实测权重对照只支持固定阶数。")
    params.update(rebin=1, backend="cpu", radius=0, export_axis=False)
    # Use full source row coordinates. Padding is structurally outside every
    # gate, dark window and peak search, not an observed zero in the fit.
    y = np.asarray(data["columns"]["Measured"], dtype=float)
    counts = np.zeros(n, dtype=np.uint64)
    counts[lo:hi] = y[lo:hi]
    t = np.arange(n, dtype=float) * dt
    ds = Dataset(counts.reshape(1, 1, 1, n), t, dt, ["Measured"], {"active_bins": [lo, hi]})
    settings = make_settings(ds, params)
    if getattr(settings.fit, "loss", "poisson") != params["loss"]:
        raise ValueError("当前拟合核心不支持选择的拟合目标。")
    rec = Analysis(ds).point({"x": 0, "y": 0}, settings)
    result = {k: rec[k] for k in ("settings", "backend", "reason", "note", "values", "gate_check",
                                  "background_check")}
    # TXT may already represent an aggregate. Never report inferred XY,
    # per-pixel dark counts or a fictitious spatial support.
    for key in ("pixels", "per_pixel"):
        result["background_check"].pop(key, None)
    result["background_check"]["units"] = "counts per Measured row"
    result.update(source="Measured", unit=unit, clock=clock, time_origin="relative to first row",
                  measured_span=[lo, hi], excluded_edges=bool(lo or hi != n))
    v = result["values"]
    v.setdefault("used_components", settings.fit.components if v["valid"] else 0)
    if v["valid"]:
        parts = range(1, v["used_components"] + 1)
        se = [v[f"tau_se_{i}"] / v[f"tau_{i}"] for i in parts if v[f"tau_se_{i}"] is not None]
        v.setdefault("max_relative_se", max(se) if len(se) == len(parts) else None)
        mean, span = export_projection(
            [v[f"amp_{i}"] for i in parts], [v[f"tau_{i}"] for i in parts],
            start=int(result["gate_check"]["start"]), rebin=1, dt_ns=dt, n_bins=n,
            label_axis=clock == "spacing")
        if np.isfinite(mean) and np.isfinite(span):
            result["comparison"] = dict(tau_export_int=float(mean), span_decades=float(span),
                                        origin="first X row; endpoint-labelled axis, ns")
        # Post-fit diagnostics only, never feed the reference to the optimizer.
        ref = data.get("reference")
        if ref and ref["display_span"]:
            left = max(int(result["gate_check"]["start"]), ref["display_span"][0])
            right = min(int(result["gate_check"]["stop"]), ref["display_span"][1])
            if left < right:
                delta = (np.asarray(rec["native_model"][left:right])
                         - np.asarray(data["columns"]["Fitted"][left:right]))
                result["reference_delta"] = dict(
                    span=[left, right], max_abs=float(np.abs(delta).max()),
                    rmse=float(np.sqrt(np.mean(delta**2))), units="exported values, as-is")
    model = rec["native_model"]
    table = {"time_from_first_ns": t.tolist(), "PL1_counts": model,
             "PL1_residual_counts": [float(v-f) if f is not None else None for v, f in zip(y, model)]}
    for i, component in enumerate(rec["native_components"], 1):
        table[f"PL1_component_{i}_counts"] = component
    result["table"] = table
    return result


def analyze_bytes(payload: bytes, spec: dict | None = None):
    data = parse_text(payload)
    if spec is not None:
        data["refit"] = refit(data, spec)
    return data


def write_table(path, data):
    """Write original columns first; derived quantities use separate columns."""
    path = Path(path)
    if path.suffix.lower() == ".json":
        encoded = json.dumps(data, ensure_ascii=False, allow_nan=False, indent=2)
        with path.open("x", encoding="utf-8", newline="\n") as stream:
            stream.write(encoded + "\n")
    elif path.suffix.lower() == ".csv":
        table = {**data["columns"], **data["derived"], **data.get("refit", {}).get("table", {})}
        headings = list(table)
        unit = data["unit"] or data.get("refit", {}).get("unit")
        if unit:
            headings[0] = f"X-Value ({unit})"
        with path.open("x", encoding="utf-8-sig", newline="") as stream:
            out = csv.writer(stream)
            out.writerow(headings)
            out.writerows(zip(*table.values()))
    else:
        raise ValueError("TXT 导出请选择新的 CSV 或 JSON 文件。")
    return path
