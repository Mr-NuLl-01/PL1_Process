"""Run-isolated analysis state and asynchronous worker used by the local UI.

Open/channel switches increment the data epoch; committed fitting, reference
and exploratory layers increment a separate revision. No partial fit is
published and a late browser request cannot silently export newer results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path
from threading import Event, RLock, Thread
import time

import numpy as np

from . import __version__, exports, fit
from .analysis import Analysis, MapRun, _int, make_settings, map_payload, metric
from .examples import make_examples
from .reader import load_dataset
from .reference import compare_reference
from .results import mapped_file, write_trace, write_zip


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
    def __init__(self, temp: Path, initial=None, sidecar=None):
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
            self.open(initial, sidecar)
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

    def open(self, path, sidecar=None, *, label=None, imported=None):
        with self._lock:
            self._idle()
            work = Analysis(load_dataset(path, sidecar))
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
                valid=int(run.result.maps["valid"].sum()),
            )
        items.extend(self.explore)
        items.extend(self.reference)
        return dict(rev=self._rev, metrics=[metric(k) for k in items], fit=summary,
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
            values = self._array(data["key"])
        return map_payload(data["key"], values, data.get("normalized", False), data.get("bins", 64))

    def point(self, data):
        with self._lock:
            self._check(data)
            work = self.work
        return work.point(data["point"], make_settings(work.dataset, data["settings"]))

    def experimental(self, data):
        with self._lock:
            self._check(data, revision=True)
            self._idle()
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
            if run and (fmt == "bundle" or key in run.result.maps or key in self.reference):
                if fmt != "trace" and make_settings(work.dataset, data["settings"]) != run.settings:
                    raise Outdated("拟合设置已变化，请重新计算全图后再导出。")
        prefix = f"PL1_series{work.dataset.metadata['series']+1}_ch{work.channel+1}_"
        if fmt in ("tif", "csv", "png"):
            tag = "_norm" if view.get("normalized") else ""
            path = folder / f"{prefix}{key}{tag}.{fmt}"
            return mapped_file(work, path, key, arr, view)
        if fmt == "hist":
            normalized = bool(view.get("normalized"))
            suffix = "_norm" if normalized else ""
            path = folder / f"{prefix}{key}{suffix}_histogram.csv"
            hist = exports.histogram(exports.normalize_map(arr) if normalized else arr, bins=bins)
            return exports.export_histogram(path, hist)
        if fmt not in ("trace", "bundle"):
            raise ValueError("不支持的导出格式。")
        trace = work.point(data["point"], make_settings(work.dataset, data["settings"]))
        if fmt == "trace":
            path = folder / f"{prefix}trace.csv"
            write_trace(path, trace, work.dataset.bin_ns)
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
