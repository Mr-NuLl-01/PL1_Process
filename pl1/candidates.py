"""Side diagnostics for *requested-order* tail fits with status 4 or 5.

A finite return can carry these flags and remain a normal numerical output.
Nothing here participates in the search, acceptance or model comparison.
"""
from __future__ import annotations

import numpy as np

from .fixed import amplitude_bounds


COMPONENT_FLAGS = {
    1: "τ 达到下界",
    2: "τ 达到上界",
    4: "振幅达到下界",
    8: "振幅达到上界",
    16: "窗内信号贡献过低",
    32: "寿命与其他分量过于接近",
}
PAIR_FLAGS = {1: (1, 2), 2: (1, 3), 4: (2, 3)}


def empty_candidates(size, cfg):
    """Flat companion to fit._empty. Zero status means no side record."""
    fields = ["background", "tau_amp", "tau_int", "quality"]
    if cfg.loss == "measured_wls":
        fields.append("wls_reduced")
    fields += [f"{key}_{i+1}" for i in range(cfg.components)
               for key in ("amp", "tau", "window_fraction")]
    out = {key: np.full(size, np.nan) for key in fields}
    for key in ("available", "converged", "evaluation_only", "last_iteration", "ill_conditioned"):
        out[key] = np.zeros(size, dtype=bool)
    for key in ("status", "components", "pair_flags"):
        out[key] = np.zeros(size, dtype=np.uint8)
    for i in range(cfg.components):
        out[f"component_flags_{i+1}"] = np.zeros(size, dtype=np.uint8)
    return out


def capture(out, indices, cfg, grid, status, done, a, tau, area, bg, dev,
            objective, dof, min_eigen):
    """Copy finite, replayable flagged parameters without mutating any input.

    Component axes already follow the output convention. Keep the same
    per-term comparisons as fit._record, including strict inequalities.
    A pair is named in output row order even for manual slow-first inputs.
    """
    rejected = np.flatnonzero((status == 4) | (status == 5))
    if not rejected.size:
        return
    rows = indices[rejected]
    evaluation = cfg.free_parameters == 0
    out["status"][rows] = status[rejected]
    out["components"][rows] = cfg.components
    out["evaluation_only"][rows] = evaluation
    out["converged"][rows] = done[rejected] & (not evaluation)
    out["ill_conditioned"][rows] = (~np.isfinite(min_eigen[rejected]) | (min_eigen[rejected] < 1.e-11))
    a, tau, area = a[rejected], tau[rejected], area[rejected]
    total = area.sum(axis=1, keepdims=True)
    alo, ahi = amplitude_bounds(cfg)
    flags = ((tau <= grid.lo * 1.00001).astype(np.uint8)
             | 2 * (tau >= grid.hi * .99999)
             | 4 * (a <= alo * 1.00001)
             | 8 * (a >= ahi * .99999)
             | 16 * (area < .0001 * total))
    for bit, (i, j) in PAIR_FLAGS.items():
        if j > cfg.components:
            continue
        x, y = tau[:, i-1], tau[:, j-1]
        close = np.abs(x-y) < .03*np.minimum(x, y)
        out["pair_flags"][rows[close]] |= bit
        flags[close, i-1] |= 32
        flags[close, j-1] |= 32
    for i in range(cfg.components):
        out[f"component_flags_{i+1}"][rows] = flags[:, i]

    # A status 4 or 5 can take precedence over nonconvergence. Its finite
    # last iterate can be inspected, separately marked from a stationary
    # point or an all-fixed evaluation. A pure status 6 never enters here.
    eligible = np.ones(len(rows), dtype=bool)
    with np.errstate(over="ignore", invalid="ignore", divide="ignore"):
        weighted = a*tau
        fraction = area / total
        values = dict(background=bg[rejected], quality=dev[rejected]/dof,
                      tau_amp=weighted.sum(axis=1)/a.sum(axis=1),
                      tau_int=(a*tau**2).sum(axis=1)/weighted.sum(axis=1))
        if cfg.loss == "measured_wls":
            values["wls_reduced"] = objective[rejected]/dof
        for i in range(cfg.components):
            values[f"amp_{i+1}"] = a[:, i]
            values[f"tau_{i+1}"] = tau[:, i]
            values[f"window_fraction_{i+1}"] = fraction[:, i]
        eligible &= ((a > 0) & (tau > 0)).all(axis=1) & (values["background"] >= 0)
        # Maximum possible group rate bounds every positive exponential sum.
        eligible &= np.isfinite((a.sum(axis=1)+values["background"])*grid.widths.max())
        for array in values.values():
            eligible &= np.isfinite(array)
    target = rows[eligible]
    out["available"][target] = True
    out["last_iteration"][target] = ~done[rejected[eligible]] & (not evaluation)
    for key, array in values.items():
        out[key][target] = array[eligible]


def candidate_point(candidates, index=()):
    """Return one JSON-safe diagnostic record or None."""
    if candidates is None or not candidates["status"][index]:
        return None
    show = bool(candidates["available"][index])
    point = {name: values[index].item() for name, values in candidates.items()
             if show or values.dtype.kind != "f"}
    parts = []
    reasons = []
    for i in range(1, point["components"]+1):
        flags = point[f"component_flags_{i}"]
        detail = [label for bit, label in COMPONENT_FLAGS.items() if bit != 32 and flags & bit]
        parts.append(detail)
        reasons.extend(f"第 {i} 项{label}" for label in detail)
    pairs = []
    for bit, (i, j) in PAIR_FLAGS.items():
        if point["pair_flags"] & bit:
            pairs.append([i, j])
            parts[i-1].append(f"寿命与第 {j} 项过于接近")
            parts[j-1].append(f"寿命与第 {i} 项过于接近")
            reasons.append(f"第 {i}、{j} 项寿命过于接近")
    if point["ill_conditioned"]:
        reasons.append("整体信息矩阵病态或非有限")
    if point["last_iteration"]:
        reasons.append("未收敛·末次迭代")
    if not show:
        reasons.append("附加诊断记录不能独立回放，主结果不受影响")
    point.update(reasons=reasons, component_reasons=parts, pairs=pairs)
    return point


def parameters(cfg, candidate):
    """Guard explicit diagnostic replay separately from accepted replay."""
    if (not candidate or not candidate.get("available") or candidate.get("status") not in (4, 5)
            or candidate.get("components") != cfg.components
            or sum(bool(candidate.get(k)) for k in
                   ("converged", "evaluation_only", "last_iteration")) != 1):
        raise ValueError("没有可回放的当前阶数候选")
    fields = [candidate.get(f"{key}_{i+1}") for key in ("amp", "tau")
              for i in range(cfg.components)]
    pars = np.asarray(fields+[candidate.get("background")], dtype=float)
    if not np.isfinite(pars).all() or np.any(pars[:-1] <= 0) or pars[-1] < 0:
        raise ValueError("候选参数缺失或不在数值域内")
    return pars[:cfg.components], pars[cfg.components:-1], pars[-1]
