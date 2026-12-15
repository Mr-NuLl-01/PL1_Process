"""Shared deterministic export semantics for the GUI and command line."""
from __future__ import annotations

import csv
import hashlib
import json
import re
import tempfile
import zipfile
from pathlib import Path

import numpy as np

from . import __version__, exports, fit
from .analysis import Analysis, MapRun, metric, _safe, pooled_reference, source_indices


def _json(path, payload):
    Path(path).write_text(json.dumps(_safe(payload), ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n", encoding="utf-8")


def _frame_tags(work):
    """Only numerical acquisition indices, never raw filenames or comments."""
    meta = work.dataset.metadata if work is not None else {}
    if meta.get("frame_count", 1) > 1:
        return {"frame_index_0based": meta["frame"], "frame_count": meta["frame_count"]}
    return {}


def write_trace(path, trace, dt, *, work=None):
    """Native ADC samples and aligned fit groups, one row per native bin.

    Model, observed count and residual are sums over the native bins in a
    group. Only its first row bears the group data. Blank means not applicable.
    """
    cfg = trace["settings"]
    k = cfg["components"]
    origin = source_indices(work)
    compare = cfg.get("export_axis", False)
    weighted = cfg.get("loss") == "measured_wls"
    extra = (["export_time_ns"] if compare else []) + (["residual_over_sqrt_max_measured_1"] if weighted else [])
    with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
        csv_out = csv.writer(out)
        csv_out.writerow(["native_bin", "time_ns", "raw_counts", "group_first",
                          "group_stop_exclusive", "group_time_ns", "observed_counts",
                          "model_counts", "residual_counts", "native_model_counts",
                          "native_residual_counts", "native_background_counts",
                          *[f"native_component_{i+1}_counts" for i in range(k)],
                          *[f"group_component_{i+1}_counts" for i in range(k)],
                          "group_background_counts", "in_background_window",
                          "reference_expected_native_counts", *extra, *origin])
        for i, count in enumerate(trace["raw"]):
            group = [""] * 6
            diagnostics = [""] * len(extra)
            group_bg = ""
            in_ref = (cfg.get("background_start") is not None
                      and cfg["background_start"] <= i < cfg["background_stop"])
            b = trace["values"]["background"]
            parts = [""] * k
            if cfg["start"] <= i < cfg["stop"] and (i - cfg["start"]) % cfg["rebin"] == 0:
                j = (i - cfg["start"]) // cfg["rebin"]
                group = [i, min(i + cfg["rebin"], cfg["stop"]), trace["time"][j],
                         trace["obs"][j], trace["model"][j], trace["residual"][j]]
                n = len(trace["raw"])
                diagnostics = ([i * dt * n / (n-cfg["rebin"])] if compare else [])
                if weighted:
                    residual = trace["residual"][j]
                    diagnostics.append("" if residual is None else residual / max(1., trace["obs"][j])**.5)
                parts = [trace["components"][c][j] for c in range(k)]
                if b is not None:
                    group_bg = (group[1] - i) * b
            native = trace["native_model"][i]
            native_residual = "" if native is None else count - native
            background = "" if native is None else trace["values"]["background"]
            csv_out.writerow([i, i * dt, count, *group, native, native_residual, background,
                              *[trace["native_components"][c][i] for c in range(k)], *parts,
                              group_bg, int(in_ref), b if in_ref else "", *diagnostics, *origin.values()])


def write_point_table(path, trace, *, work=None):
    """Portable key/value parameter table tied to the exact trace source."""
    with Path(path).open("w", encoding="utf-8-sig", newline="") as stream:
        out = csv.writer(stream)
        out.writerow(["parameter", "value", "unit", "definition"])
        out.writerow(["source", trace["source"], "", "map = stored whole-image pixel; live = point fit"])
        for name, value in source_indices(work).items():
            out.writerow([name, value, "", "acquisition indices start at zero; counts give axis lengths"])
        out.writerow(["x", trace["center"][0], "pixels", "zero-based X"])
        out.writerow(["y", trace["center"][1], "pixels", "zero-based Y"])
        out.writerow(["support", " ".join(map(str, trace["bounds"])), "pixels", "inclusive x0 y0 x1 y1"])
        out.writerow(["backend", trace["backend"], "", "map backend or independent fit backend"])
        out.writerow(["total_counts", trace["total"], "counts", "all native bins"])
        out.writerow(["reason", trace["reason"], "", "fit status explanation"])
        for k, v in trace["settings"].items():
            out.writerow(["settings." + k, v, {"dt_ns": "ns", "start": "bin",
                          "stop": "bin", "rebin": "bin", "background": "counts/pixel/bin",
                          "background_start": "bin", "background_stop": "bin",
                          "tau_min_ns": "ns", "tau_max_ns": "ns"}.get(k, ""),
                          "stop is exclusive" if k in ("stop", "background_stop") else ""])
        for key, value in trace["gate_check"].items():
            out.writerow(["gate." + key, value, "" if key in ("mode", "before_peak") else "bin",
                          "Native support; start is actual, not nominal"])
        check = trace["background_check"]
        out.writerow(["background_mode", check["mode"], "", "joint, reference, or fixed"])
        out.writerow(["support_pixels", check["pixels"], "pixels", "spatially summed support"])
        out.writerow(["background_per_pixel", check["per_pixel"], "counts/pixel/bin", "support average"])
        out.writerow(["background_per_full_group", check["per_full_group"], "counts/group", "full width only"])
        out.writerow(["zero_bins", check["zero_bins"], "bins", "native zero-count bins inside gate"])
        out.writerow(["zero_groups", check["zero_groups"], "groups", "zero-count groups inside gate"])
        out.writerow(["end_expected", check["end_expected"], "counts/bin", "last native bin: signal plus B"])
        out.writerow(["end_signal", check["end_signal"], "counts/bin", "last native bin above B"])
        out.writerow(["end_signal_fraction", check["end_signal_fraction"], "", "end_signal / end_expected"])
        for name in ("late", "reference"):
            if check[name] is not None:
                for key, val in check[name].items():
                    unit = {"mean": "counts/bin", "expected": "counts/bin", "counts": "counts",
                            "zeros": "bins", "start": "bin", "stop": "bin"}.get(key, "")
                    out.writerow([name + "." + key, val, unit, "late includes signal; native [start, stop)"])
        for key, value in trace["values"].items():
            m = metric(key)
            out.writerow([key, value, m["units"], m["title"]])
    return Path(path)


def write_point_zip(path, work, trace):
    """Curve and parameter table together, with provenance and a digest."""
    with tempfile.TemporaryDirectory(prefix="pl1-trace-") as tmp:
        stage = Path(tmp)
        write_trace(stage / "trace.csv", trace, work.dataset.bin_ns, work=work)
        write_point_table(stage / "parameters.csv", trace, work=work)
        details = {k: trace[k] for k in ("source", "center", "bounds", "settings", "backend",
                   "values", "reason", "note", "total", "background_check", "gate_check")}
        _json(stage / "trace.json", {**details, **source_indices(work)})
        files = sorted(stage.iterdir())
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as out:
            for p in files:
                out.write(p, p.name)
            out.writestr("SHA256SUMS.txt", sums)
    return path


def mapped_file(analysis, destination, key, values, view=None):
    """vmin/vmax and palette only affect PNG, never numerical values."""
    view = view or {}
    meta = analysis.metric(key)
    normalized = bool(view.get("normalized", False))
    if not normalized and not key.startswith("delta__"):
        codes = fit.categories(key)
        bounds = (min(codes), max(codes)) if codes else {
            "phasor_g": (-1, 1), "phasor_s": (-1, 1)}.get(key)
        if bounds:
            view = {"vmin": bounds[0], "vmax": bounds[1], **view}
    return exports.export_array(
        destination, values, normalize=normalized,
        units=meta["units"],
        label=meta["title"],
        cmap=view.get("cmap", meta["palette"]), vmin=view.get("vmin"), vmax=view.get("vmax"),
        pixel_size_um=analysis.dataset.metadata.get("pixel_size_um"),
        categories=fit.categories(key) if not normalized else None,
        **_frame_tags(analysis),
    )


def _record(analysis, run, arrays, display):
    meta = analysis.dataset.metadata
    record = {
        "software": "PL1 Process", "version": __version__,
        "channel_index_0based": analysis.channel, **_frame_tags(analysis),
        "channel_label": analysis.describe()["channels"][analysis.channel],
        "source_kind": "tdflim" if analysis.has_trace else "tiff",
        "shape_yxt": list(analysis.counts.shape) if analysis.has_trace else None,
        "shape_yx": [analysis.height, analysis.width],
        "axis": "rows Y from top, columns X from left, zero-based. Gate [start,stop) in native bins.",
        "source": {k: meta.get(k) for k in (
            "synthetic", "file_version", "channel_ids", "series", "series_count", "frame", "frame_count",
            "bin_ns", "tac_ns", "active_bins", "occupied_span", "pixel_size_um",
            "bounds_um", "warnings", "acquisition")},
        "arrays": {k: analysis.metric(k) for k in arrays},
        "display_png_only": display, "status_codes": fit.STATUS,
        "readme": ("TIFF=float32, CSV=unscaled numeric matrix; raw intensity includes all bins. "
                   "Invalid lifetime is NaN, not zero. PNG may be normalized or clipped for viewing. "
                   "Quick G and S use the original full gate, record period, harmonic 1, t0=0, "
                   "bin centres, no IRF or background correction; separate from the phasor dialog."),
    }
    if run is not None:
        codes, counts = np.unique(run.result.maps["status"], return_counts=True)
        record["fit"] = {
            "parameters": run.settings.dump(), "backend": run.result.backend,
            "note": run.result.note, "elapsed_seconds": run.seconds,
            "status_counts": dict(zip(codes.tolist(), counts.tolist())),
            "model": "tail-only sum A_i exp(-t/tau_i) + B; no IRF reconvolution",
            "objective": ("minimize sum((measured-model)^2/max(measured,1)) on grouped counts; "
                          "keep zero observations; wls_reduced divides by N-p. quality is Poisson "
                          "deviance/(N-p) at this fit, NOT the objective. High-count comparison only."
                          if run.settings.fit.loss == "measured_wls" else
                          "Poisson count likelihood; quality is Poisson deviance/(N-p)."),
            "export_axis": ({"formula": "Grouped amplitudes at the first fit sample are extrapolated to "
                                        "ADC zero, then intensity-weighted on t_j = j*TAC/(M-1), M=full groups.",
                             "label_step_ns": analysis.dataset.bin_ns * run.settings.fit.rebin
                             * analysis.n / (analysis.n-run.settings.fit.rebin),
                             "warning": "Not a corrected physical lifetime. Fast components can dominate "
                                        "the extrapolation. origin_decades is the shift in log10 fast:slow "
                                        "amplitude ratio. tau_export_se is a local delta-method diagnostic "
                                        "from the joint covariance, not a guaranteed confidence interval."}
                            if run.settings.fit.export_axis else None),
            "selection": ("strict: fixed requested order. bic: compare valid orders 1..K, "
                          "same counts, gate, rebin, dark constraint and spatial support. "
                          "D + p*log(N); N = decay groups plus one disjoint reference total if used. "
                          "used_components=0 means invalid; absent terms are NaN. "
                          "requested_status is the originally requested highest order. "
                          "bic_gap is the difference between the two best valid criteria."),
            "occupied_stop_policy": ("parameters.occupied_stop=true = explicitly accepted a provisional all-channel zero-tail "
                              "suggestion for this channel's fit stop only, not a SET, "
                              "an acquisition mask, a phasor gate or a change to raw data."),
            "gate_policy": ("Manual: start is shared. Automatic: start is nominal only; "
                            "gate_start and peak_bin maps store actual native bins. "
                            "A missing gate means no fit. Stop is exclusive. "
                            "Local peak search stops at T2. Shared uses the acquisition-wide peak."),
            "time_origin": ("A_i is the fitted first native bin above B at the actual gate. "
                            "Alpha, fraction, tau_amp and tau_int can change with that origin. "
                            "Check a common tail gate for quantitative comparisons."),
            "pooled_reference": pooled_reference(analysis.global_trace, run.settings.fit),
            "background_mode": run.settings.fit.background_mode,
            "background_units": ("B: counts/native bin over actual spatial support; fixed input: counts/pixel/native bin. "
                                 "Reference: one disjoint aggregate observation with mean B * reference width. "
                                 "All zeros included; no pre-subtraction."),
            "tau_amp": "sum(A_i*tau_i)/sum(A_i)",
            "tau_int": "sum(A_i*tau_i^2)/sum(A_i*tau_i)",
        }
        if "used_components" in run.result.maps:
            record["fit"]["order_counts"] = np.bincount(
                run.result.maps["used_components"].ravel(), minlength=4).tolist()
    return record


def write_results(directory, analysis: Analysis, run: MapRun | None, *,
                  extra=None, trace=None, display=None, figures=None, bins=64, comparison=None):
    """Write a fresh analysis bundle. Reject existing files rather than overwrite."""
    dest = Path(directory)
    if dest.exists() and any(dest.iterdir()):
        raise FileExistsError("输出目录非空。请指定新目录，以保留原来的结果。")
    dest.mkdir(parents=True, exist_ok=True)
    arrays = dict(analysis.native)
    if run:
        arrays.update(run.result.maps)
    if extra:
        arrays.update(extra)
    display = display or {}
    if figures is None:
        figures = ("intensity", "tau_amp", "tau_int", "quality", "status",
                   "tau_export_int", "wls_reduced", "tau_export_se", "origin_decades")
    for key, arr in arrays.items():
        if not re.fullmatch(r"[a-z0-9_]+", key):
            raise ValueError("无效的输出字段")
        for ext in ("tif", "csv"):
            mapped_file(analysis, dest / f"{key}.{ext}", key, arr)
        if key in figures and np.isfinite(arr).any():
            view = display.get(key, {})
            mapped_file(analysis, dest / f"{key}.png", key, arr, view)
            h = exports.histogram(arr, bins=bins)
            exports.export_histogram(dest / f"{key}_histogram.csv", h)
    metadata = _record(analysis, run, arrays, display)
    if run:
        from .protocol import recipe
        _json(dest / "fit_recipe.json", recipe(analysis, run.settings))
    if comparison:
        metadata["reference_comparison"] = comparison
    if trace:
        write_trace(dest / "trace.csv", trace, analysis.dataset.bin_ns, work=analysis)
        write_point_table(dest / "trace_parameters.csv", trace, work=analysis)
        metadata["trace"] = {k: trace[k] for k in (
            "source", "center", "bounds", "total", "values", "settings", "backend", "reason", "note",
            "background_check", "gate_check")}
    _json(dest / "analysis.json", metadata)
    with (dest / "SHA256SUMS.txt").open("w", encoding="ascii") as manifest:
        for file in sorted(dest.iterdir()):
            if file.name == "SHA256SUMS.txt":
                continue
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            manifest.write(f"{digest}  {file.name}\n")
    return dest


def write_zip(path: Path, analysis, run, **kwargs):
    """Use a separate directory so the ZIP cannot include unrelated files."""
    with tempfile.TemporaryDirectory(prefix="pl1-map-") as temp:
        dest = write_results(temp, analysis, run, **kwargs)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=4) as out:
            for item in sorted(dest.iterdir()):
                out.write(item, item.name)
