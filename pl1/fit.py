"""Batched, tail-only Poisson fits for time-resolved photon histograms.

The CPU and optional CUDA paths run the same float64 model, optimizer and
acceptance criteria. See docs/fitting.md for the amplitude/time conventions.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from math import isfinite
from numbers import Integral
from typing import Callable

import numpy as np

STATUS = {
    0: "有效",
    1: "窗口内光子数不足",
    2: "存在非有限或负计数",
    3: "窗口中未检测到显著衰减",
    4: "寿命达到拟合边界",
    5: "分量不可分辨",
    6: "达到迭代上限，未收敛",
    7: "数值求解失败",
}


class FitCancelled(RuntimeError):
    """The caller requested cancellation; no partial map is returned."""


@dataclass(frozen=True)
class FitConfig:
    dt_ns: float
    start: int = 0
    stop: int | None = None
    components: int = 1
    rebin: int = 1
    min_counts: float = 50
    backend: str = "cpu"
    tau_min_ns: float | None = None
    tau_max_ns: float | None = None
    max_iter: int = 80
    background: float | None = None


@dataclass
class MapResult:
    maps: dict[str, np.ndarray]
    backend: str
    note: str


@dataclass
class PointResult:
    values: dict[str, float | int | bool]
    time_ns: np.ndarray
    observed: np.ndarray
    fitted: np.ndarray
    residual: np.ndarray
    backend: str
    note: str


@dataclass(frozen=True)
class _Grid:
    stop: int
    n: int
    left: np.ndarray
    widths: np.ndarray
    centers: np.ndarray
    lo: float
    hi: float
    p: int


def _grid(cfg: FitConfig, n_bins: int) -> _Grid:
    stop = n_bins if cfg.stop is None else cfg.stop
    for key, value in (("start", cfg.start), ("stop", stop),
                       ("components", cfg.components), ("rebin", cfg.rebin),
                       ("max_iter", cfg.max_iter)):
        if not isinstance(value, Integral) or isinstance(value, (bool, np.bool_)):
            raise ValueError(f"{key} 必须是整数")
    if not 0 <= cfg.start < stop <= n_bins:
        raise ValueError(f"拟合窗口应符合 0 ≤ 起点 < 终点 ≤ {n_bins}（不含终点）")
    n = stop - cfg.start
    if cfg.components not in (1, 2, 3) or not 1 <= cfg.rebin <= n or cfg.max_iter < 1:
        raise ValueError("指数个数须为 1–3，时间合并宽度和最大迭代数须为正整数且合并宽度不可超过窗口")
    if cfg.backend not in ("cpu", "cuda", "auto"):
        raise ValueError("请选择 cpu、cuda 或 auto")
    if not isfinite(cfg.dt_ns) or cfg.dt_ns <= 0:
        raise ValueError("原始时间分辨率必须为正数（ns/道）")
    if not isfinite(cfg.min_counts) or cfg.min_counts < 0:
        raise ValueError("光子阈值须为非负有限数")
    if cfg.background is not None and (not isfinite(cfg.background) or cfg.background < 0):
        raise ValueError("固定背景应为每个原始时间道的非负计数")
    lo = cfg.dt_ns * cfg.rebin * .2 if cfg.tau_min_ns is None else cfg.tau_min_ns
    hi = cfg.dt_ns * n * 10 if cfg.tau_max_ns is None else cfg.tau_max_ns
    if not (0 < lo < hi and isfinite(hi) and isfinite(cfg.dt_ns * n / lo)):
        raise ValueError("寿命范围应满足 0 < 最小值 < 最大值，单位 ns")
    p = 2 * cfg.components + int(cfg.background is None)
    left = np.arange(0, n, cfg.rebin, dtype=np.int64)
    if left.size <= p:
        raise ValueError(f"时间合并后仅 {left.size} 点，当前模型至少需要 {p + 1} 点")
    widths = np.minimum(n - left, cfg.rebin).astype(np.float64)
    return _Grid(stop, n, left, widths, left + (widths - 1) * .5, lo, hi, p)


def _bin(y: np.ndarray, grid: _Grid, cfg: FitConfig) -> np.ndarray:
    """Sum counts, preserving a possibly shorter last bin."""
    window = y[..., cfg.start:grid.stop]
    if cfg.rebin == 1:
        return np.asarray(window, dtype=np.float64)
    return np.add.reduceat(window, grid.left, axis=-1, dtype=np.float64)


# Parameters are logs of [A1,...Ak,tau1,...tauk,(B)]. A is the first
# original-bin count above background at the start of the selected tail.
def _model(xp, theta, left, widths, cfg: FitConfig, derivative=False):
    k = cfg.components
    pars = xp.exp(theta)
    q = cfg.dt_ns / pars[:, k:2*k, None]
    x = q * left
    signal = pars[:, :k, None] * xp.exp(-x)
    if cfg.rebin > 1:
        # Exact geometric sum, not evaluation at the group midpoint.
        v = q * widths
        signal *= xp.expm1(-v) / xp.expm1(-q)
        if derivative:
            # s(z)=z/(exp(z)-1), in a form that stays finite for large z.
            def s(z):
                return z * xp.exp(-z) / (-xp.expm1(-z))
            x += s(q) - s(v)
    if cfg.background is None:
        bg = pars[:, -1:, None] * widths
        mu = signal.sum(1) + bg[:, 0]
    else:
        mu = signal.sum(1) + cfg.background * widths
    mu = xp.maximum(mu, 1.e-150)
    if not derivative:
        return mu
    terms = [signal, signal * x]
    if cfg.background is None:
        terms.append(bg)
    return mu, xp.concatenate(terms, axis=1)


def _seed(y, grid: _Grid, cfg: FitConfig, scales, fractions):
    """Initialize with a background-corrected time moment and signal areas."""
    total = y.sum(1)
    if cfg.background is None:
        tail = slice(-max(1, y.shape[1] // 6), None)
        rate = y[:, tail].sum(1) / grid.widths[tail].sum()
        bg = np.maximum(.2 / grid.n, .9 * rate)
    else:
        bg = np.full(len(y), cfg.background)
    net = np.maximum(total - bg * grid.n, total * .02)
    moment = np.sum(y * grid.centers, axis=1) - bg * grid.n * (grid.n - 1) * .5
    t = np.clip(.5 + moment / net, .5 * cfg.rebin, grid.n * .65)
    tau = np.clip(cfg.dt_ns * t[:, None] * scales, grid.lo, grid.hi)
    q = cfg.dt_ns / tau
    area = np.expm1(-grid.n * q) / np.expm1(-q)
    amplitudes = net[:, None] * fractions / area
    params = [amplitudes, tau]
    if cfg.background is None:
        params.append(bg[:, None])
    return np.log(np.concatenate(params, axis=1))


def _fisher(xp, y, mu, jac, refine=False):
    # Expected, not observed, Poisson information. Zero-count bins stay in
    # the likelihood, including their derivatives.
    over_mu = jac / mu[:, None, :]
    score = (over_mu @ (y - mu)[..., None])[..., 0]
    if refine:
        # Speed convergence where observed background counts are sparse:
        # positive semidefinite outer-product curvature with a Fisher floor.
        # This changes the step, never the Poisson objective or reported SEM.
        over_mu *= (.95 * xp.minimum(y / mu, 1.e6) + .05)[:, None, :]
    info = over_mu @ jac.swapaxes(1, 2)
    return score, info


def _check(cancel):
    if cancel is not None and cancel():
        raise FitCancelled("拟合已取消")


def _solve_batch(xp, y, seed, grid, cfg, cancel):
    """Damped Fisher scoring in log-space with a per-trace trust parameter."""
    k = cfg.components
    left = xp.asarray(grid.left, dtype=xp.float64)
    widths = xp.asarray(grid.widths)
    low = xp.full(grid.p, np.log(1.e-12))
    high = xp.full(grid.p, np.log(1.e30))
    low[k:2*k] = np.log(grid.lo)
    high[k:2*k] = np.log(grid.hi)
    theta = xp.clip(xp.asarray(seed), low, high)
    total = y.sum(1)
    sat = (y * xp.log(xp.maximum(y, 1.e-150))).sum(1) - total
    diag = xp.eye(grid.p)[None, :, :]
    done = xp.zeros(len(y), dtype=bool)
    damping = xp.full(len(y), .01)
    for iteration in range(cfg.max_iter):
        if iteration % 4 == 0:
            _check(cancel)
        active = xp.flatnonzero(~done)
        if not active.size:
            break
        yp, th = y[active], theta[active]
        mu, jac = _model(xp, th, left, widths, cfg, True)
        score, info = _fisher(xp, yp, mu, jac, refine=iteration >= 14)
        scale = xp.sqrt(xp.maximum(xp.diagonal(info, axis1=1, axis2=2), 1.e-16))
        h = info / (scale[:, :, None] * scale[:, None, :])
        g = score / scale
        fixed = ((th <= low + 1.e-10) & (g < 0)) | ((th >= high - 1.e-10) & (g > 0))
        g = xp.where(fixed, 0., g)
        h = xp.where(fixed[:, :, None] | fixed[:, None, :], diag, h)
        lam = damping[active]
        step = xp.linalg.solve(h + lam[:, None, None] * diag, g[..., None])[..., 0] / scale
        # Limit individual log steps, especially a background tending to 0.
        proposal = xp.clip(th + xp.clip(step, -1.5, 1.5), low, high)
        trial = _model(xp, proposal, left, widths, cfg)
        # Improvement in the negative log likelihood; constants cancel.
        improvement = ((mu - trial) + yp * (xp.log(trial) - xp.log(mu))).sum(1)
        accept = improvement >= 0
        theta[active] = xp.where(accept[:, None], proposal, th)
        damping[active] = xp.clip(xp.where(accept, lam * .33, lam * 6), 1.e-10, 1.e12)
        # Demand a small standardized score, not just a tiny damped step.
        done[active] = xp.max(xp.abs(g), axis=1) < 2.e-5
    mu, jac = _model(xp, theta, left, widths, cfg, True)
    _, info = _fisher(xp, y, mu, jac)
    dev = 2 * xp.maximum(0., sat + (mu - y * xp.log(mu)).sum(1))
    packed = xp.concatenate((theta, dev[:, None], done[:, None], info.reshape(len(y), -1)), axis=1)
    return packed if xp is np else xp.asnumpy(packed)


_SEEDS = {
    1: [([1.0], [1.0])],
    2: [([.25, 1.65], [.4, .6]), ([.55, 3.9], [.8, .2])],
    3: [([.12, .68, 2.8], [.25, .4, .35]), ([.32, 1.3, 6.], [.5, .35, .15])],
}


def _fit_batch(xp, y, grid, cfg, cancel):
    target = xp.asarray(y)
    best = None
    for scales, fractions in _SEEDS[cfg.components]:
        seed = _seed(y, grid, cfg, scales, fractions)
        candidate = _solve_batch(xp, target, seed, grid, cfg, cancel)
        if best is None:
            best = candidate
        else:
            improve = candidate[:, grid.p] < best[:, grid.p]
            tied = np.abs(candidate[:, grid.p] - best[:, grid.p]) < 1.e-7
            converged = candidate[:, grid.p + 1] > best[:, grid.p + 1]
            winner = np.where(tied, converged, improve)
            best[winner] = candidate[winner]
    return best


@lru_cache(maxsize=1)
def cuda_status() -> tuple[bool, str]:
    """Use a real fit for capability detection; a DLL or GPU name is insufficient."""
    try:
        import cupy as cp
        import cupyx
        if cp.cuda.runtime.getDeviceCount() < 1:
            return False, "未检测到可用的 CUDA 设备"
        cfg = FitConfig(.125, components=2, rebin=3)
        grid = _grid(cfg, 200)
        t = np.arange(200) * cfg.dt_ns
        sample = .8 + 60 * np.exp(-t / 1.1) + 9 * np.exp(-t / 6.)
        y = _bin(np.stack((sample, sample * 1.3)), grid, cfg)
        ref = _fit_batch(np, y, grid, cfg, None)
        with cupyx.errstate(linalg="raise"):
            gpu = _fit_batch(cp, y, grid, cfg, None)
        if not (np.all(gpu[:, grid.p + 1]) and
                np.allclose(ref[:, :grid.p], gpu[:, :grid.p], rtol=5.e-4, atol=5.e-4)):
            return False, "CUDA 双指数校验未通过"
        return True, "CUDA · CuPy CPU/GPU 数值自检通过"
    except ImportError:
        return False, "未安装可用的 CuPy / CUDA 运行库"
    except Exception as exc:
        return False, f"CUDA 自检失败（{type(exc).__name__}）"


def available_backends() -> tuple[str, ...]:
    return ("cpu", "cuda") if cuda_status()[0] else ("cpu",)


def _empty(size: int, k: int):
    fields = ["tau_amp", "tau_int", "background", "quality", "counts", "bic"]
    fields += [f"{key}_{i+1}" for i in range(k) for key in ("amp", "tau", "tau_se")]
    out = {key: np.full(size, np.nan) for key in fields}
    out["status"] = np.full(size, 7, dtype=np.int16)
    out["valid"] = np.zeros(size, dtype=bool)
    return out


def _record(out, indices, result, grid: _Grid, cfg: FitConfig):
    """Classify identifiability and compute weighted summaries on the host."""
    k, p = cfg.components, grid.p
    pars = np.exp(result[:, :p])
    dev = result[:, p]
    done = result[:, p + 1].astype(bool)
    info = result[:, p+2:].reshape(-1, p, p)
    finite = np.isfinite(result).all(1)
    info[~finite] = np.eye(p)
    scale = np.sqrt(np.maximum(np.diagonal(info, axis1=1, axis2=2), 1.e-30))
    norm = info / (scale[:, :, None] * scale[:, None, :])
    eigen, vec = np.linalg.eigh(norm)
    invdiag = np.sum(vec**2 / np.maximum(eigen[:, None, :], 1.e-14), axis=-1)
    se_log = np.sqrt(invdiag) / scale
    a, tau = pars[:, :k], pars[:, k:2*k]
    bg = pars[:, -1] if cfg.background is None else np.full(len(result), cfg.background)
    err = tau * se_log[:, k:2*k]
    order = np.argsort(tau, axis=1)
    a, tau, err = [np.take_along_axis(z, order, axis=1) for z in (a, tau, err)]
    q = cfg.dt_ns / tau
    area = a * np.expm1(-grid.n * q) / np.expm1(-q)
    collapse = np.any(area < .0001 * area.sum(1)[:, None], axis=1)
    collapse |= (np.diff(tau, axis=1) < .03 * tau[:, :-1]).any(1)
    collapse |= eigen[:, 0] < 1.e-11
    bound = np.any((tau <= grid.lo * 1.00001) | (tau >= grid.hi * .99999), axis=1)
    status = np.select(
        [~finite, bound, collapse, ~done], [7, 4, 5, 6], default=0
    )
    out["status"][indices] = status
    keep = status == 0
    ix = indices[keep]
    out["valid"][ix] = True
    a, tau, err = a[keep], tau[keep], err[keep]
    out["background"][ix] = bg[keep]
    out["quality"][ix] = dev[keep] / (len(grid.left) - p)
    out["bic"][ix] = dev[keep] + p * np.log(len(grid.left))
    if k == 1:
        out["tau_amp"][ix] = out["tau_int"][ix] = tau[:, 0]
    else:
        out["tau_amp"][ix] = (a * tau).sum(1) / a.sum(1)
        out["tau_int"][ix] = (a * tau**2).sum(1) / (a * tau).sum(1)
    for i in range(k):
        out[f"amp_{i+1}"][ix] = a[:, i]
        out[f"tau_{i+1}"][ix] = tau[:, i]
        out[f"tau_se_{i+1}"][ix] = err[:, i]


def _run(data, cfg, grid, xp, progress, cancel):
    shape = data.shape[:-1]
    size = int(np.prod(shape))
    out = _empty(size, cfg.components)
    budget = 1_048_576 if xp is not np else 131_072
    contiguous = data.reshape(size, -1) if data.flags.c_contiguous or not shape else None
    width = data.shape[-1] if contiguous is None else grid.n
    chunk = max(1, min(2048 if xp is not np else 256,
                       budget // max(width, len(grid.left)*cfg.components)))
    for start in range(0, size, chunk):
        _check(cancel)
        sl = slice(start, min(start + chunk, size))
        rows = np.arange(sl.start, sl.stop)
        source = contiguous[sl] if contiguous is not None else data[np.unravel_index(rows, shape)]
        source = source.reshape(len(rows), -1)
        raw = source[:, cfg.start:grid.stop]
        valid = np.isfinite(raw).all(1) & (raw >= 0).all(1)
        y = _bin(source, grid, cfg)
        total = y.sum(1)
        good = valid & np.isfinite(total)
        out["counts"][sl] = np.where(good, total, np.nan)
        low = (total < cfg.min_counts) | (total <= 0)
        # Under a flat histogram with N arrivals, the conditional standard
        # error of the mean bin is sqrt(Var_uniform/N). Require a 2σ shift.
        center = (grid.n - 1) * .5
        shift = np.sum(y * (center - grid.centers), axis=1)
        var = np.dot(grid.widths, (center - grid.centers)**2) / grid.n
        decay = shift > 2 * np.sqrt(var * np.maximum(total, 0))
        if cfg.background is not None:
            decay &= total > cfg.background * grid.n
        out["status"][sl] = np.select([~good, low, ~decay], [2, 1, 3], default=7)
        fit = good & ~low & decay
        if np.any(fit):
            result = _fit_batch(xp, np.ascontiguousarray(y[fit]), grid, cfg, cancel)
            _record(out, rows[fit], result, grid, cfg)
        if progress:
            progress(sl.stop, size)
    _check(cancel)
    return {key: arr.reshape(shape) for key, arr in out.items()}


def fit_map(
    data, cfg: FitConfig, progress: Callable[[int, int], None] | None = None,
    cancel: Callable[[], bool] | None = None,
) -> MapResult:
    """Fit each row of [..., time] independently. Failure never becomes zero lifetime."""
    data = np.asarray(data)
    if not data.ndim or not data.size or data.dtype.kind not in "uif":
        raise ValueError("需要非空的数值计数矩阵，最后一维为时间道")
    grid = _grid(cfg, data.shape[-1])
    _check(cancel)
    note = ""
    if cfg.backend != "cpu":
        available, reason = cuda_status()
        if available:
            try:
                import cupy as cp
                import cupyx
                with cupyx.errstate(linalg="raise"):
                    maps = _run(data, cfg, grid, cp, progress, cancel)
                return MapResult(maps, "cuda", reason)
            except FitCancelled:
                raise
            except Exception as exc:
                if cfg.backend == "cuda":
                    raise RuntimeError(f"CUDA 拟合中断（{type(exc).__name__}）") from exc
                reason = f"CUDA 计算失败（{type(exc).__name__}），整幅重新计算"
        if cfg.backend == "cuda":
            raise RuntimeError(reason)
        note = reason + "；已使用 CPU"
    return MapResult(_run(data, cfg, grid, np, progress, cancel), "cpu", note)


def fit_trace(y, cfg: FitConfig) -> PointResult:
    """Fit one trace, then evaluate the same snapshot model used on a map."""
    y = np.asarray(y)
    if y.ndim != 1:
        raise ValueError("单点拟合需要一维时间直方图")
    res = fit_map(y, cfg)
    values = {key: value.item() for key, value in res.maps.items()}
    return replay_trace(y, cfg, values, res.backend, res.note)


def replay_trace(y, cfg: FitConfig, values: dict, backend: str, note: str = "") -> PointResult:
    """Evaluate stored fit parameters against their original ADC curve.

    No new model search, fitting or source selection occurs here. The caller
    supplies the exact same gate, aggregation and snapshot as the map.
    """
    y = np.asarray(y)
    if y.ndim != 1:
        raise ValueError("曲线重建需要一维时间直方图")
    grid = _grid(cfg, len(y))
    time_ns = cfg.dt_ns * (grid.centers + cfg.start)
    observed = _bin(y, grid, cfg)
    fitted = np.full(observed.shape, np.nan)
    if values["valid"]:
        pars = [values[f"{key}_{i+1}"] for key in ("amp", "tau") for i in range(cfg.components)]
        if cfg.background is None:
            pars.append(values["background"])
        fitted = _model(np, np.log([pars]), grid.left, grid.widths, cfg)[0]
    return PointResult(values, time_ns, observed, fitted, observed - fitted, backend, note)


def trace_components(n_bins: int, cfg: FitConfig, values: dict):
    """Native and rebinned model predictions, NaN where not estimated."""
    grid = _grid(cfg, n_bins)
    k = cfg.components
    native = np.full((k, n_bins), np.nan)
    grouped = np.full((k, len(grid.left)), np.nan)
    model = np.full(n_bins, np.nan)
    if values["valid"]:
        a = np.asarray([values[f"amp_{i+1}"] for i in range(k)])
        tau = np.asarray([values[f"tau_{i+1}"] for i in range(k)])
        rel_time = cfg.dt_ns * np.arange(grid.n)
        tail = a[:, None] * np.exp(-rel_time / tau[:, None])
        native[:, cfg.start:grid.stop] = tail
        model[cfg.start:grid.stop] = tail.sum(axis=0) + values["background"]
        grouped = np.add.reduceat(tail, grid.left, axis=1)
    return native, grouped, model
