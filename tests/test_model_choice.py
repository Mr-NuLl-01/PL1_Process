"""Fit and export invariants; every input is a synthetic count array."""
from __future__ import annotations

from dataclasses import replace
import csv
import json
import math

import numpy as np
import pytest

from pl1 import fit, reader
from pl1.analysis import Analysis, make_settings
from pl1.cli import main
from pl1.examples import _archive
from pl1.results import write_trace, write_point_table


def signal(k, taus=(.37, 2.24, 9.6)):
    t = np.arange(509) * .075
    return np.exp(-t[:, None] / np.asarray(taus)[:k]) @ np.array([7000., 1500., 400.])[:k]


@pytest.mark.parametrize("k", [1, 2, 3])
@pytest.mark.parametrize("mode", ["zero", "joint", "fixed", "ref"])
def test_orders_recover_ideal_and_use_the_actual_observation_count(k, mode):
    # Last group has only one bin; the 60-bin reference is ONE observation.
    b = 0 if mode == "zero" else 1.62
    cfg = fit.FitConfig(.075, components=3, rebin=4, model_choice="bic", stop=509,
                        background=b if mode == "fixed" else None)
    if mode == "ref":
        cfg = replace(cfg, background_start=509, background_stop=569)
    y = np.r_[signal(k) + b, [b] * 60]
    fitpoint = fit.fit_trace(y, cfg)
    v = fitpoint.values
    assert v["valid"] and v["used_components"] == k
    np.testing.assert_allclose([v[f"tau_{j+1}"] for j in range(k)],
                               [.37, 2.24, 9.6][:k], rtol=2e-5)
    assert v["background"] == pytest.approx(b, abs=1e-5)
    observations = math.ceil(509 / 4) + (mode == "ref")
    free = 2*k + (mode != "fixed")
    assert v["bic"] == pytest.approx(free * math.log(observations), abs=2e-5)
    assert v["max_relative_se"] == pytest.approx(
        max(v[f"tau_se_{j+1}"] / v[f"tau_{j+1}"] for j in range(k)))
    for j in range(1, 4):
        single = fit.fit_trace(y, replace(cfg, components=j, model_choice="strict")).values
        assert v["requested_status" if j == 3 else f"status_{j}"] == single["status"]
        np.testing.assert_allclose(v[f"bic_{j}"], single["bic"], equal_nan=True)
    # Both native and grouped models replay exactly the selected components.
    native, grouped, model = fit.trace_components(len(y), cfg, v)
    assert np.isnan(native[k:]).all() and np.isnan(grouped[k:]).all()
    assert np.isnan(model[509:]).all()
    np.testing.assert_allclose(model[:509], y[:509], atol=5e-4, rtol=1e-5)
    np.testing.assert_allclose(fitpoint.fitted, np.add.reduceat(model[:509], np.arange(0, 509, 4)))
    np.testing.assert_allclose(fitpoint.fitted[-1], model[508])


def test_restart_at_zero_floor_is_not_evidence_for_the_third_component():
    # Seed 2 of this synthetic experiment was stuck at the iteration limit.
    # A numerical solution now exists, but it is weak and BIC selects two.
    sig = signal(3, (.83, 4.2, 21.6))
    rng = np.random.default_rng(7719)
    x = rng.poisson(sig/sig.sum()*700 + .025, size=(2, len(sig)))[1]
    cfg = fit.FitConfig(.075, components=3, rebin=4)
    strict = fit.fit_trace(x, cfg).values
    assert strict["status"] == 0 and strict["used_components"] == 3
    assert strict["max_relative_se"] > 1. and strict["background"] == 0
    point = fit.fit_trace(x, replace(cfg, model_choice="bic"))
    assert point.values["used_components"] == 2 and point.values["requested_status"] == 0
    assert np.isnan(point.values["tau_3"])
    assert point.values["bic_3"] == pytest.approx(strict["bic"])
    scores = sorted(point.values[f"bic_{i+1}"] for i in range(3))
    assert point.values["bic_gap"] == pytest.approx(scores[1] - scores[0])
    # Verify D independently, including y=0 rows (which contribute 2*mu).
    y, mu = point.observed, point.fitted
    positive = y > 0
    dev = 2*((mu-y).sum() + (y[positive]*np.log(y[positive]/mu[positive])).sum())
    assert point.values["bic"] == pytest.approx(dev + 5*np.log(len(y)), rel=1e-8)


def test_too_few_groups_never_resets_or_widens_the_window():
    cfg = fit.FitConfig(.2, components=3, model_choice="bic", stop=5)
    y = np.exp(-np.arange(10)*.2/.4)*1000 + 5
    v = fit.fit_trace(y, cfg).values
    assert v["used_components"] == 1 and v["status_2"] == v["requested_status"] == 11
    assert np.isnan(v["bic_3"]) and np.isnan(v["bic_gap"])
    assert v["tau_1"] == pytest.approx(.4, abs=1e-6)
    with pytest.raises(ValueError, match="至少"):
        fit.fit_trace(y, replace(cfg, model_choice="strict"))
    with pytest.raises(ValueError, match="至少"):
        fit.fit_trace(y, replace(cfg, stop=3))


def test_rejections_and_cancel_propagate_to_each_candidate():
    cfg = fit.FitConfig(.1, components=3, model_choice="bic")
    arr = np.array([[0.]*100, [1.]*100, [1.]*99 + [-1.]])
    v = fit.fit_map(arr, cfg).maps
    for key in ["status", "status_1", "status_2", "requested_status"]:
        np.testing.assert_array_equal(v[key][[0,2]], [1, 2])
    np.testing.assert_array_equal(v["valid"], [False,True,False])
    np.testing.assert_array_equal(v["used_components"], [0,1,0])
    for order in (1,2,3):
        np.testing.assert_array_equal(np.isfinite(v[f"bic_{order}"]), v["valid"])
    assert v["bic"][1] == min(v[f"bic_{order}"][1] for order in (1,2,3))
    with pytest.raises(fit.FitCancelled):
        fit.fit_map(signal(3), cfg, cancel=lambda: True)
    with pytest.raises(ValueError, match="strict"):
        fit.fit_trace(signal(1), replace(cfg, model_choice="other"))


def test_peak_failures_and_unavailable_lower_terms_round_trip_as_missing(tmp_path):
    counts = np.stack([np.r_[np.zeros(3), np.rint(signal(k)+1.1)] for k in (1, 2, 3)]
                      + [np.zeros(512)]).astype("<u2")[None, None, :, :]
    w = Analysis(reader.Dataset(counts, np.arange(512)*.075, .075, ["test"], {}))
    s = make_settings(w.dataset, dict(components=3, model_choice="bic", rebin=4,
                                      gate_mode="local_peak", backend="cpu"))
    run = w.run(s)
    m = run.result.maps
    assert m["used_components"].tolist() == [[1, 2, 3, 0]]
    assert m["requested_status"][0, 3] == 1
    for prefix in ("alpha", "fraction"):
        parts = np.stack([m[f"{prefix}_{j}"] for j in range(1, 4)])
        np.testing.assert_allclose(np.nansum(parts, axis=0), [[1, 1, 1, 0]])
        assert np.isnan(parts[2, 0, :2]).all()
    p = dict(x=1, y=0)
    trace = w.map_point(p, run)
    assert trace["values"]["tau_3"] is None and trace["values"]["fraction_3"] is None
    assert trace["values"]["tau_2"] == pytest.approx(w.point(p, s)["values"]["tau_2"])
    assert trace["background_check"]["end_signal"] > 0.
    write_trace(tmp_path/"point.csv", trace, .075)
    write_point_table(tmp_path/"parameters.csv", trace)
    with (tmp_path/"point.csv").open(encoding="utf-8-sig") as stream:
        rows = list(csv.DictReader(stream))
    assert not any(r["native_component_3_counts"] or r["group_component_3_counts"] for r in rows)
    with (tmp_path/"parameters.csv").open(encoding="utf-8-sig") as stream:
        fields = {r["parameter"]:r["value"] for r in csv.DictReader(stream)}
    assert fields["settings.model_choice"] == "bic" and fields["used_components"] == "2"
    assert fields["tau_3"] == "" and fields["end_signal"]


def test_grouped_nonzero_floor_scales_with_actual_roi_area_not_nominal_radius():
    y = np.rint(signal(2) + 3).astype("<u2")
    counts = np.broadcast_to(y, (1, 4, 4, len(y)))
    w = Analysis(reader.Dataset(counts, np.arange(len(y))*.075, .075, ["test"], {}))
    s = make_settings(w.dataset, dict(components=3, model_choice="bic", radius=1,
                                      background=3, rebin=4, backend="cpu"))
    m = w.run(s)
    for xy, area in [(0, 4), (1, 9)]:
        p = dict(x=xy, y=xy)
        trace = w.map_point(p, m)
        live = w.point(p, s)
        check = trace["background_check"]
        assert check["per_pixel"] == 3 and check["pixels"] == area
        assert check["per_full_group"] == 3*4*area
        assert trace["values"]["background"] == 3*area
        np.testing.assert_allclose(live["model"], trace["model"])
        assert trace["values"]["used_components"] == 2


def test_edge_hint_protects_empty_detectors_sparse_tails_and_rare_late_events():
    c = np.zeros((2, 1, 1, 128), dtype="<u2")
    c[..., 14:101] = 14
    assert reader._occupied_span(c) == [14, 101]
    assert reader._occupied_span(c[..., ::-1]) == [27, 114]
    c[1, 0, 0, 108] = 1
    assert reader._occupied_span(c) == [14, 128]  # never skip that count
    c[0, 0, 0, 2] = 1
    assert reader._occupied_span(c) is None
    c[0, 0, 0, 2] = c[1, 0, 0, 108] = 0
    c[1] = 0
    assert reader._occupied_span(c) is None
    c[1, 0, 0, 14:101] = 1
    assert reader._occupied_span(c) is None
    c[:] = 0
    assert reader._occupied_span(c) is None


def test_archive_cli_explicit_trial_fit_end_does_not_modify_raw_or_intensity(tmp_path):
    raw = tmp_path/"test-synthetic.iss-tdflim"
    x = np.zeros((2, 3, 4, 256), dtype="<u2")
    x[..., 10:240] = np.rint(1300*np.exp(-np.arange(230)/18.) + 3)
    raw.write_bytes(_archive(x, 25.6))
    ds = reader.load_dataset(raw)
    assert ds.metadata["occupied_span"] == [10, 240]
    assert ds.metadata["active_bins"] is None and Analysis(ds).defaults["stop"] == 256
    np.testing.assert_array_equal(ds.counts, x)
    with pytest.raises(ValueError, match="T₂"):
        make_settings(ds, {"occupied_stop": True, "stop": 239})
    out = tmp_path/"result"
    assert main(["run", str(raw), "--backend", "cpu", "--start", "10", "--use-occupied-stop",
                 "--model-choice", "bic", "--components", "3", "-o", str(out)]) == 0
    obj = json.loads((out/"analysis.json").read_text(encoding="utf-8"))
    params = obj["fit"]["parameters"]
    assert params["occupied_stop"] and params["stop"] == 240 and params["model_choice"] == "bic"
    assert obj["source"]["active_bins"] is None and obj["source"]["occupied_span"] == [10, 240]
    np.testing.assert_array_equal(np.loadtxt(out/"intensity.csv", delimiter=","), x[0].sum(-1))
    for name in ["used_components", "requested_status", "bic_3", "max_relative_se"]:
        assert (out/(name+".tif")).exists() and (out/(name+".csv")).exists()


@pytest.mark.skipif(not fit.cuda_status()[0], reason="real CUDA device required")
def test_bic_cpu_cuda_match_on_same_image():
    traces = np.stack([signal(k)+1.62 for k in [1, 2, 3]]).reshape(1, 3, -1)
    cfg = fit.FitConfig(.075, components=3, rebin=4, model_choice="bic")
    cpu = fit.fit_map(traces, cfg)
    cuda = fit.fit_map(traces, replace(cfg, backend="cuda"))
    assert cuda.backend == "cuda"
    for key in ["used_components", "tau_int", "tau_1", "tau_2", "tau_3", "background", "bic"]:
        np.testing.assert_allclose(cpu.maps[key], cuda.maps[key], equal_nan=True, rtol=2e-5, atol=2e-5)
