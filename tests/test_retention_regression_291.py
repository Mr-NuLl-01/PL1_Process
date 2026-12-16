"""Native 2.9.1 regressions. Only deterministic, synthetic counts."""
import csv
import json
import numpy as np
import pytest

from pl1 import fit, protocol, studio
from pl1.analysis import Analysis, make_settings
from pl1.examples import _archive
from pl1.reader import Dataset, load_dataset
from pl1.results import trace_state, write_trace
from pl1.workspace import Workspace

P = {"x": 0, "y": 0}


def sample(values):
    raw = np.rint(values)[None, None, None, :].astype("<u2")
    return Analysis(Dataset(raw, np.arange(raw.shape[-1])*.1, .1, ["test"], {}))


def test_late_peak_preview_keeps_raw_partial_groups_and_does_not_reset_t1(tmp_path):
    x = np.arange(1024) - 1019
    y = np.rint(800*np.where(x >= 0, np.exp(-x/30), np.exp(-.5*(x/2)**2)))
    path = tmp_path/"late.iss-tdflim"
    path.write_bytes(_archive(y[None, None, None, :].astype("<u2"), 102.4))
    ws = Workspace(tmp_path, path)
    try:
        state = ws.description()
        cfg = state["defaults"]
        assert cfg["start"] == 1019 and cfg["rebin"] == 4
        req = dict(settings=cfg, point=P, epoch=state["epoch"], rev=state["rev"])
        preview = ws.point(req)
        assert preview["values"]["status"] == 11
        assert preview["gate_check"]["start"] == preview["settings"]["start"] == 1019
        assert preview["obs"] == [sum(y[1019:1023]), y[1023]]
        assert preview["raw"] == list(y) and all(v is None for v in preview["model"])
        write_trace(tmp_path/"raw.csv", preview, .1, work=ws.work)
        with (tmp_path/"raw.csv").open(encoding="utf-8-sig") as f:
            assert [float(row["raw_counts"]) for row in csv.DictReader(f)] == list(y)
        with pytest.raises(ValueError, match="过窄"):
            ws.launch(req)
        assert ws.job is None
        auto = ws.point(dict(req, settings=dict(cfg, gate_mode="local_peak")))
        assert auto["values"]["status"] == 9 and auto["gate_check"]["start"] is None
        assert auto["raw"] == list(y)
        fine = ws.point(dict(req, settings=dict(cfg, rebin=1)))
        assert fine["gate_check"]["start"] == 1019 and fine["obs"] == list(y[1019:])
        with pytest.raises(ValueError):
            ws.launch(dict(req, settings=dict(cfg, rebin=1), include_candidates="false"))
        assert ws.job is None
    finally:
        ws.close()


def test_peak_diagnostics_and_sensitivity_replay_actual_local_start():
    t = np.arange(1024)
    y = np.where(t >= 120, 100*np.exp(-(t-120)/30), 0.)
    y[777] = 1200
    w = sample(y)
    s = make_settings(w.dataset, dict(gate_mode="local_peak", rebin=4, backend="cpu"))
    live = w.point(P, s)
    saved = w.map_point(P, w.run(s))
    for trace in (live, saved):
        g = trace["gate_check"]
        assert g["measured_max"] == g["local_peak"] == g["start"] == 777
        assert g["pulse_peak"] == 120
    assert protocol.sensitivity(w, P, s)["rows"][0]["start"] == 777
    pulse = make_settings(w.dataset, dict(gate_mode="pulse", rebin=4, backend="cpu"))
    assert w.point(P, pulse)["gate_check"]["start"] == 120


def test_missing_information_does_not_make_up_uncertainties_or_discard_values():
    cfg = fit.FitConfig(.1, stop=80, tau_init=(2.,), amp_init=(100.,))
    out = fit._empty(1, 1, manual=True)
    row = np.r_[np.log([100., 2., .1]), 1., 1., np.full(9, np.nan), 1.][None, :]
    before = row.copy()
    fit._record(out, np.array([0]), row, fit._grid(cfg, 80), cfg)
    np.testing.assert_array_equal(row, before)
    assert out["status"][0] == 5 and out["valid"][0]
    for key, value in (("tau_1", 2.), ("amp_1", 100.), ("background", .1)):
        assert out[key][0] == pytest.approx(value)
    for key in ("tau_se_1", "amp_se_1", "background_se", "info_min_eigen", "slow_bg_corr"):
        assert np.isnan(out[key][0]), key


def test_explicit_bounds_and_legacy_recipe_have_different_documented_ranges():
    w = sample(80*np.exp(-np.arange(1024)/40)+.12)
    cfg = make_settings(w.dataset, dict(w.desktop_defaults(), tau_init=[.05], min_counts=12))
    wide = protocol.recipe(w, cfg)
    assert protocol.load_recipe(w, wide, backend="cpu") == cfg
    assert cfg.fit.minimum_tau == pytest.approx(.04)
    old = json.loads(json.dumps(wide))
    del old["parameters"]["bounds_policy"]
    with pytest.raises(ValueError, match="tau_1"):
        protocol.load_recipe(w, old)
    old["parameters"]["tau_init"] = [.11]
    s = protocol.load_recipe(w, old, backend="cpu")
    assert s.fit.bounds_policy == "legacy" and s.fit.minimum_tau == pytest.approx(.08)
    assert s.fit.min_counts == 12 and s.fit.tau_init == (.11,)
    assert protocol.load_recipe(w, protocol.recipe(w, s), backend="cpu") == s


def test_replay_pre_fix_workspace_requires_match_of_numeric_and_raw_data():
    w = sample(80*np.exp(-np.arange(1024)/40)+.12)
    cfg = make_settings(w.dataset, dict(w.desktop_defaults(), max_iter=2))
    run = w.run(cfg)
    record = studio.snapshot(w, cfg, P, run)
    assert record["diagnostic_revision"] == 2
    _, _, replay = studio.restore(w, record)
    trace = w.map_point(P, replay)
    assert trace_state(trace)["last_iteration"] and trace["values"]["status"] == 6
    assert trace["values"]["tau_int"] == pytest.approx(run.result.maps["tau_int"][0, 0])
    # Simulate the old diagnostic layout without touching the numerical arrays.
    previous = w.run(cfg)
    previous.result.maps["last_iteration_mask"] = np.zeros((1, 1), dtype=bool)
    old = dict(record, map_digest=studio._map_digest(previous))
    del old["diagnostic_revision"]
    assert old["map_digest"] != record["map_digest"]
    assert studio.restore(w, old)[2].result.maps["last_iteration_mask"][0, 0]
    with pytest.raises(ValueError):
        studio.restore(w, dict(record, map_digest=old["map_digest"]))
    previous.result.maps["tau_int"] = previous.result.maps["tau_int"] + .001
    with pytest.raises(ValueError):
        studio.restore(w, dict(old, map_digest=studio._map_digest(previous)))
    with pytest.raises(ValueError):
        studio.restore(w, dict(old, include_candidates=True))
    with pytest.raises(ValueError):
        studio.restore(sample(81*np.exp(-np.arange(1024)/40)+.12), old)


def test_optional_bin2_roundtrip_leaves_default_native_maps_unchanged(tmp_path):
    pytest.importorskip("scipy")
    from pl1_bin2.__main__ import dispatch
    t = np.arange(192)*.125
    counts = np.rint([4+430*np.exp(-t/.4), 4+420*np.exp(-t/3.4), 0*t])
    raw = np.tile(counts, (1,3,1,1)).astype("<u2")
    path = tmp_path/"synthetic.iss-tdflim"
    path.write_bytes(_archive(raw, 24.))
    def run():
        ds = load_dataset(path)
        np.testing.assert_array_equal(raw, ds.counts)
        w = Analysis(ds)
        cfg = make_settings(ds, w.desktop_defaults())
        return cfg, w.run(cfg).result.maps
    initial, before = run()
    assert dispatch(["--self-test"]) == 0
    settings, after = run()
    assert settings == initial and set(before) == set(after)
    for key, array in before.items():
        np.testing.assert_array_equal(array, after[key], err_msg=key)
