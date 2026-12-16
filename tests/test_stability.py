"""Synthetic count experiments. No instrument files or reference software."""

from dataclasses import replace

import numpy as np
import pytest

from pl1 import fit, stability


@pytest.mark.parametrize("invalid", [True, False, np.bool_(True), "1.0", -1., 0., np.nan, np.inf])
@pytest.mark.parametrize("name", ["tau_min_ns", "tau_max_ns"])
def test_finite_strictly_positive_bounds(name, invalid):
    with pytest.raises(ValueError, match="寿命范围"):
        fit.fit_trace(np.ones(100), fit.FitConfig(.1, **{name: invalid}))


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
@pytest.mark.parametrize("amps,taus,bg", [
    ([2416., 56.], [3.67, 5.21], 5.),
    ([20., 70., 380.], [1.28, 2.64, 5.10], None),
])
def test_positive_restricted_mixtures_and_short_group(loss, amps, taus, bg):
    # These overlapping mixtures stalled with moment and duration seeds.
    # A large relative SE is still expected even for a noiseless input.
    cfg = fit.FitConfig(.1, components=len(amps), rebin=3, loss=loss, background=bg,
                        tau_min_ns=1., tau_max_ns=6.5)
    t = np.arange(241) * .1
    signals = np.asarray(amps)[:, None] * np.exp(-t/np.asarray(taus)[:, None])
    y = signals.sum(axis=0) + 5.
    point = fit.fit_trace(y, cfg)
    v = point.values
    assert v["valid"] and v["converged"]
    assert v["start_count"] >= 3 and 0 < v["near_count"] <= v["start_count"]
    assert v["warning_flags"] & 1 and v["reliability"] == 1
    np.testing.assert_allclose(point.fitted, np.add.reduceat(y, np.arange(0, 241, 3)), rtol=1.e-6)
    assert v["background"] == pytest.approx(5., abs=1.e-6)
    for j, tau in enumerate(taus, 1):
        assert v[f"tau_{j}"] == pytest.approx(tau, rel=2.e-6)
        assert v[f"window_fraction_{j}"] == pytest.approx(signals[j-1].sum()/signals.sum())
    if bg is not None:
        assert v["slow_bg_corr"] == 0.


def test_slow_tail_local_covariance_and_fixed_background():
    t = .1*np.arange(101)
    y = 2. + 500*np.exp(-t/21.)
    cfg = fit.FitConfig(.1, rebin=3)
    point = fit.fit_trace(y, cfg)
    v = point.values
    assert v["converged"] and v["valid"] and v["reliability"] == 1
    assert v["tau_1"] == pytest.approx(21., rel=1.e-6)
    assert v["warning_flags"] == 1 | 2 | 16
    # Independent native derivatives in linear coordinates for A, tau, B.
    e = np.exp(-t/21.)
    jac = np.column_stack((e, 500*e*t/21.**2, np.ones_like(t)))
    j = np.add.reduceat(jac, np.arange(0, 101, 3), axis=0)
    info = j.T @ (j/point.observed[:, None])
    cov = np.linalg.inv(info)
    rho = cov[1, 2] / np.sqrt(cov[1, 1]*cov[2, 2])
    assert v["slow_bg_corr"] == pytest.approx(rho, rel=1.e-7)
    assert v["max_relative_se"] == pytest.approx(np.sqrt(cov[1, 1])/21., rel=1.e-6)
    assert v["info_min_eigen"] > 0.
    fixed = fit.fit_trace(y, replace(cfg, background=2.)).values
    assert fixed["valid"] and fixed["slow_bg_corr"] == 0.
    assert fixed["max_relative_se"] < v["max_relative_se"]
    assert fixed["warning_flags"] == 16


def test_reference_and_partial_group_are_not_extra_time_blocks():
    t = .12*np.arange(247)
    y = np.r_[7. * np.ones(9), 7. + 300*np.exp(-t/1.2) + 35*np.exp(-t/6.5)]
    cfg = fit.FitConfig(.12, start=9, components=2, rebin=4,
                        background_start=0, background_stop=9)
    g = fit._grid(cfg, len(y))
    grouped = fit._bin(y, g, cfg)
    trials = np.stack((grouped, 0.*grouped, grouped))
    trials[-1, -1] += 1.e4
    rows, params = stability.pencil_seed(trials, g, cfg, np.full(3, 63.))
    np.testing.assert_array_equal(rows, [0, 2])
    np.testing.assert_allclose(np.exp(params), [[300, 35, 1.2, 6.5, 7]]*2, rtol=2.e-6)
    point = fit.fit_trace(y, cfg)
    assert point.values["valid"] and point.observed[-1] == pytest.approx(y[-3:].sum())
    np.testing.assert_allclose(point.fitted, grouped, rtol=1.e-6)


def test_convergence_is_distinct_from_validity_and_reliability():
    t = .1*np.arange(400)
    y = .12 + 80*np.exp(-t/4.)
    cfg = fit.FitConfig(.1, background=.12, tau_max_ns=1.5)
    maps = fit.fit_map(np.stack([y, y*0]), cfg).maps
    np.testing.assert_array_equal(maps["converged"], [True, False])
    np.testing.assert_array_equal(maps["status"], [4, 1])
    np.testing.assert_array_equal(maps["valid"], [True, False])
    np.testing.assert_array_equal(maps["reliability"], [1, 0])
    assert maps["tau_int"][0] == pytest.approx(1.5)
    assert maps["start_count"][1] == 0 and np.isnan(maps["tau_int"][1])
    ok = fit.fit_trace(y, replace(cfg, tau_max_ns=12.)).values
    assert ok["valid"] and ok["reliability"] == 2 and ok["warning_flags"] == 0


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_converged_but_nearly_singular_mixture_stays_visible(loss):
    t = np.arange(240)*.1
    amp = np.array([89.73643083, 125.89773411, 66.7667853])
    tau = np.array([2.45161053, 2.60615745, 4.49534114])
    y = 5 + (amp[:, None]*np.exp(-t/tau[:, None])).sum(axis=0)
    cfg = fit.FitConfig(.1, components=3, loss=loss, background=5., rebin=3,
                        tau_min_ns=1., tau_max_ns=6.5)
    point = fit.fit_trace(y, cfg)
    v = point.values
    assert v["converged"] and v["info_min_eigen"] < 1.e-11
    assert v["status"] == 5 and v["valid"] and v["reliability"] == 1
    assert sum(v[f"window_fraction_{i}"] for i in range(1,4)) == pytest.approx(1.)
    np.testing.assert_allclose(point.observed, np.add.reduceat(y, np.arange(0, len(y), 3)))
    assert np.isfinite(point.fitted).all()


def test_multistart_near_minima_and_same_window_bic_replay():
    t = np.arange(180)*.08
    y = np.random.default_rng(665).poisson(.4+12*np.exp(-t/3)+20*np.exp(-t/.5),
                                          size=(58, 180))[-1]
    cfg = fit.FitConfig(.08, components=3, rebin=3)
    strict = fit.fit_trace(y, cfg).values
    assert strict["valid"] and strict["near_count"] >= 2
    assert strict["start_spread"] >= np.log(1.25) and strict["warning_flags"] & 4
    choice = replace(cfg, components=2, model_choice="bic")
    m = fit.fit_map(np.stack([y, y*0]), choice).maps
    stored = {key: arr[0].item() for key, arr in m.items()}
    replay = fit.replay_trace(y, choice, stored, "cpu")
    point = fit.fit_trace(y, choice)
    for key in stored:
        np.testing.assert_allclose(point.values[key], stored[key], equal_nan=True)
    np.testing.assert_allclose(point.fitted, replay.fitted)
    assert stored["used_components"] == 1 and 0 < stored["bic_gap"] < 2
    assert stored["warning_flags"] & 8 and stored["reliability"] == 1
    assert stored["window_fraction_1"] == 1. and np.isnan(stored["window_fraction_2"])
    assert np.isnan(m["window_fraction_1"][1]) and m["reliability"][1] == 0
    assert m["near_count"][1] == m["start_count"][1] == 0


def test_single_surviving_order_has_no_invented_bic_gap():
    y = np.exp(-np.arange(8)*.2/.4)*1000 + 5
    cfg = fit.FitConfig(.2, components=2, model_choice="bic", stop=5)
    v = fit.fit_trace(y, cfg).values
    assert v["valid"] and v["requested_status"] == 11 and np.isnan(v["bic_gap"])
    assert v["warning_flags"] & 32 and v["reliability"] == 1


def _shoulder(seed, index):
    # Delayed shoulders deliberately violate the double-exponential model.
    # Check optimization on unchanged measured weights, not physical recovery.
    rng = np.random.default_rng(seed)
    t = np.arange(180)*.1
    amp = rng.uniform(0, 30, (512, 1))
    height = rng.uniform(2, 18, (512, 1))
    center = rng.uniform(.4, 3, (512, 1))
    return rng.poisson(.8 + 15*np.exp(-t/4) + amp*np.exp(-t/.22)
                       + height*np.exp(-((t-center)/.45)**2))[index]


def test_wls_can_escape_two_agreeing_local_minima():
    y = _shoulder(5151, 453)
    cfg = fit.FitConfig(.1, components=2, rebin=2, loss="measured_wls")
    g = fit._grid(cfg, len(y))
    obs = y.reshape(1, -1, 2).sum(axis=2).astype(float)
    local = []
    for scales, fractions in fit._SEEDS[2]:
        seed = fit._seed(obs, g, cfg, scales, fractions)
        result = fit._solve_batch(np, obs, seed, g, cfg, None)[0]
        assert result[g.p+1] == 1
        local.append(result[g.p])
    assert abs(local[0] - local[1]) < 1.e-6
    point = fit.fit_trace(y, cfg)
    assert point.values["valid"] and point.values["start_count"] >= 3
    objective = ((obs-point.fitted)**2/np.maximum(obs, 1.)).sum()
    assert objective < min(local) - 2.
    assert point.values["wls_reduced"] == pytest.approx(objective/(obs.size-g.p))


def test_wls_improvement_requires_two_lifetimes_to_move_together():
    y = _shoulder(8272, 268)
    cfg = fit.FitConfig(.1, components=2, rebin=2, loss="measured_wls", background=.8)
    g = fit._grid(cfg, len(y))
    obs = y.reshape(1, -1, 2).sum(axis=2).astype(float)
    initial = []
    for scales, fractions in fit._SEEDS[2]:
        seed = fit._seed(obs, g, cfg, scales, fractions)
        initial.append(fit._solve_batch(np, obs, seed, g, cfg, None))
    np.testing.assert_allclose(initial[0][:, :5], initial[1][:, :5], rtol=1.e-6)
    assert stability.wls_swap(obs, g, cfg, None, initial[0]) is None
    rows, candidate = stability.wls_swap(obs, g, cfg, None, initial[0], pair=True)
    assert rows.tolist() == [0]
    a, b, t1, t2 = np.exp(candidate[0])
    t = .1*np.arange(len(y))
    predicted = (.8 + a*np.exp(-t/t1) + b*np.exp(-t/t2)).reshape(-1, 2).sum(axis=1)
    objective = ((predicted-obs)**2 / np.maximum(obs, 1.)).sum()
    assert objective < initial[0][0, g.p] - 5.
    v = fit.fit_trace(y, cfg).values
    assert v["valid"] and v["background"] == .8 and v["start_count"] >= 3
    assert v["wls_reduced"]*(obs.size-g.p) < objective


@pytest.mark.parametrize("pair", [False, True])
@pytest.mark.parametrize("mode", ["fixed", "joint", "reference"])
def test_wls_replacement_profiles_positive_amplitudes_and_actual_exposures(mode, pair):
    t = np.arange(241)*.1
    y = np.r_[np.full(12, 4.), 4. + 150*np.exp(-t/.5) + 40*np.exp(-t/4)]
    cfg = fit.FitConfig(.1, start=12, components=2, rebin=3, loss="measured_wls",
                        background=4. if mode == "fixed" else None)
    ref = None
    if mode == "reference":
        cfg = replace(cfg, background_start=0, background_stop=12)
        ref = np.array([48.])
    g = fit._grid(cfg, len(y))
    obs = fit._bin(y[None, :], g, cfg)
    bad = [35., 35., 2., 4.] + ([] if mode == "fixed" else [4.])
    mu = 4. + 35*np.exp(-t/2) + 35*np.exp(-t/4)
    obj = ((obs-np.add.reduceat(mu, g.left))**2/np.maximum(obs, 1.)).sum()
    rows, seeds = stability.wls_swap(obs, g, cfg, ref, np.r_[np.log(bad), obj][None, :], pair=pair)
    assert rows.tolist() == [0]
    p = np.exp(seeds[0])
    basis = np.exp(-t[:, None]/p[2:4])
    design = np.add.reduceat(basis, g.left, axis=0)
    target = obs[0] - 4*g.widths if mode == "fixed" else obs[0]
    if mode != "fixed":
        design = np.column_stack((design, g.widths))
    if mode == "reference":
        design = np.vstack([design, [0., 0., 12.]])
        target = np.r_[target, ref]
    std = np.sqrt(np.maximum(obs[0] if ref is None else np.r_[obs[0], ref], 1.))
    beta = np.linalg.lstsq(design/std[:, None], target/std, rcond=None)[0]
    assert (beta > 0).all()
    np.testing.assert_allclose(np.r_[p[:2], p[4:]], beta, rtol=1.e-8)
    assert (((target - design @ beta)/std)**2).sum() < obj
