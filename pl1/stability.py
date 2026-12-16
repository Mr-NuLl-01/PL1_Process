"""Numerical initialization and advisory diagnostics for exponential tails.

All routines operate on host-side batches. The CPU and CUDA paths use the
same seeds and diagnostics, and solve the full observations on their backend.
"""
from __future__ import annotations

import numpy as np

LOG_SPREAD_WARNING = np.log(1.25)


def _wls_pairs(atoms, trial, weight, xx, xy, yy, width, target, free):
    """Profile all distinct double-exponential grid pairs in bounded tiles.

    The dot products are taken once per data row and atom pair. For a free
    background, project the exposure column out before the 2x2 solve and
    check the nonnegative boundary separately. Nonpositive signal amplitudes
    belong to lower-order faces, not the requested two-component interior.
    """
    n = len(weight)
    value = np.full(n, np.inf)
    params = np.zeros((n, 4+int(free)))
    if free:
        w = weight * width
        ww = (w * width).sum(axis=1, keepdims=True)
        wy = (w * target).sum(axis=1, keepdims=True)
        wx = w @ atoms.T
    first, second = np.triu_indices(len(trial), 1)
    # Limit temporary pair-by-time and pair-by-pixel products separately.
    block = max(1, min(262144 // len(width), 65536 // n))
    for start in range(0, len(first), block):
        i, j = first[start:start+block], second[start:start+block]
        gram = weight @ (atoms[i]*atoms[j]).T
        for intercept in ([False, True] if free else [False]):
            aa, ab, bb = xx[:, i], gram, xx[:, j]
            ay, by = xy[:, i], xy[:, j]
            base = yy[:, None]
            if intercept:
                wa, wb = wx[:, i], wx[:, j]
                aa, ab, bb = aa-wa*wa/ww, ab-wa*wb/ww, bb-wb*wb/ww
                ay, by, base = ay-wa*wy/ww, by-wb*wy/ww, base-wy*wy/ww
            det = aa*bb - ab*ab
            valid = (aa > 0) & (bb > 0) & (det > 1.e-12*aa*bb)
            denom = np.where(valid, det, 1.)
            a = (ay*bb - by*ab) / denom
            b = (by*aa - ay*ab) / denom
            valid &= (a > 0) & (b > 0)
            if intercept:
                bg = (wy-wa*a-wb*b) / ww
                valid &= bg > 0
            obj = np.where(valid, base-ay*a-by*b, np.inf)
            col = np.argmin(obj, axis=1)
            rows = np.flatnonzero(obj[np.arange(n), col] < value)
            ix = col[rows]
            value[rows] = obj[rows, ix]
            params[rows, :4] = np.column_stack((a[rows, ix], b[rows, ix],
                                                trial[i[ix]], trial[j[ix]]))
            if free:
                params[rows, 4] = bg[rows, ix] if intercept else 1.e-12
    return value, params


def _wls_single(atoms, trial, weight, xx, xy, yy, width, target, free, fixed, tau, best, p):
    """Eliminate retained terms and screen each one-lifetime replacement."""
    k = tau.shape[1]
    if free:
        fixed = np.concatenate((fixed, np.broadcast_to(width, (len(best), 1, len(width)))), axis=1)
    weighted = fixed * weight[:, None, :]
    gram = weighted @ fixed.swapaxes(1, 2)
    rhs = (weighted @ target[..., None])[..., 0]
    cross = weighted @ atoms.T
    value = best[:, p].copy()
    params = np.exp(best[:, :p])
    updated = np.zeros(len(best), dtype=bool)
    for i in range(k):
        for intercept in ([True, False] if free else [False]):
            # Eliminate the retained linear terms by Schur complement.
            cols = np.delete(np.arange(k+int(intercept)), i)
            g = gram[:, cols][:, :, cols]
            d, v = np.linalg.eigh(g)
            good = d[:, 0] > 1.e-12 * d[:, -1]
            inv = (v / np.where(good[:, None, None], d[:, None, :], 1.)) @ v.swapaxes(1, 2)
            h = rhs[:, cols]
            u = cross[:, cols]
            base = (inv @ h[..., None])[..., 0]
            proj = inv @ u
            norm = xx - (proj*u).sum(axis=1)
            score = xy - (base[:, :, None]*u).sum(axis=1)
            amp = score / np.maximum(norm, 1.e-100)
            coefs = base[:, :, None] - proj*amp[:, None, :]
            feasible = (good[:, None] & (norm > 1.e-12*xx) & (amp > 0)
                        & (coefs > 0).all(axis=1))
            obj = yy[:, None] - (base*h).sum(axis=1, keepdims=True) - score*amp
            obj = np.where(feasible, obj, np.inf)
            j = np.argmin(obj, axis=1)
            row = np.flatnonzero(obj[np.arange(len(best)), j] < value - 1.e-7)
            if not row.size:
                continue
            col = j[row]
            value[row] = obj[row, col]
            updated[row] = True
            params[row, i] = amp[row, col]
            params[row, k:2*k] = tau[row]
            params[row, k+i] = trial[col]
            if free:
                params[row, -1] = 1.e-12
            params[np.ix_(row, np.where(cols == k, 2*k, cols))] = coefs[row, :, col]
    return updated, params


def wls_swap(y, grid, cfg, reference, best, *, pair=False):
    """Search another WLS basin by replacing one or two lifetimes.

    At every trial, re-estimate *all* amplitudes and the intercept by
    weighted linear regression. Check both a free intercept and B=0.
    Skip rank-deficient or nonpositive-amplitude trials. This is only a
    search for improved feasible starts, not a lower-order model search.
    """
    k = cfg.components
    free = cfg.background is None
    tau = np.exp(best[:, k:2*k])
    width = grid.widths
    if reference is not None:
        y = np.column_stack((y, reference))
        width = np.r_[width, cfg.background_width]
    weight = 1./np.maximum(y, 1.)
    target = y if free else y - cfg.background * width

    def design(times):
        q = cfg.dt_ns / times[..., None]
        x = np.exp(-q*grid.left) * np.expm1(-q*grid.widths) / np.expm1(-q)
        if reference is not None:
            x = np.concatenate((x, np.zeros_like(x[..., :1])), axis=-1)
        return x

    # A shared logarithmic dictionary (about six trials per decade).
    size = int(np.clip(np.ceil((np.log(grid.hi)-np.log(grid.lo))*6/np.log(10)), 12, 36))
    trial = np.geomspace(grid.lo, grid.hi, size+2)[1:-1]
    atoms = design(trial)
    xx = weight @ (atoms*atoms).T
    xy = (weight * target) @ atoms.T
    yy = (weight * target * target).sum(axis=1)
    if pair:
        if k != 2:
            raise ValueError("The pair dictionary is for double-exponential fits only.")
        value, params = _wls_pairs(atoms, trial, weight, xx, xy, yy, width, target, free)
        updated = np.isfinite(value)
    else:
        updated, params = _wls_single(atoms, trial, weight, xx, xy, yy, width, target,
                                      free, design(tau), tau, best, grid.p)
    rows = np.flatnonzero(updated)
    if not rows.size:
        return None
    # Re-evaluate in count units to guard against cancellation in the
    # Schur complement on nearly collinear candidates.
    p = params[rows]
    mu = (p[:, :k, None]*design(p[:, k:2*k])).sum(axis=1)
    if free:
        mu += p[:, -1:] * width
    check = ((target[rows] - mu)**2 * weight[rows]).sum(axis=1)
    better = check < best[rows, grid.p] - 1.e-7
    if pair:
        # A coarse pair can slightly overestimate a competitive minimum.
        # Refine a distinct near solution using the same diagnostic scales.
        distance = np.abs(np.log(p[:, 2:4]) - np.sort(best[rows, 2:4], axis=1))
        better |= ((distance >= LOG_SPREAD_WARNING).all(axis=1)
                   & (check <= best[rows, grid.p] + 2.))
    if not better.any():
        return None
    return rows[better], np.log(p[better])


def pencil_seed(y, grid, cfg, reference):
    """Recover a restricted, positive seed from equal exposure blocks.

    Summing m consecutive native samples gives x_j = m B + Σ c_i r_i**j,
    r_i = exp(-m dt / τ_i). A difference removes a free B, multiplying each
    c_i by (1-r_i). Thus two shifted Hankel matrices are V diag(c) V.T
    and V diag(c*r) V.T, V[j,i] = r_i**j. Their generalized eigenvalues
    are r_i. A noisy set of blocks need not admit positive, distinct roots
    or weights. Discard such seeds, never discard observations from a fit.
    """
    k = cfg.components
    free = cfg.background is None
    blocks = 2*k + int(free)
    per = grid.n // (cfg.rebin * blocks)
    if not per:
        return None
    m = per * cfg.rebin
    x = y[:, :blocks*per].reshape(len(y), blocks, per).sum(axis=2)
    z = x[:, :-1] - x[:, 1:] if free else x - m*cfg.background
    rows = np.flatnonzero((z > 0).all(axis=1) & (np.diff(z, axis=1) < 0).all(axis=1))
    if not rows.size:
        return None
    ij = np.add.outer(np.arange(k), np.arange(k))
    scaled = z[rows] / z[rows, :1]
    d, v = np.linalg.eigh(scaled[:, ij])
    # Whiten only positive, numerically independent directions.
    keep = d[:, 0] > 1.e-11*d[:, -1]
    rows = rows[keep]
    if not rows.size:
        return None
    white = v[keep] / np.sqrt(d[keep, None, :])
    r = np.linalg.eigvalsh(white.swapaxes(1, 2) @ scaled[keep][:, ij+1] @ white)
    keep = ((r[:, 0] > 0) & (r[:, -1] < 1) &
            (np.diff(r, axis=1) > 1.e-7).all(axis=1))
    rows, r = rows[keep], r[keep]
    tau = -m*cfg.dt_ns / np.log(r)
    keep = (tau[:, 0] > grid.lo) & (tau[:, -1] < grid.hi)
    rows, r, tau = rows[keep], r[keep], tau[keep]
    if not rows.size:
        return None
    vand = r[:, None, :] ** np.arange(k)[None, :, None]
    weights = np.linalg.solve(vand, z[rows, :k, None])[..., 0]
    if free:
        weights /= 1-r
    amp = weights * (-np.expm1(-cfg.dt_ns/tau)) / (1-r)
    fields = [amp, tau]
    if free:
        bg = ((x[rows, 0]-weights.sum(axis=1))/m if reference is None
              else reference[rows]/cfg.background_width)
        fields.append(np.maximum(bg[:, None], 1.e-12))
    pars = np.column_stack(fields)
    keep = np.isfinite(pars).all(axis=1) & (amp > 0).all(axis=1)
    if not keep.any():
        return None
    return rows[keep], np.log(pars[keep])


class Starts:
    """Short-lived record of initializations, without storing per-bin data."""

    def __init__(self, k, p, *, ordered=False):
        self.k, self.p = k, p
        self.trials = []
        self.ordered = ordered

    def _lifetimes(self, result):
        values = result[:, self.k:2*self.k]
        return values.copy() if self.ordered else np.sort(values, axis=1)

    def add(self, rows, result):
        p = self.p
        log_tau = self._lifetimes(result)
        done = np.isfinite(result).all(axis=1) & (result[:, p+1] == 1)
        self.trials.append((rows, log_tau, result[:, p].copy(), done))

    def disagree(self, best):
        """Check the first set of converged solutions before adding retries."""
        reference = self._lifetimes(best)
        result = np.zeros(len(best), dtype=bool)
        for rows, log_tau, _, done in self.trials:
            distance = np.max(np.abs(log_tau - reference[rows]), axis=1)
            result[rows] |= done & (distance >= LOG_SPREAD_WARNING)
        return result

    def summarize(self, best, polished):
        """Compare lifetimes with the final optimum of the same order.

        Near means within 2 objective units, not a confidence set. An
        additive-intercept polish or face check continues a previously
        unfinished start and must not count as another initialization.
        """
        count = np.zeros(len(best), dtype=np.int16)
        near = polished.astype(np.int16)
        spread = np.zeros(len(best))
        optimum = self._lifetimes(best)
        for rows, log_tau, obj, done in self.trials:
            count[rows] += 1
            close = done & (obj <= best[rows, self.p] + 2.)
            near[rows] += close
            distance = np.max(np.abs(log_tau - optimum[rows]), axis=1)
            spread[rows] = np.maximum(spread[rows], np.where(close, distance, 0.))
        spread[near < 2] = 0.
        return dict(start_count=count, near_count=near, start_spread=spread)
