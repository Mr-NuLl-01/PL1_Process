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

from . import exports, fit, gating
from .reader import Dataset


@dataclass(frozen=True)
class Settings:
    """One reproducible fit request. Gate endpoints are zero-based native bins."""
    fit: fit.FitConfig
    radius: int = 0
    gate_mode: str = "manual"
    occupied_stop: bool = False

    peak_start: int | None = None
    peak_stop: int | None = None
    peak_rebin: int | None = None
    peak_offset: int = 0
    reference_radius: int = 16
    engine: str = "native"

    def search(self, active):
        return (active[0] if self.peak_start is None else self.peak_start,
                active[1] if self.peak_stop is None else self.peak_stop)

    def dump(self):
        fields = asdict(self)
        options = fields.pop("fit")
        for key in ("tau_init", "amp_init", "tau_fix", "amp_fix"):
            options[key] = list(options[key])
        return {**options, **fields}


@dataclass(frozen=True)
class MapRun:
    settings: Settings
    result: Any
    seconds: float
    include_candidates: bool = False
    accepted_maps: dict | None = None
    engine_data: dict | None = None

    def policy(self):
        maps = self.result.maps
        valid = int(maps["valid"].sum())
        count = int(maps["candidate_mask"].sum())
        return dict(engine=self.settings.engine, include_candidates=self.include_candidates, candidate_count=count,
                    last_iteration_count=int(maps["last_iteration_mask"].sum()),
                    unavailable_count=int(maps["valid"].size)-valid-count, valid=valid)

    def with_candidates(self, enabled):
        """Legacy API compatibility. Every returned value is already shown."""
        if type(enabled) is not bool:
            raise ValueError("候选开关应为布尔值")
        return self


def _candidate_estimates(k):
    # Statistical validity, diagnostics, selected order and all standard errors
    # stay on the original acceptance mask even when a rejected fit is shown.
    yield from ("tau_amp", "tau_int", "background", "quality", "wls_reduced")
    for j in range(1, k+1):
        for field in ("tau", "amp", "fraction", "alpha", "window_fraction"):
            yield f"{field}_{j}"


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
    try:
        n = float(value)
    except OverflowError as exc:
        raise ValueError(f"{label}超出数值范围") from exc
    if not math.isfinite(n) or n < low:
        raise ValueError(f"{label}必须为不小于 {low} 的有限数")
    return n


def make_settings(dataset: Dataset, params: dict, *, preview=False) -> Settings:
    from .engines import ENGINES
    engine = params.get("engine","native")
    if not isinstance(engine,str) or engine not in ENGINES:
        raise ValueError("未登记的拟合引擎")
    bounds_policy = params.get("bounds_policy","wide")
    if bounds_policy not in ("wide","legacy"):
        raise ValueError("未知寿命边界策略")
    length = dataset.counts.shape[-1]
    active = dataset.metadata.get("active_bins") or [0, length]
    mode = params.get("gate_mode", "manual")
    if mode not in gating.MODES:
        raise ValueError("未知的拟合区间模式")
    start = _int(params.get("start", active[0]), 0, length - 1, "起始 bin")
    stop = _int(params.get("stop", active[1]), 1, length, "结束 bin")
    if not (active[0] <= start < active[1] and active[0] < stop <= active[1]):
        raise ValueError(f"拟合区间须在有效采集区 [{active[0]}, {active[1]}) 内；区间外填充道不是实测零计数")
    components = _int(params.get("components", 1), 1, 3, "指数项数")
    choice = params.get("model_choice", "strict")
    if choice not in ("strict", "bic"):
        raise ValueError("指数阶数策略须为 strict 或 bic")
    loss = params.get("loss", "poisson")
    fit.validate_loss(loss, choice)
    occupied_stop = params.get("occupied_stop", False)
    span = dataset.metadata.get("occupied_span")
    if not isinstance(occupied_stop, bool) or (
            occupied_stop and (not span or span[1] >= length or stop != span[1])):
        raise ValueError("全零边建议仅对当前数据的建议终点有效，请确认实际 T₂。")
    rebin = _int(params.get("rebin", 1), 1, length, "时间合并")
    export_axis = params.get("export_axis", False)
    if not isinstance(export_axis, bool):
        raise ValueError("export_axis 必须是布尔值")
    if export_axis:
        if mode != "manual" or choice != "strict":
            raise ValueError("导出轴对照需要全图共用手动区间和固定阶数。")
        fit.projection.validate_axis(start, stop, rebin, length)
    iters = _int(params.get("max_iter", 80), 2, 800, "最大迭代次数")
    backend = params.get("backend", "auto")
    if backend not in ("cpu", "auto", "cuda"):
        raise ValueError("计算后端应为 auto、cpu 或 cuda")
    # Not enough observations for the fit and at least one residual degree of freedom.
    fixed = _real(params.get("background"), "固定背景", optional=True)
    rows = {}
    for name in ("tau_init", "amp_init", "tau_fix", "amp_fix"):
        items = params.get(name, ())
        if not isinstance(items, (list, tuple)) or len(items) not in (0, components):
            raise ValueError(f"{name} 需要与指数项数相符的数组")
        rows[name] = tuple(items)
    tau_min = _real(params.get("tau_min_ns"), "τ 下界", optional=True)
    tau_max = _real(params.get("tau_max_ns"), "τ 上界", optional=True)
    if tau_min == 0 or tau_max == 0 or (tau_min and tau_max and tau_min >= tau_max):
        raise ValueError("τ 范围应满足 0 < 下界 < 上界")
    cfg = fit.FitConfig(
        dt_ns=dataset.bin_ns, start=start, stop=stop, components=components, rebin=rebin,
        bounds_policy=bounds_policy,
        min_counts=_real(params.get("min_counts", 0), "最低光子数"),
        backend=backend, tau_min_ns=tau_min, tau_max_ns=tau_max, max_iter=iters,
        background=fixed, background_start=params.get("background_start"),
        background_stop=params.get("background_stop"), model_choice=choice, loss=loss, export_axis=export_axis,
    )
    cfg = replace(cfg, **rows, amp_min=_real(params.get("amp_min"), "振幅下界", optional=True),
                  amp_max=_real(params.get("amp_max"), "振幅上界", optional=True))
    fit.validate_parameters(cfg)
    short = math.ceil((stop-start)/rebin) < cfg.minimum_groups
    if mode == "manual" and (stop <= start or short and not (preview and engine == "native")):
        raise ValueError(f"拟合窗口过窄，至少需要 {cfg.minimum_groups} 个合并后的时间点。请扩大区间或提高 Res。")
    fit.validate_background(cfg, length, active, check_overlap=mode == "manual")
    def optional_int(key, low, high):
        return None if params.get(key) is None else _int(params[key], low, high, key)
    s = Settings(cfg, _int(params.get("radius", 0), 0, 4, "空间半径"), mode, occupied_stop,
                 optional_int("peak_start", active[0], active[1]-1),
                 optional_int("peak_stop", active[0]+1, active[1]),
                 optional_int("peak_rebin", 1, length),
                 _int(params.get("peak_offset", 0), -length, length, "峰偏移"),
                 _int(params.get("reference_radius", 16), 0, max(16, length), "参考半径"), engine)
    lo, hi = s.search(active)
    if hi <= lo:
        raise ValueError("寻峰范围为空")
    if mode not in gating.INDEPENDENT and s.peak_offset:
        raise ValueError("峰偏移只适用于独立定位模式")
    return s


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


def _spatial_map(data, settings, progress, cancel, active, global_peak):
    """Tile a neighbourhood fit by rows to bound RAM; never crop its halo."""
    r = settings.radius
    h, w, n = data.shape
    if not r:
        from .parallel import worker_count, run_tiles
        workers = worker_count(data.shape, settings)
        if workers > 1:
            return run_tiles(data, settings, active, global_peak, workers, progress, cancel)
        return gating.apply(data, settings.fit, settings.gate_mode, active, global_peak, progress, cancel, settings=settings)
    height = max(1, (16 << 20) // max(1, w * n * 8))
    full, candidates = {}, {}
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
            res = gating.apply(src, cfg, settings.gate_mode, active, global_peak, advance, cancel, settings=settings)
            offset += src.size // n
            if res.backend != "none" and res.backend not in backends:
                backends.append(res.backend)
            if res.note and res.note not in notes:
                notes.append(res.note)
            for output, arrays in ((full, res.maps), (candidates, res.candidates)):
                for key, values in arrays.items():
                    if key not in output:
                        output[key] = np.empty((h, w), dtype=values.dtype)
                    output[key][first:last][target] = values
    return fit.MapResult(maps=full, backend="+".join(backends) or "none",
                         note=" / ".join(notes), candidates=candidates)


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
    "tau_export_int": ("对照寿命 · 零时刻外推", "Export-axis extrapolated lifetime", "ns", "inferno"),
    "origin_decades": ("外推放大 · 快慢比", "Origin shift in log10 amplitude ratio", "decades", "magma"),
    "tau_export_se": ("对照寿命 · 局部标准误", "Export-axis local standard error", "ns", "magma"),
    "peak_bin": ("自动峰位", "Detected peak", "native bin", "cividis"),
    "raw_peak_bin": ("原始最高道", "First native maximum", "native bin", "cividis"),
    "peak_ties": ("原始最高点个数", "Native maxima", "bins", "cividis"),
    "group_peak_bin": ("最高组起点", "Maximum group start", "native bin", "cividis"),
    "pulse_peak_bin": ("邻道支持峰", "Supported peak", "native bin", "cividis"),
    "reference_peak_bin": ("全图参考峰", "Frame reference", "native bin", "cividis"),
    "support_pixels": ("实际支持像素数", "Spatial support", "pixels", "viridis"),
    "free_parameters": ("自由参数数", "Free parameters", "", "viridis"),
    "dof": ("残差自由度", "Residual degrees of freedom", "", "viridis"),
    "background_se": ("背景标准误", "Background SE", "counts/bin", "magma"),
    "evaluation_only": ("全参数固定", "Evaluation only", "0 / 1", "grayscale"),
    "reliability": ("可靠性提示", "Reliability screen", "code", "viridis"),
    "converged": ("数值收敛", "Convergence", "0 / 1", "grayscale"),
    "warning_flags": ("诊断警告位", "Warning flags", "mask", "cividis"),
    "start_count": ("初值数", "Initializations", "", "viridis"),
    "near_count": ("近优解数", "Near-optimal starts", "", "viridis"),
    "start_spread": ("近优寿命分歧", "Maximum absolute log lifetime ratio", "", "magma"),
    "slow_bg_corr": ("慢寿命与背景相关", "Slow lifetime-background correlation", "", "balance"),
    "info_min_eigen": ("归一化信息矩阵最小特征值", "Minimum normalized information eigenvalue", "", "magma"),
    "gate_start": ("实际拟合起点", "Actual fit start", "native bin", "cividis"),
    "background": ("常数背景", "Constant background", "counts/bin", "cividis"),
    "quality": ("Poisson 偏差 / 自由度", "Poisson deviance / dof", "", "cividis"),
    "wls_reduced": ("实测加权残差平方和 / 自由度", "Measured WLS / dof", "", "cividis"),
    "bic": ("BIC", "Bayesian information criterion", "", "cividis"),
    "used_components": ("实际指数阶数", "Selected order (0 = invalid)", "order", "turbo"),
    "requested_status": ("最高阶原始状态", "Requested order status", "code", "turbo"),
    "max_relative_se": ("最大相对标准误", "Maximum lifetime SE / lifetime", "", "magma"),
    "bic_gap": ("前两名 BIC 差值", "BIC gap: next minus best", "", "cividis"),
    "candidate_mask": ("可回放异常候选", "Available rejected candidates", "0 / 1", "grayscale"),
    "last_iteration_mask": ("未收敛·末次迭代", "Unconverged last iterate", "0 / 1", "grayscale"),
    "candidate_included": ("已纳入异常候选", "Included rejected candidates", "0 / 1", "grayscale"),
    "iss_tau_amplitude_reported": ("ISS 原厂振幅加权", "ISS reported amplitude-weighted lifetime", "ns", "turbo"),
    "iss_tau_fraction_reported": ("ISS 原厂分数加权", "ISS reported fraction-weighted lifetime", "ns", "turbo"),
    "iss_replay_error": ("ISS 重建差异（诊断）", "ISS replay difference (diagnostic)", "relative", "turbo"),
    "reference_drift": ("参考暗窗漂移（诊断）", "Reference window drift (diagnostic)", "0 / 1", "grayscale"),
    "valid": ("有拟合数值", "Fit output present", "0 / 1", "grayscale"),
    "status": ("状态码", "Fit status", "code", "turbo"),
    "preview_ns": ("文件预览值", "File preview (not refitted)", "ns", "inferno"),
    "mean_arrival": ("平均到达时间", "Mean arrival time", "ns", "magma"),
    "arrival_std": ("时间分布标准差", "Arrival time spread", "ns", "magma"),
    "phasor_g": ("快捷 G · 记录周期 t₀=0", "Uncalibrated G (record period, t0=0)", "", "balance"),
    "phasor_s": ("快捷 S · 记录周期 t₀=0", "Uncalibrated S (record period, t0=0)", "", "balance"),
}
for _i in range(1, 4):
    _METRICS[f"bic_{_i}"] = (f"候选 {_i} 阶 BIC", f"BIC order {_i}", "", "cividis")
    _METRICS[f"status_{_i}"] = (f"候选 {_i} 阶状态", f"Status order {_i}", "code", "turbo")
    _METRICS[f"tau_{_i}"] = (f"分量寿命 τ{_i}", f"Lifetime {_i}", "ns", "inferno")
    _METRICS[f"amp_{_i}"] = (f"分量振幅 A{_i}", f"Amplitude {_i}", "counts/bin", "viridis")
    _METRICS[f"amp_se_{_i}"] = (f"振幅 A{_i} 标准误", f"Amplitude {_i} SE", "counts/bin", "magma")
    _METRICS[f"tau_se_{_i}"] = (f"τ{_i} 标准误", f"Lifetime {_i} SE", "ns", "cividis")
    _METRICS[f"fraction_{_i}"] = (f"积分占比 f{_i}", f"Integrated fraction {_i}", "", "viridis")
    _METRICS[f"window_fraction_{_i}"] = (f"有限窗贡献 {_i}", f"In-gate signal fraction {_i}", "", "viridis")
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
        # Model selection leaves missing terms NaN. They do not contribute
        # to the denominator, and their own fractions must stay missing.
        f /= np.nansum(f, axis=0)
        a /= np.nansum(a, axis=0)
    out = {}
    for i in range(n):
        out[f"alpha_{i+1}"] = a[i]
        out[f"fraction_{i+1}"] = f[i]
    return out


def source_indices(work):
    """Numerical location within the acquisition, not identifying data."""
    if work is None:
        return {}
    meta = work.dataset.metadata
    return dict(channel_index_0based=work.channel,
                series_index_0based=meta.get("series", 0), series_count=meta.get("series_count", 1),
                frame_index_0based=meta.get("frame", 0), frame_count=meta.get("frame_count", 1))


def pooled_reference(global_trace, cfg):
    """Screen the selected frame/channel once, never overlapping box sums."""
    if not cfg.background_width:
        return None
    y = global_trace[cfg.background_start:cfg.background_stop]
    midpoint = len(y)//2
    return dict(drift=bool(fit.reference_drift(y)),
                early=float(y[:midpoint].mean()), late=float(y[midpoint:].mean()),
                counts=float(y.sum()), units="counts/native bin, entire channel and frame")


def _background_check(raw, native_model, bounds, cfg, result, global_trace, *, candidate=False):
    """Trace diagnostics in native channels, independent of plot scaling.

    Late bins need not be dark. Their arithmetic means are empirical checks,
    not baseline constraints, and the exact same checks are used on replay.
    """
    x0, y0, x1, y1 = bounds
    pixels = (x1 - x0 + 1) * (y1 - y0 + 1)
    b = result.values["background"] if result.values["valid"] or candidate else None

    def region(a, z, is_reference=False):
        obs = raw[a:z]
        expected = b if is_reference else float(native_model[a:z].mean()) if b is not None else None
        return dict(start=int(a), stop=int(z), counts=float(obs.sum()),
                    zeros=int(np.count_nonzero(obs == 0)), mean=float(obs.mean()),
                    expected=expected, drift=bool(fit.reference_drift(obs)) if len(obs) >= 8 else None)

    n = cfg.stop - cfg.start
    first = cfg.stop - min(n, max(8, n // 4))
    edges = np.linspace(first, cfg.stop, min(3, cfg.stop - first) + 1, dtype=int)
    late = region(first, cfg.stop) if n else None
    reference = (region(cfg.background_start, cfg.background_stop, True)
                 if cfg.background_width else None)
    # A visibly sloped signal is not the same as a sloped baseline. Report
    # the exact remaining contribution at the last native bin; don't roll
    # a partial group into an apparent change in the background level.
    end = float(native_model[cfg.stop-1]) if b is not None and n else None
    signal = None if end is None else max(0., end-b)
    return dict(mode=cfg.background_mode, units="counts/native bin over selected support",
                end_expected=end, end_signal=signal,
                end_signal_fraction=(signal/end if end else None),
                pixels=pixels, per_pixel=None if b is None else b / pixels,
                per_full_group=None if b is None else b * cfg.rebin,
                zero_groups=int(np.count_nonzero(result.observed == 0)),
                zero_bins=int(np.count_nonzero(raw[cfg.start:cfg.stop] == 0)),
                reference=reference, late=late, pooled_reference=pooled_reference(global_trace, cfg),
                low_groups=int(np.count_nonzero(result.observed < 5)),
                blocks=[region(a, z) for a, z in zip(edges[:-1], edges[1:])])


def residual_diagnostics(result, cfg):
    y, mu = result.observed, result.fitted
    raw = y-mu
    with np.errstate(divide="ignore", invalid="ignore"):
        d = np.where(y > 0, y*np.log(y/mu), 0.)-raw
        residuals = dict(raw=raw, pearson=raw/np.sqrt(mu),
                         deviance=np.sign(raw)*np.sqrt(2*np.maximum(d, 0.)),
                         device=raw/np.sqrt(np.maximum(1., y)))
    segments = []
    if len(y):
        for ix in np.array_split(np.arange(len(y)), min(3, len(y))):
            obs, pred = y[ix].sum(), mu[ix].sum()
            segments.append(dict(start=cfg.start+ix[0]*cfg.rebin,
                                 stop=min(cfg.stop, cfg.start+(ix[-1]+1)*cfg.rebin),
                                 observed=obs, expected=pred,
                                 pearson_sum=(obs-pred)/np.sqrt(pred) if pred > 0 else None))
    return dict(residuals=residuals, segments=segments)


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
        self.active = dataset.metadata.get("active_bins") or [0, self.n]
        lo, hi = self.active
        gate_counts = self.global_trace[lo:hi]
        self.peak = int(lo+np.argmax(gate_counts)) if gate_counts.size and np.max(gate_counts) > 0 else -1
        self.resolutions = resolution_options(self.n)
        self.preferred_rebin = next((r["rebin"] for r in self.resolutions if r["res"] <= 320),
                                    self.resolutions[-1]["rebin"])
        # A nominal global start is useful for manual edits, but local gates
        # are always computed on the exact count support selected for fitting.
        active = self.active
        start = self.peak if self.peak >= 0 else active[0]
        self.defaults = dict(start=start, stop=active[1], components=1, min_counts=0,
                             rebin=self.preferred_rebin, radius=0, backend="auto",
                             background=None, background_start=None, background_stop=None,
                             tau_min_ns=None, tau_max_ns=None, max_iter=80,
                             model_choice="strict", loss="poisson", export_axis=False, occupied_stop=False,
                             peak_start=None, peak_stop=None, peak_rebin=None, peak_offset=0, reference_radius=16)

    def desktop_defaults(self):
        """Explicit desktop policy, independent of legacy recipe and API defaults."""
        # Manual T1 is the measured maximum. A short tail must result in
        # the normal, visible window warning, not a fit of the entire pulse.
        return dict(self.defaults, backend="cpu", gate_mode="manual", loss="measured_wls",
                    engine="native", bounds_policy="wide",
                    tau_init=[], amp_init=[], tau_fix=[], amp_fix=[], amp_min=None, amp_max=None)

    def describe(self):
        return _safe(dict(
            source_kind="tdflim", has_trace=True, channel=self.channel,
            channels=self.dataset.channel_names, height=self.height,
            width=self.width, n=self.n, dt=self.dataset.bin_ns, peak=self.peak,
            raw_peak=int(np.argmax(self.global_trace)),
            total=self.intensity.sum(dtype=np.uint64), meta=self.dataset.metadata,
            defaults={**self.defaults, "gate_mode": "manual"}, resolutions=self.resolutions,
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

    def reference_peak(self, settings):
        search = settings.search(self.active)
        if tuple(self.active) == search:
            return self.peak
        return int(gating.measured_peak(self.global_trace, search))

    def _point_input(self, point, settings: Settings):
        x0, y0, x1, y1 = bounds = self.selection(point, settings.radius)
        raw = self.counts[y0:y1+1, x0:x1+1].sum(axis=(0, 1), dtype=np.float64)
        cfg = settings.fit
        if cfg.background is not None:
            cfg = replace(cfg, background=cfg.background * (x1 - x0 + 1) * (y1 - y0 + 1))
        return bounds, raw, cfg

    def _pack_trace(self, stored, backend, note, bounds, raw, settings, cfg, source, point,
                    candidate=None):
        replayable = bool(not stored["valid"] and candidate and candidate["available"])
        reason = fit.STATUS.get(int(stored["status"]), "未识别状态")
        if stored["valid"]:
            if stored.get("evaluation_only"):
                reason += " · 全固定模型评估"
            elif settings.engine == "native" and not stored["converged"]:
                reason += " · 保留未收敛末次迭代"
        elif replayable:
            reason += " · 旧版诊断回放"
        elif stored["status"] == 4:
            reason = "手动初值超出本窗口搜索范围，未运行求解"
        actual = stored.get("gate_start", cfg.start)
        if stored["status"] == 11 and settings.gate_mode == "manual" and not stored["valid"]:
            # A real, short window is still displayable. Keep its exact
            # raw/group counts and nominal T1; do not fabricate a fit.
            left = np.arange(cfg.start, cfg.stop, cfg.rebin)
            widths = np.minimum(cfg.rebin, cfg.stop-left)
            t = (left + (widths-1)*.5)*cfg.dt_ns
            obs = np.add.reduceat(raw[:cfg.stop], left, dtype=np.float64)
            absent = np.full(len(left), np.nan)
            result = fit.PointResult(stored, t, obs, absent, absent, backend, note)
            native_parts = np.full((cfg.components, len(raw)), np.nan)
            grouped_parts = np.full((cfg.components, len(left)), np.nan)
            native_model = np.full(len(raw), np.nan)
        elif np.isfinite(actual):
            cfg = replace(cfg, start=int(actual))
            if replayable:
                result = fit.replay_candidate(raw, cfg, candidate, backend, note)
                native_parts, grouped_parts, native_model = fit.candidate_components(len(raw), cfg, candidate)
                # Use the original status record. A curve is displayable even
                # though the original fitted parameters were rejected.
                shown = {k: candidate[k] for k in _candidate_estimates(cfg.components)
                         if k in candidate and k in stored}
                result = replace(result, values={**stored, **shown})
            else:
                result = fit.replay_trace(raw, cfg, stored, backend, note)
                native_parts, grouped_parts, native_model = fit.trace_components(len(raw), cfg, stored)
        else:
            # No usable interval: preserve the unmodified raw trace, but no
            # invented fitted samples or placeholder fit at the window start.
            cfg = replace(cfg, start=cfg.stop)
            empty = np.empty(0)
            result = fit.PointResult(stored, empty, empty, empty, empty, backend, note)
            native_parts = np.full((cfg.components, len(raw)), np.nan)
            grouped_parts = np.empty((cfg.components, 0))
            native_model = np.full(len(raw), np.nan)
        values = {**result.values, **_fractions(result.values, settings.fit.components)}
        lo, hi = self.active
        local = int(gating.measured_peak(raw, self.active, stop=cfg.stop))
        hi = cfg.stop
        measured_peak = int(np.argmax(raw[lo:hi])) + lo if np.any(raw[lo:hi]) else None
        a, z = settings.search(self.active)
        width = settings.peak_rebin or cfg.rebin
        left, grouped = gating.peak_grid(raw, (a, z), width)
        ties = np.flatnonzero(raw[a:z] == raw[a:z].max()) + a if raw[a:z].any() else []
        groups = left[grouped == grouped.max()] if grouped.any() else []
        x0, y0, x1, y1 = bounds
        values["support_pixels"] = (x1-x0+1)*(y1-y0+1)
        gate_check = dict(mode=settings.gate_mode, measured_max=measured_peak,
                          raw_peaks=ties, group_peaks=groups,
                          group_peak=groups[0] if len(groups) else None,
                          group_stop=min(z, (groups[0]//width+1)*width) if len(groups) else None,
                          pulse_peak=values["pulse_peak_bin"], reference_peak=values["reference_peak_bin"],
                          search_start=a, search_stop=z,
                          local_peak=None if local < 0 else local,
                          global_peak=None if self.peak < 0 else self.peak,
                          start=actual, stop=cfg.stop,
                          nominal_start=settings.fit.start,
                          before_peak=bool(local >= 0 and actual < local))
        return _safe(dict(
            **residual_diagnostics(result, cfg), raw=raw, bounds=list(bounds), center=[int(point["x"]), int(point["y"])],
            total=float(raw.sum()), values=values, source=source,
            time=result.time_ns, obs=result.observed, model=result.fitted, residual=result.residual,
            native_model=native_model, native_components=native_parts, components=grouped_parts,
            candidate=candidate,
            background_check=_background_check(raw, native_model, bounds, cfg, result, self.global_trace,
                                               candidate=replayable),
            gate_check=gate_check, backend=result.backend, note=result.note,
            settings={**settings.dump(), "start": cfg.start},
            reason=reason,
        ))

    def point(self, point, settings: Settings, *, engine_dir=None):
        if settings.engine != "native":
            from .engines import external
            return external(self,settings,engine_dir,point=point)
        bounds, raw, cfg = self._point_input(point, settings)
        cfg = replace(cfg, backend="cpu")
        if settings.gate_mode == "manual" and math.ceil((cfg.stop-cfg.start)/cfg.rebin) < cfg.minimum_groups:
            values = fit._empty(1, cfg.components, cfg.model_choice, cfg.loss, cfg.export_axis,
                                manual=cfg.manual_parameters)
            stored = {key: value.item() for key, value in values.items()}
            peaks = gating.peak_maps(raw, settings.search(self.active), settings.peak_rebin or cfg.rebin,
                                      self.reference_peak(settings))
            stored.update({k:v.item() for k,v in peaks.items()})
            stored.update(status=11, gate_start=cfg.start, counts=float(raw[cfg.start:cfg.stop].sum()))
            return self._pack_trace(stored, "none", "窗口过窄，仅预览原始数据", bounds, raw, settings,
                                    cfg, "live", point)
        result = gating.apply(raw, cfg, settings.gate_mode, self.active,
                              self.reference_peak(settings), settings=settings)
        stored = {key: value.item() for key, value in result.maps.items()}
        return self._pack_trace(stored, result.backend, result.note, bounds, raw, settings, cfg,
                                "live", point, fit.candidate_point(result.candidates))

    def map_point(self, point, run: MapRun):
        """Reconstruct a selected map pixel from the prior exact fit snapshot."""
        if point.get("roi") is not None:
            raise ValueError("整图结果只对应单个像素或该像素的拟合邻域，不适用于任意选区。")
        if run.settings.engine != "native":
            from .engines import ENGINES
            return ENGINES[run.settings.engine].replay(self,point,run)
        x = _int(point["x"], 0, self.width-1, "X")
        y = _int(point["y"], 0, self.height-1, "Y")
        bounds, raw, cfg = self._point_input(point, run.settings)
        # Point replay is independent of the current map inclusion policy.
        accepted = run.accepted_maps if run.include_candidates else run.result.maps
        values = {key: value[y, x].item() for key, value in accepted.items()
                  if key not in ("candidate_mask", "candidate_included", "last_iteration_mask")}
        return self._pack_trace(values, run.result.backend, run.result.note, bounds, raw,
                                run.settings, cfg, "map", point,
                                fit.candidate_point(run.result.candidates, (y,x)))

    def run(self, settings: Settings, progress=None, cancel=None, *, engine_dir=None):
        if settings.engine != "native":
            from .engines import external
            return external(self,settings,engine_dir,progress=progress,cancel=cancel)
        start = time.perf_counter()
        result = _spatial_map(self.counts, settings, progress, cancel, self.active,
                              self.reference_peak(settings))
        r = settings.radius
        def span(n):
            i = np.arange(n)
            return np.minimum(i+r+1, n)-np.maximum(0, i-r)
        result.maps["support_pixels"] = span(self.height)[:, None]*span(self.width)
        _cancelled(cancel)
        result.maps.update(_fractions(result.maps, settings.fit.components))
        candidates = result.candidates
        # A diagnostic is not a second or excluded estimate. Count the
        # returned native model even when no legacy side record exists.
        maps = result.maps
        mask = candidates["available"] & ~maps["valid"]
        last = (maps["valid"] & ~maps["converged"] & np.logical_not(maps.get("evaluation_only", False)))
        last |= mask & candidates["last_iteration"]
        result.maps.update(candidate_mask=mask, candidate_included=np.zeros_like(mask),
                           last_iteration_mask=last)
        for arrays in (result.maps, candidates):
            for array in arrays.values():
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
