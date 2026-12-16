"""Ground truth, likelihood identities and GUI/CLI contract for the 2.1 tail model.

No commercial files, screenshots or private measurements are used.
"""
from __future__ import annotations

import csv
from dataclasses import replace
import json
from unittest.mock import patch

import numpy as np
import pytest

from pl1 import fit, gating
from pl1.analysis import Analysis, make_settings
from pl1.cli import main
from pl1.examples import _archive
from pl1.reader import Dataset
from pl1.results import write_trace, write_point_table


def fixture(rows, active=(0, 1024)):
    counts = np.array(rows, dtype="<u2")[None, None, :, :]
    return Analysis(Dataset(counts, np.arange(1024) * .1, .1,
                            ["Synthetic"], {"active_bins": list(active)}))


def pulse(k, amp, tau=3.1):
    t = (np.arange(1024) - k) * .1
    return amp * np.where(t < 0, np.exp(-.5*(t/.23)**2), np.exp(-t/tau)) + .1


def moving():
    r = np.random.default_rng(982)
    return fixture([r.poisson(pulse(123, 1400)), r.poisson(pulse(140, 50))])


def config(work, **kw):
    opts = {**work.describe()["defaults"], "backend": "cpu", **kw}
    return make_settings(work.dataset, opts)


@pytest.mark.parametrize("k", [1, 2, 3])
@pytest.mark.parametrize("background", [0., .023, 1.])
@pytest.mark.parametrize("with_reference", [False, True])
def test_exact_means_and_short_final_group(k, background, with_reference):
    # Real-valued means, deliberately not draws from a noisy experiment.
    # These test the forward model and maximum likelihood, not precision.
    n = 871
    y = np.full(1024, background)
    lifetimes = [.55, 3.8, 10.7][:k]
    for a, tau in zip([500, 200, 80], lifetimes):
        y[:n] += a * np.exp(-np.arange(n)*.1/tau)
    cfg = fit.FitConfig(.1, stop=n, rebin=4, components=k, max_iter=120,
                        background_start=n if with_reference else None,
                        background_stop=1024 if with_reference else None)
    result = fit.fit_trace(y, cfg)
    v = result.values
    assert v["valid"]
    assert v["background"] == pytest.approx(background, abs=1.e-6)
    np.testing.assert_allclose([v[f"tau_{i+1}"] for i in range(k)], lifetimes, rtol=2.e-6)
    np.testing.assert_allclose(result.fitted, np.add.reduceat(y[:n], np.arange(0, n, 4)),
                               rtol=2.e-6, atol=2.e-6)
    assert result.fitted[-1] == pytest.approx(y[n-3:n].sum(), abs=1.e-6)
    assert len(result.fitted) == 218  # no reference injection into decay graph
    np.testing.assert_allclose(result.time_ns[-1], .1*(n-2))


def test_sparse_reference_combines_zero_observations_without_double_use():
    n = 817
    y = np.random.default_rng(428).poisson(65*np.exp(-np.arange(1024)*.1/3.)+.023)
    cfg = fit.FitConfig(.1, stop=n, rebin=3, background_start=860, background_stop=1001)
    r = fit.fit_trace(y, cfg)
    v = r.values
    assert v["valid"] and 0 < v["background"] < .08
    w = np.minimum(3, n-np.arange(0, n, 3))
    ref = y[860:1001]
    assert (ref==0).mean() > .9
    # Direct independent score: even when y_j=0 the term is -w_j.
    score = np.sum(w * (r.observed / r.fitted - 1))
    score += ref.sum()/v["background"] - len(ref)
    assert abs(score) < 1.e-5
    pred = np.r_[r.fitted, v["background"]*len(ref)]
    obs = np.r_[r.observed, ref.sum()]
    dev = 2*np.sum(pred-obs + obs*np.log(np.maximum(1.e-100, obs)/pred))
    assert v["quality"] == pytest.approx(dev/(len(pred)-3))
    assert v["bic"] == pytest.approx(dev + 3*np.log(len(pred)))


@pytest.mark.parametrize("a,b,fixed", [(0, 7, None), (29, 40, None), (20, 28, 0),
                                        (20, None, None), (20.5, 30, None), (10, 22, None),
                                        (971, 1004, None)])
def test_disjoint_reference_and_padding(a,b,fixed):
    work = fixture([pulse(130, 50)], (20,992))
    with pytest.raises(ValueError):
        config(work, gate_mode="manual", start=32, stop=950, background_start=a,
               background_stop=b, background=fixed)
    for bad in (dict(start=0), dict(stop=1000)):
        with pytest.raises(ValueError):
            config(work, gate_mode="manual", **bad)


def test_reference_reports_drift_without_discarding_the_fit():
    y = np.rint(pulse(121, 300))
    cfg = fit.FitConfig(.1, start=125, stop=800, background_start=800, background_stop=1000)
    y[800:1000] = 0
    ok = fit.fit_trace(y, cfg)
    assert ok.values["valid"] and ok.values["background"] == 0
    y[800:840] = 6
    fit_with_drift = fit.fit_trace(y, cfg)
    assert fit_with_drift.values["reference_drift"]
    assert fit_with_drift.values["valid"] and np.isfinite(fit_with_drift.fitted).all()
    np.testing.assert_array_equal(fit_with_drift.observed, y[cfg.start:cfg.stop])


def test_low_counts_must_not_seed_a_spurious_narrow_spike():
    # With a single moment seed this reproducible 149-photon trace entered
    # a worse local minimum (tau=0.0536, deviance=578.46).
    y = np.random.default_rng(2782).poisson(1.65*np.exp(-np.arange(880)*.1/3.1)+.122)
    v = fit.fit_trace(y, fit.FitConfig(.1)).values
    assert v["valid"] and y.sum() == 149
    assert v["tau_1"] == pytest.approx(3.753681, abs=.00001)
    assert v["quality"]*(880-3) == pytest.approx(496.852398, abs=.0001)
    assert v["background"] == pytest.approx(.109927, abs=1.e-5)


@pytest.mark.parametrize("fixed", [None, 10.])
def test_short_pulse_on_bright_flat_background_survives_screen(fixed):
    # The centroid test alone misses most of these events.
    y = np.random.default_rng(8765).poisson(20*np.exp(-np.arange(1024)*.1/.4)+10, (128, 1024))
    assert y[1, :8].sum() == 153 and y[1].sum() == 10370
    m = fit.fit_map(y, fit.FitConfig(.1, background=fixed)).maps
    assert m["valid"][1] and m["valid"].sum() >= 124
    assert .35 < np.nanmedian(m["tau_1"]) < .45
    flat = np.full((2, 1024), 10.)
    flat_maps = fit.fit_map(flat, fit.FitConfig(.1, background=fixed)).maps
    assert flat_maps["valid"].all() and np.isfinite(flat_maps["tau_1"]).all()
    np.testing.assert_array_equal(flat_maps["counts"], flat.sum(-1))


def test_local_peak_vs_global_summed_roi_and_snapshot():
    work = moving()
    point = {"x":1, "y":0}
    assert config(work).gate_mode == "manual"
    s = config(work, gate_mode="local_after")
    assert s.gate_mode == "local_after"
    assert work.peak == 123
    result = work.point(point, s)
    assert result["settings"]["start"] == 144
    assert result["gate_check"]["local_peak"] == 140
    assert .97 < result["values"]["quality"] < 1.04
    assert 2.95 < result["values"]["tau_1"] < 3.15
    shared = work.point(point, config(work, gate_mode="shared"))
    assert shared["gate_check"]["before_peak"]
    assert shared["settings"]["start"] == 127 and shared["values"]["quality"] > 4.
    roi = work.point({**point, "roi":[0, 0, 1, 0]}, s)
    assert roi["settings"]["start"] == 127
    at_peak = work.point(point, config(work, gate_mode="local_peak"))
    assert at_peak["settings"]["start"] == 140
    assert at_peak["time"][0] == pytest.approx(14.15)
    assert at_peak["obs"][0] == sum(at_peak["raw"][140:144])
    manual = work.point(point, config(work, gate_mode="manual", start=149))
    assert manual["settings"]["start"] == 149
    for mode in ("local_after", "local_peak", "shared", "manual"):
        cfg = config(work, gate_mode=mode, start=149)
        live = work.point(point, cfg)
        run = work.run(cfg)
        saved = work.map_point(point, run)
        assert live["gate_check"] == saved["gate_check"]
        assert live["background_check"] == saved["background_check"]
        assert saved["model"] == pytest.approx(live["model"])
        assert not run.result.maps["tau_1"].flags.writeable
        if mode != "manual":
            assert run.result.maps["gate_start"][0, 1] == saved["settings"]["start"]
            assert run.result.maps["peak_bin"][0, 1] == (123 if mode == "shared" else 140)


def test_peak_search_is_robust_but_fitting_keeps_hot_bin():
    y = np.rint(pulse(140, 50))
    y[777] = 1200
    work = fixture([y])
    a = work.point(dict(x=0,y=0), config(work, gate_mode="pulse"))
    assert a["gate_check"]["measured_max"] == 777
    assert a["gate_check"]["local_peak"] == 777
    assert abs(a["gate_check"]["pulse_peak"]-140) <= 1
    assert a["settings"]["start"] == a["gate_check"]["pulse_peak"]
    assert sum(a["obs"]) == sum(a["raw"][a["settings"]["start"]:])
    assert max(a["obs"]) >= 1200
    b = fixture([np.rint(pulse(140, 50)+pulse(777, 90))])
    choice = b.point(dict(x=0,y=0), config(b, gate_mode="local_after", stop=525))
    assert choice["gate_check"]["local_peak"] == 140
    assert choice["gate_check"]["measured_max"] == 140
    assert choice["settings"]["start"] == 144


@pytest.mark.parametrize("y,status", [(np.rint(pulse(1019, 1000)), 9),
                                      (np.zeros(1024), 1), (np.ones(1024), 9)])
def test_no_accidental_wrap_to_start(y,status):
    work = fixture([y])
    run = work.run(config(work, gate_mode="pulse"))
    point = work.map_point(dict(x=0,y=0), run)
    assert point["values"]["status"] == status
    assert point["gate_check"]["start"] is None
    assert not point["obs"] and not any(point["native_model"])
    assert run.result.backend == "none"


def test_per_pixel_reference_overlap_preserves_valid_regions_and_export(tmp_path):
    work = moving()
    cfg = config(work, gate_mode="local_after", background_start=130, background_stop=139)
    run = work.run(cfg)
    assert run.result.maps["status"][0, 0] == 10
    cfg = config(work, gate_mode="local_after", background_start=892, background_stop=1024, stop=889)
    run = work.run(cfg)
    t = work.map_point(dict(x=1,y=0), run)
    assert t["values"]["valid"] and t["background_check"]["reference"]["stop"] == 1024
    path = tmp_path/"trace.csv"
    write_trace(path, t, .1)
    with path.open(encoding="utf-8-sig") as f:
        records = list(csv.DictReader(f))
    assert len(records) == 1024
    assert sum(int(v["in_background_window"]) for v in records) == 132
    assert sum(float(v["raw_counts"]) for v in records) == t["total"]
    last = [v for v in records if v["group_first"]][-1]
    assert float(last["group_background_counts"]) == pytest.approx(t["values"]["background"])
    write_point_table(path, t)
    with path.open(encoding="utf-8-sig") as f:
        kv = {r["parameter"]:r["value"] for r in csv.DictReader(f)}
    assert kv["gate.mode"] == "local_after" and kv["gate.start"] == "144.0"
    assert kv["background_mode"] == "reference" and kv["source"] == "map"


def test_cli_with_native_synthetic_archive(tmp_path):
    raw = tmp_path/"Synthetic.iss-tdflim"
    raw.write_bytes(_archive(moving().dataset.counts,102.4))
    dest = tmp_path/"results"
    assert main(["run",str(raw),"--backend","cpu","--res","256","--gate","local-peak",
                 "--stop","875","--background-window","900","1024","--point","1","0",
                 "-o",str(dest)]) == 0
    record = json.loads((dest/"analysis.json").read_text(encoding="utf-8"))
    assert record["fit"]["parameters"]["gate_mode"] == "local_peak"
    assert record["fit"]["background_mode"] == "reference"
    assert (dest/"gate_start.csv").exists() and (dest/"peak_bin.tif").exists()
    np.testing.assert_array_equal(np.loadtxt(dest/"gate_start.csv", delimiter=","), [123,140])


@patch("pl1.fit.cuda_status", return_value=(False, "synthetic missing device"))
def test_explicit_cuda_on_auto_gate_never_silently_runs_cpu(_):
    work = moving()
    with pytest.raises(RuntimeError, match="missing device"):
        work.run(config(work, backend="cuda"))
    run = work.run(config(work, backend="auto"))
    assert run.result.backend == "cpu" and "missing device" in run.result.note


def test_cuda_adaptive_image_parity_if_available():
    if not fit.cuda_status()[0]:
        pytest.skip("No CUDA backend passed its double-exponential self-test")
    work = moving()
    for bg in ({}, {"stop":870, "background_start":900, "background_stop":1024}, {"background":.1}):
        cfg = config(work, **bg)
        a = work.run(cfg).result
        b = work.run(replace(cfg, fit=replace(cfg.fit, backend="cuda"))).result
        assert b.backend == "cuda"
        for field in ("gate_start","peak_bin","status","tau_int","background","quality"):
            np.testing.assert_allclose(a.maps[field], b.maps[field], rtol=2.e-5, atol=2.e-6)
