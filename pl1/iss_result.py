"""Store ISS public returns unchanged and separately derive comparable views."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import fit
from .analysis import _fractions, _safe, residual_diagnostics


_STOPS = frozenset(("ConvergedOnEpsF", "ConvergedOnEpsX"))
_REASONS = (
    "无光子或低于用户设置阈值，未调用原厂拟合器",
    "保留原厂返回值",
    "保留原厂返回值；原厂停止原因未确认为收敛",
    "原厂未返回有限的参数或曲线",
    "保留原厂返回值；有非正常符号的参数",
    "保留原厂返回值；有分量振幅为零",
    "保留作兼容的旧状态码",
    "保留作兼容的旧状态码",
    "保留原厂返回值；返回背景与设定不一致",
    "初值换算超出浮点范围，未调用原厂拟合器",
)


class Snapshot:
    """One request, one numeric snapshot. No DLL paths or source filenames."""

    def __init__(self, shape, cfg, grid, groups, digest):
        self.shape, self.cfg, self.grid = shape, cfg, grid
        size = int(np.prod(shape))
        k, m = cfg.components, len(grid.left)
        self.maps = fit._empty(size, k, cfg.model_choice, cfg.loss, manual=cfg.manual_parameters)
        self.maps["support_pixels"] = np.zeros(size, dtype=np.int32)
        self.maps["gate_start"] = np.full(size, float(cfg.start))
        for key in ("iss_tau_amplitude_reported", "iss_tau_fraction_reported", "iss_replay_error"):
            self.maps[key] = np.full(size, np.nan)
        self.candidates = fit.empty_candidates(size, cfg)
        self.meta = dict(
            engine="iss", assembly_version="", assembly_sha256=digest,
            adc_step_ns=cfg.dt_ns, step_ns=cfg.dt_ns*cfg.rebin, rebin=cfg.rebin,
            res=groups, first_group=cfg.start//cfg.rebin, stop_group=cfg.stop//cfg.rebin,
            tau_bounds_ns=[float(grid.lo), float(grid.hi)], stop_reasons=["NotSubmitted"],
            reasons=list(_REASONS), background_mode=cfg.background_mode,
            model_reference="First maximum group inside the gate. A and Offset in counts/group.",
            model_check="Diagnostic only: maximum relative difference from native replay; no threshold or masking.",
            reported_policy="Keep raw numerical returns and grouped model independently of quality or stop reason.",
            residual_semantics="Raw ISS IntensityRes over [first_group, stop_group), last value retained.",
            seed_policy="One start. Supplied rows or PL1 moment initialization, converted to the peak group.",
            loss="measured_wls",
        )
        self.arrays = {
            "stop_code": np.zeros(size, dtype=np.int32),
            "reason_code": np.zeros(size, dtype=np.uint8),
            "iteration_count": np.full(size, -1, dtype=np.int32),
            "peak_group": np.full(size, -1, dtype=np.int32),
            "comparable": np.zeros(size, dtype=bool),
            "returned": np.zeros(size, dtype=bool),
            "curve_available": np.zeros(size, dtype=bool),
            "model_replay_error": np.full(size, np.nan),
        }
        for name in ("chi_square", "background", "background_init", "wls"):
            self.arrays[name] = np.full(size, np.nan)
        for name in ("tau", "amp", "fraction", "tau_init", "amp_init"):
            self.arrays[name] = np.full((size, k), np.nan)
        for name in ("model", "residual"):
            self.arrays[name] = np.full((size, m), np.nan)

    def screen(self, offset, groups, area, peaks):
        """Apply the requested count threshold on the exact gated groups."""
        rows = slice(offset, offset+len(area))
        total = groups[:, self.meta["first_group"]:self.meta["stop_group"]].sum(axis=1)
        self.maps["counts"][rows] = total
        self.maps["support_pixels"][rows] = area
        for key, values in peaks.items():
            if key not in self.maps:
                self.maps[key] = np.full(len(self.maps["counts"]), np.nan)
            self.maps[key][rows] = values
        selected = (total >= self.cfg.min_counts) & (total > 0)
        self.maps["status"][rows] = np.where(selected, 7, 1)
        return np.flatnonzero(selected)

    def reject_start(self, rows, peak):
        self.arrays["reason_code"][rows] = 9
        self.arrays["peak_group"][rows] = peak
        self.maps["status"][rows] = 7

    def record(self, rows, request, peak, response):
        """Capture raw returns before any guards, transformations or sorting."""
        codes, iterations, values = response
        out = self.arrays
        stops = self.meta["stop_reasons"]
        for i, reason in zip(rows, codes):
            if reason not in stops:
                stops.append(reason)
            out["stop_code"][i] = stops.index(reason)
        k, m = self.cfg.components, len(self.grid.left)
        out["iteration_count"][rows] = iterations
        out["peak_group"][rows] = peak
        out["background_init"][rows] = request[:, 0]
        out["tau_init"][rows] = request[:, 1:1+k]
        out["amp_init"][rows] = request[:, 1+k:1+2*k]
        out["chi_square"][rows] = values[:, 0]
        out["background"][rows] = values[:, 1]
        tau = values[:, 2:2+k]
        amp = values[:, 2+k:2+2*k]
        out["tau"][rows] = tau
        out["amp"][rows] = amp
        out["fraction"][rows] = values[:, 2+2*k:2+3*k]
        pred = values[:, 2+3*k:2+3*k+m]
        out["model"][rows] = pred
        out["residual"][rows] = values[:, 2+3*k+m:]
        gate_start = 1+2*k+self.meta["first_group"]
        observed = request[:, gate_start:gate_start+m]
        # The last proprietary residual can be a placeholder. Compute an
        # independent objective from every observation, never from ChiSquare.
        with np.errstate(over="ignore", invalid="ignore"):
            wls = ((observed-pred)**2/np.maximum(observed, 1.)).sum(axis=1)
        out["wls"][rows] = wls
        self.maps["start_count"][rows] = 1
        # A warning or a failed conversion to another coordinate system
        # must never suppress the original parameters, curve, or residual.
        fraction = out["fraction"][rows]
        curve = np.isfinite(pred).all(axis=1)
        returned = np.isfinite(tau).all(axis=1) & np.isfinite(amp).all(axis=1) & np.isfinite(values[:, 1])
        done = np.array([code in _STOPS for code in codes], dtype=bool)
        out["returned"][rows] = returned
        out["curve_available"][rows] = curve
        out["comparable"][rows] = curve
        physically_signed = (tau <= 0).any(axis=1) | (amp < 0).any(axis=1) | (values[:, 1] < 0)
        zero = (amp == 0).any(axis=1)
        bound = ((tau <= self.grid.lo * 1.00001) | (tau >= self.grid.hi * .99999)).any(axis=1)
        split = np.diff(np.sort(tau, axis=1), axis=1)
        close = (split < .03 * np.sort(tau, axis=1)[:, :-1]).any(axis=1)
        wrong_b = np.zeros(len(rows), bool) if self.cfg.background is None else (values[:, 1] != request[:, 0])
        out["reason_code"][rows] = np.select(
            [~(returned | curve), physically_signed, wrong_b, zero, ~done],
            [3, 4, 8, 5, 2], default=1
        )
        self.maps["status"][rows] = np.select(
            [~(returned | curve), physically_signed | bound, zero | close, ~done],
            [7, 4, 5, 6], default=0
        )
        self.maps["valid"][rows] = returned | curve
        self.maps["converged"][rows] = done
        # The primary raw exports are engine_data arrays containing vendor
        # values verbatim. Named PL1 lifetime layers still mean their named
        # T1/native-bin quantities; an undefined conversion stays missing.
        if returned.any():
            self._record_values(rows[returned], observed[returned], pred[returned], wls[returned], fraction[returned])

    def _record_values(self, rows, observed, pred, wls, fraction):
        out, maps, cfg = self.arrays, self.maps, self.cfg
        k = cfg.components
        tau = out["tau"][rows]
        a_raw = out["amp"][rows]
        bg = out["background"][rows] / cfg.rebin
        shift = (out["peak_group"][rows] - self.meta["first_group"]) * self.meta["step_ns"]
        with np.errstate(over="ignore", under="ignore", invalid="ignore", divide="ignore"):
            q = cfg.dt_ns / tau
            group_factor = np.expm1(-cfg.rebin*q) / np.expm1(-q)
            amp = a_raw * np.exp(shift[:, None]/tau) / group_factor
            amp = np.where(a_raw == 0., 0., amp)
            amp = np.where(np.isfinite(amp), amp, np.nan)
            t1alpha = np.sum(amp*tau, axis=1) / np.sum(amp, axis=1)
            t1int = np.sum(amp*tau**2, axis=1) / np.sum(amp*tau, axis=1)
            f = amp * np.expm1(-self.grid.n*q) / np.expm1(-q)
            f /= np.sum(f, axis=1, keepdims=True)
            raw_f = np.sum(fraction * tau, axis=1)
            raw_a = np.sum(a_raw * tau, axis=1) / np.sum(a_raw, axis=1)
            if cfg.export_axis:
                translate = np.exp((cfg.start*cfg.dt_ns)/tau)
                a0 = amp*translate
                export = np.sum(a0*tau**2, axis=1) / np.sum(a0*tau, axis=1)
            model = bg[:, None]*self.grid.widths
            for j in range(k):
                l = self.grid.left[None,:]
                widths = self.grid.widths[None,:]
                qj = q[:,j,None]
                model = model + amp[:,j,None] * np.exp(-qj*l) * np.expm1(-qj*widths)/np.expm1(-qj)
            rx = np.max(np.abs(model-pred)/np.maximum(1.,np.abs(pred)), axis=1)
        finite_or_missing = lambda v: np.where(np.isfinite(v), v, np.nan)
        out["model_replay_error"][rows] = finite_or_missing(rx)
        for j in range(k):
            maps[f"tau_{j+1}"][rows] = tau[:,j]
            maps[f"amp_{j+1}"][rows] = amp[:,j]
            maps[f"window_fraction_{j+1}"][rows] = finite_or_missing(f[:,j])
        maps["iss_tau_amplitude_reported"][rows] = finite_or_missing(raw_a)
        maps["iss_tau_fraction_reported"][rows] = finite_or_missing(raw_f)
        maps["iss_replay_error"][rows] = finite_or_missing(rx)
        maps["background"][rows] = bg
        maps["tau_amp"][rows] = finite_or_missing(t1alpha)
        maps["tau_int"][rows] = finite_or_missing(t1int)
        if k > 1:
            maps["used_components"][rows] = k
        if cfg.export_axis:
            maps["tau_export_int"][rows] = finite_or_missing(export)
        dof = len(self.grid.left)-self.grid.p
        if dof > 0:
            maps["wls_reduced"][rows] = finite_or_missing(wls/dof)
            with np.errstate(invalid="ignore", divide="ignore"):
                good = np.isfinite(pred).all(1) & (pred >= 0).all(1) & ((observed == 0) | (pred > 0)).all(1)
                term = np.where(observed == 0, 0., observed*(np.log(observed)-np.log(pred)))
                poisson_dev = np.where(good, 2*np.maximum(0., (pred-observed+term).sum(1))/dof, np.nan)
            maps["quality"][rows] = finite_or_missing(poisson_dev)

    def freeze(self):
        maps = {name: value.reshape(self.shape) for name, value in self.maps.items()}
        records = {name: value.reshape(self.shape) for name, value in self.candidates.items()}
        raw = {name: value.reshape(self.shape+value.shape[1:]) for name, value in self.arrays.items()}
        maps.update(_fractions(maps, self.cfg.components))
        maps.update(candidate_mask=records["available"], last_iteration_mask=records["last_iteration"],
                    candidate_included=np.zeros(self.shape, dtype=bool))
        for arrays in (maps, records, raw):
            for array in arrays.values():
                array.flags.writeable = False
        note = "ISS VistaVision · Tail · CPU · 原厂分组预测与原始残差独立保存，诊断不筛除返回值。"
        return fit.MapResult(maps, "cpu", note, records), dict(metadata=self.meta, arrays=raw)


def trace(work, point, run, index):
    """Replay the actual grouped prediction, including the original final group."""
    result = run.result
    settings = run.settings
    bounds, raw, cfg = work._point_input(point, settings)
    official = run.accepted_maps if run.include_candidates else result.maps
    stored = {name: v[index].item() for name, v in official.items()
              if name not in ("candidate_mask", "last_iteration_mask", "candidate_included")}
    candidate = fit.candidate_point(result.candidates, index)
    meta = run.engine_data["metadata"]
    vendor = {k: v[index] for k, v in run.engine_data["arrays"].items()}
    vendor["stop_reason"] = meta["stop_reasons"][int(vendor["stop_code"])]
    vendor["reason"] = meta["reasons"][int(vendor["reason_code"])]
    vendor["metadata"] = meta
    source = "map" if index else "live"
    packed = work._pack_trace(stored, result.backend, result.note, bounds, raw, settings,
                              cfg, source, point, candidate)
    if vendor["curve_available"]:
        # Native samples and component traces are derived. The sum and
        # residual on the grouped axis use the vendor model itself.
        measured = np.asarray(packed["obs"], dtype=float)
        predicted = vendor["model"]
        residual = measured-predicted
        point_result = fit.PointResult(stored, np.asarray(packed["time"]), measured, predicted,
                                       residual, result.backend, result.note)
        packed.update(_safe(dict(model=predicted, residual=residual,
                                 **residual_diagnostics(point_result, cfg))))
    packed["iss"] = _safe(vendor)
    packed["reason"] += " · ISS " + vendor["stop_reason"] + " · " + vendor["reason"]
    return packed
