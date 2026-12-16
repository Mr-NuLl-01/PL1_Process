"""Explicit time-domain models on native bins. No fitted data interpolation.

The Poisson normal equations have one small block per curve plus the shared
kinetic parameters. Eliminate local amplitude/background blocks first so the
cost of a shared fit is linear in the number of pixels.
"""
from __future__ import annotations

import hashlib
import json
import math

import numpy as np

from .analysis import _int, _real, _safe


def _digest(document):
    return hashlib.sha256(json.dumps(document, ensure_ascii=False, allow_nan=False,
                                    sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def calibration(counts, dt_ns, source_id, channel, *, dark=0., synthetic=False):
    """Seal an explicitly supplied calibration, not a column inferred from a decay file."""
    a = np.asarray(counts, float)
    if a.ndim != 1 or len(a) < 4 or not np.isfinite(a).all() or (a < 0).any():
        raise ValueError("IRF 需要一维有限非负实测计数")
    if not isinstance(source_id, str) or not 0 < len(source_id.strip()) <= 128:
        raise ValueError("请填写校准记录编号")
    item = dict(format="PL1.IRF/1", kind="synthetic" if synthetic else "measured",
                source_id=source_id.strip(), dt_ns=_real(dt_ns, "IRF dt", low=1e-12),
                channel=_int(channel, 0, 65535, "IRF 通道"), dark=_real(dark, "IRF 暗计数"),
                counts=a.tolist())
    if a.max() <= dark or np.ptp(a) == 0:
        raise ValueError("IRF 不含可用脉冲")
    return {**item, "sha256": _digest(item)}


def read_irf(record, n, dt, channel, synthetic):
    if not isinstance(record, dict) or record.get("kind") not in ("measured", "synthetic"):
        raise ValueError("再卷积需要独立的 PL1.IRF/1 校准文件")
    if record["kind"] == "synthetic" and not synthetic:
        raise ValueError("合成 IRF 仅可用于合成示例")
    clean = calibration(record.get("counts"), record.get("dt_ns"), record.get("source_id"),
                        record.get("channel"), dark=record.get("dark"), synthetic=record["kind"] == "synthetic")
    if record != clean:
        raise ValueError("IRF 校验和或字段不符")
    if len(clean["counts"]) != n or not math.isclose(clean["dt_ns"], dt, rel_tol=1e-7) or clean["channel"] != channel:
        raise ValueError("IRF 长度、通道或时间道宽与数据不符")
    h = np.maximum(0., np.asarray(clean["counts"])-clean["dark"])
    return h/h.sum()


def basis(n, dt, shape, model, *, irf=None, shift=0., periodic=False):
    """Rows are per-native-bin predictions at unit amplitude, starting at t=0.

    For periodic excitation, the ADC record covers exactly one period.
    Sum the geometric series of prior pulses before circular convolution.
    Fractional delays blend adjacent *IRF* samples, never photon observations.
    """
    t = np.arange(n)*dt
    if model == "stretched":
        return np.exp(-(t/shape[0])**shape[1])[None]
    tau = np.array(shape)[:, None]
    curves = np.exp(-t/tau)
    if model == "rise":
        return curves[1:]-curves[:1]
    if irf is None:
        return curves
    if periodic:
        curves /= -np.expm1(-n*dt/tau)
    i = np.arange(n)-shift
    h = np.interp(i, np.arange(n), irf, left=0., right=0., period=n if periodic else None)
    if not periodic:
        # Include partial end bins when the impulse moves off the record.
        h += np.where((i < 0) & (i > -1), irf[0]*(1+i), 0.)
        h += np.where((i > n-1) & (i < n), irf[-1]*(n-i), 0.)
    size = n if periodic else 2*n
    return np.maximum(np.fft.irfft(np.fft.rfft(h, size)*np.fft.rfft(curves, size),
                                   size)[:, :n], 0.)


def _deviance(y, mu):
    positive = y > 0
    return max(0., float(2*((mu-y).sum() + (y[positive]*np.log(y[positive]/mu[positive])).sum())))


def _project(y, mu, common, local, damping, rates=None):
    """Poisson Fisher step and profiled information for shared log parameters."""
    w = 1/np.maximum(mu, 1.e-12)
    residual = (y-mu)*w
    H = (common.transpose(0, 2, 1)*w[:, None]) @ common
    C = (local*w[:, None]) @ local.T
    cross = (common.transpose(0, 2, 1)*w[:, None]) @ local.T
    g = (common * residual[..., None]).sum((0, 1))
    local_g = residual @ local.T
    def damp(a):
        diag = np.maximum(np.diagonal(a, axis1=-2, axis2=-1), 1.e-15)
        return a + np.eye(a.shape[-1])*diag[..., None, :]*damping
    if rates is not None:
        # At a zero local rate with an outward score, hold that coefficient
        # on its face for this step. Reconsider all scores on every iteration.
        # Clipping an unconstrained solution alone biases the shared step.
        fixed = (rates == 0) & (local_g <= 0)
        keep = ~fixed
        C = (C*keep[:, :, None]*keep[:, None, :]
             + np.eye(C.shape[-1])*fixed[:, None, :])
        cross = cross*keep[:, None, :]
        local_g = local_g*keep
    inv = np.linalg.inv(damp(C))
    eliminate = cross @ inv
    profile = H.sum(0)-(eliminate @ cross.transpose(0, 2, 1)).sum(0)
    step = np.linalg.solve(damp(profile), g-(eliminate @ local_g[..., None]).sum(0)[:, 0])
    local_step = (inv @ (local_g-(cross.transpose(0, 2, 1) @ step))[..., None])[..., 0]
    return step, local_step, profile, inv, eliminate


def joint_fit(traces, dt, start, stop, *, model="exp", components=1, rebin=1,
              irf=None, shift=0., period_ns=None, background=None, max_iter=100,
              tau_min_ns=None, tau_max_ns=None):
    """CPU Poisson fit. Inputs must have common timing and disjoint photon support."""
    data = np.asarray(traces, float)
    if data.ndim != 2 or not len(data) or not np.isfinite(data).all() or np.any(data < 0):
        raise ValueError("需要非负、有限的逐条光子直方图")
    n = data.shape[1]
    _int(start, 0, n-1, "T1")
    _int(stop, start+1, n, "T2")
    _int(rebin, 1, n, "分组")
    _int(components, 1, 3, "阶数")
    _int(max_iter, 2, 800, "迭代上限")
    dt = _real(dt, "道宽", low=1e-12)
    if model not in ("exp", "rise", "stretched", "reconvolution"):
        raise ValueError("未知动力学模型")
    if model in ("rise", "stretched") and components != 1:
        raise ValueError("拉伸或上升模型仅支持一个动力学过程")
    if model == "reconvolution":
        if irf is None or len(irf) != n or np.min(irf) < 0 or not np.isclose(np.sum(irf), 1):
            raise ValueError("缺少有效归一化 IRF")
        if abs(_real(shift, "IRF 偏移", low=-1)) > 1:
            raise ValueError("IRF 亚道偏移限 ±1 道")
        if period_ns is not None and not math.isclose(_real(period_ns, "周期"), n*dt, rel_tol=1e-7):
            raise ValueError("周期模型要求一个完整记录恰为一个已确认的激发周期")
    elif irf is not None or shift != 0 or period_ns is not None:
        raise ValueError("仅再卷积使用 IRF、偏移或周期")
    k = components
    free = background is None
    b = 0. if free else _real(background, "背景")
    left = np.arange(0, stop-start, rebin)
    width = np.diff(np.r_[left, stop-start])
    y = np.add.reduceat(data[:, start:stop], left, axis=1)
    shape_count = 2 if model in ("rise", "stretched") else k
    dof = y.size-len(y)*(k+free)-shape_count
    if dof < 1 or len(left) <= k+free or (y.sum(1) == 0).any():
        raise ValueError("共同窗口太短或存在无光子曲线")
    span = (stop-start)*dt
    lower = .2*dt*rebin if tau_min_ns is None else _real(tau_min_ns, "寿命下界", low=1.e-12)
    upper = n*dt*10 if tau_max_ns is None else _real(tau_max_ns, "寿命上界", low=1.e-12)
    if lower >= upper or not math.isfinite(upper):
        raise ValueError("寿命约束不相容")
    lo, hi = np.full(shape_count, lower), np.full(shape_count, upper)
    if model == "stretched":
        lo[-1], hi[-1] = .1, 1.
    lo, hi = np.log(lo), np.log(hi)

    def design(q):
        if irf is None:
            native = basis(stop-start, dt, np.exp(q), model)
        else:
            native = basis(n, dt, np.exp(q), model, irf=irf, shift=shift,
                           periodic=period_ns is not None)[:, start:stop]
        parts = np.add.reduceat(native, left, axis=1)
        return np.vstack((parts, width)) if free else parts

    def jac(q, rates):
        eps = 1.e-5
        return np.stack([rates @ ((design(q+d)-design(q-d))/(2*eps))
                         for d in np.eye(len(q))*eps], axis=-1)

    def solve(initial):
        q = np.clip(np.log(initial), lo+.000001, hi-.000001)
        mat = design(q)
        rates = np.maximum(np.linalg.lstsq(mat.T, (y-b*width).T, rcond=None)[0].T, 1.e-5)
        mu = np.maximum(rates @ mat + b*width, 1.e-12)
        value, damping = _deviance(y, mu), .01
        done = False
        for iteration in range(max_iter):
            dq, dr, *_ = _project(y, mu, jac(q, rates), mat, damping, rates)
            proposal = np.clip(q+np.clip(dq, -1., 1.), lo, hi)
            next_rates = np.maximum(0., rates+dr)
            next_mat = design(proposal)
            estimate = np.maximum(next_rates @ next_mat+b*width, 1.e-12)
            loss = _deviance(y, estimate)
            if loss <= value+1.e-10:
                done = (abs(value-loss) <= 1.e-8*(1+value)
                        and np.max(abs(q-proposal)) < 1.e-5 and damping < 1.)
                value, q, mat, rates, mu = loss, proposal, next_mat, next_rates, estimate
                damping = max(1.e-9, damping/3)
                if done:
                    break
            else:
                damping *= 5
                if damping > 1.e10:
                    break
        return value, done, q, rates, mu, mat, iteration+1

    candidates = []
    for scale in (.06, .25, .65):
        init = [span*scale] if shape_count == 1 else span*scale*np.geomspace(.18, 1.8, shape_count)
        if model == "stretched":
            init = [span*scale, .8]
        try:
            candidates.append(solve(init))
        except np.linalg.LinAlgError:
            continue
    if not candidates:
        raise ValueError("所有初值均遇到奇异信息矩阵")
    value, done, q, rates, mu, mat, iterations = min(candidates, key=lambda x: x[0])
    shape = np.exp(q)
    flags = []
    if not done:
        flags.append("not_converged")
    if np.any((q-lo < 1.e-5) | (hi-q < 1.e-5)):
        flags.append("shape_boundary")
    if model == "rise" and shape[0] >= shape[1]:
        flags.append("invalid_rise")
    if model != "stretched" and np.any(np.diff(np.sort(shape)) < np.sort(shape)[:-1]*.03):
        flags.append("overlap")
    if np.any(rates[:, :k].sum(1) <= 0) or np.any(rates[:, :k].sum(0) <= 0):
        flags.append("missing_signal")
    se = np.full(len(shape), np.nan)
    local_se = np.full_like(rates, np.nan)
    try:
        _, _, profile, inv, elim = _project(y, mu, jac(q, rates), mat, 0.)
        if np.linalg.cond(profile) > 1.e10 or np.linalg.eigvalsh(profile).min() <= 0:
            raise np.linalg.LinAlgError
        covariance = np.linalg.inv(profile)
        se = np.sqrt(covariance.diagonal())*shape
        local_se = np.sqrt(np.diagonal(inv+elim.transpose(0, 2, 1) @ covariance @ elim, axis1=1, axis2=2))
    except np.linalg.LinAlgError:
        flags.append("singular")
    order = np.argsort(shape) if k > 1 else np.arange(k)
    if k > 1:
        shape, se = shape[order], se[order]
    names = {"stretched": ["scale_ns", "beta"], "rise": ["rise_ns", "decay_ns"]}.get(
        model, [f"tau_{i+1}_ns" for i in range(k)])
    at_zero = (rates == 0)
    local_se[at_zero] = np.nan
    return _safe(dict(model=model, local_boundary=bool(at_zero.any()), backend="cpu", loss="poisson", converged=done,
                      valid=not flags, flags=flags, start=start, stop=stop, dt_ns=dt, rebin=rebin,
                      time_ns=(left+start+(width-1)/2)*dt, widths=width, iterations=iterations,
                      shift_bins=shift, period_ns=period_ns, deviance=value, dof=dof,
                      candidates=[dict(deviance=v, converged=d, shape=np.exp(a)) for v, d, a, *_ in candidates],
                      parameters=dict(zip(names, shape)), local_se=dict(zip(names, se)),
                      weak=bool(np.any(se >= shape*.5) or not np.isfinite(se).all() or at_zero.any()),
                      curves=[dict(amplitude=r[order], amplitude_se=e[order],
                                   background=r[-1] if free else b, background_se=e[-1] if free else None,
                                   observed=obs, predicted=m, residual=obs-m)
                              for r, e, obs, m in zip(rates, local_se, y, mu)]))

