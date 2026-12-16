"""Synthetic conditional fits, with independent count and covariance checks."""
from dataclasses import replace

import numpy as np
import pytest

from pl1 import fit


def mixture(k=3, n=301, bg=1.5):
    tau = np.array([7., 2., .4])[:k]
    amp = np.array([40., 160., 500.])[:k]
    t = .1*np.arange(n)
    return bg + amp @ np.exp(-t/tau[:, None]), amp, tau


@pytest.mark.parametrize("option", [
    dict(tau_init=[1., 2.]), dict(amp_init=(1.,)), dict(tau_fix=(1, 0)),
    dict(amp_fix=(False, True)), dict(tau_init=(1., None), tau_fix=(False, True)),
    dict(amp_init=(0., 1.)), dict(tau_init=(-1., 3.)), dict(amp_init=(True, 2.)),
    dict(tau_init=(np.inf, None)), dict(amp_init=(None, np.nan)),
    dict(tau_init=(2., 3.), tau_min_ns=2.), dict(tau_init=(2., 3.), tau_max_ns=3.),
    dict(amp_init=(3., None), amp_max=3.), dict(amp_init=(3., None), amp_min=4.),
    dict(amp_min=-1.), dict(amp_min=2., amp_max=2.), dict(amp_max=np.inf),
    dict(amp_init=(10., None), model_choice="bic"), dict(amp_min=1., export_axis=True),
    dict(tau_init=(.05, None), rebin=4, bounds_policy="legacy"),
    dict(tau_init=(.04, None), rebin=4, bounds_policy="wide"),
    dict(bounds_policy="unknown"), dict(min_counts=False), dict(min_counts=np.nan),
])
def test_invalid_inputs_are_never_clipped_or_ignored(option):
    c = fit.FitConfig(.1, components=2, **option)
    with pytest.raises(ValueError):
        fit.validate_parameters(c)
    with pytest.raises(ValueError):
        fit.fit_trace(mixture()[0], c)


def test_blank_rows_do_not_change_automatic_model_selection():
    y, _, _ = mixture(2)
    c = fit.FitConfig(.1, components=2, rebin=3, model_choice="bic")
    blank = replace(c, amp_init=(None, None), tau_init=(None, None),
                    amp_fix=(False, False), tau_fix=(False, False))
    assert not blank.manual_parameters
    a, b = fit.fit_map(y, c).maps, fit.fit_map(y, blank).maps
    assert a.keys() == b.keys() and "evaluation_only" not in a
    for key in a:
        np.testing.assert_equal(a[key], b[key])


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
@pytest.mark.parametrize("k", [1, 2, 3])
def test_free_initial_values_are_real_starts_and_stay_in_row_order(k, loss):
    y, amp, tau = mixture(k)
    c = fit.FitConfig(.1, components=k, rebin=3, loss=loss, background=1.5,
                      tau_init=tuple(.9*tau), amp_init=tuple(1.1*amp))
    # With one iteration and no alternate automatic starts, only the
    # exact supplied solution begins at the stationary point.
    limited = replace(c, max_iter=1)
    early = fit.fit_trace(y, limited)
    exact = fit.fit_trace(y, replace(limited, amp_init=tuple(amp), tau_init=tuple(tau)))
    assert early.values["valid"] and early.values["status"] == 6
    assert not early.values["converged"] and np.isfinite(early.fitted).all()
    np.testing.assert_allclose(early.residual, early.observed-early.fitted)
    assert exact.values["valid"] and exact.values["start_count"] == 1
    result = fit.fit_trace(y, c)
    v = result.values
    assert v["valid"] and v["converged"] and not v["evaluation_only"]
    assert v["free_parameters"] == 2*k and v["dof"] == 101-2*k
    for i, (a, t) in enumerate(zip(amp, tau), 1):
        assert v[f"amp_{i}"] == pytest.approx(a, rel=1.e-5)
        assert v[f"tau_{i}"] == pytest.approx(t, rel=1.e-5)
        assert v[f"amp_se_{i}"] > 0 and v[f"tau_se_{i}"] > 0
    assert np.isnan(v["background_se"])


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_incorrect_fixed_tau_gives_conditional_not_unconstrained_amplitude(loss):
    t = np.arange(179)*.1
    y = 200*np.exp(-t/4.)
    c = fit.FitConfig(.1, rebin=4, loss=loss, background=0., tau_init=(2.7,), tau_fix=(True,))
    result = fit.fit_trace(y, c)
    v = result.values
    x = np.add.reduceat(np.exp(-t/2.7), np.arange(0, 179, 4))
    obs = result.observed
    w = 1/np.maximum(obs, 1.)
    expected = obs.sum()/x.sum() if loss == "poisson" else (obs*w)@x/((x*w)@x)
    assert v["valid"] and v["tau_1"] == 2.7 and v["amp_1"] == pytest.approx(expected)
    assert np.isnan(v["tau_se_1"]) and np.isnan(v["max_relative_se"])
    assert v["dof"] == len(obs)-1 and v["free_parameters"] == 1
    mu = x*expected
    dev = 2 * (mu - obs + obs*np.log(obs/mu)).sum()
    assert v["quality"] == pytest.approx(dev/(len(obs)-1))
    if loss == "poisson":
        assert v["bic"] == pytest.approx(dev+np.log(len(obs)))
    else:
        assert v["wls_reduced"] == pytest.approx(w@((obs-mu)**2)/(len(obs)-1))


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_partial_manual_with_dark_reference_reduced_information(loss):
    y, amp, tau = mixture(2)
    raw = np.r_[np.full(20, 1.5), y]
    c = fit.FitConfig(.1, start=20, components=2, rebin=4, loss=loss,
                      tau_init=(7., None), tau_fix=(True, False),
                      amp_init=(None, 160.), amp_fix=(False, True),
                      background_start=0, background_stop=20)
    p = fit.fit_trace(raw, c)
    v = p.values
    assert v["valid"] and v["tau_1"] == 7. and v["amp_2"] == 160.
    assert np.isnan(v["tau_se_1"]) and np.isnan(v["amp_se_2"])
    assert v["free_parameters"] == 3 and v["dof"] == len(p.observed)+1-3
    assert v["tau_2"] == pytest.approx(2.) and v["amp_1"] == pytest.approx(40.)
    # Derivatives in linear coordinates with columns A1, tau2, B.
    t = .1*np.arange(len(y))
    native = np.column_stack((np.exp(-t/tau[0]), amp[1]*np.exp(-t/tau[1])*t/tau[1]**2,
                              np.ones(len(y))))
    j = np.vstack((np.add.reduceat(native, np.arange(0, len(y), 4), axis=0), [0., 0., 20.]))
    var = np.r_[p.observed, 30.]
    cov = np.linalg.inv(j.T @ (j/var[:, None]))
    np.testing.assert_allclose([v["amp_se_1"], v["tau_se_2"], v["background_se"]],
                               np.sqrt(np.diag(cov)), rtol=1.e-5)
    assert v["max_relative_se"] == pytest.approx(v["tau_se_2"]/v["tau_2"])
    assert abs(v["slow_bg_corr"]) < 1.e-10


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_fixed_amplitude_rows_with_automatic_lifetimes_and_map_replay(loss):
    y, amp, tau = mixture()
    cfg = fit.FitConfig(.1, components=3, rebin=3, loss=loss,
                        amp_init=tuple(amp), amp_fix=(True,)*3)
    arr = np.stack([y, y+.5, np.zeros_like(y)])
    maps = fit.fit_map(arr, cfg).maps
    assert maps["status"].tolist() == [0, 0, 1]
    np.testing.assert_allclose(maps["background"][:2], [1.5, 2.], atol=2.e-5)
    for i, (a, t) in enumerate(zip(amp, tau), 1):
        np.testing.assert_equal(maps[f"amp_{i}"][:2], a)
        assert np.isnan(maps[f"amp_se_{i}"]).all()
        np.testing.assert_allclose(maps[f"tau_{i}"][:2], t, rtol=2.e-5)
    for row in range(3):
        values = {name: data[row].item() for name, data in maps.items()}
        replay = fit.replay_trace(arr[row], cfg, values, "cpu")
        point = fit.fit_trace(arr[row], cfg)
        np.testing.assert_allclose(replay.fitted, point.fitted, rtol=1.e-6)
        if row < 2:
            native, grouped, model = fit.trace_components(len(y), cfg, values)
            np.testing.assert_allclose(native[:, 0], amp)
            np.testing.assert_allclose(grouped.sum(axis=0) + np.r_[np.full(100, 3.), 1.] *
                                       values["background"], replay.fitted)
            np.testing.assert_allclose(model, arr[row], rtol=2.e-6)
        else:
            assert values["used_components"] == 0 and np.isnan(replay.fitted).all()


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_all_fixed_is_an_evaluation_and_only_background_can_be_free(loss):
    y, amp, tau = mixture(2)
    cfg = fit.FitConfig(.1, components=2, rebin=3, loss=loss, background=1.,
                        amp_init=tuple(amp), amp_fix=(True, True),
                        tau_init=tuple(tau), tau_fix=(True, True))
    q = fit.fit_trace(y, cfg)
    v = q.values
    assert cfg.minimum_groups == 1 and v["free_parameters"] == 0 and v["dof"] == len(q.fitted)
    assert v["evaluation_only"] and v["valid"] and not v["converged"]
    assert v["start_count"] == v["near_count"] == 0 and np.isnan(v["info_min_eigen"])
    assert v["background"] == 1. and v["quality"] > 0.
    np.testing.assert_allclose(q.fitted, np.add.reduceat(y-.5, np.arange(0, len(y), 3)))
    single = fit.fit_trace(y, replace(cfg, background=None)).values
    assert single["valid"] and not single["evaluation_only"] and single["converged"]
    assert single["background"] == pytest.approx(1.5) and single["background_se"] > 0
    assert single["free_parameters"] == 1 and single["dof"] == len(q.fitted)-1


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_bounds_and_collapse_do_not_fabricate_a_lower_order(loss):
    y, _, _ = mixture(2)
    cfg = fit.FitConfig(.1, components=2, rebin=3, loss=loss, background=1.5)
    for kwargs, status in [(dict(amp_max=80.), 4),
                           (dict(tau_init=(2., 2.), tau_fix=(True, True)), 5)]:
        p = fit.fit_trace(y, replace(cfg, **kwargs))
        assert p.values["status"] == status and p.values["used_components"] == 2
        assert p.values["valid"] and np.isfinite(p.fitted).all()
        assert np.isfinite(p.values["tau_2"])
    # 400 ns is outside legacy [..,301] but inside wide [..,602].
    for policy, value in (("legacy",400.), ("wide",800.)):
        skipped = fit.fit_trace(y, replace(cfg, bounds_policy=policy, tau_init=(value, None)))
        assert skipped.values["status"] == 4 and skipped.values["used_components"] == 0
        assert not skipped.values["valid"] and np.isnan(skipped.fitted).all()


def test_automatic_gate_preserves_manual_rows_on_live_and_replayed_map():
    from pl1.analysis import Analysis, make_settings
    from pl1.reader import Dataset
    n = 320
    counts = np.zeros((1, 1, 3, n), dtype=np.uint16)
    for i, start in enumerate([15, 22]):
        y, _, _ = mixture(2, n=n-start)
        counts[0, 0, i, start:] = np.rint(y)
    work = Analysis(Dataset(counts, np.arange(n)*.1, .1, ["Test"], {}))
    settings = make_settings(work.dataset, dict(
        backend="cpu", gate_mode="raw_peak", rebin=4, components=2, background=1.5,
        tau_init=[7., 1.7], tau_fix=[True, False], amp_init=[None, 160.], amp_fix=[False, True]))
    run = work.run(settings)
    m = run.result.maps
    assert m["valid"].tolist() == [[True, True, False]]
    assert m["gate_start"][0, :2].tolist() == [15., 22.]
    for i in range(3):
        point = dict(x=i, y=0)
        live = work.point(point, settings)
        saved = work.map_point(point, run)
        assert live["values"] == saved["values"]
        assert live["model"] == saved["model"]
        if i < 2:
            assert live["values"]["tau_1"] == 7. and live["values"]["amp_2"] == 160.
            assert live["values"]["tau_se_1"] is None and live["values"]["amp_se_2"] is None
            assert live["values"]["dof"] == len(live["obs"])-2


def test_small_gate_counts_only_free_parameters():
    y = 100*np.exp(-.1*np.arange(8)/.4)
    cfg = fit.FitConfig(.1, background=0., rebin=4, tau_init=(.4,), tau_fix=(True,))
    v = fit.fit_trace(y, cfg).values
    assert v["valid"] and v["dof"] == 1 and v["amp_1"] == pytest.approx(100.)
    with pytest.raises(ValueError, match="至少"):
        fit.fit_trace(y, replace(cfg, tau_fix=(False,)))


@pytest.mark.parametrize("width,tau", [(8, 1.2), (64, 2.)])
def test_single_partial_group_replays_observations_and_fixed_model(width, tau):
    from pl1.analysis import Analysis, make_settings
    from pl1.reader import Dataset
    n = 256
    raw = np.zeros((1, 1, 2, n), dtype=np.uint16)
    raw[0, 0, 0] = np.rint(600*np.exp(-np.arange(n)*.1/tau))
    raw[0, 0, 1, -1] = np.iinfo(np.uint16).max
    work = Analysis(Dataset(raw, np.arange(n)*.1, .1, ["Test"], {}))
    settings = make_settings(work.dataset, dict(
        gate_mode="raw_peak", backend="cpu", rebin=width, background=0.,
        tau_init=[tau], tau_fix=[True], amp_init=[600.], amp_fix=[True]))
    run = work.run(settings)
    assert run.result.maps["status"].tolist() == [[0, 4 if width == 64 else 0]]
    point = work.map_point(dict(x=1, y=0), run)
    assert point["obs"] == [65535.] and point["model"] == [pytest.approx(600.)]
    assert point["values"]["counts"] == 65535.
    assert not point["values"]["converged"] and point["values"]["valid"]
    assert point["values"]["tau_1"] == tau and point["values"]["evaluation_only"]
    assert not run.result.maps["last_iteration_mask"].any()


@pytest.mark.skipif(not fit.cuda_status()[0], reason="real CuPy CUDA device required")
@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_cpu_cuda_manual_constraints(loss):
    y, _, _ = mixture(2)
    c = fit.FitConfig(.1, components=2, rebin=3, loss=loss, tau_init=(7., 1.7),
                      tau_fix=(True, False), amp_init=(None, 160.), amp_fix=(False, True))
    src = np.stack([y, y+1, y*0.])
    cpu, gpu = fit.fit_map(src, c), fit.fit_map(src, replace(c, backend="cuda"))
    assert gpu.backend == "cuda"
    for key in ("status", "valid", "amp_1", "amp_2", "tau_1", "tau_2",
                "tau_se_1", "amp_se_2", "background", "background_se", "dof"):
        np.testing.assert_allclose(cpu.maps[key], gpu.maps[key], rtol=1.e-3, atol=1.e-5)
