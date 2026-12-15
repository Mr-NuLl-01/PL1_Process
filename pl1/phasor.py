"""Measured decay projections and an explicitly separate TIFF coordinate map.

A Fourier coordinate (not a lifetime) is valid without knowing the laser
repetition rate. The period defaults to the span of the original record, never
the macrotime clock or the width of a selected subwindow. No IRF correction is
implied, including when a period is explicitly supplied. A lifetime-only TIFF
has no time axis; it always requires a user-supplied period or frequency.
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
    if not math.isfinite(value) or not lo <= value <= hi:
        raise ValueError(f"{label}超出允许范围 [{lo:g}, {hi:g}]。")
    return float(value)


def _encode(array):
    raw = np.ascontiguousarray(array, dtype="<f8")
    return base64.b64encode(memoryview(raw).cast("B")).decode("ascii")


def phasor_payload(decay, dt_ns, *, period_ns=None, start=0, stop=None,
                   harmonic=1, origin_ns=0., min_counts=1, background=0.):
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
    period = dt * nt if period_ns is None else _number(period_ns, "周期 (ns)", 1e-12, 1e18)
    if not h * dt < period / 2:
        raise ValueError("谐波频率应低于采样频率的一半，请降低阶数或增大周期。")

    n = last - first
    centers = (np.arange(first, last, dtype=np.float64) + 0.5) * dt
    phase = 2 * np.pi * h * ((np.remainder(centers, period) - t0 % period) / period)
    cs, sn = np.cos(phase), np.sin(phase)
    g, s, count = np.empty((3, ny, nx), dtype=np.float64)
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

    config = dict(dt_ns=dt, start=first, stop=last, bins=nt,
                  period_ns=period, period_source="record" if period_ns is None else "manual",
                  harmonic=h, origin_ns=t0, min_counts=threshold, background=level,
                  irf_corrected=False, frequency_mhz=1000 * h / period)
    return dict(shape=[ny, nx], config=config, valid=int(np.isfinite(g).sum()),
                g=_encode(g), s=_encode(s), count=_encode(count))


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
    if (period_ns is None) == (repetition_mhz is None):
        raise ValueError("请填写实际激发周期（ns）或重复频率（MHz），二选一。")
    h = _integer(harmonic, "谐波阶数", 1, 256)
    if period_ns is not None:
        period = _number(period_ns, "激发周期 (ns)", 1e-12, 1e18)
        repetition = 1000.0 / period
        source = "manual_period_ns"
    else:
        repetition = _number(repetition_mhz, "重复频率 (MHz)", 1e-15, 1e15)
        period = 1000.0 / repetition
        source = "manual_repetition_mhz"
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
