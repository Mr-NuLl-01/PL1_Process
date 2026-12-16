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
from .candidates import COMPONENT_FLAGS, PAIR_FLAGS
from .analysis import Analysis, MapRun, metric, _safe, pooled_reference, source_indices


_ISS_METADATA = {
    "engine", "assembly_version", "assembly_sha256", "adc_step_ns", "step_ns", "rebin", "res",
    "first_group", "stop_group", "tau_bounds_ns", "stop_reasons", "reasons", "model_reference",
    "model_check", "residual_semantics", "seed_policy", "loss", "background_mode", "reported_policy",
}
_ISS_FIELDS = {
    "stop_reason", "chi_square", "iteration_count", "background", "tau", "amp", "fraction",
    "model", "residual", "comparable", "reason", "peak_group", "tau_init", "amp_init", "background_init",
    "returned", "curve_available", "model_replay_error",
}


def iss_metadata(meta):
    """Only algorithm metadata. In particular, never include the installation directory."""
    return {k:v for k,v in meta.items() if k in _ISS_METADATA}


def iss_record(trace):
    raw = trace.get("iss")
    if raw is None:
        return None
    detail = {k:v for k,v in raw.items() if k in _ISS_FIELDS}
    detail["metadata"] = iss_metadata(raw.get("metadata") or {})
    return _safe(detail)


def iss_fields(trace):
    """Keep solver order and the solver's own amplitude reference and group units."""
    raw = trace.get("iss")
    if raw is None:
        return {}
    fields = {
        "iss_stop_reason": raw.get("stop_reason"),
        "iss_chi_square": raw.get("chi_square"),
        "iss_iteration_count": raw.get("iteration_count"),
        "iss_comparable": raw.get("comparable"),
        "iss_returned": raw.get("returned"),
        "iss_curve_available": raw.get("curve_available"),
        "iss_model_replay_error_diagnostic": raw.get("model_replay_error"),
        "iss_reason": raw.get("reason"),
        "iss_peak_group_0based": raw.get("peak_group"),
        "iss_background_counts_per_group": raw.get("background"),
        "iss_background_init_counts_per_group": raw.get("background_init"),
    }
    for name, suffix in (("tau", "_ns"), ("amp", "_counts_per_group"), ("fraction", ""),
                         ("tau_init", "_ns"), ("amp_init", "_counts_per_group")):
        values = raw.get(name)
        for i in range(trace["settings"]["components"]):
            fields[f"iss_{name}_{i+1}{suffix}"] = values[i] if values is not None and i<len(values) else None
    return fields


def iss_columns(trace):
    """Sparse alignment to native ADC rows, never interpolation or residual repair."""
    raw = trace.get("iss")
    if raw is None:
        return {}
    cfg = trace["settings"]
    n, step = len(trace["raw"]), cfg["rebin"]
    first = (raw.get("metadata") or {}).get("first_group", cfg["start"]//step)
    columns = {name: [None]*n for name in ("iss_group_0based", "iss_model_counts_per_group", "iss_intensity_res")}
    model, residual = raw.get("model"), raw.get("residual")
    for j,i in enumerate(range(cfg["start"],cfg["stop"],step)):
        columns["iss_group_0based"][i] = first+j
        if model is not None and j<len(model):
            columns["iss_model_counts_per_group"][i] = model[j]
        if residual is not None and j<len(residual):
            columns["iss_intensity_res"][i] = residual[j]
    return columns


def _json(path, payload):
    Path(path).write_text(json.dumps(_safe(payload), ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n", encoding="utf-8")


def _frame_tags(work):
    """Only numerical acquisition indices, never raw filenames or comments."""
    meta = work.dataset.metadata if work is not None else {}
    if meta.get("frame_count", 1) > 1:
        return {"frame_index_0based": meta["frame"], "frame_count": meta["frame_count"]}
    return {}


def trace_state(trace):
    """Classify the exported curve without changing its acceptance status."""
    values = trace["values"]
    candidate = trace.get("candidate") or {}
    valid = bool(values["valid"])
    status = int(values["status"])
    available = not valid and status in (4, 5) and bool(candidate.get("available"))
    state = "valid" if valid else "candidate" if available else "unavailable"
    engine = trace["settings"].get("engine", "native")
    record = candidate if available else values
    converged = bool(record.get("converged", False))
    evaluation = bool(record.get("evaluation_only", False))
    # ISS exposes its own stop reason, not the native solver iteration state.
    last = (valid and engine == "native" and not converged and not evaluation)
    return dict(engine=engine,
                solution_kind=state, status=status, valid=valid, candidate_available=available,
                last_iteration=last or (available and bool(candidate.get("last_iteration"))),
                converged=converged, evaluation_only=evaluation,
                reason=trace["reason"])


def candidate_fields(candidate):
    """Flatten independent causes; preserve original component numbering."""
    c = candidate or {}
    rows = c.get("component_reasons", [])
    fields = dict(candidate_components=c.get("components"),
                  candidate_ill_conditioned=c.get("ill_conditioned"),
                  candidate_pair_flags=c.get("pair_flags"),
                  candidate_pairs=" | ".join(f"{a}+{b}" for a,b in c.get("pairs", [])),
                  candidate_reasons=" | ".join(c.get("reasons", [])))
    for i in range(1, 4):
        fields[f"candidate_component_flags_{i}"] = c.get(f"component_flags_{i}")
        fields[f"candidate_component_reasons_{i}"] = " | ".join(rows[i-1]) if i <= len(rows) else ""
    return fields


def trace_fields(trace):
    return {**trace_state(trace), **candidate_fields(trace.get("candidate")), **iss_fields(trace)}


def trace_provenance(trace):
    record = {**trace_state(trace), "candidate": trace.get("candidate")}
    if trace.get("iss") is not None:
        record["iss"] = iss_record(trace)
    return record


def trace_details(trace):
    details = {k: trace[k] for k in ("source", "center", "bounds", "settings", "backend",
               "values", "reason", "note", "total", "background_check", "gate_check", "segments")}
    return {**details, **trace_provenance(trace)}


def write_trace(path, trace, dt, *, work=None):
    """Native ADC samples and aligned fit groups, one row per native bin.

    Model, observed count and residual are sums over the native bins in a
    group. Only its first row bears the group data. Blank means not applicable.
    """
    cfg = trace["settings"]
    k = cfg["components"]
    origin = source_indices(work)
    state = trace_fields(trace)
    original = iss_columns(trace)
    compare = cfg.get("export_axis", False)
    weighted = cfg.get("loss") == "measured_wls"
    residual_keys = ("pearson", "deviance", "device")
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
                          "reference_expected_native_counts", *extra, *["residual_"+key for key in residual_keys],
                          *origin, "trace_source", *state, *original])
        for i, count in enumerate(trace["raw"]):
            group = [""] * 6
            diagnostics = [""] * len(extra)
            other = [""] * len(residual_keys)
            group_bg = ""
            in_ref = (cfg.get("background_start") is not None
                      and cfg["background_start"] <= i < cfg["background_stop"])
            b = trace["values"]["background"]
            parts = [""] * k
            if cfg["start"] <= i < cfg["stop"] and (i - cfg["start"]) % cfg["rebin"] == 0:
                j = (i - cfg["start"]) // cfg["rebin"]
                group = [i, min(i + cfg["rebin"], cfg["stop"]), trace["time"][j],
                         trace["obs"][j], trace["model"][j], trace["residual"][j]]
                other = [trace["residuals"][key][j] for key in residual_keys]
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
                              group_bg, int(in_ref), b if in_ref else "", *diagnostics, *other, *origin.values(),
                              trace["source"], *state.values(), *(column[i] for column in original.values())])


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
        for key, value in trace_fields(trace).items():
            if key != "reason" and key not in trace["values"]:
                if key.startswith("iss_"):
                    unit = "ns" if key.endswith("_ns") else "counts/group" if key.endswith("_counts_per_group") else ""
                    out.writerow([key, value, unit, "ISS original order; amplitude origin = first in-window peak group"])
                else:
                    out.writerow([key, value, "", "valid = model returned; diagnostics do not discard finite estimates"
                                  if key == "solution_kind" else "fit diagnostics"])
        if trace.get("iss") is not None:
            out.writerow(["iss_intensity_res", "see trace.csv", "",
                          "Original IntensityRes, including the reported final group. Separate from PL1 residuals."])
            out.writerow(["converted_reference", "first native bin in fit window", "counts/bin",
                          "Converted amp_i and background when available. Raw group returns use iss_ prefix."])
        for k, v in trace["settings"].items():
            if isinstance(v, (list, tuple)):
                for i, item in enumerate(v, 1):
                    unit = {"tau_init": "ns", "amp_init": "counts/bin"}.get(k, "")
                    out.writerow([f"settings.{k}_{i}", item, unit, "component row input"])
                continue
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
        _json(stage / "trace.json", {**trace_details(trace), **source_indices(work)})
        files = sorted(stage.iterdir())
        sums = "".join(f"{hashlib.sha256(p.read_bytes()).hexdigest()}  {p.name}\n" for p in files)
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as out:
            for p in files:
                out.write(p, p.name)
            out.writestr("SHA256SUMS.txt", sums)
    return path


def mapped_file(analysis, destination, key, values, view=None, *, candidate_policy=None, bad_mask=None):
    """vmin/vmax and palette only affect PNG, never numerical values."""
    view = view or {}
    meta = analysis.metric(key)
    normalized = bool(view.get("normalized", False))
    marked = (Path(destination).suffix.lower() == ".png" and view.get("mark_bad") is True
              and exports.markable(key))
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
        bad_mask=bad_mask if marked else None, bad_color=view.get("bad_color", exports.DEFAULT_BAD_COLOR),
        **({"candidate_policy": candidate_policy} if candidate_policy is not None else {}),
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
                   "Missing or mathematically undefined quantities are NaN. Finite solver outputs remain. "
                   "valid means an output is present, not that a physical claim is accepted. Status codes are diagnostic. PNG may be normalized or clipped for viewing. "
                   "Quick G and S use the original full gate, record period, harmonic 1, t0=0, "
                   "bin centres, no IRF or background correction; separate from the phasor dialog."),
    }
    if run is not None:
        codes, counts = np.unique(run.result.maps["status"], return_counts=True)
        record["fit"] = {
            "engine": run.settings.engine,
            "parameters": run.settings.dump(), "backend": run.result.backend,
            "note": run.result.note, "elapsed_seconds": run.seconds,
            "status_counts": dict(zip(codes.tolist(), counts.tolist())),
            "candidate_policy": run.policy(),
            "retention": "Finite numerical returns are retained; status is advisory. User-specified thresholds and uncomputable results remain explicit.",
            "candidate_fields": {
                "candidate_mask": "1 = rejected but replayable. Retains the original status code.",
                "candidate_included": "1 = included in displayed estimate layers. Does not change valid.",
                "last_iteration_mask": "1 = native final iterate retained without convergence. Not an exclusion.",
                "unavailable": "valid=0 and candidate_mask=0. No model estimate.",
                "converged": "Numerical termination only. Evaluation-only has no optimized parameters.",
                "component_flags": COMPONENT_FLAGS,
                "pair_flags": PAIR_FLAGS,
            },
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
                          "used_components=0 means no model returned. Diagnostic order is separate. "
                          "requested_status is the originally requested highest order. "
                          "bic_gap is the difference between the two best valid criteria."),
            "occupied_stop_policy": ("parameters.occupied_stop=true = explicitly accepted a provisional all-channel zero-tail "
                              "suggestion for this channel's fit stop only, not a SET, "
                              "an acquisition mask, a phasor gate or a change to raw data."),
            "warning_bits": fit.WARNING_FLAGS,
            "gate_policy": ("Manual: start is shared. Automatic: start is nominal only; "
                            "gate_start and peak_bin maps store actual native bins. "
                            "A missing gate means no fit. Stop is exclusive. "
                            "Legacy local modes search up to T2. Independent modes use peak_start:peak_stop and signed peak_offset."),
            "time_origin": ("A_i is the fitted first native bin above B at the actual gate. "
                            "Alpha, fraction, tau_amp and tau_int can change with that origin. "
                            "Check a common tail gate for quantitative comparisons."),
            "pooled_reference": pooled_reference(analysis.global_trace, run.settings.fit),
            "effective_tau_bound_rule": {
                "minimum_ns": "explicit tau_min_ns, else dt_ns × rebin × (0.1 wide or 0.2 legacy)",
                "maximum_ns": "explicit tau_max_ns, else actual gate width in ns × (20 wide or 10 legacy)",
                "applies_to": "optimizer only; boundary diagnostics do not delete outputs",
            },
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
        if run.settings.engine == "iss":
            record["fit"].update(
                model="ISS Tail Fitting. Native-bin estimates and replay are conversions when available.",
                objective="ISS reported chi_square and IntensityRes are preserved separately from PL1 diagnostics.",
                time_origin="iss_raw.npz: original component order, amp in counts/group at the first highest "
                            "group within the fit window. Converted amp_i: counts/native bin at the window start.",
                raw_output={"arrays":"iss_raw.npz", "metadata":"iss_metadata.json",
                            "layout":"Y,X,...; model and residual last axis follows the original grouped fit window",
                            "status":"Use stop_code and reason_code with stop_reasons and reasons in metadata. "
                                     "Raw output may remain available when conversion failed."},
            )
    return record


def write_results(directory, analysis: Analysis, run: MapRun | None, *,
                  extra=None, trace=None, display=None, figures=None, bins=64, comparison=None, diagnostics=None):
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
    policy = run.policy() if run else None
    if figures is None:
        figures = ("intensity", "tau_amp", "tau_int", "quality", "status",
                   "tau_export_int", "wls_reduced", "tau_export_se", "origin_decades")
    tiff_unrepresentable = []
    for key, arr in arrays.items():
        if not re.fullmatch(r"[a-z0-9_]+", key):
            raise ValueError("无效的输出字段")
        mapped = run is not None and key.removeprefix("delta__") in run.result.maps
        mapped_file(analysis, dest / f"{key}.csv", key, arr, candidate_policy=policy if mapped else None)
        try:
            mapped_file(analysis, dest / f"{key}.tif", key, arr, candidate_policy=policy if mapped else None)
        except ValueError as exc:
            if "float32 TIFF" not in str(exc):
                raise
            tiff_unrepresentable.append(key)
        if key in figures:
            view = display.get(key, {})
            marked = mapped and exports.markable(key) and view.get("mark_bad") is True
            mask = run.result.maps["candidate_mask"] if marked else None
            finite = np.isfinite(arr).any()
            if finite or (mask is not None and mask.any()):
                mapped_file(analysis, dest / f"{key}.png", key, arr, view,
                            candidate_policy=policy if mapped else None, bad_mask=mask)
            if finite:
                h = exports.histogram(arr, bins=bins)
                exports.export_histogram(dest / f"{key}_histogram.csv", h)
    metadata = _record(analysis, run, arrays, display)
    if tiff_unrepresentable:
        metadata["tiff_unrepresentable_csv_preserved"] = tiff_unrepresentable
    if run:
        from .protocol import recipe
        _json(dest / "fit_recipe.json", recipe(analysis, run.settings))
        if run.engine_data:
            # Preserve the full, unfiltered return arrays even for a hidden
            # candidate or a fit with no safe native-bin reconstruction.
            payload = run.engine_data
            raw_arrays = {k: np.asarray(v) for k,v in payload["arrays"].items()}
            if any(not re.fullmatch(r"[a-z0-9_]+", k) or a.dtype.kind not in "buif"
                   for k,a in raw_arrays.items()):
                raise ValueError("原厂原始数组应只含数值字段。")
            np.savez_compressed(dest / "iss_raw.npz", **raw_arrays)
            _json(dest / "iss_metadata.json", iss_metadata(payload["metadata"]))
        if run.result.candidates and np.any(run.result.candidates["status"]):
            maps = run.result.maps
            with (dest / "candidate_diagnostics.csv").open("w", encoding="utf-8-sig", newline="") as stream:
                out = csv.writer(stream)
                out.writerow(["x", "y", "engine", "status", "valid", "candidate_available", "candidate_included", "converged", "last_iteration",
                              "evaluation_only", *candidate_fields(None)])
                for y,x in zip(*np.nonzero(run.result.candidates["status"])):
                    c = fit.candidate_point(run.result.candidates, (y,x))
                    out.writerow([x, y, run.settings.engine, maps["status"][y,x], maps["valid"][y,x],
                                  maps["candidate_mask"][y,x], int(maps["candidate_included"][y,x]),
                                  c["converged"], c["last_iteration"], c["evaluation_only"], *candidate_fields(c).values()])
    if comparison:
        metadata["reference_comparison"] = comparison
    if trace:
        write_trace(dest / "trace.csv", trace, analysis.dataset.bin_ns, work=analysis)
        write_point_table(dest / "trace_parameters.csv", trace, work=analysis)
        metadata["trace"] = trace_details(trace)
    if diagnostics is not None:
        _json(dest / "sensitivity.json", diagnostics)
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
