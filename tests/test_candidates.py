"""A side diagnostic must not suppress, duplicate or replace the numerical result."""
from dataclasses import replace
import json

import numpy as np
import pytest

from pl1 import fit


def decay(n=400):
    return .12 + 80*np.exp(-.1*np.arange(n)/4.)


@pytest.mark.parametrize("key", ["candidate_mask", "candidate_included", "last_iteration_mask"])
def test_diagnostic_categories_remain_binary(key):
    labels = fit.categories(key)
    assert set(labels) == {0, 1} and labels[0] != labels[1]


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
@pytest.mark.parametrize("bounds,bit", [(dict(tau_min_ns=6.), 1), (dict(tau_max_ns=2.), 2),
                                       (dict(amp_min=140.), 4), (dict(amp_max=50.), 8)])
def test_diagnostic_replay_matches_returned_estimates_and_short_group(loss, bounds, bit):
    y = decay(405)
    cfg = fit.FitConfig(.1, start=3, stop=399, rebin=7, background=.12, loss=loss, **bounds)
    result = fit.fit_map(y, cfg)
    point = fit.candidate_point(result.candidates)
    assert point["status"] == 4 and point["available"] and point["converged"]
    assert point["component_flags_1"] == bit and len(point["component_reasons"][0]) == 1
    assert point["components"] == 1 and not point["evaluation_only"]
    assert not any("se_" in k or k.endswith("_se") for k in result.candidates)
    json.dumps(point, allow_nan=False)
    official = fit.fit_trace(y, cfg)
    assert official.values["valid"] and official.values["status"] == 4
    assert np.isfinite(official.fitted).all() and official.values["tau_1"] == point["tau_1"]
    assert result.maps["tau_int"] == pytest.approx(point["tau_int"])
    assert result.maps["quality"] == point["quality"]
    replay = fit.replay_candidate(y, cfg, point)
    np.testing.assert_allclose(official.fitted, replay.fitted)
    native, groups, model = fit.candidate_components(len(y), cfg, point)
    x = np.arange(396)*.1
    prediction = point["amp_1"] * np.exp(-x/point["tau_1"])
    left = np.arange(0, 396, 7)
    assert np.isnan(native[:, :3]).all() and np.isnan(model[399:]).all()
    np.testing.assert_allclose(native[0, 3:399], prediction)
    np.testing.assert_allclose(groups[0], np.add.reduceat(prediction, left))
    np.testing.assert_allclose(replay.fitted, np.add.reduceat(.12+prediction, left))
    np.testing.assert_allclose(replay.observed, np.add.reduceat(y[3:399], left))
    np.testing.assert_allclose(replay.residual, replay.observed-replay.fitted)
    obs, mu = replay.observed, replay.fitted
    dev = 2*(mu-obs+obs*np.log(obs/mu)).sum()
    assert point["quality"] == pytest.approx(dev/(len(obs)-2))
    if loss == "measured_wls":
        wls = ((mu-obs)**2/np.maximum(obs, 1.)).sum()
        assert point["wls_reduced"] == pytest.approx(wls/(len(obs)-2))
    else:
        assert "wls_reduced" not in point
    assert result.maps["amp_1"] == point["amp_1"] and result.maps["valid"]


def test_unfinished_bound_exposes_last_iterate_without_changing_status():
    y = decay()
    cfg = fit.FitConfig(.1, tau_max_ns=1.5, max_iter=1)
    result = fit.fit_map(y, cfg)
    p = fit.candidate_point(result.candidates)
    assert p["status"] == 4 and p["available"] and not p["converged"]
    assert p["component_flags_1"] == 2 and "未收敛·末次迭代" in p["reasons"]
    assert p["last_iteration"] and not p["evaluation_only"]
    assert result.maps["valid"] and not result.maps["converged"]
    assert result.maps["tau_1"] == p["tau_1"] and np.isfinite(fit.fit_trace(y, cfg).fitted).all()
    replay = fit.replay_candidate(y, cfg, p)
    expected = p["background"] + p["amp_1"]*np.exp(-np.arange(len(y))*.1/p["tau_1"])
    np.testing.assert_allclose(replay.fitted, expected)
    native, grouped, model = fit.candidate_components(len(y), cfg, p)
    np.testing.assert_allclose(model, expected)
    np.testing.assert_allclose(native, grouped)
    with pytest.raises(ValueError):
        fit.replay_candidate(y, cfg, dict(p, last_iteration=False))
    with pytest.raises(ValueError):
        fit.candidate_components(len(y), cfg, dict(p, converged=True))


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_finite_degenerate_last_iteration_and_nonfinite_input(loss):
    cfg = fit.FitConfig(.1, components=2, tau_init=(2., 2.), tau_fix=(True, True),
                        amp_init=(50., 20.), max_iter=1, background=.12, loss=loss)
    y = decay()
    data = np.stack([y, y])
    data[1, 150] = np.nan
    result = fit.fit_map(data, cfg)
    assert result.maps["status"].tolist() == [5, 2]
    assert result.maps["valid"].tolist() == [True, False]
    assert result.maps["used_components"].tolist() == [2,0]
    assert result.candidates["last_iteration"].tolist() == [True, False]
    p = fit.candidate_point(result.candidates, 0)
    assert p["available"] and not p["converged"] and p["pairs"] == [[1, 2]]
    assert "未收敛·末次迭代" in p["reasons"]
    assert np.isfinite(fit.replay_candidate(y, cfg, p).fitted).all()
    assert fit.candidate_point(result.candidates, 1) is None


def test_rejection_without_solve_and_ordinary_failures_have_no_candidate():
    y = decay()
    cfg = fit.FitConfig(.1)
    for counts, control, expected in [
        (y, cfg, 0), (y*0, cfg, 1), (y-10., cfg, 2), (y*0+5, cfg, 0),
        (y, replace(cfg, tau_init=(900.,)), 4), (y, replace(cfg, max_iter=1), 6),
    ]:
        result = fit.fit_map(counts, control)
        assert result.maps["status"] == expected
        assert fit.candidate_point(result.candidates) is None
    assert fit.candidate_point(fit.MapResult({}, "cpu", "").candidates) is None


def test_manual_row_identity_and_concurrent_pair_and_area_reasons():
    taus = (6.1, .8, 6.)
    amps = (30., 500., 1.e-5)
    cfg = fit.FitConfig(.1, components=3, background=.12, tau_init=taus, amp_init=amps,
                        tau_fix=(True,)*3, amp_fix=(True,)*3, rebin=3)
    signal = np.array(amps)[:, None] * np.exp(-.1*np.arange(320)/np.array(taus)[:, None])
    y = .12 + signal.sum(axis=0)
    result = fit.fit_map(y, cfg)
    p = fit.candidate_point(result.candidates)
    assert p["available"] and p["evaluation_only"] and not p["converged"] and not p["last_iteration"]
    assert p["status"] == 5 and p["pairs"] == [[1, 3]] and p["pair_flags"] == 2
    assert p["component_flags_1"] == 32 and p["component_flags_2"] == 0
    assert p["component_flags_3"] == 32 | 16 and len(p["component_reasons"][2]) == 2
    for i in (1, 2, 3):
        assert p[f"tau_{i}"] == taus[i-1] and p[f"amp_{i}"] == amps[i-1]
        assert p[f"window_fraction_{i}"] == pytest.approx(signal[i-1].sum()/signal.sum())
    np.testing.assert_allclose(fit.candidate_components(len(y), cfg, p)[0], signal)
    assert result.maps["used_components"] == 3 and result.maps["valid"]
    np.testing.assert_array_equal([result.maps[f"tau_{j}"] for j in (1,2,3)], taus)


def test_information_matrix_alone_never_blames_individual_components():
    # All three terms are interior, separated and of appreciable area.
    t = np.arange(240)*.1
    a = np.array([89.73643083, 125.89773411, 66.7667853])
    tau = np.array([2.45161053, 2.60615745, 4.49534114])
    y = 5+(a[:, None]*np.exp(-t/tau[:, None])).sum(axis=0)
    cfg = fit.FitConfig(.1, components=3, tau_min_ns=1., tau_max_ns=6.5, rebin=3, background=5.)
    result = fit.fit_map(y, cfg)
    p = fit.candidate_point(result.candidates)
    assert p["status"] == 5 and p["available"] and p["ill_conditioned"]
    assert p["component_reasons"] == [[], [], []] and not p["pairs"]
    assert len(p["reasons"]) == 1 and result.maps["info_min_eigen"] < 1.e-11
    assert p["tau_1"] < p["tau_2"] < p["tau_3"]


def test_bic_never_assigns_a_lower_order_to_a_rejected_candidate():
    y = decay()
    cfg = fit.FitConfig(.1, components=2, model_choice="bic")
    good = fit.fit_map(y, cfg)
    assert good.maps["used_components"] == 1 and good.maps["requested_status"] == 5
    assert fit.candidate_point(good.candidates) is None
    limited = replace(cfg, background=.12, tau_max_ns=1.5)
    mixed = np.stack((y*0, y, .12+100*np.exp(-np.arange(len(y))/6.)))[None, :, :]
    result = fit.fit_map(mixed, limited)
    assert all(x.shape == (1, 3) for x in result.candidates.values())
    assert fit.candidate_point(result.candidates, (0, 0)) is None
    assert fit.candidate_point(result.candidates, (0, 2)) is None
    # The selected BIC result must not borrow a rejected higher order's
    # parameter or side record. Inspect the requested two-term fit explicitly.
    assert fit.candidate_point(result.candidates, (0,1)) is None
    strict = fit.fit_map(y, replace(limited, model_choice="strict"))
    p = fit.candidate_point(strict.candidates)
    assert p["components"] == 2 and p["status"] == 4 and p["available"]
    assert p["component_flags_1"] == p["component_flags_2"] == 34
    assert p["ill_conditioned"] and p["pairs"] == [[1, 2]]
    assert result.maps["used_components"][0, 1] == 1
    assert result.maps["bic_1"][0,1] < result.maps["bic_2"][0,1]
    assert result.maps["tau_int"][0, 1] == pytest.approx(1.5)
    assert np.isnan(result.maps["tau_2"][0,1]) and np.isfinite(strict.maps["tau_2"])
    with pytest.raises(ValueError):
        fit.replay_candidate(y, replace(limited, components=1), p)
    with pytest.raises(ValueError):
        fit.replay_candidate(y, limited, dict(p, tau_1=np.nan))


def test_legacy_run_is_unchanged_with_and_without_the_optional_side_arrays():
    data = np.stack([decay(), decay()*0, decay()*1.2])
    cfg = fit.FitConfig(.1, components=2, background=.12, tau_max_ns=1.5)
    grid = fit._grid(cfg, data.shape[-1])
    plain = fit._run(data, cfg, grid, np, None, None)
    records = fit.empty_candidates(3, cfg)
    current = fit._run(data, cfg, grid, np, None, None, candidates=records)
    assert current.keys() == plain.keys() and records["available"].any()
    for key in plain:
        np.testing.assert_array_equal(plain[key], current[key])


def test_independent_peak_buckets_and_explicit_display_mask():
    from pl1.analysis import Analysis, make_settings
    from pl1.reader import Dataset
    t = np.arange(256)*.1
    data = np.zeros((1, 1, 3, len(t)), dtype=np.uint16)
    for i, (start, tau) in enumerate([(5, 4.), (18, .65)]):
        data[0, 0, i, start:] = np.rint(2 + 250*np.exp(-t[:len(t)-start]/tau))
    work = Analysis(Dataset(data, t, .1, ["Synthetic"], {}))
    cfg = make_settings(work.dataset, dict(components=1, tau_max_ns=1.5, backend="cpu",
                                           background=2., gate_mode="raw_peak", rebin=5))
    run = work.run(cfg)
    base = run.result.maps
    assert base["status"].tolist() == [[4, 0, 1]]
    assert not base["candidate_mask"].any()
    np.testing.assert_array_equal(base["valid"], [[True, True, False]])
    displayed = run.with_candidates(True)
    assert displayed is run and base["tau_1"][0, 0] == pytest.approx(1.5)
    assert np.isnan(displayed.result.maps["tau_1"][0, 2])
    for name in ("status", "valid", "reliability", "tau_se_1"):
        np.testing.assert_array_equal(displayed.result.maps[name], base[name])
    for i in range(3):
        point = dict(x=i, y=0)
        live = work.point(point, cfg)
        for view in (run, displayed, displayed.with_candidates(False)):
            stored = work.map_point(point, view)
            assert stored["candidate"] == live["candidate"]
            assert stored["values"] == live["values"] and stored["model"] == live["model"]
