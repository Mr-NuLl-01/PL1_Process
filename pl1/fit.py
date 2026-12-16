"""Batched, tail-only Poisson and measured-count WLS fits for time-resolved photon histograms.

The CPU and optional CUDA paths run the same float64 model, optimizer and
acceptance criteria. See docs/fitting.md for the amplitude/time conventions.
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from functools import lru_cache
from math import isfinite
from numbers import Integral, Real
from typing import Callable

import numpy as np

from . import candidates as rejected, fixed as constraints, projection, stability
from .candidates import candidate_point, empty_candidates

STATUS = {
    0: "已返回拟合数值",
    1: "窗口内光子数不足",
    2: "存在非有限或负计数",
    3: "窗口中未检测到显著衰减",
    4: "寿命或振幅达到拟合边界",
    5: "分量不可分辨",
    6: "迭代未收敛或目标函数非有限",
    7: "数值求解失败",
    8: "暗窗明显不平坦，可能仍有信号",
    9: "未定位可靠峰或峰后区间太短",
    10: "自动拟合区与参考暗窗重叠",
    11: "该阶时间组不足，请提高 Res 或扩大窗口",
}

# Advisory only. None of these flags changes status, validity, BIC or the fit.
WARNING_FLAGS = {
    1: "寿命局部相对标准误 ≥ 50% 或信息矩阵非有限",
    2: "慢寿命与背景的局部相关系数绝对值 ≥ 0.95",
    4: "近优初值解与所选解的寿命比相差至少 1.25 倍",
    8: "前两名 BIC 相差不到 2",
    16: "最慢寿命超过拟合窗口长度",
    32: "只有一个阶数返回了可比较的 BIC",
}


def categories(key):
    """Labels shared by data, image and figure exports."""
    if key in ("status", "requested_status", "status_1", "status_2"):
        return STATUS
    if key == "used_components":
        return {0: "invalid", 1: "mono", 2: "double", 3: "triple"}
    if key == "valid":
        return {0: "invalid", 1: "valid"}
    if key == "candidate_mask":
        return {0: "无可回放候选", 1: "可回放异常候选"}
    if key == "candidate_included":
        return {0: "未纳入", 1: "已纳入异常候选"}
    if key == "last_iteration_mask":
        return {0: "非未收敛末次迭代", 1: "未收敛·末次迭代"}
    if key == "converged":
        return {0: "未收敛或未求解", 1: "数值收敛"}
    if key == "evaluation_only":
        return {0: "拟合或未求解", 1: "全固定模型评估"}
    if key == "reliability":
        return {0: "无数值返回", 1: "有诊断警告", 2: "未触发诊断警告"}
    return None


class FitCancelled(RuntimeError):
    """The caller requested cancellation; no partial map is returned."""


@dataclass(frozen=True)
class FitConfig:
    dt_ns: float
    start: int = 0
    stop: int | None = None
    components: int = 1
    rebin: int = 1
    min_counts: float = 0
    backend: str = "cpu"
    tau_min_ns: float | None = None
    tau_max_ns: float | None = None
    max_iter: int = 80
    background: float | None = None
    background_start: int | None = None
    background_stop: int | None = None
    # Strict by default for existing scripts. With 'bic', components is a
    # ceiling: lower orders compete only on the identical Poisson counts.
    model_choice: str = "strict"
    # Measurement-weighted LM is a comparison model for high-count traces;
    # the Poisson likelihood remains the default and the only BIC path.
    loss: str = "poisson"
    # Optional, derived export-axis comparison. Keep native statistics intact.
    export_axis: bool = False
    # Parameter rows keep their identity for explicit starts and constraints.
    # Amplitudes are counts per native bin on the supplied spatial support.
    tau_init: tuple[float | None, ...] = ()
    amp_init: tuple[float | None, ...] = ()
    tau_fix: tuple[bool, ...] = ()
    amp_fix: tuple[bool, ...] = ()
    amp_min: float | None = None
    amp_max: float | None = None
    bounds_policy: str = "wide"

    @property
    def minimum_tau(self):
        return self.tau_min_ns if self.tau_min_ns is not None else (
            self.dt_ns * self.rebin * (.1 if self.bounds_policy == "wide" else .2))

    def maximum_tau(self, width):
        return self.tau_max_ns if self.tau_max_ns is not None else (
            self.dt_ns * width * (20 if self.bounds_policy == "wide" else 10))

    @property
    def manual_parameters(self) -> bool:
        return (self.amp_min is not None or self.amp_max is not None
                or any(v is not None for v in self.tau_init)
                or any(v is not None for v in self.amp_init)
                or any(self.tau_fix) or any(self.amp_fix))

    @property
    def free_parameters(self) -> int:
        return 2*self.components + int(self.background is None) - sum(self.tau_fix) - sum(self.amp_fix)

    @property
    def background_mode(self) -> str:
        if self.background is not None:
            return "fixed"
        return "reference" if self.background_start is not None else "joint"

    @property
    def background_width(self) -> int:
        return 0 if self.background_start is None else self.background_stop - self.background_start

    @property
    def minimum_groups(self) -> int:
        """At least one residual degree of freedom on the decay alone.

        In a model comparison, higher orders may be unavailable in this
        window. Mark those candidates explicitly instead of hiding an
        estimable lower-order solution, or widening the window.
        """
        return 3 + int(self.background is None) if self.model_choice == "bic" else self.free_parameters + 1


def validate_parameters(cfg: FitConfig):
    """Validate starts, fixed rows and limits independently of data selection."""
    if cfg.bounds_policy not in ("legacy", "wide"):
        raise ValueError("寿命范围策略无效")
    if (not isinstance(cfg.min_counts, Real) or isinstance(cfg.min_counts, bool)
            or not isfinite(cfg.min_counts) or cfg.min_counts < 0):
        raise ValueError("光子阈值须为非负有限数")
    constraints.validate(cfg)


def validate_loss(loss, choice):
    if loss not in ("poisson", "measured_wls"):
        raise ValueError("目标函数须为 poisson 或 measured_wls")
    if loss == "measured_wls" and choice != "strict":
        raise ValueError("实测加权 LM 仅用于固定阶数的独立对照。需要 BIC 选阶请切换到 Poisson。")


def validate_background(cfg: FitConfig, n_bins: int, active=None, *, check_overlap=True):
    """A reference is an extra set of measured bins, not a second use of the tail."""
    if cfg.background is not None and (isinstance(cfg.background, (bool, np.bool_))
                                      or not isfinite(cfg.background) or cfg.background < 0):
        raise ValueError("固定背景应为每个原始时间道的非负计数")
    a, b = cfg.background_start, cfg.background_stop
    if a is None and b is None:
        return
    if cfg.background is not None:
        raise ValueError("固定背景与参考暗窗不可同时指定")
    if any(not isinstance(i, Integral) or isinstance(i, (bool, np.bool_)) for i in (a, b)):
        raise ValueError("参考暗窗需要两个原始时间道整数端点")
    lo, hi = (0, n_bins) if active is None else active
    if not (0 <= a < b <= n_bins and lo <= a < b <= hi and b - a >= 8):
        raise ValueError(f"参考暗窗须在有效采集区 [{lo}, {hi}) 内，至少 8 个原始道，不能使用填充道")
    if check_overlap and a < (n_bins if cfg.stop is None else cfg.stop) and b > cfg.start:
        raise ValueError("参考暗窗不可与拟合窗口重叠；请先将拟合终点移至暗窗起点之前，或选择峰前无信号区")


def reference_drift(counts: np.ndarray) -> np.ndarray:
    """Flag gross nonstationarity at three fixed splits of a dark reference.

    Conditional on N photons from a constant Poisson process, the count up
    to fraction f of the window is Binomial(N, f). Hoeffding + a union
    bound gives a conservative <= 1e-5 false alarm probability per trace.
    These are rejection diagnostics, not a test that certifies darkness.
    """
    n = counts.shape[-1]
    total = counts.sum(axis=-1, dtype=np.float64)
    flag = np.zeros_like(total, dtype=bool)
    for j in (n // 4, n // 2, 3 * n // 4):
        delta = counts[..., :j].sum(axis=-1, dtype=np.float64) - total * (j / n)
        flag |= 2 * delta**2 > np.maximum(0., total) * np.log(6.e5)
    return flag


@dataclass
class MapResult:
    maps: dict[str, np.ndarray]
    backend: str
    note: str
    candidates: dict[str, np.ndarray] | None = None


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
    n_bins: int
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
    validate_parameters(cfg)
    # A fully specified model is evaluated even on a single partial group.
    # No free parameter is estimated from that observation.
    single_fixed = cfg.free_parameters == 0 and n <= cfg.rebin
    if cfg.rebin < 1 or (cfg.rebin > n and not single_fixed) or cfg.max_iter < 1:
        raise ValueError("指数个数须为 1–3，时间合并宽度和最大迭代数须为正整数且合并宽度不可超过窗口")
    if cfg.backend not in ("cpu", "cuda", "auto"):
        raise ValueError("请选择 cpu、cuda 或 auto")
    if cfg.model_choice not in ("strict", "bic"):
        raise ValueError("指数阶数策略须为 strict 或 bic")
    validate_loss(cfg.loss, cfg.model_choice)
    if not isinstance(cfg.export_axis, bool):
        raise ValueError("export_axis 必须是布尔值")
    if cfg.export_axis:
        if cfg.model_choice != "strict":
            raise ValueError("导出轴对照请用固定阶数。")
        projection.validate_axis(cfg.start, stop, cfg.rebin, n_bins)
    if (not isinstance(cfg.dt_ns, Real) or isinstance(cfg.dt_ns, bool)
            or not isfinite(cfg.dt_ns) or cfg.dt_ns <= 0):
        raise ValueError("原始时间分辨率必须为正数（ns/道）")
    validate_background(cfg, n_bins)
    lo, hi = cfg.minimum_tau, cfg.maximum_tau(n)
    # A derived search range is not a restriction on a fully fixed model.
    empty_range = single_fixed and cfg.tau_max_ns is None
    if (any(not isinstance(t, Real) or isinstance(t, bool) for t in (lo, hi))
            or not (lo > 0 and hi > 0 and isfinite(hi) and isfinite(cfg.dt_ns * n / lo))
            or cfg.dt_ns / hi == 0 or (not empty_range and np.log(float(lo)) >= np.log(float(hi)))):
        raise ValueError("寿命范围应满足 0 < 最小值 < 最大值，单位 ns")
    p = 2 * cfg.components + int(cfg.background is None)
    left = np.arange(0, n, cfg.rebin, dtype=np.int64)
    if left.size < cfg.minimum_groups:
        raise ValueError(f"时间合并后仅 {left.size} 点，当前模型至少需要 {cfg.minimum_groups} 点")
    widths = np.minimum(n - left, cfg.rebin).astype(np.float64)
    return _Grid(n_bins, stop, n, left, widths, left + (widths - 1) * .5, lo, hi, p)


def _bin(y: np.ndarray, grid: _Grid, cfg: FitConfig) -> np.ndarray:
    """Sum counts, preserving a possibly shorter last bin."""
    window = y[..., cfg.start:grid.stop]
    if cfg.rebin == 1:
        return np.asarray(window, dtype=np.float64)
    return np.add.reduceat(window, grid.left, axis=-1, dtype=np.float64)


# Parameters are logs of [A1,...Ak,tau1,...tauk,(B)]. A is the first
# original-bin count above background at the start of the selected tail.
def _model(xp, theta, left, widths, cfg: FitConfig, derivative=False, *, reference=False, curvature=False):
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
            sq, sv = s(q), s(v)
            x += sq - sv
            if curvature:
                variance = sq*(q+sq) - sv*(v+sv)
    if reference:
        # A single disjoint aggregate observation with expectation n_ref * B.
        # No extrapolated signal, and no contribution to the decay time axis.
        signal[:, :, -1] = 0.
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
    jac = xp.concatenate(terms, axis=1)
    if not curvature:
        return mu, jac
    # d²S/d(log tau)² = S (mean² - mean + variance) of lag/τ
    # under this group's own geometric weights, including short groups.
    second = signal * (x*x - x + (variance if cfg.rebin > 1 else 0.))
    return mu, jac, second


def _seed(y, grid: _Grid, cfg: FitConfig, scales, fractions, reference=None):
    """Initialize with a background-corrected time moment and signal areas."""
    total = y.sum(1)
    if reference is not None:
        # The observed mean is only a seed. The optimizer estimates B using
        # both regions, including reference windows recording no arrivals.
        bg = np.maximum(.2 / grid.n, reference / cfg.background_width)
    elif cfg.background is None:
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


def _measured_normal(xp, y, mu, jac):
    """Normal equations with frozen measured variances max(y, 1).

    A zero observation participates with unit variance; it never disappears.
    The inverse normal matrix is a local curvature diagnostic only, not the
    sampling covariance of a sparse histogram with random observed weights.
    """
    weighted = jac / xp.maximum(y, 1.)[:, None, :]
    score = (weighted @ (y - mu)[..., None])[..., 0]
    return score, weighted @ jac.swapaxes(1, 2)


def _measured_profile(xp, y, signal, widths, jac=None):
    """Eliminate B exactly at *each* LM step in measured WLS.

    The group width is also the exposure of the disjoint dark observation.
    For B>0, project derivatives off the whitened width column; otherwise
    differentiate on the constrained face B=0. This removes the spurious
    convergence of a multiplicative background update near a boundary.
    """
    weight = widths / xp.maximum(y, 1.)
    denom = (widths * weight).sum(1)
    b = xp.maximum(0., ((y-signal) * weight).sum(1) / denom)
    mu = signal + b[:, None] * widths
    if jac is None:
        return mu, b
    along = (jac @ weight[..., None])[..., 0] / denom[:, None]
    projection = xp.where((b > 0)[:, None], along, 0.)
    return mu, b, jac - projection[:, :, None] * widths


def _newton_step_matrix(xp, y, mu, raw_jac, second, h, scale, fixed, score, cfg):
    """Use local residual curvature only when safe for the free parameters.

    For nearly overlapping decays Gauss–Newton can converge extremely slowly,
    even with a small score. Correct the search direction, never the objective
    or the covariance reported to the user. For a profiled WLS intercept the
    Gauss–Newton part is already projected, and the residual curvature uses
    the unprojected derivatives (residual orthogonal to free intercept).
    In the Poisson restart, B is additive, with zero second derivative.
    """
    k = cfg.components
    near = xp.max(xp.abs(score), axis=1) < .25
    wls = cfg.loss == "measured_wls"
    residual = (y - mu) / (xp.maximum(y, 1.) if wls else mu)
    if wls:
        exact = h.copy()
    else:
        scaled = raw_jac / mu[:, None, :] / scale[:, :, None]
        exact = (scaled * y[:, None, :]) @ scaled.swapaxes(1, 2)
    deriv = (raw_jac @ residual[:, :, None])[..., 0]
    dtt = (second @ residual[:, :, None])[..., 0]
    i = xp.arange(k)
    exact[:, i, i] -= deriv[:, :k] / scale[:, :k]**2
    exact[:, k+i, k+i] -= dtt / scale[:, k:2*k]**2
    cross = deriv[:, k:2*k] / (scale[:, :k] * scale[:, k:2*k])
    exact[:, i, k+i] -= cross
    exact[:, k+i, i] -= cross
    exact = xp.where(fixed[:, :, None] | fixed[:, None, :], h, exact)
    finite = xp.isfinite(exact).all(axis=(1, 2))
    trial = xp.where((near & finite)[:, None, None], exact, h)
    safe = xp.linalg.eigvalsh(trial)[:, 0] > 1.e-10
    return xp.where(safe[:, None, None], trial, h)


def _check(cancel):
    if cancel is not None and cancel():
        raise FitCancelled("拟合已取消")


def _profile_background(xp, y, signal, widths, current):
    """Solve the nonnegative Poisson score for B conditional on A and tau.

    Each observation has mean S_i + w_i*B. With A and tau held fixed the
    score sum(y_i / (S_i / w_i + B)) - sum(w_i) decreases monotonically.
    In particular a zero-count observation still contributes -w_i.
    Check B=0 in linear units: the log-B gradient alone vanishes there even
    when it is not an optimum. For positive roots use safeguarded Newton
    on a known bracket. This step changes neither the data nor objective.
    """
    rate = xp.maximum(signal / widths, 1.e-140)
    exposure = widths.sum()
    at_zero = (y / rate).sum(1) <= exposure
    lo = xp.zeros_like(current)
    hi = y.sum(1) / exposure
    b = xp.minimum(current, hi)
    for _ in range(48):
        inv = 1. / (rate + b[:, None])
        ratio = y * inv
        score = ratio.sum(1) - exposure
        active = ~at_zero & (xp.abs(score) > 1.e-10 * exposure)
        if not bool(xp.any(active)):
            break
        lo = xp.where(score > 0, b, lo)
        hi = xp.where(score < 0, b, hi)
        trial = b + score / xp.maximum((ratio * inv).sum(1), 1.e-100)
        trial = xp.where((trial > lo) & (trial < hi), trial, .5 * (lo + hi))
        b = xp.where(active, trial, b)
    return xp.where(at_zero, 0., b)


def _solve_batch(xp, y, seed, grid, cfg, cancel, *, linear_floor=False, polish=False,
                 zero_face=False):
    """Damped Fisher scoring or WLS LM, with optional additive B.

    For sparse tails the log B step can stall as B tends to zero. In the
    alternative search we use a projected additive step for B, including
    its one-sided score at the boundary. The model, likelihood and reported
    local error diagnostic are the same as for the multiplicative search.
    """
    k = cfg.components
    with_ref = cfg.background_width > 0
    wls = cfg.loss == "measured_wls"
    left = xp.asarray(np.r_[grid.left, 0] if with_ref else grid.left, dtype=xp.float64)
    widths = xp.asarray(np.r_[grid.widths, cfg.background_width] if with_ref else grid.widths)
    profile = wls and cfg.background is None
    if zero_face and (not profile or with_ref):
        raise ValueError("A zero-face trial requires a free WLS intercept without a reference.")
    control = replace(cfg, background=0.) if profile else cfg
    dim = grid.p - int(profile)
    low = xp.full(dim, np.log(1.e-12))
    high = xp.full(dim, np.log(1.e30))
    low[k:2*k] = np.log(grid.lo)
    high[k:2*k] = np.log(grid.hi)
    held = None
    signal_fixed = False
    if cfg.manual_parameters:
        mask = constraints.signals(cfg)
        signal_fixed = bool(mask.all())
        held = xp.asarray(np.pad(mask, (0, dim-2*k)))
        amin, amax = constraints.amplitude_bounds(cfg)
        low[:k], high[:k] = np.log(float(amin)), np.log(float(amax))
    # Do not clip a fully specified evaluation to a window-dependent
    # search box. Explicit limits have already been checked by validate().
    theta = xp.asarray(seed[:, :dim])
    if cfg.free_parameters:
        theta = xp.clip(theta, low, high)
    total = y.sum(1)
    sat = (y * xp.log(xp.maximum(y, 1.e-150))).sum(1) - total
    diag = xp.eye(dim)[None, :, :]
    done = xp.zeros(len(y), dtype=bool)
    if signal_fixed:
        # No nonlinear search. A free background is solved conditionally
        # below. With fixed B this is an evaluation, not convergence.
        done[:] = True
    damping = xp.full(len(y), 1.e-6 if polish else .01)
    for iteration in range(cfg.max_iter):
        if iteration % 4 == 0:
            _check(cancel)
        active = xp.flatnonzero(~done)
        if not active.size:
            break
        yp, th = y[active], theta[active]
        use_newton = k > 1 and ((wls and iteration >= 12) or polish)
        if use_newton:
            mu, jac, second = _model(xp, th, left, widths, control, True,
                                     reference=with_ref, curvature=True)
            raw_jac = jac
        else:
            mu, jac = _model(xp, th, left, widths, control, True, reference=with_ref)
        if profile and not zero_face:
            mu, _, jac = _measured_profile(xp, yp, mu, widths, jac)
        elif linear_floor and cfg.background is None:
            jac[:, -1] = widths
        if wls:
            score, info = _measured_normal(xp, yp, mu, jac)
        else:
            score, info = _fisher(xp, yp, mu, jac, refine=iteration >= 14)
        scale = xp.sqrt(xp.maximum(xp.diagonal(info, axis1=1, axis2=2), 1.e-16))
        h = info / (scale[:, :, None] * scale[:, None, :])
        g = score / scale
        fixed = ((th <= low + 1.e-10) & (g < 0)) | ((th >= high - 1.e-10) & (g > 0))
        if held is not None:
            fixed |= held
        g = xp.where(fixed, 0., g)
        h = xp.where(fixed[:, :, None] | fixed[:, None, :], diag, h)
        if use_newton:
            h = _newton_step_matrix(xp, yp, mu, raw_jac, second, h, scale, fixed, g, cfg)
        lam = damping[active]
        step = xp.linalg.solve(h + lam[:, None, None] * diag, g[..., None])[..., 0] / scale
        # Limit individual log steps, especially a background tending to 0.
        proposal = xp.clip(th + xp.clip(step, -1.5, 1.5), low, high)
        if linear_floor and control.background is None:
            rate = xp.exp(th[:, -1]) + step[:, -1]
            proposal[:, -1] = xp.log(xp.clip(rate, 1.e-12, 1.e30))
        trial = _model(xp, proposal, left, widths, control, reference=with_ref)
        if profile and not zero_face:
            trial, _ = _measured_profile(xp, yp, trial, widths)
        if wls:
            # Difference of squared errors, avoiding subtraction of two
            # nearly equal whole-frame objectives close to convergence.
            improvement = ((mu - trial) * (mu + trial - 2*yp) / xp.maximum(yp, 1.)).sum(1)
        elif polish:
            # Small updates near a stationary point: take the log of the
            # ratio directly rather than subtracting two nearly equal logs.
            delta = trial - mu
            ratio = delta/mu
            logratio = xp.where(ratio > -.5, xp.log1p(xp.maximum(-.5, ratio)),
                                xp.log(trial) - xp.log(mu))
            improvement = (-delta + yp * logratio).sum(1)
        else:
            improvement = ((mu - trial) + yp * (xp.log(trial) - xp.log(mu))).sum(1)
        accept = improvement >= 0
        theta[active] = xp.where(accept[:, None], proposal, th)
        damping[active] = xp.clip(xp.where(accept, lam * .33, lam * 6), 1.e-10, 1.e12)
        # Demand a small standardized score, not just a tiny damped step.
        done[active] = xp.max(xp.abs(g), axis=1) < (1.e-6 if wls or polish else 2.e-5)
    if cfg.background is None:
        signal = _model(xp, theta, left, widths, replace(cfg, background=0.), reference=with_ref)
        if wls:
            _, b = _measured_profile(xp, y, signal, widths)
            if zero_face:
                # A signal-only stationary point qualifies for the free
                # problem only if the exact one-sided B score is nonpositive.
                # The full Jacobian below still includes the B column.
                done &= b == 0
            theta = xp.concatenate([theta, xp.zeros((len(y), 1))], axis=1)
        else:
            b = _profile_background(xp, y, signal, widths, xp.exp(theta[:, -1]))
        # Keep a finite tangent for the local Fisher diagnostic; publish the
        # constrained zero, not the 1e-12 numerical log-coordinate sentinel.
        theta[:, -1] = xp.log(xp.maximum(b, 1.e-12))
    mu, jac = _model(xp, theta, left, widths, cfg, True, reference=with_ref)
    if cfg.background is None:
        mu = xp.where((b == 0)[:, None], signal, mu)
    final_score, info = (_measured_normal(xp, y, mu, jac) if wls
                         else _fisher(xp, y, mu, jac))
    if cfg.background is None:
        # A large move to the conditional optimum must not disguise an
        # unconverged signal fit. Check signal directions after refinement.
        sig_scale = xp.sqrt(xp.maximum(xp.diagonal(info, axis1=1, axis2=2)[:, :2*k], 1.e-16))
        score_check = xp.abs(final_score[:, :2*k]) / sig_scale
        if held is not None:
            score_check = xp.where(held[:2*k], 0., score_check)
        done &= xp.max(score_check, axis=1) < 2.e-4
    dev = 2 * xp.maximum(0., sat + (mu - y * xp.log(mu)).sum(1))
    objective = (((y - mu)**2 / xp.maximum(y, 1.)).sum(1) if wls else dev)
    fields = [theta, objective[:, None], done[:, None], info.reshape(len(y), -1)]
    if wls:
        # D is still reported at the WLS estimate, not used for optimization.
        fields.append(dev[:, None])
    packed = xp.concatenate(fields, axis=1)
    return packed if xp is np else xp.asnumpy(packed)


_SEEDS = {
    1: [([1.0], [1.0])],
    2: [([.25, 1.65], [.4, .6]), ([.55, 3.9], [.8, .2])],
    3: [([.12, .68, 2.8], [.25, .4, .35]), ([.32, 1.3, 6.], [.5, .35, .15])],
}


def _duration_seed(y, grid, cfg, reference):
    """Independent multi-exponential seed from the time span, not the mean.

    Strong backgrounds and long tails can make two moment seeds converge
    to nearly the same spike. Place well separated lifetime atoms across
    the observed span, then update only the nonnegative amplitudes by a
    few Poisson mixture (EM) steps. All time groups, including residual
    partial groups and a separate reference observation, enter unchanged.
    This is an initialization, never a substituted fit or a lifetime prior.
    """
    k = cfg.components
    positions = [.024, .32] if k == 2 else [.010, .065, .42]
    tau = np.clip(grid.n * cfg.dt_ns * np.asarray(positions), grid.lo, grid.hi)
    # Respect restrictive user bounds without starting two atoms coincident.
    if np.any(np.diff(tau) <= .03 * tau[:-1]):
        tau = np.geomspace(grid.lo, grid.hi, 2*k+1)[1::2]
    q = cfg.dt_ns / tau[:, None]
    design = np.exp(-q * grid.left) * np.expm1(-q * grid.widths) / np.expm1(-q)
    if reference is not None:
        design = np.column_stack((design, np.zeros(k)))
        y = np.column_stack((y, reference))
    if cfg.background is None:
        widths = grid.widths if reference is None else np.r_[grid.widths, cfg.background_width]
        design = np.vstack((design, widths))
        floor = 0.
    else:
        floor = cfg.background * grid.widths
    exposure = design.sum(1)
    rates = np.maximum(y.sum(1, keepdims=True), 1.) / (len(design) * exposure)
    for _ in range(8):
        rates *= (y / np.maximum(rates @ design + floor, 1.e-140)) @ design.T / exposure
    fields = [rates[:, :k], np.broadcast_to(tau, (len(y), k))]
    if cfg.background is None:
        fields.append(rates[:, -1:])
    return np.log(np.maximum(np.concatenate(fields, axis=1), 1.e-12))


def _choose(first, second, p):
    # Prefer the better objective, breaking numerical ties by convergence.
    d1, d2 = first[:, p], second[:, p]
    tied = np.abs(d2 - d1) < 1.e-7
    better = np.where(tied, second[:, p + 1] > first[:, p + 1], d2 < d1)
    select = np.isfinite(second[:, :p+1]).all(1) & (better | ~np.isfinite(first[:, :p+1]).all(1))
    return np.where(select[:, None], second, first)


def _manual_batch(xp, y, grid, cfg, cancel, reference, diagnostics):
    """Run only starts that honor the user's parameter rows and constraints."""
    k, p = cfg.components, grid.p
    target = xp.asarray(y if reference is None else np.column_stack((y, reference)))
    starts = stability.Starts(k, p, ordered=True)
    best = None
    # Every trial begins at all supplied values. Use independent estimates
    # of missing lifetimes, without an unconstrained replacement search.
    complete_tau = cfg.tau_init and all(t is not None for t in cfg.tau_init)
    families = _SEEDS[k][:1] if complete_tau else _SEEDS[k]
    for family, (scales, fractions) in enumerate(families):
        _check(cancel)
        seed = _seed(y, grid, cfg, scales, fractions, reference)
        seed = constraints.prepare_seed(seed, y, grid, cfg, reference)
        for variant in constraints.assignments(seed, cfg) if family == 0 else (seed,):
            candidate = _solve_batch(xp, target, variant, grid, cfg, cancel)
            starts.add(slice(None), candidate)
            best = candidate if best is None else _choose(best, candidate, p)
    if k > 1 and not complete_tau:
        _check(cancel)
        seed = _duration_seed(y, grid, cfg, reference)
        seed = constraints.prepare_seed(seed, y, grid, cfg, reference)
        other = _solve_batch(xp, target, seed, grid, cfg, cancel, linear_floor=True)
        starts.add(slice(None), other)
        best = _choose(best, other, p)
    unfinished = (best[:, p+1] == 0) & np.isfinite(best).all(axis=1)
    if cfg.max_iter >= 12 and unfinished.any():
        _check(cancel)
        refined = _solve_batch(xp, target[xp.asarray(unfinished)], best[unfinished, :p],
                               grid, cfg, cancel, linear_floor=True, polish=True)
        best[unfinished] = _choose(best[unfinished], refined, p)
    if diagnostics is not None and cfg.free_parameters:
        diagnostics.update(starts.summarize(best, unfinished & (best[:, p+1] == 1)))
    return best


def _fit_batch(xp, y, grid, cfg, cancel, reference=None, *, diagnostics=None):
    if cfg.manual_parameters:
        return _manual_batch(xp, y, grid, cfg, cancel, reference, diagnostics)
    target = xp.asarray(y if reference is None else np.column_stack((y, reference)))
    starts = stability.Starts(cfg.components, grid.p)
    unfinished = np.zeros(len(y), dtype=bool)

    def try_pencil(mask):
        # Moment seeds can pile up at the same user bound. An additional
        # family derived from the observed blocks helps with weak mixtures
        # and slow tails. Still evaluate the entire original objective.
        if cfg.max_iter < 12 or not mask.any():
            return
        _check(cancel)
        extra = stability.pencil_seed(y[mask], grid, cfg,
                                      None if reference is None else reference[mask])
        if extra is not None:
            subset, seed = extra
            which = np.flatnonzero(mask)[subset]
            other = _solve_batch(xp, target[xp.asarray(which)], seed, grid, cfg,
                                 cancel, linear_floor=True)
            starts.add(which, other)
            best[which] = _choose(best[which], other, grid.p)

    best = None
    for scales, fractions in _SEEDS[cfg.components]:
        seed = _seed(y, grid, cfg, scales, fractions, reference)
        candidate = _solve_batch(xp, target, seed, grid, cfg, cancel)
        starts.add(slice(None), candidate)
        best = candidate if best is None else _choose(best, candidate, grid.p)
    if cfg.components == 1:
        # A few extra late photons can drive the background-corrected
        # first moment to its lower bound. A sub-bin spike on top of a
        # high background can then be a local, not global, optimum.
        # Retry with an independent broad seed where this is plausible.
        tau, initial = np.exp(best[:, 1]), np.exp(seed[:, 1])
        narrow = cfg.dt_ns * cfg.rebin * 1.5
        total = y.sum(1)
        retry = ((initial <= narrow) | (tau <= max(narrow, grid.lo * 1.00001))
                 | (tau >= grid.hi * .99999)
                 | (total < grid.n * .4) | (best[:, grid.p + 1] == 0))
        if np.any(retry):
            _check(cancel)
            scale = cfg.dt_ns * grid.n / 25.
            if not grid.lo < scale < grid.hi:
                scale = np.exp(.5 * (np.log(grid.lo) + np.log(grid.hi)))
            q = cfg.dt_ns / scale
            area = np.expm1(-grid.n * q) / np.expm1(-q)
            photons = total[retry]
            bg = .7 * photons / grid.n if cfg.background is None else cfg.background
            amp = np.maximum(photons - grid.n * bg, .02 * photons) / area
            fields = [amp, np.full(len(amp), scale)]
            if cfg.background is None:
                fields.append(bg)
            alternative = np.log(np.column_stack(fields))
            other = _solve_batch(xp, target[xp.asarray(retry)], alternative, grid, cfg, cancel)
            starts.add(retry, other)
            best[retry] = _choose(best[retry], other, grid.p)
            try_pencil(best[:, grid.p+1] == 0)
    else:
        k = cfg.components
        tau = np.sort(np.exp(best[:, k:2*k]), axis=1)
        disagree = starts.disagree(best)
        q = cfg.dt_ns / np.exp(best[:, k:2*k])
        area = np.exp(best[:, :k]) * np.expm1(-grid.n*q) / np.expm1(-q)
        # A second family of starts only for suspect minima; do not charge
        # every pixel the full retry cost. Never discard a better solution
        # just because a competing seed happens to have converged.
        retry = ((best[:, grid.p+1] == 0) |
                 disagree | (area.min(axis=1) < .0001 * area.sum(axis=1)) |
                 (tau[:, 0] <= grid.lo * 1.00001) |
                 (tau[:, -1] >= grid.hi * .99999) |
                 (np.diff(tau, axis=1) <= .05 * tau[:, :-1]).any(1) |
                 ~np.isfinite(best).all(1))
        if np.any(retry):
            _check(cancel)
            alternative = _duration_seed(y[retry], grid, cfg,
                                         None if reference is None else reference[retry])
            other = _solve_batch(xp, target[xp.asarray(retry)], alternative, grid, cfg,
                                 cancel, linear_floor=True)
            starts.add(retry, other)
            best[retry] = _choose(best[retry], other, grid.p)
            try_pencil(retry)
        if cfg.loss == "measured_wls" and cfg.max_iter >= 12:
            # Two converged moment starts can agree on a local minimum.
            # Also test a joint move for double exponentials: either
            # lifetime alone may be trapped by the other. Only the fully
            # optimized result may compete under the usual objective.
            for pair in ([False, True] if k == 2 else [False]):
                _check(cancel)
                eligible = np.flatnonzero(np.isfinite(best).all(1) & (best[:, grid.p] > 1.e-7))
                if not eligible.size:
                    break
                swap = stability.wls_swap(y[eligible], grid, cfg,
                                          None if reference is None else reference[eligible],
                                          best[eligible], pair=pair)
                if swap is not None:
                    subset, seed = swap
                    which = eligible[subset]
                    extra = _solve_batch(xp, target[xp.asarray(which)], seed, grid, cfg, cancel)
                    starts.add(which, extra)
                    best[which] = _choose(best[which], extra, grid.p)
        # Polish only the still-unconverged rows. Keep every previously
        # accepted fit unchanged. This restart uses the current best signal,
        # an additive intercept at the nonnegative boundary and the true
        # (guarded) local curvature. No extra iterations for tiny debug runs.
        unfinished = (best[:, grid.p+1] == 0) & np.isfinite(best).all(1)
        if cfg.max_iter >= 12 and np.any(unfinished):
            _check(cancel)
            improved = _solve_batch(xp, target[xp.asarray(unfinished)],
                                    best[unfinished, :grid.p], grid, cfg, cancel,
                                    linear_floor=True, polish=True)
            best[unfinished] = _choose(best[unfinished], improved, grid.p)
            if cfg.loss == "measured_wls" and cfg.background is None and not cfg.background_width:
                # The profiled objective changes curvature at B=0. A nearly
                # tangent search can zigzag across that boundary. On unresolved
                # rows only, test the face directly. No solved fit is touched,
                # and a better-looking but KKT-infeasible face is never used.
                retry = np.flatnonzero((best[:, grid.p+1] == 0) & np.isfinite(best).all(1))
                if retry.size:
                    _check(cancel)
                    face = _solve_batch(xp, target[xp.asarray(retry)], best[retry, :grid.p],
                                        grid, cfg, cancel, polish=True, zero_face=True)
                    ok = (face[:, grid.p+1] == 1) & np.isfinite(face).all(1)
                    ok &= face[:, grid.p] <= best[retry, grid.p]
                    best[retry[ok]] = face[ok]
    if diagnostics is not None:
        polished = unfinished & (best[:, grid.p+1] == 1)
        diagnostics.update(starts.summarize(best, polished))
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
        for comparison in (cfg, replace(cfg, loss="measured_wls")):
            ref = _fit_batch(np, y, grid, comparison, None)
            with cupyx.errstate(linalg="raise"):
                gpu = _fit_batch(cp, y, grid, comparison, None)
            if not (np.all(gpu[:, grid.p + 1]) and
                    np.allclose(ref[:, :grid.p], gpu[:, :grid.p], rtol=5.e-4, atol=5.e-4)):
                return False, f"CUDA 双指数校验未通过（{comparison.loss}）"
        props = cp.cuda.runtime.getDeviceProperties(cp.cuda.Device().id)
        model = props.get("name", "NVIDIA GPU")
        if isinstance(model, bytes):
            model = model.decode("utf-8", errors="replace")
        return True, f"CUDA · {model} · CuPy CPU/GPU 双指数自检通过（Poisson + WLS）"
    except ImportError:
        return False, "未安装可用的 CuPy / CUDA 运行库"
    except Exception as exc:
        return False, f"CUDA 自检失败（{type(exc).__name__}）"


def available_backends() -> tuple[str, ...]:
    return ("cpu", "cuda") if cuda_status()[0] else ("cpu",)


def _empty(size: int, k: int, choice: str = "strict", loss: str = "poisson", export_axis: bool = False,
           *, manual: bool = False):
    fields = ["tau_amp", "tau_int", "background", "quality", "counts",
              "info_min_eigen", "max_relative_se", "slow_bg_corr", "start_spread",
              "wls_reduced" if loss == "measured_wls" else "bic"]
    if export_axis:
        fields.extend(["tau_export_int", "origin_decades", "tau_export_se"])
    if manual:
        fields += ["free_parameters", "dof", "background_se"]
        fields += [f"amp_se_{i+1}" for i in range(k)]
    fields += [f"{key}_{i+1}" for i in range(k)
               for key in ("amp", "tau", "tau_se", "window_fraction")]
    out = {key: np.full(size, np.nan) for key in fields}
    out["status"] = np.full(size, 7, dtype=np.int16)
    out["valid"] = np.zeros(size, dtype=bool)
    out["reference_drift"] = np.zeros(size, dtype=bool)
    out["converged"] = np.zeros(size, dtype=bool)
    if manual:
        out["evaluation_only"] = np.zeros(size, dtype=bool)
    for key in ("warning_flags", "reliability", "start_count", "near_count"):
        out[key] = np.zeros(size, dtype=np.int16)
    if k > 1:
        out["used_components"] = np.zeros(size, dtype=np.int16)
        if choice == "bic":
            out["bic_gap"] = np.full(size, np.nan)
            for order in range(1, k + 1):
                out[f"bic_{order}"] = np.full(size, np.nan)
                key = "requested_status" if order == k else f"status_{order}"
                out[key] = np.full(size, 7, dtype=np.int16)
    return out


def _record(out, indices, result, grid: _Grid, cfg: FitConfig, *, candidates=None):
    """Classify identifiability and compute weighted summaries on the host."""
    k, p = cfg.components, grid.p
    pars = np.exp(result[:, :p])
    dev = result[:, -1 if cfg.loss == "measured_wls" else p]
    done = result[:, p + 1].astype(bool)
    info = result[:, p+2:p+2+p*p].reshape(-1, p, p).copy()
    finite = np.isfinite(pars).all(1)
    has_objective = np.isfinite(dev) & np.isfinite(result[:, p])
    good_info = np.isfinite(info).all(axis=(1, 2))
    info[~good_info] = np.eye(p)
    manual = cfg.manual_parameters
    free = cfg.free_parameters if manual else p
    observations = len(grid.left) + int(cfg.background_width > 0)
    if manual:
        locked = constraints.restrict_information(cfg, info, pars)
        out["free_parameters"][indices] = free
        out["dof"][indices] = observations - free
        out["evaluation_only"][indices] = free == 0
    scale = np.sqrt(np.maximum(np.diagonal(info, axis1=1, axis2=2), 1.e-30))
    norm = info / (scale[:, :, None] * scale[:, None, :])
    eigen, vec = np.linalg.eigh(norm)
    invdiag = np.sum(vec**2 / np.maximum(eigen[:, None, :], 1.e-14), axis=-1)
    se_log = np.sqrt(invdiag) / scale
    # The identity above is a batch-linear-algebra placeholder only.
    # It is not a measured covariance or a numerical uncertainty.
    se_log[~good_info] = np.nan
    if manual:
        se_log[:, locked] = np.nan
    a, tau = pars[:, :k], pars[:, k:2*k]
    if cfg.background is None:
        bg = np.where(pars[:, -1] <= 1.00001e-12, 0., pars[:, -1])
    else:
        bg = np.full(len(result), cfg.background)
    err = tau * se_log[:, k:2*k]
    order = np.argsort(tau, axis=1)
    sorted_tau = np.take_along_axis(tau, order, axis=1)
    if not manual:
        a, err = [np.take_along_axis(z, order, axis=1) for z in (a, err)]
        tau = sorted_tau
    q = cfg.dt_ns / tau
    area = a * np.expm1(-grid.n * q) / np.expm1(-q)
    collapse = np.any(area < .0001 * area.sum(1)[:, None], axis=1)
    collapse |= (np.diff(sorted_tau, axis=1) < .03 * sorted_tau[:, :-1]).any(1)
    collapse |= (eigen[:, 0] < 1.e-11) | ~good_info
    bound = np.any((tau <= grid.lo * 1.00001) | (tau >= grid.hi * .99999), axis=1)
    if manual:
        alo, ahi = constraints.amplitude_bounds(cfg)
        bound |= ((a <= alo*1.00001) | (a >= ahi*.99999)).any(axis=1)
    status = np.select(
        [~finite, bound, collapse, ~done | ~has_objective], [7, 4, 5, 6], default=0
    )
    out["status"][indices] = status
    out["converged"][indices] = done & finite & (free > 0)
    out["info_min_eigen"][indices] = np.where(finite & good_info & (free > 0), eigen[:, 0], np.nan)
    # The side record explains boundaries and close components. It does
    # not veto a numerical return or participate in model selection.
    if candidates is not None:
        rejected.capture(candidates, indices, cfg, grid, status, done, a, tau, area, bg, dev,
                         result[:, p], observations-free, np.where(good_info, eigen[:, 0], np.nan))
    keep = finite
    ix = indices[keep]
    out["valid"][ix] = True
    if manual:
        for i in range(k):
            out[f"amp_se_{i+1}"][ix] = a[keep, i] * se_log[keep, i]
        if cfg.background is None:
            # At B=0 the solver retains a small positive tangent scale.
            out["background_se"][ix] = pars[keep, -1] * se_log[keep, -1]
    # A correlation of the local inverse information, normalized in log
    # coordinates. Sorting the lifetimes does not reorder the eigensystem.
    # With a fixed intercept there is no adjustable coupling (coded 0).
    # At fitted B=0 this describes the unconstrained tangent only.
    if cfg.background is None:
        slow = k + order[keep, -1]
        row = np.flatnonzero(keep)
        cov = (vec[row, slow] * vec[keep, -1] / np.maximum(eigen[keep], 1.e-14)).sum(axis=1)
        corr = cov / np.sqrt(invdiag[row, slow] * invdiag[keep, -1])
        out["slow_bg_corr"][ix] = np.where(good_info[keep], np.clip(corr, -1., 1.), np.nan)
    else:
        out["slow_bg_corr"][ix] = 0.
    if cfg.export_axis:
        # Derivatives match the UNSORTED solver order. Use the full local
        # covariance (not a sum of marginal lifetime errors). At a boundary
        # this is a tangent diagnostic only; see the extrapolation warning.
        mean, span, grad = projection._project(
            pars[keep, :k], pars[keep, k:2*k], start=cfg.start, rebin=cfg.rebin,
            dt_ns=cfg.dt_ns, n_bins=grid.n_bins,
        )
        out["tau_export_int"][ix] = mean
        out["origin_decades"][ix] = span
        score = np.einsum("bi,bij->bj", grad/scale[keep, :2*k], vec[keep, :2*k, :])
        usable_info = good_info[keep] & (eigen[keep, 0] > 0)
        out["tau_export_se"][ix[usable_info]] = np.sqrt(
            np.sum(score[usable_info]**2/eigen[keep][usable_info], axis=1))
    a, tau, err = a[keep], tau[keep], err[keep]
    fraction = area[keep] / area[keep].sum(axis=1, keepdims=True)
    if not manual or sum(cfg.tau_fix) < k:
        if manual:
            free_tau = ~np.asarray(cfg.tau_fix or (False,)*k)
            out["max_relative_se"][ix] = (err[:, free_tau]/tau[:, free_tau]).max(1)
        else:
            out["max_relative_se"][ix] = (err/tau).max(1)
    flags = (((out["max_relative_se"][ix] >= .5) | ~good_info[keep]).astype(np.int16)
             | 2 * (np.abs(out["slow_bg_corr"][ix]) >= .95)
             | 4 * (out["start_spread"][ix] >= stability.LOG_SPREAD_WARNING)
             | 16 * (sorted_tau[keep, -1] > grid.n * cfg.dt_ns))
    out["warning_flags"][ix] = flags
    out["reliability"][ix] = np.where((flags != 0) | (status[keep] != 0), 1, 2)
    out["background"][ix] = bg[keep]
    out["quality"][ix] = np.where(np.isfinite(dev[keep]), dev[keep] / (observations - free), np.nan)
    if cfg.loss == "measured_wls":
        score = result[keep, p]
        out["wls_reduced"][ix] = np.where(np.isfinite(score), score / (observations - free), np.nan)
    else:
        out["bic"][ix] = np.where(has_objective[keep], dev[keep] + free * np.log(observations), np.nan)
    if k == 1:
        out["tau_amp"][ix] = out["tau_int"][ix] = tau[:, 0]
    else:
        out["used_components"][ix] = k
        out["tau_amp"][ix] = (a * tau).sum(1) / a.sum(1)
        out["tau_int"][ix] = (a * tau**2).sum(1) / (a * tau).sum(1)
    for i in range(k):
        out[f"amp_{i+1}"][ix] = a[:, i]
        out[f"tau_{i+1}"][ix] = tau[:, i]
        out[f"tau_se_{i+1}"][ix] = err[:, i]
        out[f"window_fraction_{i+1}"][ix] = fraction[:, i]


def _copy_rejection(out, rows):
    """Record screening failures applying to every order before any solve."""
    if "requested_status" in out:
        for key in out:
            if key == "requested_status" or key.startswith("status_"):
                out[key][rows] = out["status"][rows]


def _fit_orders(out, rows, xp, y, grid, cfg, cancel, reference, *, candidates=None):
    """Compete complete, independently estimated models, not individual terms.

    All candidates share y, time origin, grouping, reference and pixel support.
    For N observations and p free parameters, D + p log(N) differs from BIC
    by a data-only term. N counts time groups plus one independent reference
    total, never the number of photons. Only valid candidates enter the sort.
    """
    def solve(values, indices, spec, control, refused=None):
        diagnostics = {}
        result = _fit_batch(xp, y, spec, control, cancel, reference, diagnostics=diagnostics)
        for field, scores in diagnostics.items():
            values[field][indices] = scores
        _record(values, indices, result, spec, control, candidates=refused)

    k = cfg.components
    if cfg.manual_parameters and cfg.free_parameters and any(t is not None and t >= grid.hi for t in cfg.tau_init):
        # An automatic start can shorten the default lifetime range for
        # just one subset of a map. Never silently clip its manual seeds.
        out["status"][rows] = 4
        return
    if cfg.model_choice == "strict" or k == 1:
        solve(out, rows, grid, cfg, candidates)
        return
    best = np.full(len(y), np.inf)
    second = np.full(len(y), np.inf)
    rr = np.arange(len(y))
    highest = None
    for order in range(1, k + 1):
        _check(cancel)
        control = replace(cfg, components=order, model_choice="strict")
        spec = replace(grid, p=2*order + int(cfg.background is None))
        key = "requested_status" if order == k else f"status_{order}"
        if len(grid.left) < control.minimum_groups:
            out[key][rows] = 11
            continue
        values = _empty(len(y), order)
        if order == k and candidates is not None:
            highest = empty_candidates(len(y), cfg)
        solve(values, rr, spec, control, highest)
        out[f"bic_{order}"][rows] = values["bic"]
        out[key][rows] = values["status"]
        criterion = np.where(values["valid"] & np.isfinite(values["bic"]), values["bic"], np.inf)
        better = criterion < best - 1.e-7
        second = np.where(better, best, np.minimum(criterion, second))
        best = np.where(better, criterion, best)
        update = better | ~np.isfinite(best)
        if update.any():
            # Ascending order means no stale higher-order entries survive.
            # If all fail, retain diagnostics for the last attempted order.
            selected = rows[update]
            for field, array in values.items():
                if field not in ("counts", "reference_drift"):
                    out[field][selected] = array[update]
            out["used_components"][rows[better]] = order
    gap = np.isfinite(second)
    out["bic_gap"][rows[gap]] = np.maximum(0., second[gap] - best[gap])
    out["warning_flags"][rows[gap & (out["bic_gap"][rows] < 2.)]] |= 8
    out["warning_flags"][rows[~gap & np.isfinite(best)]] |= 32
    out["reliability"][rows[out["warning_flags"][rows] != 0]] = 1
    failed = rows[~np.isfinite(best)]
    out["status"][failed] = out["requested_status"][failed]
    if highest is not None and failed.size:
        # Never mix a rejected higher order with an accepted BIC model.
        # Nor may a failed lower order stand in for the requested one.
        for key, array in highest.items():
            candidates[key][failed] = array[~np.isfinite(best)]


def _early_excess(y, total, grid, fixed):
    """Detect short, real tails even when a wide background dilutes the mean.

    Under a flat Poisson null, given total N, the first w native channels
    contain Binomial(N,w/n) photons. A one-sided Chernoff bound with a
    six-window union correction supplements the existing centroid screen.
    A prescribed B must also admit net early signal above its own Poisson
    null, not merely a higher first-bin count relative to the rest.
    """
    strong = np.zeros(len(y), dtype=bool)
    threshold = np.log(6 / 1.e-3)
    n = np.maximum(total, 1.e-100)
    for j in (1, 2, 4, 8, 16, 32):
        if j >= y.shape[1]:
            break
        w = grid.widths[:j].sum()
        f = w / grid.n
        k = np.maximum(y[:, :j].sum(1), 0.)
        other = np.maximum(total - k, 0.)
        d = k * np.log(np.maximum(k/n, 1.e-150)/f)
        d += other * np.log(np.maximum(other/n, 1.e-150)/(1.-f))
        early = (k > n*f) & (d > threshold)
        if fixed is not None and fixed > 0:
            null = fixed*w
            d_fixed = k*np.log(np.maximum(k, 1.e-150)/null) - k + null
            early &= (k > null) & (d_fixed > threshold)
        strong |= early
    return strong


def _run(data, cfg, grid, xp, progress, cancel, *, candidates=None):
    shape = data.shape[:-1]
    size = int(np.prod(shape))
    out = _empty(size, cfg.components, cfg.model_choice, cfg.loss, cfg.export_axis,
                 manual=cfg.manual_parameters)
    budget = 1_048_576 if xp is not np else 131_072
    contiguous = data.reshape(size, -1) if data.flags.c_contiguous or not shape else None
    width = data.shape[-1] if contiguous is None else grid.n + cfg.background_width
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
        reference = None
        drift = np.zeros(len(y), dtype=bool)
        if cfg.background_width:
            window = source[:, cfg.background_start:cfg.background_stop]
            reference = window.sum(1, dtype=np.float64)
            good &= np.isfinite(reference) & (window >= 0).all(1)
            drift = reference_drift(window)
        out["status"][sl] = np.select([~good, low], [2, 1], default=7)
        out["reference_drift"][sl] = drift
        _copy_rejection(out, sl)
        fit = good & ~low
        if np.any(fit):
            extra = reference[fit] if reference is not None else None
            _fit_orders(out, rows[fit], xp, np.ascontiguousarray(y[fit]), grid, cfg, cancel,
                        extra, candidates=candidates)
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

    def run(xp, backend, note):
        # A CPU retry must start with fresh companion arrays, even if CUDA
        # failed after producing some intermediate rows.
        shape = data.shape[:-1]
        records = empty_candidates(int(np.prod(shape)), cfg)
        maps = _run(data, cfg, grid, xp, progress, cancel, candidates=records)
        return MapResult(maps, backend, note, {k: v.reshape(shape) for k, v in records.items()})

    note = ""
    if cfg.backend != "cpu":
        available, reason = cuda_status()
        if available:
            try:
                import cupy as cp
                import cupyx
                with cupyx.errstate(linalg="raise"):
                    return run(cp, "cuda", reason)
            except FitCancelled:
                raise
            except Exception as exc:
                if cfg.backend == "cuda":
                    raise RuntimeError(f"CUDA 拟合中断（{type(exc).__name__}）") from exc
                reason = f"CUDA 计算失败（{type(exc).__name__}），当前求解批次改用 CPU 重算"
        if cfg.backend == "cuda":
            raise RuntimeError(reason)
        note = reason + "；已使用 CPU"
    return run(np, "cpu", note)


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
        used = int(values.get("used_components", cfg.components))
        pars = [values[f"{key}_{i+1}"] for key in ("amp", "tau") for i in range(used)]
        with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
            a, tau = np.asarray(pars[:used]), np.asarray(pars[used:])
            q = cfg.dt_ns / tau
            signal = a[:,None]*np.exp(-q[:,None]*grid.left) * (np.expm1(-q[:,None]*grid.widths)/np.expm1(-q[:,None]))
            fitted = np.sum(signal, axis=0) + values["background"]*grid.widths
    return PointResult(values, time_ns, observed, fitted, observed - fitted, backend, note)


def trace_components(n_bins: int, cfg: FitConfig, values: dict):
    """Native and rebinned model predictions, NaN where not estimated."""
    grid = _grid(cfg, n_bins)
    k = cfg.components
    native = np.full((k, n_bins), np.nan)
    grouped = np.full((k, len(grid.left)), np.nan)
    model = np.full(n_bins, np.nan)
    if values["valid"]:
        used = int(values.get("used_components", k))
        a = np.asarray([values[f"amp_{i+1}"] for i in range(used)])
        tau = np.asarray([values[f"tau_{i+1}"] for i in range(used)])
        rel_time = cfg.dt_ns * np.arange(grid.n)
        tail = a[:, None] * np.exp(-rel_time / tau[:, None])
        native[:used, cfg.start:grid.stop] = tail
        model[cfg.start:grid.stop] = tail.sum(axis=0) + values["background"]
        grouped[:used] = np.add.reduceat(tail, grid.left, axis=1)
    return native, grouped, model


def replay_candidate(y, cfg: FitConfig, candidate: dict, backend: str = "cpu",
                     note: str = "") -> PointResult:
    """Explicit diagnostic replay only. No fitting or changes to accepted maps."""
    y = np.asarray(y)
    if y.ndim != 1:
        raise ValueError("候选回放需要一维时间直方图")
    a, tau, bg = rejected.parameters(cfg, candidate)
    grid = _grid(cfg, len(y))
    t = cfg.dt_ns * (grid.centers + cfg.start)
    observed = _bin(y, grid, cfg)
    theta = np.log(np.r_[a, tau])[None, :]
    fitted = _model(np, theta, grid.left, grid.widths, replace(cfg, background=bg))[0]
    return PointResult(candidate, t, observed, fitted, observed-fitted, backend, note)


def candidate_components(n_bins: int, cfg: FitConfig, candidate: dict):
    """Native and grouped rejected predictions for an explicitly chosen record."""
    a, tau, bg = rejected.parameters(cfg, candidate)
    grid = _grid(cfg, n_bins)
    native = np.full((cfg.components, n_bins), np.nan)
    model = np.full(n_bins, np.nan)
    tail = a[:, None] * np.exp(-cfg.dt_ns*np.arange(grid.n)/tau[:, None])
    native[:, cfg.start:grid.stop] = tail
    model[cfg.start:grid.stop] = tail.sum(axis=0) + bg
    grouped = np.add.reduceat(tail, grid.left, axis=1)
    return native, grouped, model
