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
from .analysis import Analysis, MapRun, metric, _safe


def _json(path, payload):
    Path(path).write_text(json.dumps(_safe(payload), ensure_ascii=False, indent=2,
                                    allow_nan=False) + "\n", encoding="utf-8")


def write_trace(path, trace, dt):
    """Native ADC samples and aligned fit groups, one row per native bin.

    Model, observed count and residual are sums over the native bins in a
    group. Only its first row bears the group data. Blank means not applicable.
    """
    cfg = trace["settings"]
    with Path(path).open("w", encoding="utf-8-sig", newline="") as out:
        csv_out = csv.writer(out)
        csv_out.writerow(["native_bin", "time_ns", "raw_counts", "group_first",
                          "group_stop_exclusive", "group_time_ns", "observed_counts",
                          "model_counts", "residual_counts"])
        for i, count in enumerate(trace["raw"]):
            group = [""] * 6
            if cfg["start"] <= i < cfg["stop"] and (i - cfg["start"]) % cfg["rebin"] == 0:
                j = (i - cfg["start"]) // cfg["rebin"]
                group = [i, min(i + cfg["rebin"], cfg["stop"]), trace["time"][j],
                         trace["obs"][j], trace["model"][j], trace["residual"][j]]
            csv_out.writerow([i, i * dt, count] + group)


def mapped_file(analysis, destination, key, values, view=None):
    """vmin/vmax and palette only affect PNG, never numerical values."""
    view = view or {}
    meta = metric(key)
    normalized = bool(view.get("normalized", False))
    if not normalized and not key.startswith("delta__"):
        bounds = {"status": (0, max(fit.STATUS)), "valid": (0, 1),
                  "phasor_g": (-1, 1), "phasor_s": (-1, 1)}.get(key)
        if bounds:
            view = {"vmin": bounds[0], "vmax": bounds[1], **view}
    return exports.export_array(
        destination, values, normalize=normalized,
        units=meta["units"],
        label=meta["title"],
        cmap=view.get("cmap", meta["palette"]), vmin=view.get("vmin"), vmax=view.get("vmax"),
        pixel_size_um=analysis.dataset.metadata.get("pixel_size_um"),
        categories=({"status": fit.STATUS, "valid": {0: "invalid", 1: "valid"}}.get(key)
                    if not normalized else None),
    )


def _record(analysis, run, arrays, display):
    meta = analysis.dataset.metadata
    record = {
        "software": "PL1 Process", "version": __version__,
        "channel_index_0based": analysis.channel,
        "channel_label": analysis.dataset.channel_names[analysis.channel],
        "shape_yxt": list(analysis.counts.shape),
        "axis": "rows Y from top, columns X from left, zero-based. Gate [start,stop) in native bins.",
        "source": {k: meta.get(k) for k in (
            "synthetic", "file_version", "channel_ids", "series", "series_count",
            "bin_ns", "tac_ns", "active_bins", "pixel_size_um", "bounds_um", "warnings")},
        "arrays": {k: metric(k) for k in arrays},
        "display_png_only": display, "status_codes": fit.STATUS,
        "readme": ("TIFF=float32, CSV=unscaled numeric matrix; raw intensity includes all bins. "
                   "Invalid lifetime is NaN, not zero. PNG may be normalized or clipped for viewing. "
                   "Experimental maps use the original full gate without IRF/background correction."),
    }
    if run is not None:
        codes, counts = np.unique(run.result.maps["status"], return_counts=True)
        record["fit"] = {
            "parameters": run.settings.dump(), "backend": run.result.backend,
            "note": run.result.note, "elapsed_seconds": run.seconds,
            "status_counts": dict(zip(codes.tolist(), counts.tolist())),
            "model": "tail-only sum A_i exp(-t/tau_i) + B; Poisson counts; no IRF reconvolution",
            "tau_amp": "sum(A_i*tau_i)/sum(A_i)",
            "tau_int": "sum(A_i*tau_i^2)/sum(A_i*tau_i)",
        }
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
        figures = ("intensity", "tau_amp", "tau_int", "quality", "status")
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
    if comparison:
        metadata["reference_comparison"] = comparison
    if trace:
        write_trace(dest / "trace.csv", trace, analysis.dataset.bin_ns)
        metadata["trace"] = {k: trace[k] for k in (
            "bounds", "total", "values", "settings", "backend", "reason", "note")}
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
