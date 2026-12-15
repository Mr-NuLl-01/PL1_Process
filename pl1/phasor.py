"""Measured phasors, optional reference ratios, and *separate* TIFF coordinates.

Desktop period presets are not inferred from a clock or a record. The
standalone raw API retains its explicit record-span Fourier fallback. No
choice of period or time origin by itself constitutes an IRF correction.
"""
from __future__ import annotations

import base64
import math
from numbers import Integral, Real

import numpy as np


def _integer(value, label, lo, hi):
    if isinstance(value, bool) or not isinstance(value, Integral) or not lo <= value <= hi:
        raise ValueError(f"{label}须为 {lo} 到 {hi} 之间的整数。")
    return int(value)


def _number(value, label, lo=0.0, hi=1e15):
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(f"{label}须为实数。")
    if not lo <= value <= hi or not math.isfinite(value):
        raise ValueError(f"{label}超出允许范围 [{lo:g}, {hi:g}]。")
    return float(value)


def _encode(array):
    raw = np.ascontiguousarray(array, dtype="<f8")
    return base64.b64encode(memoryview(raw).cast("B")).decode("ascii")


def _period(period_ns, repetition_mhz, *, record_span=None):
    if period_ns is None and repetition_mhz is None and record_span is not None:
        return record_span, "record"
    if (period_ns is None) == (repetition_mhz is None):
        raise ValueError("请填写实际激发周期（ns）或重复频率（MHz），二选一。")
    if period_ns is not None:
        return _number(period_ns, "激发周期 (ns)", 1e-12, 1e18), "manual_period_ns"
    f = _number(repetition_mhz, "重复频率 (MHz)", 1e-15, 1e15)
    return 1000.0 / f, "manual_repetition_mhz"


def _span(bounds, nt):
    if bounds is None:
        return None
    if not isinstance(bounds, (list, tuple)) or len(bounds) != 2:
        raise ValueError("接收范围无效。")
    start = _integer(bounds[0], "接收起始 bin", 0, nt - 1)
    return [start, _integer(bounds[1], "接收结束 bin", start + 1, nt)]


def _coverage(first, last, dt, period, h, source, active, occupied):
    """Window width is not evidence that all phases were actually acquired."""
    width = (last - first) * dt
    cycles = width / period
    delta = abs(cycles - round(cycles))
    status = "integer"
    if source == "record":
        status = "record_span"
    elif round(cycles) >= 1 and delta <= 1e-9:
        pass
    elif round(cycles) >= 1 and delta <= min(1e-3, dt / period):
        status = "near_integer"
    else:
        status = "partial" if cycles < 1 else "non_integer"

    def beyond(span):
        return span is not None and (first < span[0] or last > span[1])

    block = ""
    if status == "record_span":
        block = "请填写并核实激发周期，记录跨度不能代替激发周期。"
    elif beyond(active):
        block = "窗内含 SET 接收区外的填充道，不能按整周期校正。"
    elif not active and beyond(occupied):
        block = "记录边缘全零，尚未证实完整采集，暂停参考校正。"
    elif status != "integer":
        block = "参考校正需覆盖完整整数个激发周期，不要为凑整而改动激发周期。"
    elif period / (h * dt) < 16:
        block = "每个谐波周期不足 16 道，当前近似校正不适用。"
    return dict(window_ns=width, coverage_cycles=cycles, coverage_status=status,
                unverified_zero_edges=not active and beyond(occupied),
                active_bins=active, occupied_span=occupied, calibration_block=block)


def _reference_ratio(reference, period, h, origin, coverage):
    """One complex multiplier at one frequency, not a deconvolved time series.

    The reference must use record-zero, not a separately aligned peak. The
    continuous reference is an approximation for finite bins. Operational
    barriers for very low modulation and excessive gain are not accuracy
    guarantees; see docs/Phasor.md.
    """
    if coverage["calibration_block"]:
        raise ValueError(coverage["calibration_block"])
    if origin != 0:
        raise ValueError("参考校正统一用记录起点 t₀ = 0，不能叠加峰位对齐。")
    if (not isinstance(reference, dict) or set(reference) != {"g", "s", "tau_ns", "confirmed"}
            or reference["confirmed"] is not True):
        raise ValueError("请核实参考与样品的周期、通道、谐波、时间零点、道宽与积分窗一致。")
    g = _number(reference["g"], "参考 g", -1., 1.)
    s = _number(reference["s"], "参考 s", -1., 1.)
    tau = _number(reference["tau_ns"], "标准寿命 (ns)")
    measured = complex(g, s)
    if not 1e-3 <= abs(measured) <= 1 + 1e-9:
        raise ValueError("参考相量模应在 0.001 到 1 之间，请核查信噪比和坐标。")
    ideal = 1 / complex(1., -2 * np.pi * h * tau / period)
    ratio = ideal / measured
    if abs(ratio) > 20:
        raise ValueError("参考校正将噪声放大超过 20 倍，请换用信号更强的参考。")
    if abs(measured) > 1.05 * abs(ideal):
        raise ValueError("参考调制度明显高于该标准的理想值，请核对寿命、单位及分析频率。")
    return ratio, dict(method="single_frequency_ratio", g=g, s=s, tau_ns=tau,
                       factor_real=ratio.real, factor_imag=ratio.imag)


def phasor_payload(decay, dt_ns, *, period_ns=None, start=0, stop=None,
                   harmonic=1, origin_ns=0., min_counts=1, background=0.,
                   repetition_mhz=None, reference=None, active_bins=None, occupied_span=None):
    """Compute g + is = sum((n-b) exp(+i w (t-t0))) / sum(n-b).

    `decay` has axes Y, X, native microtime. `origin_ns` is measured from
    the left edge of bin zero, not the start of the integration gate. Net
    counts must be positive and >= min_counts. Background is constant per
    pixel per native bin; retain signed differences without rectification.
    Arrays are C-order binary64, little-endian, base64 for JSON transport.
    `count` is raw window intensity (not net); excluded g,s are NaN. This
    analysis never changes a trace, a fit or the workspace revision.
    """
    cube = np.asarray(decay)
    if cube.ndim != 3 or cube.dtype.kind not in "iuf" or not cube.size:
        raise ValueError("需要原始 Y × X × 时间道的光子计数，单幅 TIFF 不含衰减曲线。")
    ny, nx, nt = cube.shape
    if ny * nx > 4_194_304 or max(ny, nx) > 8192:
        raise ValueError("交互相量图支持至多 4194304 像素，单边最多 8192 像素。")
    if nt < 3 or nt > 1_048_576:
        raise ValueError("原始时间道数量应为 3 到 1048576。")
    dt = _number(dt_ns, "道宽 (ns)", 1e-12, 1e12)
    first = _integer(start, "起始 bin", 0, nt - 3)
    last = nt if stop is None else _integer(stop, "结束 bin", first + 3, nt)
    h = _integer(harmonic, "谐波阶数", 1, 256)
    t0 = _number(origin_ns, "时间零点 (ns)", -1e15)
    threshold = _number(min_counts, "净光子阈值")
    level = _number(background, "背景 (counts/bin)")
    period, source = _period(period_ns, repetition_mhz, record_span=dt * nt)
    if source == "manual_period_ns":
        source = "manual"  # retained raw API label
    if not h * dt < period / 2:
        raise ValueError("谐波频率应低于采样频率的一半，请降低阶数或增大周期。")
    active, occupied = _span(active_bins, nt), _span(occupied_span, nt)
    if active and level and (first < active[0] or last > active[1]):
        raise ValueError("请先将积分窗设在 SET 接收区内，不能对填充道扣除背景。")
    coverage = _coverage(first, last, dt, period, h, source, active, occupied)
    calibrated = reference is not None
    calibration = None
    if calibrated:
        ratio, calibration = _reference_ratio(reference, period, h, t0, coverage)

    n = last - first
    centers = (np.arange(first, last, dtype=np.float64) + 0.5) * dt
    phase = 2 * np.pi * h * ((np.remainder(centers, period) - t0 % period) / period)
    cs, sn = np.cos(phase), np.sin(phase)
    g, s, count = np.empty((3, ny, nx), dtype=np.float64)
    pooled = 0j
    total_net = 0.
    # Avoid a copy of the full Y,X,T cube, even for a strided gate.
    cols = max(1, min(nx, (1 << 20) // n))
    rows = max(1, (1 << 20) // (cols * n))
    for y in range(0, ny, rows):
        for x in range(0, nx, cols):
            tile = np.s_[y:y + rows, x:x + cols]
            a = cube[tile][..., first:last].astype(np.float64, copy=True)
            if not np.isfinite(a).all() or a.min() < 0 or a.max() > 2**53:
                raise ValueError("相量分析需要有限、非负的原始光子计数。")
            count[tile] = a.sum(axis=-1)
            a -= level
            net = count[tile] - level * n
            valid = (net > 0) & (net >= threshold)
            # Do not clip phasors to a semicircle: truncation, background,
            # IRF delays or noise can all place valid observations outside it.
            net[~valid] = np.nan
            g[tile] = np.einsum("ijk,k->ij", a, cs) / net
            s[tile] = np.einsum("ijk,k->ij", a, sn) / net
            # A pooled standard uses photon weights, distinct from the
            # equal-pixel votes of the density. Invalid pixels never enter.
            total_net += float(net[valid].sum())
            pooled += complex(np.sum((g[tile] * net)[valid]),
                              np.sum((s[tile] * net)[valid]))

    preview = None
    if total_net:
        z0 = (pooled / total_net) * np.exp(2j * np.pi * h * (t0 % period) / period)
        preview = dict(g=float(z0.real), s=float(z0.imag), net_counts=total_net)
    original = {}
    if calibrated:
        original = dict(g_uncorrected=_encode(g), s_uncorrected=_encode(s))
        g, s = g * ratio.real - s * ratio.imag, g * ratio.imag + s * ratio.real
    config = dict(source="tdflim_counts", method="reference_ratio" if calibrated else "fourier_projection",
                  measured=True, dt_ns=dt, start=first, stop=last, bins=nt,
                  period_ns=period, period_source=source,
                  repetition_mhz=None if source == "record" else 1000 / period,
                  harmonic=h, origin_ns=t0, min_counts=threshold, background=level,
                  origin_source="record_start" if t0 == 0 else "manual",
                  irf_corrected=calibrated, frequency_mhz=1000 * h / period,
                  background_warning=bool(level and coverage["unverified_zero_edges"]),
                  reference=calibration, pooled_uncorrected_t0_zero=preview, **coverage)
    return dict(shape=[ny, nx], config=config, valid=int(np.isfinite(g).sum()),
                g=_encode(g), s=_encode(s), count=_encode(count), **original)


def lifetime_phasor_payload(lifetime_ns, *, period_ns=None, repetition_mhz=None, harmonic=1):
    """Place a numerical lifetime on the ideal *continuous* single-decay arc.

    This is a change of coordinates, not a Fourier measurement. There is no
    decay cube, no photon field, no gate/IRF recovery and no inferred period.
    A positive lifetime gives one vote irrespective of the displayed LUT.
    """
    image = np.asarray(lifetime_ns)
    if image.ndim != 2 or not image.size or image.dtype.kind not in "iuf":
        raise ValueError("需要单幅 Y × X 寿命数值图，单位 ns。")
    if image.size > 4_194_304 or max(image.shape) > 8192:
        raise ValueError("交互相量图支持至多 4194304 像素，单边最多 8192 像素。")
    period, source = _period(period_ns, repetition_mhz)
    h = _integer(harmonic, "谐波阶数", 1, 256)
    repetition = 1000.0 / period if repetition_mhz is None else float(repetition_mhz)
    tau = image.astype(np.float64, copy=False)
    valid = np.isfinite(tau) & (tau > 0)
    g = np.full(tau.shape, np.nan)
    s = np.full(tau.shape, np.nan)
    # TIFF values can span the full float32 range. For u > 1 evaluate at
    # 1/u, keeping large lifetimes finite and avoiding squared overflow.
    scale = 2 * np.pi * h / period
    small = valid & (tau <= 1 / scale)
    large = valid & ~small
    u = tau[small] * scale
    g[small] = 1.0 / (1.0 + u * u)
    s[small] = u * g[small]
    inv = (1 / scale) / tau[large]
    g[large] = inv * inv / (1.0 + inv * inv)
    s[large] = inv / (1.0 + inv * inv)
    config = dict(source="lifetime_tiff_ns", method="monoexponential_equivalent",
                  measured=False, lifetime_units="ns", harmonic=h, period_ns=period,
                  period_source=source, repetition_mhz=repetition,
                  frequency_mhz=h * repetition, valid_rule="finite_positive")
    return dict(shape=list(tau.shape), config=config, valid=int(valid.sum()),
                g=_encode(g), s=_encode(s), lifetime_ns=_encode(tau))
