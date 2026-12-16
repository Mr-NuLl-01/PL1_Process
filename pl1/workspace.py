"""Run-isolated analysis state and asynchronous worker used by the local UI.

Open/channel switches increment the data epoch; committed fitting, reference
and exploratory layers increment a separate revision. No partial fit is
published and a late browser request cannot silently export newer results.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import base64
import json
import math
import os
from pathlib import Path
import tempfile
import zipfile
from threading import Event, RLock, Thread
import time

import numpy as np

from . import __version__, engines, exports, fit
from .analysis import Analysis, MapRun, _int, make_settings, map_payload
from .distribution import distribution, export_distribution
from .examples import make_examples
from .reader import load_dataset
from .reference import compare_reference
from .results import mapped_file, write_trace, write_point_table, write_point_zip, write_zip
from .tiff import open_source


class Outdated(ValueError):
    """The browser view or data source no longer corresponds to this request."""


_PERIOD_LOCK = RLock()
_BUILTIN_PERIOD_NS = 100.0


def _period_path():
    # Stable across desktop restarts and the bridge's random loopback ports.
    # Neither the name nor the location is accepted from the browser.
    if os.name == "nt":
        base = os.environ.get("LOCALAPPDATA") or Path.home() / "AppData" / "Local"
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    return Path(base) / "PL1-Process" / "phasor-periods.json"


def _period_number(v):
    if (type(v) not in (float, int) or not 1e-12 <= v <= 1e18 or not math.isfinite(v)):
        raise ValueError("设备周期须为有限正数（ns）。")
    return float(v)


def _period_slot(v):
    if type(v) is not int or not 1 <= v <= 4:
        raise ValueError("请选择设备 1 至 4。")
    return v


def _read_periods():
    # A malformed or inaccessible preference must never prevent importing
    # data. Do not silently replace that file on the next save.
    state = dict(active=1, periods=[None] * 4, fallback_ns=_BUILTIN_PERIOD_NS, warning="")
    with _PERIOD_LOCK:
        try:
            with _period_path().open("rb") as stream:
                raw = stream.read(1025)
            if len(raw) > 1024:
                raise ValueError
            data = json.loads(raw)
            if (not isinstance(data, dict) or set(data) != {"active", "periods"}
                    or not isinstance(data["periods"], list) or len(data["periods"]) != 4):
                raise ValueError
            slots = [None if v is None else _period_number(v) for v in data["periods"]]
            state.update(active=_period_slot(data["active"]), periods=slots)
        except FileNotFoundError:
            pass
        except (ValueError, OSError, RuntimeError, OverflowError):
            state["warning"] = "无法读取设备周期。先用临时值；请核对本机 phasor-periods.json 及权限。"
    return state


def _store_period(slot, value):
    with _PERIOD_LOCK:
        current = _read_periods()
        if current["warning"]:
            raise ValueError(current["warning"])
        periods = current["periods"]
        periods[slot - 1] = value
        active = slot if value is not None else current["active"]
        if periods[active - 1] is None:
            active = next((i for i, v in enumerate(periods, 1) if v is not None), 1)
        path = _period_path()
        path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix="ph-", delete=False) as tmp:
            pending = Path(tmp.name)
        try:
            pending.write_text(json.dumps(dict(active=active, periods=periods), allow_nan=False),
                               encoding="ascii")
            os.replace(pending, path)
        finally:
            pending.unlink(missing_ok=True)
        return _read_periods()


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
        self.iss_directory = None
        self._dual_job = self._dual_thread = self._dual_runs = None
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
        if self._dual_job and self._dual_job.stage == "running":
            raise Outdated("正在进行双引擎对照，请先取消或等待完成。")
        if self.job and self.job.stage == "running":
            raise Outdated("正在拟合，请先取消或等待完成。")

    def _check(self, data, *, revision=False):
        if data.get("epoch") != self._data_epoch or (revision and data.get("rev") != self._rev):
            raise Outdated("数据已变化，请刷新当前工作台。")

    def _replace(self, work):
        self._data_epoch += 1
        self._rev += 1
        self.run = self.job = self.comparison = None
        self._dual_job = self._dual_runs = None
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
            frame = _int(data.get("frame", meta["frame"]), 0, meta["frame_count"]-1, "帧索引")
            channel = _int(data.get("channel", self.work.channel), 0, self.work.dataset.counts.shape[0]-1,
                           "通道索引")
            dataset = self.work.dataset
            if series != meta["series"] or frame != meta["frame"]:
                selected = load_dataset(self.path, self.sidecar, series=series, frame=frame)
                # Files supplied by path may have been modified since open.
                identity = ("file_version", "series_count", "frame_count", "channel_ids",
                            "tac_ns", "pixel_size_um", "bounds_um", "set_parameters")
                if (selected.counts.shape != dataset.counts.shape
                        or any(selected.metadata[k] != meta[k] for k in identity)):
                    raise Outdated("主文件或 SET 的采集参数发生变化，请重新打开。")
                dataset = selected
            self._replace(Analysis(dataset, channel))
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
            if self.work.has_trace:
                data["defaults"] = self.work.desktop_defaults()
            data.update(engines=engines.configuration(self.iss_directory), name=self.label, epoch=self._data_epoch, phasor_defaults=_read_periods(),
                        **self._layers())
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
                **run.policy(), metrics=list(run.result.maps),
            )
            if run.engine_data:
                summary["engine_metadata"] = run.engine_data["metadata"]
            if "used_components" in run.result.maps:
                summary["order_counts"] = np.bincount(
                    run.result.maps["used_components"].ravel(), minlength=4).tolist()
                summary["weak"] = int(np.count_nonzero(run.result.maps["max_relative_se"] >= .5))
        items.extend(self.explore)
        items.extend(self.reference)
        return dict(rev=self._rev, metrics=[self.work.metric(k) for k in items], fit=summary,
                    experimental=bool(self.explore), comparison=self.comparison)

    def candidates(self, data):
        """Switch view atomically; invalidate dependent comparisons, never refit."""
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            if not self.run:
                raise ValueError("请先完成整图拟合")
            view = self.run.with_candidates(data["include_candidates"])
            if view is not self.run:
                if self.comparison and self.comparison["key"] in view.result.maps:
                    self.reference, self.comparison = {}, None
                self.run = view
                self._rev += 1
            return self._layers()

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

    def text_histogram(self, data, payload):
        """No state change: compare the full, unnormalized numeric layer."""
        from .textdata import map_distribution
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            key = data["key"]
            if key not in ("tau_int", "tau_amp", "tau_export_int", "tau_1", "tau_2", "tau_3",
                           "tiff_lifetime", "intensity", "tiff_intensity"):
                raise ValueError("请选已计算的寿命图层或光强图层。")
            metric, values = self.work.metric(key), self._array(key)
            meta = self.work.dataset.metadata
            if meta.get("normalized_from_source"):
                raise ValueError("请用未归一化的数值 TIFF 对照 TXT。")
            if key == "tiff_lifetime" and self.work.phasor_block:
                raise ValueError(self.work.phasor_block)
            if key == "tiff_intensity" and meta.get("source_unit"):
                # A PL1 intensity TIFF can explicitly contain counts. The
                # generic intensity display label (a.u.) is not a conversion.
                unit = meta["source_unit"].strip().lower()
                if unit not in ("counts", "a.u."):
                    raise ValueError("TIFF 声明的单位与光强不匹配，请核对数据类型。")
                metric = {**metric, "units": unit}
            info = dict(synthetic=bool(meta.get("synthetic")), shape_yx=list(values.shape),
                        channel_index_0based=getattr(self.work, "channel", 0),
                        frame_index_0based=meta.get("frame", 0),
                        series_index_0based=meta.get("series", 0))
            if self.run and key in self.run.result.maps:
                info["fit_settings"] = self.run.settings.dump()
                info["candidate_policy"] = self.run.policy()
        return map_distribution(payload, values, metric=metric, unit=data["unit"], origin=info)

    def image(self, data):
        with self._lock:
            self._check(data, revision=True)
            key = data["key"]
            values, meta = self._array(key), self.work.metric(key)
            run = self.run
        if run:
            mask = run.result.maps["candidate_mask"]
            meta = {**meta, "candidate_mask": base64.b64encode(mask.tobytes()).decode("ascii"),
                    "last_iteration_mask": base64.b64encode(run.result.maps["last_iteration_mask"].tobytes()).decode("ascii"),
                    "include_candidates": run.include_candidates}
        # UI-only support mask. A missing third lifetime can mean that
        # the valid model has two components, not that the pixel failed.
        # Never replace its NaN by a fabricated zero in the numerical map.
        base, _, suffix = key.rpartition("_")
        if run and "used_components" in run.result.maps and (
                key == "used_components" or
                (base in {"amp", "tau", "tau_se", "alpha", "fraction", "window_fraction"} and suffix in {"1", "2", "3"})):
            maps = run.result.maps
            top = run.settings.fit.components
            order = top if key == "used_components" else int(suffix)
            status = maps.get("requested_status" if order == top else f"status_{order}", maps["status"])
            # Two low bits: chosen order (0 means no fit). Upper bits:
            # screening status for this order, or the final rejection code.
            used = maps["used_components"]
            packed = ((np.where(used > 0, status, maps["status"]) << 2) | used).astype("u1")
            meta = {**meta, "order_index": order,
                    "order_bits": base64.b64encode(packed.tobytes()).decode("ascii")}
        return map_payload(key, values, data.get("normalized", False), data.get("bins", 64), meta=meta)

    def histogram(self, data):
        with self._lock:
            self._check(data, revision=True)
            key = data["key"]
            values, unit = self._array(key), self.work.metric(key)["units"]
            policy = self.run.policy() if self.run and key in self.run.result.maps else None
        result = distribution(values, data.get("histogram"), display_normalized=data.get("normalized", False),
                              units=unit)
        if policy is not None:
            result["candidate_policy"] = policy
        return result

    def point(self, data):
        with self._lock:
            use_map = data.get("trace_source") == "map"
            self._check(data, revision=use_map)
            self._time_data()
            work, run, engine_dir = self.work, self.run, self.iss_directory
        if use_map:
            if run is None:
                raise ValueError("尚无整图拟合结果。")
            return work.map_point(data["point"], run)
        return work.point(data["point"], make_settings(work.dataset, data["settings"], preview=True),
                          engine_dir=engine_dir)

    def _display(self, display, work=None):
        from . import paper
        if not isinstance(display,dict) or set(display)-{"styles","figures","paperStyle","paperPoints",
                                                         "histSettings","traceView","yscale","markPoor","badColor"}:
            raise ValueError("工作区显示设置无效")
        for name in ("styles","figures","paperStyle","traceView","histSettings"):
            if not isinstance(display.get(name,{}),dict):
                raise ValueError("工作区显示设置应为对象")
        if type(display.get("traceView",{}).get("showBackground",True)) is not bool:
            raise ValueError("背景线显示设置无效")
        color = display.get("badColor","#ff2d87")
        if (type(display.get("markPoor",False)) is not bool or not isinstance(color,str)
                or len(color)!=7 or color[0]!="#" or any(c not in "0123456789abcdefABCDEF" for c in color[1:])):
            raise ValueError("异常点颜色设置无效")
        paper.style(display.get("paperStyle",{}))
        points = display.get("paperPoints",[])
        if not isinstance(points,list) or len(points)>6:
            raise ValueError("叠加选点过多")
        for pt in points:
            (work or self.work).selection(pt,0)
        for view in display.get("styles",{}).values():
            if "cmap" in view:
                exports.color_lut(view["cmap"])
            if view.get("mode")=="manual":
                exports._limits(None,view["vmin"],view["vmax"])
        return display

    def studio(self, data):
        from . import studio
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            work = self.work
            if data["action"] == "save":
                return studio.snapshot(work, make_settings(work.dataset, data["settings"]),
                                       data["point"], self.run, data.get("layer"),
                                       trace_source=data.get("trace_source","live"),
                                       display=self._display(data.get("display",{})))
            if data["action"] == "restore":
                record = data["record"]
                # Reopen only an indexed plane of the already attached acquisition.
                src = record["source"]
                frame, series = src["frame_index_0based"], src["series_index_0based"]
                channel = src["channel_index_0based"]
                meta = work.dataset.metadata
                if (frame,series) != (meta["frame"],meta["series"]):
                    ds = load_dataset(self.path,self.sidecar,frame=frame,series=series)
                    work = Analysis(ds,channel)
                elif channel != work.channel:
                    work = Analysis(work.dataset,channel)
                display = self._display(record.get("display",{}), work)
                settings, point, run = studio.restore(work, record, engine_dir=self.iss_directory)
                self._replace(work)
                self.run = run
                return dict(workspace=self.description(), settings=settings.dump(),
                            point=point, layer=record.get("layer"), display=display,
                            trace_source=record.get("trace_source","live"))
            if data["action"] == "study":
                result = studio.study(work, self.path, self.sidecar, data["spec"])
                return dict(report=result, figure=studio.svg(result, result["position_index"]))
            raise ValueError("未知的工作台操作")

    def protocol(self, data):
        """Preview, validate and transfer parameters without replacing live data."""
        from . import protocol
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            work = self.work
        action = data.get("action")
        if action == "import":
            backend = data.get("backend", "auto")
            params = protocol.load_recipe(work, data["recipe"], backend=backend)
            if params.fit.rebin not in {item["rebin"] for item in work.resolutions}:
                raise ValueError("该配方的时间合并宽度不在工作台选项中，可用 run --recipe 重放。")
            return {"settings": params.dump()}
        if action == "align":
            width = _int(data["rebin"], 1, work.n, "合并宽度")
            stop = _int(data["stop"], work.active[0]+1, work.active[1], "T₂")
            return protocol.aligned_gate(work.global_trace, work.active, width, stop)
        settings = make_settings(work.dataset, data["settings"])
        if action == "export":
            return protocol.recipe(work, settings)
        if action == "sensitivity":
            return protocol.sensitivity(work, data["point"], settings)
        raise ValueError("未知的拟合协议请求。")

    def phasor_defaults(self, data):
        """The only write path for period presets. No paths, labels or measurements."""
        with self._lock:
            self._check(data, revision=True)
            op = data.get("action")
            allowed = {"epoch", "rev", "action", "slot"}
            if op == "save":
                allowed.add("period_ns")
            if op not in ("save", "clear") or set(data) != allowed:
                raise ValueError("请明确选择保存或清除指定设备周期。")
            slot = _period_slot(data["slot"])
            value = _period_number(data["period_ns"]) if op == "save" else None
            return _store_period(slot, value)

    def phasor(self, data):
        from .phasor import lifetime_phasor_payload, phasor_payload
        with self._lock:
            self._check(data, revision=True)
            work = self.work
        params = data.get("params")
        if not isinstance(params, dict):
            raise ValueError("请提供相量参数。")
        preset = None
        if "period_slot" in data:
            slot = _period_slot(data["period_slot"])
            saved = _read_periods()["periods"][slot - 1]
            period = saved if saved is not None else _BUILTIN_PERIOD_NS
            if (_period_number(params.get("period_ns")) != period
                    or params.get("repetition_mhz") is not None):
                raise Outdated("设备周期已变化，请重新打开数据或手动填写本次周期。")
            preset = "device_default" if saved is not None else "provisional"
            if preset == "provisional" and params.get("reference") is not None:
                raise ValueError("校正前请先核实并输入实际周期，或明确保存设备周期。")
        if not work.has_trace:
            if work.phasor_block:
                raise ValueError(work.phasor_block)
            if set(params) - {"period_ns", "repetition_mhz", "harmonic"}:
                raise ValueError("寿命等效投影仅接受激发周期或重复频率及谐波；它不包含实测时间道。")
            result = lifetime_phasor_payload(work.plane.values, **params)
        else:
            if set(params) - {"period_ns", "repetition_mhz", "harmonic", "start", "stop",
                              "origin_ns", "min_counts", "background", "reference"}:
                raise ValueError("原始相量参数无效。")
            meta = work.dataset.metadata
            dt = work.dataset.bin_ns
            result = phasor_payload(work.counts, dt, active_bins=meta.get("active_bins"),
                                     occupied_span=meta.get("occupied_span"), **params)
            cfg = result["config"]
            if data.get("align_peak") is True:
                peak = int(np.argmax(work.global_trace))
                if (not work.global_trace[peak] or cfg["irf_corrected"]
                        or not math.isclose((peak + .5) * dt, cfg["origin_ns"], rel_tol=1e-12)):
                    raise ValueError("峰道中心与当前数据不符，请重新选择零点。")
                cfg.update(origin_source="peak_center", peak_bin=peak)
        if preset:
            result["config"].update(period_source=preset, device_slot=slot)
        return result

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

    def engines(self, data):
        action = data["action"]
        with self._lock:
            self._check(data,revision=True)
            self._idle()
            if action == "enable":
                if data.get("confirmed") is not True:
                    raise ValueError("必须明确确认所选原厂目录可信并已获授权")
                self.iss_directory = engines.directory(data.get("directory",""))
            elif action == "disable":
                self.iss_directory = None
            elif action == "choose":
                return dict(directory=engines.choose())
            else:
                raise ValueError("未知的引擎配置操作")
            self._dual_job = self._dual_runs = None
            return engines.configuration(self.iss_directory)

    def _dual_state(self, data):
        self._check(data,revision=True)
        if self._dual_job is None or data.get("job") != self._dual_job.id:
            raise Outdated("请重新开始本次对照")
        return self._dual_job

    def dual(self, data):
        from . import dual
        with self._lock:
            self._check(data,revision=True)
            self._time_data()
            work, directory = self.work, self.iss_directory
            action=data["action"]
            if action in ("progress","cancel","replay"):
                job = self._dual_state(data)
                if action=="cancel":
                    job.stop.set()
                if action=="replay":
                    if job.stage!="done" or not self._dual_runs:
                        raise ValueError("没有可回放的双引擎对照")
                    a,b=self._dual_runs
                    return dual.compare_point(work.map_point(data["point"],a),
                                              work.map_point(data["point"],b))
                out=job.describe()
                if job.stage=="done":
                    out.update(dual.payload(self._dual_runs))
                return out
            self._idle()
            cfg=make_settings(work.dataset,data["settings"])
            if action=="map":
                dual.requests(work,cfg,directory)
                self._job_id+=1
                job=self._dual_job=Job(self._job_id,2*work.width*work.height,cfg.dump())
                self._dual_runs=None
                self._dual_thread=Thread(target=self._compare_maps,args=(job,work,cfg,directory),
                                         daemon=True,name="pl1-engine-comparison")
                self._dual_thread.start()
                return job.describe()
            if action!="point":
                raise ValueError("未知双引擎操作")
        return dual.point(work,cfg,directory,data["point"])

    def _compare_maps(self, job, work, cfg, directory):
        from . import dual
        def advance(done,total):
            with self._lock:
                job.done,job.total=done,total
        try:
            pair=dual.maps(work,cfg,directory,advance,job.stop.is_set)
            with self._lock:
                if self._dual_job is not job or work is not self.work or job.stop.is_set():
                    raise fit.FitCancelled()
                self._dual_runs=pair
                job.seconds=time.perf_counter()-job.started
                job.stage="done"
        except Exception as exc:
            with self._lock:
                job.seconds=time.perf_counter()-job.started
                job.stage="cancelled" if isinstance(exc,fit.FitCancelled) else "failed"
                if job.stage=="failed":
                    job.error=_job_error(exc)

    def dual_export(self, data, folder):
        from . import dual
        with self._lock:
            job=self._dual_state(data)
            if job.stage!="done" or not self._dual_runs:
                raise ValueError("请先完成双引擎对照")
            work,pair=self.work,self._dual_runs
        return dual.export(folder,work,pair)

    def launch(self, data):
        with self._lock:
            self._check(data, revision=True)
            self._idle()
            self._time_data()
            work = self.work
            cfg = make_settings(work.dataset, data["settings"])
            engines.require(cfg,self.iss_directory)
            if cfg.engine != "native":
                engines.ENGINES[cfg.engine].adapter().validate(work,cfg)
            include = data.get("include_candidates", False)
            if type(include) is not bool:
                raise ValueError("候选开关应为布尔值")
            self._job_id += 1
            job = self.job = Job(self._job_id, work.height * work.width, cfg.dump())
            self._thread = Thread(target=self._compute, args=(job, work, cfg, include), daemon=True,
                                  name=f"pl1-fit-{job.id}")
            self._thread.start()
            return job.describe()

    def _compute(self, job, work, cfg, include=False):
        def advance(done, total):
            with self._lock:
                job.done, job.total = done, total
        try:
            if cfg.engine == "native":
                run = work.run(cfg, advance, job.stop.is_set)
            else:
                run = work.run(cfg, advance, job.stop.is_set, engine_dir=self.iss_directory)
            run = run.with_candidates(include)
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
            engine_dir = self.iss_directory
            extra = {**self.explore, **self.reference}
            key = data["key"]
            arr = self._array(key)
            fmt = data["format"]
            view = data.get("view", {})
            bins = _int(data.get("bins", 64), 4, 2048, "柱数")
            both = data.get("display", {})
            for k in both:
                self._array(k)
            from . import paper
            trace_formats = ("trace", "parameters", "trace_bundle", "paper_png", "paper_svg",
                             "paper_zip", "paper_origin", "paper_summary")
            base_key = key.split("__")[-1]
            if run and (fmt == "bundle" or base_key in run.result.maps):
                if fmt not in trace_formats and make_settings(work.dataset, data["settings"]) != run.settings:
                    raise Outdated("拟合设置已变化，请重新计算全图后再导出图层。已完成像素的曲线仍可单独导出。")
        meta = work.dataset.metadata
        frame_tag = f"frame{meta['frame']+1}_" if meta.get("frame_count", 1) > 1 else ""
        prefix = (f"PL1_series{meta['series']+1}_{frame_tag}ch{work.channel+1}_"
                  if work.has_trace else "PL1_TIFF_")
        policy = run.policy() if run and base_key in run.result.maps else None
        bad_mask = (run.result.maps["candidate_mask"] if policy and exports.markable(key)
                    and view.get("mark_bad") is True else None)
        if policy and run.settings.engine != "native":
            prefix += run.settings.engine+"_"
        if policy and run.include_candidates and fmt not in trace_formats:
            prefix += "with_candidates_"
        if fmt in paper.FORMATS:
            cfg = (make_settings(work.dataset,data["settings"]) if work.has_trace and fmt in trace_formats
                   and data.get("trace_source") != "map" else None)
            return paper.export(work, run, data, key, arr, folder, prefix, cfg, engine_dir=engine_dir)
        if fmt in ("tif", "csv"):
            numeric_normalized = data.get("numeric_normalized", False) is True
            tag = "_norm" if numeric_normalized else ""
            path = folder / f"{prefix}{key}{tag}.{fmt}"
            return mapped_file(work, path, key, arr, {**view,"normalized":numeric_normalized},
                               candidate_policy=policy, bad_mask=bad_mask)
        if fmt in ("png", "svg", "figure_pair"):
            return _figure(work, folder, prefix, key, arr, fmt, view, data.get("figure"), candidate_policy=policy, bad_mask=bad_mask)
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
                ymax=dist["ymax"], xlabel=fopt.get("xlabel", ""), candidate_policy=policy))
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
                trace = work.point(data["point"], make_settings(work.dataset, data["settings"]), engine_dir=engine_dir)
        elif fmt in trace_formats:
            raise ValueError("数值 TIFF 没有原始时间道，不能导出 TRPL。")
        if fmt in trace_formats:
            x, y = trace["center"]
            stem = f"{prefix}{trace['source']}_x{x}_y{y}"
            if fmt == "trace":
                path = folder / f"{stem}_trace.csv"
                write_trace(path, trace, work.dataset.bin_ns, work=work)
            elif fmt == "parameters":
                path = write_point_table(folder / f"{stem}_parameters.csv", trace, work=work)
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
            if self._dual_job:
                self._dual_job.stop.set()
        if self._dual_thread:
            self._dual_thread.join(timeout=5)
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


def _figure(work, folder, prefix, key, arr, fmt, view, opts=None, *, candidate_policy=None, bad_mask=None):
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
        categories=fit.categories(key) if not normalized else None, candidate_policy=candidate_policy,
        bad_mask=bad_mask, bad_color=view.get("bad_color","#ff2d87"),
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
