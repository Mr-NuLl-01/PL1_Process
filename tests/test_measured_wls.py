"""Independent, synthetic checks of profiled B and the comparison objective."""
from dataclasses import replace
from unittest.mock import patch

import numpy as np
import pytest

from pl1 import fit
from pl1.fit import FitConfig, fit_map, fit_trace


def signal(order, background, n=320, t0=32):
    i = np.arange(n)-t0
    times = np.maximum(i, 0)*.16
    terms = [900*np.exp(-times/.85), 300*np.exp(-times/4.2), 125*np.exp(-times/16)]
    return np.where(i < 0, background, sum(terms[:order])+background)


def settings(**changes):
    template = FitConfig(.16, start=32, stop=308, components=2, rebin=4, max_iter=180,
                         loss="measured_wls")
    return replace(template, **changes)


@pytest.mark.parametrize("order", [1, 2, 3])
@pytest.mark.parametrize("background", [0., 3., None])
def test_exact_curves_and_replay_without_fabricated_component(order, background):
    true_b = 2.7 if background is None else background
    y = signal(order, true_b)
    cfg = settings(background=background, components=order, export_axis=True)
    actual = fit_trace(y, cfg)
    v = actual.values
    assert v["valid"] and "bic" not in v
    assert v["wls_reduced"] < 1.e-11 and v["quality"] < 1.e-8
    np.testing.assert_allclose(v["background"], true_b, atol=1e-6)
    for i, want in enumerate([.85, 4.2, 16.][:order], 1):
        np.testing.assert_allclose(v["tau_" + str(i)], want, rtol=1e-6)
    np.testing.assert_allclose(actual.fitted, actual.observed, atol=1.e-5)
    assert np.isfinite(v["tau_export_se"]) and v["tau_export_se"] > 0.
    without = fit_trace(y, replace(cfg, export_axis=False))
    assert "tau_export_int" not in without.values
    for key, value in without.values.items():
        assert value == v[key]


def test_zero_observations_remain_in_loss_and_poisson_diagnostic():
    rng = np.random.default_rng(94)
    y = rng.poisson(signal(1, .01)*.1)
    # Add zeros in parts of the signal with measurable model weight.
    y[[38, 42, 46]] = 0
    cfg = settings(rebin=1, components=1, background=.001)
    r = fit_trace(y, cfg)
    yy, mu = r.observed, r.fitted
    denom = len(yy)-2
    assert r.values["valid"] and np.sum(yy == 0) > len(yy)//2
    keep = yy > 0
    chi2 = ((yy-mu)**2/np.maximum(1., yy)).sum()
    ignored = ((yy[keep]-mu[keep])**2/yy[keep]).sum()
    assert chi2 > ignored + 1.
    dev = 2*((mu-yy).sum() + (yy[keep]*np.log(yy[keep]/mu[keep])).sum())
    np.testing.assert_allclose(chi2/denom, r.values["wls_reduced"], rtol=1.e-10)
    np.testing.assert_allclose(dev/denom, r.values["quality"], rtol=1.e-10)


@pytest.mark.parametrize("zero", [False, True])
def test_valid_disjoint_reference_is_one_additional_observation(zero):
    rng = np.random.default_rng(725)
    y = rng.poisson(signal(2, 2.))
    if zero:
        y[:24] = 0
    cfg = settings(background_start=0, background_stop=24, rebin=5)
    r = fit_trace(y, cfg)
    assert r.values["valid"]
    yy = np.r_[r.observed, y[:24].sum()]
    mu = np.r_[r.fitted, 24*r.values["background"]]
    # Last decay group has width 1 (not full width); reference has width 24.
    assert len(yy) == 57 and yy[-2] == y[307]
    objective = ((yy-mu)**2/np.maximum(yy, 1.)).sum()
    np.testing.assert_allclose(objective/(len(yy)-5), r.values["wls_reduced"], rtol=1.e-10)


def test_profile_of_intercept_and_link_to_original_score():
    widths = np.array([4., 4., 4., 1., 12.])
    sig = np.array([[20., 14., 6., .3, 0.], [23., 17., 7., .8, 0.]])
    obs = np.array([[29., 16., 9., 1., 18.], [18., 12., 0., 0., 0.]])
    jac = np.random.default_rng(7).normal(size=(2, 4, 5))
    mu, beta, part = fit._measured_profile(np, obs, sig, widths, jac)
    assert beta[0] > 0 and beta[1] == 0
    score = np.sum(widths*(obs-mu)/np.maximum(obs, 1.), axis=1)
    assert abs(score[0]) < 1e-12 and score[1] < 0
    np.testing.assert_allclose((part[0]*widths/np.maximum(obs[0],1.)).sum(1), 0., atol=1e-14)
    np.testing.assert_allclose(part[1], jac[1])
    for j in range(jac.shape[1]):
        plus = fit._measured_profile(np, obs, sig+1e-5*jac[:,j], widths)[0]
        minus = fit._measured_profile(np, obs, sig-1e-5*jac[:,j], widths)[0]
        np.testing.assert_allclose(part[:,j], (plus-minus)/2e-5, atol=1e-8)


@pytest.mark.parametrize("rebin", [1, 5, 8])
def test_native_sum_first_and_second_derivatives(rebin):
    cfg = settings(stop=291, rebin=rebin, components=3)
    grid = fit._grid(cfg, 320)
    theta = np.log([[400., 61., 30., .9, 5., 14., 2.]])
    def calc(th):
        return fit._model(np, th, grid.left, grid.widths, cfg, True, curvature=True)
    mu, jac, second = calc(theta)
    native = np.arange(grid.n)
    expected = 2.+sum(a*np.exp(-native*.16/tau) for a, tau in zip((400.,61.,30.), (.9,5.,14.)))
    np.testing.assert_allclose(mu[0], np.add.reduceat(expected,grid.left), rtol=1.e-12)
    for j in range(theta.size):
        dtheta = np.zeros_like(theta)
        dtheta[0,j] = 1.e-5
        yp, jp, _ = calc(theta+dtheta)
        ym, jm, _ = calc(theta-dtheta)
        np.testing.assert_allclose(jac[:,j], (yp-ym)/2e-5, atol=2.e-7, rtol=1.e-7)
        if 3 <= j < 6:
            np.testing.assert_allclose(second[:,j-3], (jp[:,j]-jm[:,j])/2e-5,
                                       atol=2.e-7, rtol=1.e-7)


def test_profile_newton_curvature_matches_numerical_score():
    cfg = settings(stop=291, rebin=5, background=0.)
    grid = fit._grid(cfg, 320)
    theta = np.log([[110., 26., .85, 6.]])
    mu = fit._model(np, theta, grid.left, grid.widths, cfg)
    y = mu + 3.7*grid.widths + .04*np.sin(grid.left)
    def loss_parts(th):
        m, raw, c = fit._model(np,th,grid.left,grid.widths,cfg,True,curvature=True)
        m, _, jac = fit._measured_profile(np,y,m,grid.widths,raw)
        score, info = fit._measured_normal(np,y,m,jac)
        return score, info, m, raw, c
    score, info, m, raw, c = loss_parts(theta)
    scale = np.sqrt(np.diagonal(info,axis1=1,axis2=2))
    mul = scale[:, :, None]*scale[:, None, :]
    h = fit._newton_step_matrix(np,y,m,raw,c,info/mul,scale,
                                np.zeros_like(score,dtype=bool),score/scale,cfg)
    assert np.max(abs(h-info/mul)) > 1.e-6
    d = np.eye(4)*1.e-5
    empirical = np.vstack([(loss_parts(theta-e)[0]-loss_parts(theta+e)[0])/2e-5 for e in d])
    np.testing.assert_allclose((h*mul)[0], empirical, rtol=2e-7, atol=2e-8)


def test_fit_rejects_invalid_order_choices_and_marks_uninformative_rows():
    y = signal(2, 1.)
    with pytest.raises(ValueError, match="BIC"):
        fit_trace(y, settings(model_choice="bic"))
    with pytest.raises(ValueError, match="measured_wls"):
        fit_trace(y, settings(loss="blend"))
    a = np.stack((y, y*0., y, y))
    a[2,130] = np.nan
    a[3,130] = -1
    maps = fit_map(a, settings(export_axis=True)).maps
    np.testing.assert_array_equal(maps["valid"], [True,False,False,False])
    for key in ("tau_export_int","origin_decades","tau_export_se","wls_reduced"):
        assert np.isnan(maps[key][1:]).all()
    with pytest.raises(fit.FitCancelled):
        fit_map(a, settings(), cancel=lambda: True)


@patch("pl1.fit.cuda_status", return_value=(False, "absent"))
def test_cpu_fallback_is_distinct_from_forced_cuda(_):
    y = signal(2,1.)
    auto = fit_trace(y,settings(backend="auto"))
    assert auto.backend == "cpu" and auto.values["valid"] and "absent" in auto.note
    with pytest.raises(RuntimeError, match="absent"):
        fit_trace(y,settings(backend="cuda"))


@pytest.mark.skipif(not fit.cuda_status()[0], reason="real CUDA device required")
def test_real_gpu_measured_projection():
    cfg = settings(components=3,export_axis=True)
    y = np.stack([signal(3,b) for b in (1.1,2.,3.)])
    c, g = fit_map(y,cfg), fit_map(y,replace(cfg,backend="cuda"))
    assert g.backend=="cuda" and g.maps["valid"].all()
    for key in ("tau_export_int","tau_int","tau_export_se","tau_3","background","wls_reduced"):
        np.testing.assert_allclose(c.maps[key],g.maps[key],rtol=5e-4,atol=5e-5)
