"""Store ISS public returns unchanged and separately derive comparable views."""
from __future__ import annotations

from dataclasses import replace

import numpy as np

from . import fit
from .analysis import _fractions, _safe, residual_diagnostics


_STOPS = frozenset(("ConvergedOnEpsF", "ConvergedOnEpsX"))
_REASONS = (
    "窗口计数不足，未调用原厂拟合器",
    "已按窗内首个最高组换算并核对原厂预测",
    "已核对原厂预测，原厂停止原因未确认为收敛",
    "原厂参数、统计量或预测缺失、非有限或不在数值域内",
    "原厂寿命非正或振幅为负，不换算",
    "原厂分量振幅为零，仅保留原阶次原始输出",
    "换算后无法逐组重建原厂预测，不提供可比估计",
    "换算结果超出有限正参数范围，不提供可比估计",
    "原厂固定背景与请求不一致，不提供可比估计",
    "从 T1 换算至窗内最高组的初值超出浮点范围，未调用原厂拟合器",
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
        self.candidates = fit.empty_candidates(size, cfg)
        self.meta = dict(
            engine="iss", assembly_version="", assembly_sha256=digest,
            adc_step_ns=cfg.dt_ns, step_ns=cfg.dt_ns*cfg.rebin, rebin=cfg.rebin,
            res=groups, first_group=cfg.start//cfg.rebin, stop_group=cfg.stop//cfg.rebin,
            tau_bounds_ns=[float(grid.lo), float(grid.hi)], stop_reasons=["NotSubmitted"],
            reasons=list(_REASONS), background_mode=cfg.background_mode,
            model_reference="First maximum group inside the gate. A and Offset in counts/group.",
            model_check="All groups: abs(delta) <= 1e-8 * max(1, abs(ISS model)).",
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
        reason = out["reason_code"]
        reason[rows] = 3
        valid = (np.isfinite(values[:, :2+3*k+m]).all(axis=1)
                 & np.isfinite(wls) & (values[:, 1] >= 0.) & (pred >= 0.).all(axis=1))
        if self.cfg.background is not None:
            wrong = valid & (values[:, 1] != request[:, 0])
            reason[rows[wrong]] = 8
            valid &= ~wrong
        invalid = valid & ((tau <= 0).any(axis=1) | (amp < 0).any(axis=1))
        reason[rows[invalid]] = 4
        valid &= ~invalid
        zero = valid & (amp == 0).any(axis=1)
        reason[rows[zero]] = 5
        self.maps["status"][rows[zero]] = 5
        valid &= ~zero
        if not valid.any():
            return
        converged = np.array([reason in _STOPS for reason in codes])
        area = self.maps["support_pixels"][rows]
        for count in np.unique(area[valid]):
            idx = valid & (area == count)
            cfg = self.cfg
            if cfg.background is not None:
                cfg = replace(cfg, background=cfg.background * int(count))
            self._convert(rows[idx], cfg, observed[idx], pred[idx], wls[idx], converged[idx])

    def _convert(self, rows, cfg, observed, pred, wls, done):
        """Compare an exact native-bin geometric sum against the returned model.

        The DLL optimized the parameters. PL1 only evaluates their Jacobian,
        local WLS curvature, diagnostics and existing rejection criteria.
        """
        out, grid = self.arrays, self.grid
        tau = out["tau"][rows]
        shift = (out["peak_group"][rows]-self.meta["first_group"])*self.meta["step_ns"]
        bg = out["background"][rows]/cfg.rebin
        out["reason_code"][rows] = 7
        with np.errstate(over="ignore", under="ignore", invalid="ignore", divide="ignore"):
            q = cfg.dt_ns/tau
            group_factor = np.expm1(-cfg.rebin*q)/np.expm1(-q)
            log_amp = np.log(out["amp"][rows]) + shift[:, None]/tau - np.log(group_factor)
            amp = np.exp(log_amp)
        safe = (np.isfinite(amp) & (amp > 0) & np.isfinite(q) & (q > 0)).all(axis=1)
        if not safe.any():
            return
        rows, observed, pred = rows[safe], observed[safe], pred[safe]
        wls, done, bg = wls[safe], done[safe], bg[safe]
        pars = np.column_stack((amp[safe], tau[safe]))
        if cfg.background is None:
            pars = np.column_stack((pars, np.maximum(bg, 1.e-12)))
        theta = np.log(pars)
        with np.errstate(over="ignore", invalid="ignore", under="ignore"):
            model, jac = fit._model(np, theta, grid.left, grid.widths, cfg, derivative=True)
            # The native log-intercept derivative has a numerical tangent at
            # B=0. Compare with the actual raw offset, not that tangent.
            if cfg.background is None:
                model += (bg-pars[:, -1])[:, None]*grid.widths
            match = (np.abs(model-pred) <= 1.e-8*np.maximum(1., np.abs(pred))).all(axis=1)
            match &= np.isfinite(jac).all(axis=(1, 2))
        out["reason_code"][rows] = 6
        if not match.any():
            return
        rows, observed, pred = rows[match], observed[match], pred[match]
        done, wls = done[match], wls[match]
        _, info = fit._measured_normal(np, observed, pred, jac[match])
        norm = np.maximum(pred, 1.e-150)
        d = pred-observed+observed*(np.log(np.maximum(observed, 1.e-150))-np.log(norm))
        dev = 2*np.maximum(0., d.sum(axis=1))
        result = np.column_stack((theta[match], wls, done, info.reshape(len(rows), -1), dev))
        out["reason_code"][rows] = np.where(done, 1, 2)
        out["comparable"][rows] = True
        self.maps["near_count"][rows] = done.astype(np.int16)
        self.maps["start_spread"][rows] = 0.
        fit._record(self.maps, rows, result, grid, cfg, candidates=self.candidates)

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
        note = "ISS VistaVision · Tail · CPU · 原厂分组预测与原始残差独立保存，可比值使用 PL1 数值筛查。"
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
    if vendor["comparable"] and (stored["valid"] or (candidate and candidate["available"])):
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
