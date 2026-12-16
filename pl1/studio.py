"""Local joint analysis, deterministic session replay and scientific output."""
from __future__ import annotations

import csv
import hashlib
import json
from pathlib import Path

import numpy as np

from . import __version__, engines, fit
from .analysis import Analysis, _int, _safe, source_indices, make_settings
from .kinetics import joint_fit, read_irf
from .protocol import load_recipe, recipe
from .reader import load_dataset


def _identity(work):
    meta = work.dataset.metadata
    h = hashlib.sha256(np.ascontiguousarray(work.counts).view("u1"))
    return dict(**source_indices(work), shape=list(work.counts.shape), active=list(work.active),
                dt_ns=work.dataset.bin_ns, channel_ids=meta.get("channel_ids"),
                counts_sha256=h.hexdigest())


def _map_digest(run, *, legacy=False, original_291=False):
    # Original 2.9.1 never populated side diagnostics or last-iteration
    # masks. Only their original empty representation is reconstructed,
    # only for old snapshots. All fitted numeric maps remain in the hash.
    missing = fit.empty_candidates(1, run.settings.fit) if original_291 else {}
    h = hashlib.sha256()
    for k, v in sorted(run.result.maps.items()):
        if legacy and k in ("candidate_mask", "candidate_included", "last_iteration_mask"):
            continue
        h.update(k.encode())
        if original_291 and k == "last_iteration_mask":
            v = np.zeros_like(v)
        h.update(np.ascontiguousarray(v).view("u1"))
    if not legacy:
        h.update(bytes([run.include_candidates]))
        for k, v in sorted(run.result.candidates.items()):
            h.update(b"candidate/"+k.encode())
            if k in missing:
                v = np.full_like(v, missing[k][0])
            h.update(np.ascontiguousarray(v).view("u1"))
    if run.engine_data:
        h.update(json.dumps(run.engine_data["metadata"],sort_keys=True,allow_nan=False,
                            ensure_ascii=True).encode())
        for k, v in sorted(run.engine_data["arrays"].items()):
            h.update(b"engine/"+k.encode())
            h.update(np.ascontiguousarray(v).view("u1"))
    return h.hexdigest()


def snapshot(work, settings, point, run=None, layer=None, *, trace_source="live", display=None):
    """Reference the local measurement by content, never by a path."""
    work.selection(point, 0)
    if trace_source not in ("live","map") or (trace_source=="map" and (not run or point.get("roi"))):
        raise ValueError("无法保存该曲线来源")
    return _safe(dict(format="PL1.Workspace/4", version=__version__, source=_identity(work),
                      diagnostic_revision=2,
                      include_candidates=run.include_candidates if run else False,
                      trace_source=trace_source, display=display or {},
                      point={k: point[k] for k in ("x", "y", "roi") if k in point},
                      live=recipe(work, settings), backend=settings.fit.backend,
                      map_recipe=recipe(work, run.settings) if run else None,
                      map_backend=run.settings.fit.backend if run else None,
                      map_digest=_map_digest(run) if run else None,
                      layer=layer if run and layer in run.result.maps else None))


def restore(work, record, *, engine_dir=None):
    if not isinstance(record, dict) or record.get("format") not in ("PL1.Workspace/1","PL1.Workspace/2","PL1.Workspace/3","PL1.Workspace/4"):
        raise ValueError("请选择工作区 JSON")
    legacy = record["format"] in ("PL1.Workspace/1","PL1.Workspace/2")
    expected = ("2.8.0.dev0" if legacy else
                "2.8.1.dev0" if record["format"]=="PL1.Workspace/3" else __version__)
    version_ok = record.get("version") == expected
    if record["format"] == "PL1.Workspace/4":
        if "diagnostic_revision" in record and record["diagnostic_revision"] != 2:
            raise ValueError("未知的工作区诊断版本")
        if record.get("include_candidates") is not False:
            raise ValueError("当前版本工作区不支持更换旧候选开关")
    if not version_ok or record.get("source") != _identity(work):
        raise ValueError("版本、帧、通道、采集区或原始计数不符。请先打开原数据并选择相同帧。")
    live = load_recipe(work, record["live"], backend=record["backend"])
    engines.require(live,engine_dir)
    point = record["point"]
    work.selection(point, 0)
    run = None
    if record["map_recipe"] is not None:
        cfg = load_recipe(work, record["map_recipe"], backend=record["map_backend"])
        run = work.run(cfg,engine_dir=engine_dir)
        if not legacy:
            run = run.with_candidates(record["include_candidates"])
        if _map_digest(run, legacy=legacy) != record["map_digest"]:
            unpatched = (record["format"] == "PL1.Workspace/4"
                         and record["version"] == "2.9.1"
                         and "diagnostic_revision" not in record and cfg.engine == "native")
            if not unpatched or _map_digest(run, original_291=True) != record["map_digest"]:
                raise ValueError("重算结果与保存记录不同，请检查代码版本和实际后端。原工作区未替换。")
    source = record.get("trace_source", "live")
    if source not in ("live", "map") or (source=="map" and (not run or point.get("roi"))):
        raise ValueError("保存的曲线来源无效")
    return live, point, run


def _plane(work, path, sidecar, frame):
    meta = work.dataset.metadata
    if meta["frame"] == frame:
        return work
    ds = load_dataset(path, sidecar, series=meta["series"], frame=frame)
    if (ds.counts.shape != work.dataset.counts.shape or
            any(ds.metadata[k] != meta[k] for k in ("frame_count", "channel_ids", "bin_ns",
                                                     "active_bins", "pixel_size_um", "bounds_um"))):
        raise ValueError("不同帧的空间或时间采样不相容")
    return Analysis(ds, work.channel)


def study(work, path, sidecar, spec):
    """One row per frame/pixel, never a spatial sum. The gate is explicit."""
    x0, y0, x1, y1 = work.selection(spec["point"], 0)
    frames = spec.get("frames", [work.dataset.metadata["frame"]])
    if not isinstance(frames, list) or not frames or len(frames) != len(set(frames)):
        raise ValueError("采集帧不可为空或重复")
    for f in frames:
        _int(f, 0, work.dataset.metadata["frame_count"]-1, "帧")
    size = (x1-x0+1)*(y1-y0+1)*len(frames)
    if size*work.n > 2**21:
        raise ValueError("联合分析超过 2²¹ 个原生观测，请缩小 ROI 或减少帧数")
    start = _int(spec["start"], work.active[0], work.active[1]-1, "共同 T1")
    stop = _int(spec["stop"], start+1, work.active[1], "共同 T2")
    options = {key: spec[key] for key in ("model", "components", "rebin", "shift", "period_ns",
               "background", "max_iter", "tau_min_ns", "tau_max_ns") if key in spec}
    calibration = spec.get("irf")
    provenance = None
    if calibration is not None:
        options["irf"] = read_irf(calibration, work.n, work.dataset.bin_ns, work.channel,
                                  work.dataset.metadata.get("synthetic", False))
        provenance = {k: v for k, v in calibration.items() if k != "counts"}
    if len(frames) > 1:
        active = load_dataset(path, sidecar, series=work.dataset.metadata["series"],
                              frame=work.dataset.metadata["frame"])
        if _identity(Analysis(active, work.channel)) != _identity(work):
            raise ValueError("载入后数据源发生变化，请重新打开")
    positions, blocks = [], []
    for f in frames:
        a = _plane(work, path, sidecar, f)
        blocks.append(a.counts[y0:y1+1, x0:x1+1].reshape(-1, a.n).copy())
        positions.extend(dict(frame=f, x=x, y=y)
                         for y in range(y0, y1+1) for x in range(x0, x1+1))
    data = np.vstack(blocks)
    dt = work.dataset.bin_ns
    result = joint_fit(data, dt, start, stop, **options)
    # Independent per-pixel exponential control at exactly the same gate.
    control_cfg = fit.FitConfig(dt_ns=dt, start=start, stop=stop, backend="cpu",
                                **{k: options[k] for k in ("components", "rebin", "background",
                                   "max_iter", "tau_min_ns", "tau_max_ns") if k in options})
    ctrl = fit.fit_map(data, control_cfg).maps
    for i, curve in enumerate(result["curves"]):
        curve.update(**positions[i], independent_tail={k: v[i] for k, v in ctrl.items()
                     if k in ("valid", "status", "tau_int", "quality", "background", "reliability")
                     or k.startswith("tau_")})
    point = spec["point"]
    anchor = next((i for i, pos in enumerate(positions)
                   if pos["x"] == point["x"] and pos["y"] == point["y"]), 0)
    if len(positions) > 1:
        single = joint_fit(data[anchor:anchor+1], dt, start, stop, **options)
        result["independent_model"] = {k: single[k] for k in ("parameters", "local_se", "valid",
                                                                 "flags", "deviance", "dof")}
    result["control"] = dict(model="independent tail", min_counts=control_cfg.min_counts,
                             components=control_cfg.components, loss=control_cfg.loss,
                             status_codes=fit.STATUS)
    result.update(version=__version__, position_index=anchor, calibration=provenance,
                  settings={k: v for k, v in options.items() if k != "irf"},
                  source=source_indices(work), synthetic=bool(work.dataset.metadata.get("synthetic")),
                  native_sha256=hashlib.sha256(np.ascontiguousarray(data).view("u1")).hexdigest(),
                  uncertainty="local Fisher SE; conditional on common shape, gate and supplied calibration",
                  interpretation="Exploratory shared model; inspect each independent control and residual.")
    return _safe(result)


def svg(result, index):
    """Vector figure of actual grouped observations, model and raw residual."""
    curve = result["curves"][index]
    t = np.asarray(result["time_ns"])
    y, m, r = (np.asarray(curve[k]) for k in ("observed", "predicted", "residual"))
    widths = np.asarray(result["widths"])
    # Display per-native-bin rates so a partial last group has correct exposure.
    y, m, r = y/widths, m/widths, r/widths
    span, top, scale = max(t[-1]-t[0], 1.e-12), max(y.max(), m.max(), 1), max(1., abs(r).max())
    x = 85+650*(t-t[0])/span
    line = " ".join(f"{a:.3f},{b:.3f}" for a, b in zip(x, 292-220*m/top))
    circles = "".join(f'<circle cx="{a:.3f}" cy="{b:.3f}" r="2.2"/>' for a,b in zip(x, 292-220*y/top))
    bars = "".join(f'M{a:.3f} 363V{b:.3f}' for a,b in zip(x, 363-46*r/scale))
    ticks = "".join(f'<text x="{85+650*i/4}" y="435" text-anchor="middle">{t[0]+span*i/4:.4g}</text>'
                    for i in range(5))
    label = "candidate" if result["valid"] else "invalid fit"
    mode = "Synthetic" if result["synthetic"] else "Measurement"
    return f"""<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 800 470" width="800" height="470">
<rect width="800" height="470" fill="white"/><g font-family="Arial,sans-serif" font-size="14" fill="#263653">
<text x="30" y="28" font-size="18" font-weight="bold">{mode} · {result['model']} · {label}</text>
<text x="30" y="51">Frame {curve['frame']+1}  ({curve['x']}, {curve['y']})     Counts / native bin</text>
<text x="497" y="51" fill="#374d8c">● Observed</text><text x="620" y="51" fill="#b7441c">— Predicted</text>
<path d="M85 72V292H735 M85 317V409 M85 363H735" stroke="#8290a0" fill="none"/>
<g fill="#374d8c">{circles}</g><polyline points="{line}" fill="none" stroke="#b7441c" stroke-width="2"/>
<path d="{bars}" stroke="#087968" stroke-width="1.5"/>
<g text-anchor="end"><text x="77" y="78">{top:.4g}</text><text x="77" y="296">0</text>
<text x="77" y="322">{scale:.3g}</text><text x="77" y="367">0</text><text x="77" y="410">−{scale:.3g}</text></g>
<text x="90" y="311">Residual / native bin</text>{ticks}
<text text-anchor="middle" x="410" y="460">Time (ns)</text></g></svg>"""


def export_study(result, output):
    folder = Path(output)
    folder.mkdir(parents=True, exist_ok=False)
    (folder/"study.json").write_text(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2),
                                     encoding="utf8")
    (folder/"trace.svg").write_text(svg(result, result["position_index"]), encoding="utf8")
    with (folder/"curves.csv").open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        writer.writerow(["frame_0based", "x", "y", "time_ns", "width_bins", "observed_counts",
                         "predicted_counts", "residual_counts", "valid"])
        for curve in result["curves"]:
            for row in zip(result["time_ns"], result["widths"], curve["observed"],
                           curve["predicted"], curve["residual"]):
                writer.writerow([curve["frame"], curve["x"], curve["y"], *row, result["valid"]])

