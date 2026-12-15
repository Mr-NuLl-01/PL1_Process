"""A *derived comparison layer*, not a change of the physical bin clock.

Group amplitudes at the first selected channel, extrapolate them to channel
zero and intensity-average on a full-window endpoint-labelled export axis.
No data values or solver decisions change when this layer is requested.
"""
from __future__ import annotations

from numbers import Integral, Real

import numpy as np


def validate_axis(start, stop, rebin, n_bins):
    if (any(not isinstance(x, Integral) or isinstance(x, (bool, np.bool_))
            for x in (start, stop, rebin, n_bins)) or not 0 <= start < stop <= n_bins
            or not 0 < rebin < n_bins or n_bins % rebin or start % rebin or stop % rebin):
        raise ValueError("导出轴对照需要完整分组：总道数、T₁、T₂ 都须为合并宽度的整倍数。")


def _s(q):
    # q/(exp(q)-1), stable both near zero and at very large q.
    return q * np.exp(-q) / -np.expm1(-q)


def _project(amplitude, tau, *, start, rebin, dt_ns, n_bins, label_axis=False):
    """Return mean, extrapolation leverage and gradient wrt [log A,log τ]."""
    validate_axis(start, n_bins, rebin, n_bins)
    a, tau = (np.asarray(z, dtype=np.float64) for z in (amplitude, tau))
    if (a.shape != tau.shape or a.ndim not in (1, 2) or not a.shape[-1]
            or not isinstance(dt_ns, Real) or isinstance(dt_ns, (bool, np.bool_))
            or not np.isfinite(dt_ns) or dt_ns <= 0 or not isinstance(label_axis, bool)):
        raise ValueError("导出轴对照的分量、起点或时间刻度无效。")
    absent = (np.isnan(a) & np.isnan(tau)) | ((a == 0) & (np.isnan(tau) | (tau > 0)))
    active = (a > 0) & (tau > 0) & np.isfinite(a) & np.isfinite(tau)
    if not (active | absent).all() or np.isinf(tau).any():
        raise ValueError("需要非负振幅和正寿命；缺项应成对标记为 NaN。")
    # The model amplitudes refer to ONE NATIVE BIN at the left gate.
    # Sum complete adjacent bins analytically before shifting the origin.
    ratio = 1.0 if label_axis else n_bins / (n_bins - rebin)
    with np.errstate(invalid="ignore", divide="ignore", over="ignore", under="ignore"):
        q = dt_ns / np.where(active, tau, 1.)
        shift = start * q
        logw = np.log(a) + np.log(tau) + shift + np.log(np.expm1(-rebin*q)/np.expm1(-q))
        logw = np.where(active, logw, -np.inf)
        w = np.exp(logw - np.max(logw, axis=-1, keepdims=True))
        w = w / w.sum(axis=-1, keepdims=True)
        span = np.max(np.where(active, shift, -np.inf), axis=-1)
        span -= np.min(np.where(active, shift, np.inf), axis=-1)
        span = np.where(active.any(axis=-1), span/np.log(10.), np.nan)
        t = np.where(active, tau, 0.)
        m = (w * t).sum(axis=-1, keepdims=True)
        da = w*(t-m)
        dt = w*t + da*(1. + _s(q) - _s(rebin*q) - shift)
        return ratio*m[..., 0], span, ratio*np.concatenate([da, dt], axis=-1)


def export_projection(amplitude, tau, *, start, rebin, dt_ns, n_bins, label_axis=False):
    """Return (export τ, relative extrapolation in decades).

    label_axis=True means that dt_ns ALREADY uses an inclusive export
    time axis, e.g. a TXT file. Values for each curve are on the last axis.
    NaN-padded, absent components carry no weight. Extrapolation span is
    the change in fast:slow amplitude *ratio* (log10), not an error bar.
    """
    return _project(amplitude, tau, start=start, rebin=rebin,
                    dt_ns=dt_ns, n_bins=n_bins, label_axis=label_axis)[:2]
