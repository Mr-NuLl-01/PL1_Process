"""One acquisition, one channel, and immutable fit records.

Image rows are Y; columns are X. The only operation that changes the spatial
support of a fitted pixel is explicit neighbourhood summation. Raw intensity
always remains the native per-pixel sum, including bins outside the fit gate.
"""
from __future__ import annotations

import base64
import math
import operator
import time
from dataclasses import asdict, dataclass, replace
from typing import Any

import numpy as np

from . import exports, fit
from .reader import Dataset


@dataclass(frozen=True)
class Settings:
    """One reproducible fit request. Gate endpoints are zero-based native bins."""
    fit: fit.FitConfig
    radius: int = 0

    def dump(self):
        return {**asdict(self.fit), "radius": self.radius}


@dataclass(frozen=True)
class MapRun:
    settings: Settings
    result: Any
    seconds: float


def _int(value, low, high, label):
    if isinstance(value, (bool, np.bool_)):
        raise ValueError(f"{label}必须是整数")
    try:
        n = operator.index(value)
    except TypeError as exc:
        raise ValueError(f"{label}必须是整数") from exc
    if not low <= n <= high:
        raise ValueError(f"{label}应在 {low} 到 {high} 之间")
    return n


def _real(value, label, *, low=0, optional=False):
    if optional and value is None:
        return None
    if not isinstance(value, (int, float)) or isinstance(value, bool):
        raise ValueError(f"{label}必须是数字")
    n = float(value)
    if not math.isfinite(n) or n < low:
        raise ValueError(f"{label}必须为不小于 {low} 的有限数")
    return n


def make_settings(dataset: Dataset, params: dict) -> Settings:
    length = dataset.counts.shape[-1]
    start = _int(params.get("start", 0), 0, length - 1, "起始 bin")
    stop = _int(params.get("stop", length), 1, length, "结束 bin")
    components = _int(params.get("components", 1), 1, 3, "指数项数")
    rebin = _int(params.get("rebin", 1), 1, length, "时间合并")
    iters = _int(params.get("max_iter", 80), 2, 800, "最大迭代次数")
    backend = params.get("backend", "auto")
    if backend not in ("cpu", "auto", "cuda"):
        raise ValueError("计算后端应为 auto、cpu 或 cuda")
    # Not enough observations for the fit and at least one residual degree of freedom.
    fixed = _real(params.get("background"), "固定背景", optional=True)
    minimum = 2 * components + int(fixed is None) + 1
    if stop <= start or math.ceil((stop - start) / rebin) < minimum:
        raise ValueError(f"拟合窗口过窄，至少需要 {minimum} 个合并后的时间点。请扩大区间或提高 Res。")
    tau_min = _real(params.get("tau_min_ns"), "τ 下界", optional=True)
    tau_max = _real(params.get("tau_max_ns"), "τ 上界", optional=True)
    if tau_min == 0 or tau_max == 0 or (tau_min and tau_max and tau_min >= tau_max):
        raise ValueError("τ 范围应满足 0 < 下界 < 上界")
    return Settings(fit.FitConfig(
        dt_ns=dataset.bin_ns, start=start, stop=stop, components=components, rebin=rebin,
        min_counts=_real(params.get("min_counts", 50), "最低光子数"),
        backend=backend, tau_min_ns=tau_min, tau_max_ns=tau_max, max_iter=iters,
        background=fixed,
    ), _int(params.get("radius", 0), 0, 4, "空间半径"))


def resolution_options(n: int):
    """Numbers of displayed/fit bins from an untruncated native gate."""
    return [{"rebin": r, "res": n // r} for r in (1, 2, 3, 4, 5, 8, 10, 16, 20, 32, 64, 128)
            if n % r == 0 and (r == 1 or n // r >= 16)]


def _box_sum(a, radius):
    """Clipped, non-wrapping spatial sum; avoid the memory cost of a window stack."""
    if not radius:
        return a
    # Use exact integer sums. The largest possible 9×9 count for a uint32 ADC
    # fits safely in a signed 64-bit integer. No implicit padding of a border ROI.
    for axis in (1, 0):
        n = a.shape[axis]
        idx = np.arange(n)
        cumulative = np.cumsum(a, axis=axis, dtype=np.int64)
        right = cumulative.take(np.minimum(idx + radius, n - 1), axis=axis)
        if n > radius + 1:
            part = [slice(None)] * a.ndim
            part[axis] = slice(radius + 1, None)
            other = part.copy()
            other[axis] = slice(None, n - radius - 1)
            right[tuple(part)] -= cumulative[tuple(other)]
        a = right
    return a


def _cancelled(fn):
    if fn is not None and fn():
        raise fit.FitCancelled("拟合已取消")


def _spatial_map(data, settings, progress, cancel):
    """Tile a neighbourhood fit by rows to bound RAM; never crop its halo."""
    r = settings.radius
    h, w, n = data.shape
    if not r:
        return fit.fit_map(data, settings.fit, progress=progress, cancel=cancel)
    height = max(1, (16 << 20) // max(1, w * n * 8))
    full = {}
    backends = []
    notes = []
    for first in range(0, h, height):
        _cancelled(cancel)
        last = min(h, first + height)
        lo, hi = max(0, first - r), min(h, last + r)
        tile = _box_sum(data[lo:hi], r)[first - lo:last - lo]
        offset = first * w

        def advance(done, total):
            if progress:
                progress(offset + done, h * w)

        # A fixed B is supplied per native pixel and bin; at a clipped edge
        # a corner has fewer contributors than the center. Batch equal areas.
        areas = None
        if settings.fit.background not in (None, 0):
            yy, xx = np.arange(first, last), np.arange(w)
            dy = np.minimum(yy+r+1, h) - np.maximum(0, yy-r)
            dx = np.minimum(xx+r+1, w) - np.maximum(0, xx-r)
            areas = dy[:, None] * dx[None, :]
        for area in np.unique(areas) if areas is not None else [None]:
            if area is None:
                target = np.s_[:, :]
                src, cfg = tile, settings.fit
            else:
                target = areas == area
                cfg = replace(settings.fit, background=settings.fit.background * int(area))
                src = tile[target]
            res = fit.fit_map(src, cfg, progress=advance, cancel=cancel)
            offset += src.size // n
            if res.backend not in backends:
                backends.append(res.backend)
            if res.note and res.note not in notes:
                notes.append(res.note)
            for key, values in res.maps.items():
                if key not in full:
                    full[key] = np.empty((h, w), dtype=values.dtype)
                full[key][first:last][target] = values
    return fit.MapResult(maps=full, backend="+".join(backends), note=" / ".join(notes))


def _safe(value):
    if isinstance(value, np.ndarray):
        return _safe(value.tolist())
    if isinstance(value, (list, tuple)):
        return [_safe(x) for x in value]
    if isinstance(value, dict):
        return {str(k): _safe(v) for k, v in value.items()}
    if isinstance(value, np.generic):
        return _safe(value.item())
    if isinstance(value, float) and not math.isfinite(value):
        return None
    return value


# id -> (localized label, publication label, physical unit, default palette)
_METRICS = {
    "intensity": ("总光子数", "Integrated intensity", "counts", "viridis"),
    "tiff_intensity": ("TIFF · 光强", "Intensity", "a.u.", "viridis"),
    "tiff_lifetime": ("TIFF · 寿命", "Lifetime", "ns", "inferno"),
    "tiff_values": ("TIFF · 数值", "Numeric TIFF", "", "cividis"),
    "counts": ("窗口光子数", "Gated counts", "counts", "viridis"),
    "tau_amp": ("振幅加权寿命", "Amplitude-weighted lifetime", "ns", "inferno"),
    "tau_int": ("强度加权寿命", "Intensity-weighted lifetime", "ns", "inferno"),
    "background": ("常数背景", "Constant background", "counts/bin", "cividis"),
    "quality": ("约化偏差", "Deviance / dof", "", "cividis"),
    "bic": ("BIC", "Bayesian information criterion", "", "cividis"),
    "valid": ("有效像素", "Validity mask", "0 / 1", "grayscale"),
    "status": ("状态码", "Fit status", "code", "turbo"),
    "preview_ns": ("文件预览值", "File preview (not refitted)", "ns", "inferno"),
    "mean_arrival": ("平均到达时间", "Mean arrival time", "ns", "magma"),
    "arrival_std": ("时间分布标准差", "Arrival time spread", "ns", "magma"),
    "phasor_g": ("相量 G", "Phasor G", "", "balance"),
    "phasor_s": ("相量 S", "Phasor S", "", "balance"),
}
for _i in range(1, 4):
    _METRICS[f"tau_{_i}"] = (f"分量寿命 τ{_i}", f"Lifetime {_i}", "ns", "inferno")
    _METRICS[f"amp_{_i}"] = (f"分量振幅 A{_i}", f"Amplitude {_i}", "counts/bin", "viridis")
    _METRICS[f"tau_se_{_i}"] = (f"τ{_i} 标准误", f"Lifetime {_i} SE", "ns", "cividis")
    _METRICS[f"fraction_{_i}"] = (f"积分占比 f{_i}", f"Integrated fraction {_i}", "", "viridis")
    _METRICS[f"alpha_{_i}"] = (f"振幅占比 α{_i}", f"Amplitude fraction {_i}", "", "viridis")


def metric(key: str):
    if key.startswith(("reference__", "delta__")):
        kind, base = key.split("__", 1)
        m = metric(base)
        difference = kind == "delta"
        return dict(key=key, label=("偏差 · " if difference else "参考 · ") + m["label"],
                    title=("Estimate - reference: " if difference else "Reference: ") + m["title"],
                    units=m["units"], palette="balance" if difference else m["palette"])
    label, title, units, palette = _METRICS.get(key, (key, key, "", "viridis"))
    return dict(key=key, label=label, title=title, units=units, palette=palette)


def _fractions(values, n):
    a = np.array([values[f"amp_{j}"] for j in range(1, n+1)], dtype=float)
    tau = np.array([values[f"tau_{j}"] for j in range(1, n+1)], dtype=float)
    f = a * tau
    with np.errstate(invalid="ignore", divide="ignore"):
        f /= f.sum(axis=0)
        a /= a.sum(axis=0)
    out = {}
    for i in range(n):
        out[f"alpha_{i+1}"] = a[i]
        out[f"fraction_{i+1}"] = f[i]
    return out


class Analysis:
    """All methods read a stable dataset. The caller controls publication of results."""

    has_trace = True
    metric = staticmethod(metric)

    def __init__(self, dataset: Dataset, channel: int = 0):
        self.dataset = dataset
        self.channel = _int(channel, 0, dataset.counts.shape[0] - 1, "通道索引")
        self.counts = dataset.counts[channel]
        self.height, self.width, self.n = self.counts.shape
        self.intensity = dataset.intensity(channel)
        self.native = {"intensity": self.intensity}
        if dataset.preview_ns is not None:
            self.native["preview_ns"] = dataset.preview_ns[channel]
        self.global_trace = self.counts.sum(axis=(0, 1), dtype=np.float64)
        self.peak = int(np.argmax(self.global_trace))
        self.resolutions = resolution_options(self.n)
        self.preferred_rebin = next((r["rebin"] for r in self.resolutions if r["res"] <= 320),
                                    self.resolutions[-1]["rebin"])
        # Start one rebinned bin after the global peak. A tail model does not
        # include an instrument response and should not be fit to its rise.
        start = self.peak + self.preferred_rebin
        active = dataset.metadata.get("active_bins") or [0, self.n]
        if start >= active[1] - 8 * self.preferred_rebin:
            start = active[0]
        self.defaults = dict(start=start, stop=active[1], components=1, min_counts=50,
                             rebin=self.preferred_rebin, radius=0, backend="auto",
                             background=None, tau_min_ns=None, tau_max_ns=None, max_iter=80)

    def describe(self):
        return _safe(dict(
            source_kind="tdflim", has_trace=True, channel=self.channel,
            channels=self.dataset.channel_names, height=self.height,
            width=self.width, n=self.n, dt=self.dataset.bin_ns, peak=self.peak,
            total=self.intensity.sum(dtype=np.uint64), meta=self.dataset.metadata,
            defaults=self.defaults, resolutions=self.resolutions,
            native=[metric(k) for k in self.native],
        ))

    def selection(self, point, radius):
        x = _int(point["x"], 0, self.width-1, "X")
        y = _int(point["y"], 0, self.height-1, "Y")
        roi = point.get("roi")
        if roi is None:
            return (max(0, x-radius), max(0, y-radius),
                    min(self.width-1, x+radius), min(self.height-1, y+radius))
        if not isinstance(roi, list) or len(roi) != 4:
            raise ValueError("选区需要四个坐标")
        x0, y0, x1, y1 = roi
        return (_int(x0, 0, self.width-1, "左"), _int(y0, 0, self.height-1, "上"),
                _int(x1, x0, self.width-1, "右"), _int(y1, y0, self.height-1, "下"))

    def _point_input(self, point, settings: Settings):
        x0, y0, x1, y1 = bounds = self.selection(point, settings.radius)
        raw = self.counts[y0:y1+1, x0:x1+1].sum(axis=(0, 1), dtype=np.float64)
        cfg = settings.fit
        if cfg.background is not None:
            cfg = replace(cfg, background=cfg.background * (x1 - x0 + 1) * (y1 - y0 + 1))
        return bounds, raw, cfg

    def _pack_trace(self, result, bounds, raw, settings, cfg, source, point):
        values = {**result.values, **_fractions(result.values, settings.fit.components)}
        native_parts, grouped_parts, native_model = fit.trace_components(len(raw), cfg, values)
        return _safe(dict(
            raw=raw, bounds=list(bounds), center=[int(point["x"]), int(point["y"])],
            total=float(raw.sum()), values=values, source=source,
            time=result.time_ns, obs=result.observed, model=result.fitted, residual=result.residual,
            native_model=native_model, native_components=native_parts, components=grouped_parts,
            backend=result.backend, note=result.note, settings=settings.dump(),
            reason=fit.STATUS.get(int(values["status"]), "未识别状态"),
        ))

    def point(self, point, settings: Settings):
        bounds, raw, cfg = self._point_input(point, settings)
        result = fit.fit_trace(raw, cfg)
        return self._pack_trace(result, bounds, raw, settings, cfg, "live", point)

    def map_point(self, point, run: MapRun):
        """Reconstruct a selected map pixel from the prior exact fit snapshot."""
        if point.get("roi") is not None:
            raise ValueError("整图结果只对应单个像素或该像素的拟合邻域，不适用于任意选区。")
        x = _int(point["x"], 0, self.width-1, "X")
        y = _int(point["y"], 0, self.height-1, "Y")
        bounds, raw, cfg = self._point_input(point, run.settings)
        values = {key: value[y, x].item() for key, value in run.result.maps.items()}
        result = fit.replay_trace(raw, cfg, values, run.result.backend, run.result.note)
        return self._pack_trace(result, bounds, raw, run.settings, cfg, "map", point)

    def run(self, settings: Settings, progress=None, cancel=None):
        start = time.perf_counter()
        result = _spatial_map(self.counts, settings, progress, cancel)
        _cancelled(cancel)
        result.maps.update(_fractions(result.maps, settings.fit.components))
        for array in result.maps.values():
            array.flags.writeable = False
        return MapRun(settings, result, time.perf_counter() - start)

    def experimental(self):
        return exports.derived_maps(self.dataset.time_ns + self.dataset.bin_ns / 2, self.counts)


def map_payload(key, values, normalized=False, bins=64, *, meta=None):
    """Send raw little-endian float64 values (including NaNs) to the offline UI."""
    bins = _int(bins, 4, 2048, "柱数")
    arr = exports.normalize_map(values) if normalized else np.asarray(values)
    hist = exports.histogram(arr, bins=bins)
    packed = np.ascontiguousarray(arr, dtype="<f8")
    return _safe(dict(
        **(meta or metric(key)), normalized=bool(normalized), shape=list(arr.shape), histogram=hist,
        raw_histogram=exports.histogram(values, bins=bins) if normalized else None,
        data=base64.b64encode(memoryview(packed).cast("B")).decode("ascii"),
    ))
