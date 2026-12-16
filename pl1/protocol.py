"""Replay parameters and non-destructive, common-gate TRPL sensitivity checks.

No reference images, server paths, data arrays or user comments are valid
recipe fields. A recipe describes an analysis; it is never a fit result.
"""
from __future__ import annotations

import json
import math
from dataclasses import replace

import numpy as np

from . import fit, gating
from .analysis import Analysis, Settings, _safe, make_settings, pooled_reference, source_indices

SCHEMA = "PL1.TRPL/1"
PEAK_SCHEMA = "PL1.TRPL/2"
ROW_SCHEMA = "PL1.TRPL/3"
_ROWS = {"amp_min", "amp_max", "tau_init", "tau_fix", "amp_init", "amp_fix"}
_PEAKS = dict(peak_start=None, peak_stop=None, peak_rebin=None, peak_offset=0, reference_radius=16)
_FIELDS = frozenset((
    "start", "stop", "components", "rebin", "radius", "min_counts", "max_iter",
    "background", "background_start", "background_stop", "tau_min_ns", "tau_max_ns",
    "model_choice", "loss", "export_axis", "gate_mode", "occupied_stop",
))


def recipe(work: Analysis, settings: Settings) -> dict:
    """Export only numerical/window choices. Never export a machine's backend."""
    fields = settings.dump()
    extended = settings.gate_mode in gating.INDEPENDENT or any(fields[k] != v for k, v in _PEAKS.items())
    keys = _FIELDS.union(_PEAKS) if extended else _FIELDS
    schema = PEAK_SCHEMA if extended else SCHEMA
    if settings.fit.manual_parameters or any(fields[k] for k in _ROWS):
        keys = _FIELDS.union(_PEAKS, _ROWS)
        schema = ROW_SCHEMA
    if settings.engine != "native":
        schema = "PL1.TRPL/4"
        keys = _FIELDS.union(_PEAKS, _ROWS, {"engine","bounds_policy"})
    elif settings.fit.bounds_policy != "legacy":
        keys = keys.union({"bounds_policy"})
    return {"format": schema, "adc_bins": work.n, "dt_ns": work.dataset.bin_ns,
            "parameters": {key: fields[key] for key in sorted(keys)}}


def load_recipe(work: Analysis, content, *, backend="auto") -> Settings:
    def unique_fields(items):
        seen = {}
        for name, value in items:
            if name in seen:
                raise ValueError("重复的配方字段")
            seen[name] = value
        return seen

    if isinstance(content, (str, bytes)):
        if len(content) > 16384 or (isinstance(content, str) and len(content.encode("utf-8")) > 16384):
            raise ValueError("拟合配方应是小于 16 KiB 的 JSON 参数文件。")
        try:
            content = json.loads(content, object_pairs_hook=unique_fields)
        except (ValueError, RecursionError, TypeError) as exc:
            raise ValueError("无法读取拟合配方，请选 PL1 导出的参数 JSON。") from exc
    if (not isinstance(content, dict) or content.get("format") not in (SCHEMA, PEAK_SCHEMA, ROW_SCHEMA, "PL1.TRPL/4") or
            set(content) != {"format", "adc_bins", "dt_ns", "parameters"}):
        raise ValueError("请用 PL1.TRPL/1、/2、/3 或 /4 格式的参数文件，不是整图结果或测量数据。")
    params, dt = content["parameters"], content["dt_ns"]
    extended = content["format"] != SCHEMA
    keys = _FIELDS.union(_PEAKS) if extended else _FIELDS
    if content["format"] in (ROW_SCHEMA,"PL1.TRPL/4"):
        keys = keys.union(_ROWS)
    if content["format"] == "PL1.TRPL/4":
        keys = keys.union({"engine","bounds_policy"})
    elif isinstance(params,dict) and "bounds_policy" in params:
        keys = keys.union({"bounds_policy"})
    if not isinstance(params, dict) or set(params) != keys or (
            not extended and params.get("gate_mode") in gating.INDEPENDENT):
        raise ValueError("配方字段不齐或含额外字段。请重新导出参数。")
    if (type(content["adc_bins"]) is not int or content["adc_bins"] != work.n or
            type(dt) not in (float, int) or not 0 < dt < 1e308 or
            not math.isclose(dt, work.dataset.bin_ns, rel_tol=1e-7)):
        raise ValueError("配方的 ADC 道数或原生时间间隔与当前数据不符。")
    # Absence of an explicit range policy identifies the pre-2.9 recipe.
    return make_settings(work.dataset, dict(params, backend=backend,
                                             bounds_policy=params.get("bounds_policy","legacy")))


def aligned_gate(y, active, rebin, stop=None, *, full_peak=False) -> dict:
    """Suggest the first complete ADC group after a supported native maximum.

    Never move a manual edge or treat an incomplete group as a full one.
    A physically rising shoulder can continue past the selected maximum;
    the result is a starting point for sensitivity checks, not IRF fitting.
    """
    right = min(active[1], stop) if stop is not None else active[1]
    # Shared auto gates use the acquisition peak. Manual suggestions and
    # per-point gates search only within T₂, as do their actual solvers.
    peak = int(gating.supported_peak(y, active, stop=active[1] if full_peak else right))
    start = gating.automatic_start(peak, rebin, "local_aligned") if peak >= 0 else None
    end = (right // rebin) * rebin
    return dict(peak=peak if peak >= 0 else None,
                start=start if start is not None and start < end else None,
                stop=end, full_groups=(end-start)//rebin if start is not None and start < end else 0)


def _at_common_origin(values, cfg, origin):
    """Intensity-weighted mean shifted FORWARD to a shared measured origin."""
    n = values.get("used_components", 1)
    a = np.array([values[f"amp_{i+1}"] for i in range(n)])
    t = np.array([values[f"tau_{i+1}"] for i in range(n)])
    logw = np.log(a) + np.log(t) - (origin-cfg.start)*cfg.dt_ns/t
    w = np.exp(logw-logw.max())
    return float((w*t).sum()/w.sum())


def _tail_prediction(raw, cfg, values, stop):
    """Predict untouched counts, never append data to the fit."""
    bins = np.arange(cfg.stop, stop)
    model = np.full(len(bins), float(values["background"]))
    for i in range(1, values.get("used_components", 1)+1):
        model += values[f"amp_{i}"] * np.exp(-(bins-cfg.start)*cfg.dt_ns/values[f"tau_{i}"])
    measured = float(raw[bins].sum())
    predicted = float(model.sum())
    return {"start": cfg.stop, "stop": stop, "measured": measured, "predicted": predicted,
            "difference": predicted-measured}


def sensitivity(work: Analysis, point, settings: Settings):
    """Refit on a single immutable count support, without touching the map.

    Trial intervals are generated in native bins, with one group as a
    perturbation unit. The first trial uses the actual live gate. Refits
    always run on CPU, even for a CUDA map. No curve is auto-selected.
    """
    if settings.engine != "native":
        raise ValueError("选窗敏感性分析仅支持 Native，请使用双引擎对照比较 ISS。")
    bounds, raw, cfg = work._point_input(point, settings)
    cfg = replace(cfg, backend="cpu")
    r = cfg.rebin
    local = aligned_gate(raw, work.active, r, cfg.stop)
    shared = aligned_gate(work.global_trace, settings.search(work.active), r, cfg.stop,
                          full_peak=settings.gate_mode == "shared")
    mode = settings.gate_mode
    if mode in gating.INDEPENDENT:
        ref = work.reference_peak(settings)
        peaks = gating.peak_maps(raw, settings.search(work.active), settings.peak_rebin or r, ref)
        peak = int(gating.locate(raw, mode, peaks, settings.search(work.active), ref, settings.reference_radius))
        if peak < 0 or peak+settings.peak_offset < work.active[0]:
            raise ValueError("独立寻峰未得到可用区间")
        cfg = replace(cfg, start=peak+settings.peak_offset)
    elif mode != "manual":
        peak = (work.reference_peak(settings) if mode == "shared" else
                int(gating.measured_peak(raw, work.active, stop=cfg.stop)))
        if peak is None or peak < 0:
            raise ValueError("没有可靠峰。请检查通道、选区和 T₂，再试手动区间。")
        cfg = replace(cfg, start=gating.automatic_start(peak, r, mode))
    start, stop = cfg.start, cfg.stop
    if start >= stop:
        raise ValueError("峰后区间不足，请检查 T₂ 或试手动区间。")
    trials = [("当前设置", cfg)]
    for label, offset in [("起点提前一组", -r), ("起点推迟一组", r), ("起点推迟两组", 2*r)]:
        if start+offset >= work.active[0]:
            trials.append((label, replace(cfg, start=start+offset)))
    # Set aside approximately one eighth of all groups. A short final
    # group goes wholly in the holdout, never splitting a training group.
    groups = (stop - start + r - 1) // r
    cut = start + r*(groups - max(1, (groups+4)//8))
    trials.append(("留出末段", replace(cfg, stop=cut)))
    if cfg.background is None:
        trials.append(("固定 B = 0", replace(cfg, background=0., background_start=None,
                                          background_stop=None)))
    else:
        trials.append(("联合拟合 B", replace(cfg, background=None)))
    for step in sorted({max(1, r//2), min(work.n, 2*r)} - {r}):
        trials.append((f"分组宽度 {step}", replace(cfg, rebin=step, export_axis=False)))
    if cfg.loss == "measured_wls":
        trials.append(("同阶 Poisson", replace(cfg, loss="poisson")))
    elif cfg.model_choice == "strict":
        trials.append(("同阶实测加权", replace(cfg, loss="measured_wls")))
    rows, accepted = [], []
    for label, trial in trials:
        row = dict(label=label, rebin=trial.rebin, start=trial.start, stop=trial.stop, loss=trial.loss,
                   background_mode=trial.background_mode)
        rows.append(row)
        try:
            result = fit.fit_trace(raw, trial)
        except ValueError as exc:
            row.update(valid=False, status=None, reason=str(exc))
            continue
        v = result.values
        row.update(valid=bool(v["valid"]), status=int(v["status"]), reason=fit.STATUS[int(v["status"])])
        if not row["valid"]:
            continue
        row.update(used_components=int(v.get("used_components", 1)),
                   tau_int=v["tau_int"], tau_export_int=v.get("tau_export_int"),
                   background=v["background"], max_relative_se=v.get("max_relative_se"),
                   tau_export_se=v.get("tau_export_se"), origin_decades=v.get("origin_decades"),
                   quality=v["quality"], wls_reduced=v.get("wls_reduced"),
                   counts=v["counts"], zero_groups=int(np.sum(result.observed == 0)),
                   low_groups=int(np.sum(result.observed < 5)), n_groups=len(result.observed))
        if label == "留出末段":
            row["prediction"] = _tail_prediction(raw, trial, v, stop)
        accepted.append((row, trial, v))
    anchor = None
    if accepted:
        anchor = max(trial.start for _, trial, _ in accepted)
        if anchor < min(trial.stop for _, trial, _ in accepted):
            for row, trial, v in accepted:
                row["tau_common"] = _at_common_origin(v, trial, anchor)
        else:
            anchor = None
    # Use portions of the actual signal only as descriptive statistics.
    # A flat field or a small pre-pulse rate does NOT prove it is dark.
    pixels = (bounds[2]-bounds[0]+1)*(bounds[3]-bounds[1]+1)
    def segment(lo, hi):
        if hi <= lo:
            return None
        data = raw[lo:hi]
        return {"start": lo, "stop": hi, "counts": float(data.sum()),
                "mean": float(data.mean()), "per_pixel": float(data.mean()/pixels),
                "drift": bool(fit.reference_drift(data)) if len(data) >= 8 else None,
                "pooled_drift": bool(fit.reference_drift(work.global_trace[lo:hi])) if len(data) >= 8 else None}
    pre = None
    if local["peak"] is not None:
        pre = segment(work.active[0], min(cfg.start, local["peak"]-max(2*r, work.n//32)))
    # Resplits reuse photons, so order frequencies are descriptive, not
    # independent validation replicates or confidence intervals.
    splits = [photon_holdout(work, point, settings, seed) for seed in range(2405, 2408)]
    return _safe(dict(**source_indices(work), center=[point["x"], point["y"]],
                      bounds=list(bounds), pixels=pixels, backend="cpu", rows=rows,
                      common_start=anchor, local=local, shared=shared,
                      pre=pre, late=segment(max(start, cut), stop),
                      pooled_reference=pooled_reference(work.global_trace, cfg),
                      holdout=splits[0], photon_splits=splits,
                      settings=settings.dump(), cut_exclusive=True))

def photon_holdout(work, point, settings, seed=2405):
    """Independent Poisson thinning conditional on user acquisition/ROI choices.

    Both the selected trace and the disjoint remainder of the frame are split,
    so a reference peak, gate, background and order never see the test events.
    """
    _, raw, cfg = work._point_input(point, settings)
    total = work.counts.sum(axis=(0, 1), dtype=np.float64)
    if not np.all(total == np.floor(total)) or not np.all(raw == np.floor(raw)):
        return dict(valid=False, seed=seed, reason="留出光子需要原始整数计数")
    rng = np.random.default_rng(seed)
    p = .8
    train = rng.binomial(raw.astype(np.int64), p)
    pooled = train + rng.binomial((total-raw).astype(np.int64), p)
    test = raw-train
    cfg = replace(cfg, backend="cpu", background=None if cfg.background is None else cfg.background*p,
                  amp_init=tuple(v*p if v is not None else None for v in cfg.amp_init),
                  amp_min=cfg.amp_min*p if cfg.amp_min is not None else None,
                  amp_max=cfg.amp_max*p if cfg.amp_max is not None else None)
    reference = int(gating.measured_peak(pooled, settings.search(work.active)))
    result = gating.apply(train, cfg, settings.gate_mode, work.active, reference, settings=settings)
    values = {k: v.item() for k, v in result.maps.items()}
    row = dict(valid=bool(values["valid"]), seed=seed, train_fraction=p,
               status=values["status"], reason=fit.STATUS[values["status"]],
               train_total=int(train.sum()), test_total=int(test.sum()))
    if row["valid"]:
        cfg = replace(cfg, start=int(values["gate_start"]))
        replay = fit.replay_trace(test, cfg, values, "cpu")
        y, mu = replay.observed, replay.fitted*((1-p)/p)
        pos = y > 0
        d = (mu-y).sum() + (y[pos]*np.log(y[pos]/mu[pos])).sum()
        row.update(start=cfg.start, stop=cfg.stop, train_counts=values["counts"],
                   test_counts=int(y.sum()), expected=mu.sum(), deviance=max(0., 2*d),
                   groups=len(y), order=values.get("used_components", 1),
                   train_tau_int=values["tau_int"])
    return _safe(row)
