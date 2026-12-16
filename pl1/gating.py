"""Tail-gate selection in native bins; no interpolation or post-fit peak hunting."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import fit

INDEPENDENT = ("raw_peak", "group_peak", "near_reference", "pulse")
MODES = ("local_after", "local_aligned", "local_peak", "shared", "manual") + INDEPENDENT


def automatic_start(peak, rebin, mode):
    """Anchor relative to the selected native maximum, never after a fitted one.

    local_after preserves the peak's phase. local_aligned instead drops
    its containing group on the absolute ADC grid. Works on arrays or ints.
    The caller still rejects a missing peak or a too-short remaining tail.
    """
    if mode == "local_aligned":
        return (peak // rebin + 1) * rebin
    return peak + (0 if mode == "local_peak" else rebin)


def measured_peak(histograms, active, *, stop=None):
    """First measured maximum in the selected native bins; -1 if empty."""
    lo, hi = active
    if stop is not None:
        hi = min(hi, stop)
    if hi <= lo:
        return np.full(histograms.shape[:-1], -1, dtype=np.int64)
    values = histograms[..., lo:hi]
    return np.where(values.max(-1) > 0, lo+values.argmax(-1), -1)


def supported_peak(histograms, active, cancel=None, *, stop=None):
    """Find a measured peak inside a sustained, non-flat pulse.

    Ignore the largest event in every candidate interval when locating the
    pulse. This avoids centering a fit on one isolated late hot bin. Then
    choose the first supported native maximum nearby, never the maximum of
    a rebinned, plotted or fitted curve. A confidence screen on the remaining
    photons is a heuristic, not a significance claim. Work in bounded tiles.
    """
    lo, hi = active
    support_width = hi-lo
    # A later echo deliberately excluded with T2 must not steal the peak.
    # Use acquisition width, not the user's cutoff, for the kernel scale.
    hi = min(hi, stop) if stop is not None else hi
    shape = histograms.shape[:-1]
    n = hi - lo
    size = int(np.prod(shape))
    peaks = np.full(size, -1, dtype=np.int64)
    if n < 5:
        return peaks.reshape(shape)
    win = min(n, max(5, min(24, round(support_width / 64))))
    batch = max(1, min(512, 262144 // n))
    for first in range(0, size, batch):
        fit._check(cancel)
        ix = np.arange(first, min(size, first+batch))
        rows = histograms[np.unravel_index(ix, shape)] if shape else histograms[np.newaxis, :]
        y = np.asarray(rows[:, lo:hi], dtype=np.float64)
        integral = np.zeros((len(ix), n+1))
        np.cumsum(y, axis=1, out=integral[:, 1:])
        sums = integral[:, win:] - integral[:, :-win]
        strongest = np.lib.stride_tricks.sliding_window_view(y, win, axis=1).max(2)
        sustain = sums - strongest
        left = sustain.argmax(1)
        rr = np.arange(len(ix))
        expected = integral[:, -1] * ((win-1)/n)
        good = sustain[rr, left] >= np.maximum(5., expected + 3.5*np.sqrt(expected+1.))
        # Include a small shoulder on the rising side, so that one high
        # native peak excluded by trimming can still anchor the gate.
        idx = left[:, None] + np.arange(-max(1, win//4), win)
        inside = (idx >= 0) & (idx < n)
        idx = np.clip(idx, 0, n-1)
        heights = y[rr[:, None], idx]
        context = (integral[rr[:, None], np.minimum(idx+3, n)]
                   - integral[rr[:, None], np.maximum(idx-2, 0)] - heights)
        # Suppress an isolated instrumental spike surrounded by silence.
        supported = inside & (context >= np.minimum(heights*.1, 3.))
        values = np.where(supported, heights, -1.)
        j = values.argmax(1)
        found = good & (values[rr, j] > 0)
        peaks[ix[found]] = lo + idx[rr, j][found]
    return peaks.reshape(shape)


def peak_grid(data, search, width):
    """Absolute ADC grid clipped to search support, no fictitious padding."""
    lo, hi = search
    left = np.r_[lo, np.arange((lo//width+1)*width, hi, width)]
    grouped = np.add.reduceat(data[..., lo:hi], left-lo, axis=-1, dtype=np.float64)
    return left, grouped


def peak_maps(data, search, width, reference, cancel=None):
    lo, hi = search
    shape = data.shape[:-1]
    n = int(np.prod(shape))
    out = {k: np.empty(n) for k in ("raw_peak_bin", "peak_ties", "group_peak_bin")}
    # Bound peak memory separately from the solver and spatial tiling.
    batch = max(1, 1048576 // (hi-lo))
    for a in range(0, n, batch):
        fit._check(cancel)
        ix = np.arange(a, min(n, a+batch))
        rows = data[np.unravel_index(ix, shape)] if shape else data[None, :]
        y = rows[:, lo:hi]
        maximum = y.max(-1)
        left, groups = peak_grid(rows, search, width)
        out["raw_peak_bin"][ix] = np.where(maximum > 0, lo+y.argmax(-1), np.nan)
        out["peak_ties"][ix] = np.where(maximum > 0, (y == maximum[:, None]).sum(-1), 0)
        out["group_peak_bin"][ix] = np.where(maximum > 0, left[groups.argmax(-1)], np.nan)
    out = {k: v.reshape(shape) for k, v in out.items()}
    pulse = supported_peak(data, search, cancel)
    out["pulse_peak_bin"] = np.where(pulse >= 0, pulse, np.nan)
    out["reference_peak_bin"] = np.full(shape, float(reference) if reference >= 0 else np.nan)
    return out


def locate(data, mode, maps, search, reference, radius):
    if mode == "near_reference":
        lo, hi = max(search[0], reference-radius), min(search[1], reference+radius+1)
        if reference < 0 or hi <= lo:
            return np.full(data.shape[:-1], -1, dtype=int)
        y = data[..., lo:hi]
        return np.where(y.max(-1) > 0, y.argmax(-1)+lo, -1)
    key = {"pulse": "pulse_peak_bin", "group_peak": "group_peak_bin", "raw_peak": "raw_peak_bin"}[mode]
    return np.nan_to_num(maps[key], nan=-1).astype(int)


def apply(data, cfg, mode, active, global_peak, progress=None, cancel=None, *, settings=None):
    search = settings.search(active) if settings else active
    width = (settings.peak_rebin if settings else None) or cfg.rebin
    maps = peak_maps(data, search, width, global_peak, cancel)
    override = None
    if mode in INDEPENDENT:
        override = locate(data, mode, maps, search, global_peak, settings.reference_radius)
    solved = _solve(data, cfg, mode, active, global_peak, progress, cancel, override,
                    settings.peak_offset if settings else 0)
    solved.maps.update(maps)
    if mode == "manual":
        solved.maps["gate_start"] = np.full(data.shape[:-1], float(cfg.start))
    return solved


def _solve(data, cfg, mode, active, global_peak, progress, cancel, override, offset):
    """Bucket equal starts so CPU/CUDA both solve groups, not pixel loops."""
    if mode == "manual":
        return fit.fit_map(data, cfg, progress, cancel)
    if cfg.export_axis:
        raise ValueError("导出轴对照请使用手动区间。")
    if cfg.backend == "cuda":
        available, reason = fit.cuda_status()
        if not available:
            raise RuntimeError(reason)
    shape = data.shape[:-1]
    n = int(np.prod(shape))
    if override is not None:
        peaks = override.reshape(-1)
    elif mode == "shared":
        peaks = np.full(n, global_peak, dtype=np.int64)
    else:
        peaks = measured_peak(data, active, stop=cfg.stop).reshape(-1)
    starts = peaks + offset if override is not None else automatic_start(peaks, cfg.rebin, mode)
    # A failed detection or late peak must not jump to the beginning of
    # acquisition. Only manual mode can select an arbitrary interval.
    usable = (peaks >= 0) & (starts >= active[0]) & (starts + (cfg.minimum_groups - 1)*cfg.rebin < cfg.stop)
    overlap = np.zeros(n, dtype=bool)
    if cfg.background_width:
        overlap = usable & (cfg.background_start < cfg.stop) & (cfg.background_stop > starts)
        usable &= ~overlap
    result = fit._empty(n, cfg.components, cfg.model_choice, cfg.loss,
                        manual=cfg.manual_parameters)
    candidates = fit.empty_candidates(n, cfg)
    result["peak_bin"] = np.where(peaks >= 0, peaks, np.nan)
    result["gate_start"] = np.where(usable, starts, np.nan)
    result["status"].fill(9)
    result["status"][overlap] = 10
    result["counts"].fill(np.nan)
    ids = np.flatnonzero(usable)
    done = n - len(ids)
    if done:
        totals = data[..., active[0]:active[1]].sum(-1, dtype=np.float64).reshape(-1)
        result["status"][~usable & ((totals < cfg.min_counts) | (totals == 0))] = 1
        fit._copy_rejection(result, ~usable)
        if progress:
            progress(done, n)
    backends, notes = [], []
    if len(ids):
        order = ids[np.argsort(starts[ids], kind="stable")]
        breaks = np.flatnonzero(np.diff(starts[order])) + 1
        # Bound non-contiguous spatial gathers while allowing many GPU rows
        # in the same fit. Never copy the whole image per distinct peak.
        batch = max(1, (32 << 20) // (data.shape[-1] * data.dtype.itemsize))
        for group in np.split(order, breaks):
            control = replace(cfg, start=int(starts[group[0]]))
            for offset in range(0, len(group), batch):
                fit._check(cancel)
                index = group[offset:offset+batch]
                rows = data[np.unravel_index(index, shape)] if shape else data[np.newaxis, :]

                def advance(i, _):
                    if progress:
                        progress(done + i, n)

                solved = fit.fit_map(rows, control, advance, cancel)
                done += len(index)
                for name, values in solved.maps.items():
                    result[name][index] = values
                for name, values in solved.candidates.items():
                    candidates[name][index] = values
                if solved.backend not in backends:
                    backends.append(solved.backend)
                if solved.note and solved.note not in notes:
                    notes.append(solved.note)
    else:
        notes.append("自动峰门不可用，未运行数值求解；请检查计数、峰位与时间窗。")
    fit._check(cancel)
    return fit.MapResult({k: v.reshape(shape) for k, v in result.items()},
                         "+".join(backends) or "none", " / ".join(notes),
                         candidates={k: v.reshape(shape) for k, v in candidates.items()})
