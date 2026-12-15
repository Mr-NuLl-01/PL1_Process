"""Run-isolated analysis state and asynchronous worker used by the local UI.

Open/channel switches increment the data epoch; committed fitting, reference
and exploratory layers increment a separate revision. No partial fit is
published and a late browser request cannot silently export newer results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
import zipfile
from threading import Event, RLock, Thread
import time

import numpy as np

from . import __version__, exports, fit
from .analysis import Analysis, MapRun, _int, make_settings, map_payload
from .distribution import distribution, export_distribution
from .examples import make_examples
from .reader import load_dataset
from .reference import compare_reference
from .results import mapped_file, write_trace, write_point_table, write_point_zip, write_zip
from .tiff import open_source


class Outdated(ValueError):
    """The browser view or data source no longer corresponds to this request."""


@dataclass
class Job:
    id: int
    total: int
    settings: dict = field(default_factory=dict)
    done: int = 0
    stage: str = "running"
    error: str = ""
    stop: Event = field(default_factory=Event)
    started: float = field(default_factory=time.perf_counter)
    seconds: float = 0

    def describe(self):
        return dict(job=self.id, settings=self.settings, done=self.done, total=self.total, stage=self.stage,
                    error=self.error, elapsed=self.seconds or (time.perf_counter() - self.started))


def _job_error(exc):
    if isinstance(exc, (ValueError, RuntimeError)):
        return str(exc)
    if isinstance(exc, MemoryError):
        return "内存不足，请减少通道分辨率或空间合并范围。"
    return f"拟合失败（{type(exc).__name__}），上一次完成的结果仍保留。"


class Workspace:
    def __init__(self, temp: Path, initial=None, sidecar=None, *, kind="generic"):
        self.temp = temp
        self._lock = RLock()
        self._demos = None
        self._import = None
        self._data_epoch = 0
        self._rev = 0
        self._job_id = 0
        self.job = None
        self._thread = None
        self.run: MapRun | None = None
        self.explore = {}
        self.reference = {}
        self.comparison = None
        if initial is not None:
            self.open(initial, sidecar, kind=kind)
        else:
            self.demo(0)

    def _idle(self):
        if self.job and self.job.stage == "running":
            raise Outdated("正在拟合，请先取消或等待完成。")

    def _check(self, data, *, revision=False):
        if data.get("epoch") != self._data_epoch or (revision and data.get("rev") != self._rev):
            raise Outdated("数据已变化，请刷新当前工作台。")

    def _replace(self, work):
        self._data_epoch += 1
        self._rev += 1
        self.run = self.job = self.comparison = None
        self.explore = {}
        self.reference = {}
        self.work = work

    def _time_data(self):
        if not self.work.has_trace:
            raise ValueError("当前是静态数值 TIFF，没有时间道。请打开原始 TDFlim 做 TRPL 拟合。")

    def open(self, path, sidecar=None, *, label=None, imported=None, kind="generic"):
        with self._lock:
            self._idle()
            work = open_source(path, sidecar, kind=kind)
            self._replace(work)
            self.path, self.sidecar = path, sidecar
            self.label = label or Path(path).name
            previous, self._import = self._import, imported
            if previous is not None:
                previous.cleanup()
            return self.description()

    def select(self, data):
        with self._lock:
            self._check(data)
            self._idle()
            self._time_data()
            meta = self.work.dataset.metadata
            series = _int(data.get("series", meta["series"]), 0, meta["series_count"]-1, "时刻")
            dataset = (self.work.dataset if series == meta["series"]
                       else load_dataset(self.path, self.sidecar, series=series))
            self._replace(Analysis(dataset, data.get("channel", 0)))
            return self.description()

    def demo(self, which):
        with self._lock:
            self._idle()
            index = _int(which, 0, 1, "示例")
            if self._demos is None:
                self._demos = make_examples(self.temp / "examples")
            return self.open(self._demos[index])

    def description(self):
        with self._lock:
            data = self.work.describe()
            data.update(name=self.label, epoch=self._data_epoch, **self._layers())
            if self.job and self.job.stage == "running":
                data["running"] = self.job.describe()
            return data

    def _layers(self):
        items = list(self.work.native)
        summary = None
        if self.run:
            run = self.run
            items.extend(run.result.maps)
            codes, counts = np.unique(run.result.maps["status"], return_counts=True)
            summary = dict(
                backend=run.result.backend, note=run.result.note, seconds=run.seconds,
                settings=run.settings.dump(), counts=dict(zip(codes.tolist(), counts.tolist())),
                valid=int(run.result.maps["valid"].sum()), metrics=list(run.result.maps),
            )
        items.extend(self.explore)
        items.extend(self.reference)
        return dict(rev=self._rev, metrics=[self.work.metric(k) for k in items], fit=summary,
                    experimental=bool(self.explore), comparison=self.comparison)

    def _array(self, key):
        if not isinstance(key, str):
            raise ValueError("请选择图层。")
        for maps in (self.work.native, self.run.result.maps if self.run else {},
                     self.explore, self.reference):
            if key in maps:
                return maps[key]
        raise ValueError("图层尚未计算，或选定通道已改变。")

    def startup(self):
        ok, msg = fit.cuda_status()
        return dict(
            version=__version__, workspace=self.description(),
            cuda=ok, cuda_note=msg, statuses=fit.STATUS,
            palettes={k: dict(label=v, rgb=exports.color_lut(k).tolist()) for k, v in exports.PALETTES.items()},
        )

    def image(self, data):
        with self._lock:
            self._check(data, revision=True)
            key = data["key"]
            values, meta = self._array(key), self.work.metric(key)
        return map_payload(key, values, data.get("normalized", False), data.get("bins", 64), meta=meta)

    def histogram(self, data):
        with self._lock:
            self._check(data, revision=True)
            key = data["key"]
            values, unit = self._array(key), self.work.metric(key)["units"]
        return distribution(values, data.get("histogram"), display_normalized=data.get("normalized", False),
                            units=unit)

    def point(self, data):
        with self._lock:
            use_map = data.get("trace_source") == "map"
            self._check(data, revision=use_map)
            self._time_data()
            work, run = self.work, self.run
        if use_map:
            if run is None:
                raise ValueError("尚无整图拟合结果。")
            return work.map_point(data["point"], run)
        return work.point(data["point"], make_settings(work.dataset, data["settings"]))

    def phasor(self, data):
        from .phasor import lifetime_phasor_payload, phasor_payload
        with self._lock:
            self._check(data, revision=True)
            work = self.work
        params = data.get("params")
        if not isinstance(params, dict):
            raise ValueError("请提供相量参数。")
        if not work.has_trace:
            if work.phasor_block:
                raise ValueError(work.phasor_block)
            if set(params) - {"period_ns", "repetition_mhz", "harmonic"}:
                raise ValueError("寿命等效投影仅接受激发周期或重复频率及谐波；它不包含实测时间道。")
            return lifetime_phasor_payload(work.plane.values, **params)
        return phasor_payload(work.counts, work.dataset.bin_ns, **params)

    def experimental(self, data):
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            if data.get("enabled") is True:
                self.explore = self.work.experimental()
            else:
                if self.comparison and self.comparison["key"] in self.explore:
                    self.reference, self.comparison = {}, None
                self.explore = {}
            self._rev += 1
            return self._layers()

    def compare(self, data, path=None):
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            if path is None:
                self.reference, self.comparison = {}, None
            else:
                key = data["key"]
                if key in self.reference:
                    raise ValueError("请与原始图层或拟合值作对照。")
                self.reference, self.comparison = compare_reference(path, key, self._array(key))
            self._rev += 1
            return self._layers()

    def launch(self, data):
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            work = self.work
            cfg = make_settings(work.dataset, data["settings"])
            self._job_id += 1
            job = self.job = Job(self._job_id, work.height * work.width, cfg.dump())
            self._thread = Thread(target=self._compute, args=(job, work, cfg), daemon=True,
                                  name=f"pl1-fit-{job.id}")
            self._thread.start()
            return job.describe()

    def _compute(self, job, work, cfg):
        def advance(done, total):
            with self._lock:
                job.done, job.total = done, total
        try:
            run = work.run(cfg, advance, job.stop.is_set)
            with self._lock:
                if job.stop.is_set() or work is not self.work or job is not self.job:
                    raise fit.FitCancelled()
                self.run = run
                self._rev += 1
                if self.comparison and self.comparison["key"] not in (*work.native, *self.explore):
                    self.reference, self.comparison = {}, None
                job.seconds = run.seconds
                job.stage = "done"
        except Exception as exc:
            with self._lock:
                job.seconds = time.perf_counter() - job.started
                if isinstance(exc, fit.FitCancelled):
                    job.stage = "cancelled"
                else:
                    job.stage, job.error = "failed", _job_error(exc)

    def progress(self, data, cancel=False):
        with self._lock:
            self._check(data)
            if self.job is None or self.job.id != data.get("job"):
                raise Outdated("任务已改变，请刷新当前工作台。")
            if cancel:
                self.job.stop.set()
            response = self.job.describe()
            if self.job.stage != "running":
                response.update(self._layers())
            return response

    def export(self, data, folder):
        """Export exactly the revision requested. Ignore unknown client filenames."""
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            work, run, comparison = self.work, self.run, self.comparison
            extra = {**self.explore, **self.reference}
            key = data["key"]
            arr = self._array(key)
            fmt = data["format"]
            view = data.get("view", {})
            bins = _int(data.get("bins", 64), 4, 2048, "柱数")
            both = data.get("display", {})
            for k in both:
                self._array(k)
            trace_formats = ("trace", "parameters", "trace_bundle")
            base_key = key.split("__")[-1]
            if run and (fmt == "bundle" or base_key in run.result.maps):
                if fmt not in trace_formats and make_settings(work.dataset, data["settings"]) != run.settings:
                    raise Outdated("拟合设置已变化，请重新计算全图后再导出图层。已完成像素的曲线仍可单独导出。")
        prefix = (f"PL1_series{work.dataset.metadata['series']+1}_ch{work.channel+1}_"
                  if work.has_trace else "PL1_TIFF_")
        if fmt in ("tif", "csv"):
            tag = "_norm" if view.get("normalized") else ""
            path = folder / f"{prefix}{key}{tag}.{fmt}"
            return mapped_file(work, path, key, arr, view)
        if fmt in ("png", "svg", "figure_pair"):
            return _figure(work, folder, prefix, key, arr, fmt, view, data.get("figure"))
        if fmt in ("hist", "hist_png", "hist_svg"):
            normalized = bool(view.get("normalized"))
            unit = work.metric(key)["units"]
            dist = distribution(arr, data.get("histogram"), display_normalized=normalized, bins=bins, units=unit)
            tag = "_norm" if dist["normalized"] else ""
            if fmt == "hist":
                path = folder / f"{prefix}{key}{tag}_histogram.csv"
                # Preserve the original 3-column API for legacy clients.
                if "histogram" not in data:
                    return exports.export_histogram(path, dist)
                return export_distribution(path, dist)
            from .figures import render_histogram
            ext = fmt.split("_")[-1]
            fopt = data.get("figure") or {}
            title = _limited_text(fopt.get("title", ""), "图题")
            path = folder / f"{prefix}{key}{tag}_histogram.{ext}"
            lo, hi = _change_range(view, dist)
            path.write_bytes(render_histogram(
                dist, fmt=ext, title=title or work.metric(key)["title"],
                units=dist["units"], dpi=fopt.get("dpi", 300),
                cmap=view.get("cmap", work.metric(key)["palette"]), vmin=lo, vmax=hi,
                ylabel={"count": "Pixels", "probability": "Probability", "density": "Probability density"}[dist["ymode"]],
                ymax=dist["ymax"], xlabel=fopt.get("xlabel", "")))
            return path
        if fmt not in (*trace_formats, "bundle"):
            raise ValueError("不支持的导出格式。")
        trace = None
        if work.has_trace:
            mode = data.get("trace_source", "live")
            if mode not in ("live", "map"):
                raise ValueError("请指定正确的曲线来源。")
            if mode == "map":
                if run is None:
                    raise ValueError("尚无整图拟合结果。")
                trace = work.map_point(data["point"], run)
            else:
                trace = work.point(data["point"], make_settings(work.dataset, data["settings"]))
        elif fmt in trace_formats:
            raise ValueError("数值 TIFF 没有原始时间道，不能导出 TRPL。")
        if fmt in trace_formats:
            x, y = trace["center"]
            stem = f"{prefix}{trace['source']}_x{x}_y{y}"
            if fmt == "trace":
                path = folder / f"{stem}_trace.csv"
                write_trace(path, trace, work.dataset.bin_ns)
            elif fmt == "parameters":
                path = write_point_table(folder / f"{stem}_parameters.csv", trace)
            else:
                path = write_point_zip(folder / f"{stem}_point.zip", work, trace)
        else:
            path = folder / f"{prefix}results.zip"
            write_zip(path, work, run, extra=extra, trace=trace, display=both,
                      figures=list(both) or None, bins=bins, comparison=comparison)
        return path

    def close(self):
        with self._lock:
            if self.job:
                self.job.stop.set()
        if self._thread:
            self._thread.join(timeout=5)
        if self._import is not None:
            self._import.cleanup()


def _limited_text(text, name):
    if text is not None and (not isinstance(text, str) or len(text) > 120
                             or any(ord(c) < 32 for c in text)):
        raise ValueError(f"{name}最长 120 字，不使用控制字符。")
    return text


def _change_range(view, dist):
    lo, hi = view.get("vmin"), view.get("vmax")
    if lo is None or hi is None:
        return lo, hi
    if dist["normalized"] == bool(view.get("normalized")):
        return lo, hi
    a, b = dist["source_min"], dist["source_max"]
    if a is None or b is None or a == b:
        return None, None
    if dist["normalized"]:
        return (lo-a)/(b-a), (hi-a)/(b-a)
    return a+lo*(b-a), a+hi*(b-a)


def _figure(work, folder, prefix, key, arr, fmt, view, opts=None):
    """Map rendering options are separate from quantitative arrays."""
    from .figures import render_map
    opts = opts or {}
    m = work.metric(key)
    pitch = work.dataset.metadata.get("pixel_size_um")
    calibration = opts.get("calibration")
    if calibration is not None:
        if not isinstance(calibration, dict):
            raise ValueError("标尺设定无效。")
        axis = calibration.get("values")
        if not isinstance(axis, list) or len(axis) != 2:
            raise ValueError("需输入 X/Y 像素步长或扫描尺寸。")
        pitch = exports._pitch(axis)
        if calibration.get("mode") == "scan":
            # Full pixel support edge-to-edge, never the current crop.
            pitch = [pitch[0]/work.width, pitch[1]/work.height]
        elif calibration.get("mode") != "pitch":
            raise ValueError("请选择用步长或扫描尺寸定义标尺。")
    output = opts.get("type", "png") if fmt == "figure_pair" else fmt
    if output not in ("png", "svg"):
        raise ValueError("图形格式应为 PNG 或 SVG。")
    normalized = bool(view.get("normalized"))
    title = _limited_text(opts.get("title", ""), "图题")
    colorbar_title = _limited_text(opts.get("colorbar_title"), "色标标题")
    options = dict(
        fmt=output, key=key, cmap=view.get("cmap", m["palette"]),
        vmin=view.get("vmin"), vmax=view.get("vmax"), normalized=normalized,
        title=title, colorbar_title=colorbar_title, axes=opts.get("axes", True),
        colorbar=opts.get("colorbar", True), colorbar_only=opts.get("colorbar_only", False),
        pixel_size_um=pitch, scale_um=opts.get("scale_um"), crop=opts.get("crop"),
        dpi=opts.get("dpi", 300), units=m["units"],
        categories=({"status": fit.STATUS, "valid": {0: "invalid", 1: "valid"}}.get(key)
                    if not normalized else None),
    )
    tag = "_norm" if normalized else ""
    if fmt == "figure_pair":
        if not pitch or options["colorbar_only"]:
            raise ValueError("两版导出需要有效的标尺标定，并选择导出地图。")
        path = folder / f"{prefix}{key}{tag}_{output}_with_without_scale.zip"
        with zipfile.ZipFile(path, "w", compression=zipfile.ZIP_DEFLATED) as z:
            z.writestr(f"{key}{tag}_plain.{output}", render_map(arr, **options, scale_bar=False))
            z.writestr(f"{key}{tag}_scale.{output}", render_map(arr, **options, scale_bar=True))
        return path
    scale = bool(opts.get("scale_bar", False))
    suffix = "_colorbar" if options["colorbar_only"] else "_scale" if scale else ""
    path = folder / f"{prefix}{key}{tag}{suffix}.{output}"
    path.write_bytes(render_map(arr, **options, scale_bar=scale))
    return path
