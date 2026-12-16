"""Validation and initial values for constrained tail fits.

Rows are amplitudes followed by lifetimes in the caller's component order.
Fixed quantities are conditional inputs. They contribute no fitted degrees
of freedom and receive no sampling error from this fit.
"""
from __future__ import annotations

from itertools import permutations
from math import isfinite
from numbers import Integral, Real

import numpy as np


def amplitude_bounds(cfg):
    return (1.e-12 if cfg.amp_min is None else cfg.amp_min,
            1.e30 if cfg.amp_max is None else cfg.amp_max)


def validate(cfg):
    k = cfg.components
    if not isinstance(k, Integral) or isinstance(k, bool) or k not in (1, 2, 3):
        raise ValueError("指数项数须为 1–3")
    for name in ("tau_init", "amp_init", "tau_fix", "amp_fix"):
        items = getattr(cfg, name)
        if not isinstance(items, tuple) or len(items) not in (0, k):
            raise ValueError(f"{name} 应为空元组或与指数行数 {k} 一致")
        if name.endswith("_fix") and any(not isinstance(x, bool) for x in items):
            raise ValueError(f"{name} 每一项须为布尔值")
    if not cfg.manual_parameters:
        return
    if cfg.model_choice != "strict" or cfg.export_axis:
        raise ValueError("手动初值、Fix 或振幅界限仅支持 strict，不可同时使用 BIC 或 export_axis")

    def positive(x):
        try:
            return isinstance(x, Real) and not isinstance(x, bool) and x > 0 and isfinite(x)
        except OverflowError:
            return False

    alo, ahi = amplitude_bounds(cfg)
    if not (positive(alo) and positive(ahi) and 1.e-12 <= alo < ahi <= 1.e30
            and np.log(float(alo)) < np.log(float(ahi))):
        raise ValueError("振幅界限须满足 1e-12 ≤ amp_min < amp_max ≤ 1e30")
    if not positive(cfg.dt_ns) or not positive(cfg.rebin):
        raise ValueError("原始时间分辨率和合并宽度须为正数")
    lo = cfg.minimum_tau
    hi = cfg.tau_max_ns
    if not positive(lo) or (hi is not None and (not positive(hi) or hi <= lo)):
        raise ValueError("寿命界限须为有限正数且下界小于上界")
    for name, lower, upper in (("amp", alo, ahi), ("tau", lo, hi)):
        inputs = getattr(cfg, name+"_init") or (None,)*k
        locks = getattr(cfg, name+"_fix") or (False,)*k
        for index, (value, lock) in enumerate(zip(inputs, locks), 1):
            if value is None:
                if lock:
                    raise ValueError(f"Fix {name}_{index} 必须填写初值")
            elif not positive(value) or value <= lower or (upper is not None and value >= upper):
                raise ValueError(f"{name}_{index} 初值须为有限正数且严格在当前界限内")


def signals(cfg):
    """Returns the lock mask for [A_1..A_K, tau_1..tau_K]."""
    empty = (False,) * cfg.components
    return np.array((cfg.amp_fix or empty) + (cfg.tau_fix or empty), dtype=bool)


def assignments(seed, cfg):
    """Try the distinct assignments of automatic taus to named amplitudes.

    For a fixed slow-first amplitude vector, an all-fast-first tau seed
    can lead to a different constrained minimum. Never permute user values.
    """
    k = cfg.components
    tau = cfg.tau_init or (None,)*k
    amp = cfg.amp_init or (None,)*k
    missing = [i for i, t in enumerate(tau) if t is None]
    if len(missing) < 2 or not any(amp[i] is not None for i in missing):
        yield seed
        return
    for order in permutations(missing):
        variant = seed.copy()
        variant[:, k+np.array(missing)] = seed[:, k+np.array(order)]
        yield variant


def prepare_seed(seed, y, grid, cfg, reference):
    """Retain every supplied coordinate while filling only missing ones.

    Match supplied lifetimes to nearby automatic atoms before filling the
    empty rows. This avoids assigning the same automatic fast lifetime to
    two rows when the caller has specified a slow-first order.
    """
    k = cfg.components
    amp = np.asarray(cfg.amp_init or (None,)*k, dtype=float)
    tau = np.asarray(cfg.tau_init or (None,)*k, dtype=float)
    has_amp = np.isfinite(amp)
    has_tau = np.isfinite(tau)
    theta = seed.copy()
    if has_tau.any() and not has_tau.all():
        perm = np.array(list(permutations(range(k))))
        cost = np.abs(theta[:, k + perm[:, has_tau]] - np.log(tau[has_tau])).sum(axis=2)
        match = perm[np.argmin(cost, axis=1)]
        theta[:, :k] = np.take_along_axis(seed[:, :k], match, axis=1)
        theta[:, k:2*k] = np.take_along_axis(seed[:, k:2*k], match, axis=1)
    theta[:, k + np.flatnonzero(has_tau)] = np.log(tau[has_tau])
    theta[:, np.flatnonzero(has_amp)] = np.log(amp[has_amp])
    lo, hi = amplitude_bounds(cfg)
    theta[:, :k] = np.clip(theta[:, :k], np.log(lo), np.log(hi))
    if not has_amp.all():
        # A new tau changes area per unit amplitude. Estimate unspecified
        # amplitudes by nonnegative multiplicative updates on the actual
        # groups. The solver still evaluates the complete chosen objective.
        q = cfg.dt_ns / np.exp(theta[:, k:2*k, None])
        design = np.exp(-q*grid.left) * np.expm1(-q*grid.widths) / np.expm1(-q)
        rates = np.exp(theta[:, :k])
        bg = np.exp(theta[:, -1:]) if cfg.background is None else cfg.background
        if reference is not None:
            bg = reference[:, None] / cfg.background_width
        exposure = design.sum(axis=2)
        for _ in range(6):
            mu = (design * rates[:, :, None]).sum(axis=1) + bg*grid.widths
            ratio = y / np.maximum(mu, 1.e-140)
            update = (design @ ratio[:, :, None])[..., 0] / exposure
            rates[:, ~has_amp] = np.clip((rates*update)[:, ~has_amp], lo, hi)
        theta[:, np.flatnonzero(~has_amp)] = np.log(rates[:, ~has_amp])
    return theta


def restrict_information(cfg, info, pars):
    """Embed the free submatrix in the full layout with decoupled units.

    After normalization the added identity block contributes only unit
    eigenvalues. The free correlation block has mean eigenvalue one, so
    its minimum and its inverse are unaffected. The caller masks the
    artificial diagonal when reporting errors or an all-fixed evaluation.
    """
    locked = np.flatnonzero(signals(cfg))
    if locked.size:
        k = cfg.components
        raw = (cfg.amp_init or (None,)*k) + (cfg.tau_init or (None,)*k)
        pars[:, locked] = np.asarray(raw, dtype=float)[locked]
        info[:, locked, :] = 0.
        info[:, :, locked] = 0.
        info[:, locked, locked] = 1.
    return locked
