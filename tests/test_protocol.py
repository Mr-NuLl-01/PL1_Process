"""The comparison path must round-trip without using any reference answer."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import numpy as np
import pytest

from pl1 import fit
from pl1.analysis import Analysis, make_settings
from pl1.examples import _setup, _xml
from pl1.protocol import aligned_gate, load_recipe, recipe, sensitivity
from pl1.reader import Dataset
from pl1.results import write_point_zip, write_results


def sample():
    h, w, bins = 6, 7, 192
    y, x, j = np.ogrid[:h,:w,:bins]
    t = np.maximum(j-25,0)*.2
    a = (1120+3*x)*np.exp(-t/1.4)+(180+y)*np.exp(-t/6.)
    data = np.rint(3+np.where(j>=25,a,0)).astype("<u2")
    data[:,:,:4] = 0
    data[:,:,184:] = 0
    return data


@pytest.fixture
def work():
    data = sample()
    meta = {"active_bins":[4,184], "frame_count":4, "frame":1, "series":0,
            "series_count":1,"occupied_span":[4,184]}
    return Analysis(Dataset(data[None],np.arange(192)*.2,.2,["synthetic"],meta))


def case(work,**edit):
    config = dict(start=28,stop=172,backend="cpu",components=2,min_counts=30.,
                  rebin=4,radius=4,max_iter=110,loss="measured_wls",export_axis=True)
    return make_settings(work.dataset,{**config,**edit})


def test_recipe_roundtrip_includes_criteria_not_hardware_or_paths(work):
    cfg = case(work)
    spec = recipe(work, cfg)
    assert set(spec) == {"format", "adc_bins", "dt_ns", "parameters"}
    assert spec["format"] == "PL1.TRPL/1" and spec["adc_bins"]==192
    assert "backend" not in spec["parameters"] and "synthetic" not in str(spec)
    assert load_recipe(work,json.dumps(spec).encode(),backend="cpu") == cfg
    assert load_recipe(work,spec,backend="auto").fit.backend == "auto"
    cfg = case(work,export_axis=False,rebin=7)
    assert load_recipe(work,recipe(work,cfg),backend="cpu") == cfg


@pytest.mark.parametrize("edit", [
    {"adc_bins":191}, {"dt_ns":.201}, {"dt_ns":True}, {"dt_ns":10**350}, {"file":"unused"},
    {"parameters":{"rebin":0}}, {"parameters":{"radius":5}},
    {"parameters":{"max_iter":1}}, {"parameters":{"tau_min_ns":10**350}},
    {"parameters":{"components":1.1}}, {"parameters":{"export_axis":1}},
    {"parameters":{"model_choice":"bic"}}, {"parameters":{"gate_mode":"shared"}},
    {"parameters":{"stop":184,"start":26}}, {"parameters":{"background":-1}},
    {"parameters":{"background":np.inf}}, {"parameters":{"min_counts":np.nan}},
    {"parameters":{"min_counts":True}}, {"parameters":{"stop":188}},
    {"parameters":{"loss":"unknown"}}, {"parameters":{"backend":"cuda"}},
])
def test_reject_ambiguous_recipe_or_changed_hardware(work,edit):
    original = recipe(work,case(work))
    if "parameters" in edit:
        original["parameters"].update(edit["parameters"])
    else:
        original.update(edit)
    with pytest.raises(ValueError):
        load_recipe(work,original)


def test_duplicate_keys_and_oversize_rejected(work):
    data = json.dumps(recipe(work,case(work)))
    for malformed in [data.replace('"radius": 4','"radius": 3, "radius": 4')," "*16384+data, b"{", "[]"]:
        with pytest.raises(ValueError):
            load_recipe(work,malformed)


def test_adc_phase_after_hot_channel_and_local_gate_stays_native(work):
    y = work.global_trace.copy()
    y[113] = y[25]*3
    proposal = aligned_gate(y,work.active,4,171)
    assert proposal == {"peak":25,"start":28,"stop":168,"full_groups":35}
    # Local-after is intentionally relative to the supported native maximum.
    settings = case(work,gate_mode="local_after",export_axis=False)
    d = work.point({"x":2,"y":4},settings)
    assert d["gate_check"]["start"]==29
    assert d["gate_check"]["local_peak"]==25
    assert aligned_gate(y*0,work.active,4)["start"] is None


def test_point_map_and_report_on_clipped_corner_keep_same_support_and_exposure(work):
    cfg = case(work,background=3)
    pt = {"x":0,"y":0}
    before = work.counts.copy()
    run = work.run(cfg)
    obj = work.map_point(pt,run)
    report = sensitivity(work,pt,cfg)
    line = report["rows"][0]
    assert line["valid"] and line["background"] == 75.
    assert report["pixels"] == 25 and report["bounds"] == [0,0,4,4]
    np.testing.assert_allclose(line["tau_export_int"],obj["values"]["tau_export_int"],rtol=1e-8)
    np.testing.assert_allclose(line["tau_export_se"],obj["values"]["tau_export_se"],rtol=1e-8)
    np.testing.assert_array_equal(obj["obs"],before[:5,:5,28:172].sum((0,1)).reshape(-1,4).sum(1))
    assert report["channel_index_0based"]==0 and report["series_index_0based"]==0
    assert report["frame_index_0based"]==1 and report["frame_count"]==4
    assert report["common_start"]==36 and report["rows"][-1]["loss"]=="poisson"
    means=[r["tau_common"] for r in report["rows"] if r["valid"] and r["background_mode"]=="fixed"
           and r["start"]>=25]
    assert len(means)>=3 and np.ptp(means)<.06
    pred = next(row["prediction"] for row in report["rows"] if "prediction" in row)
    assert pred["stop"]==172 and pred["measured"]==int(before[:5,:5,pred["start"]:172].sum())
    assert report["backend"]=="cpu"
    np.testing.assert_array_equal(before,work.counts)
    assert not run.result.maps["tau_int"].flags.writeable


def test_tail_prediction_does_not_see_held_bins(work):
    cfg = case(work)
    q={"x":3,"y":2}
    def tail():
        report = sensitivity(work,q,cfg)
        return next(row["prediction"] for row in report["rows"] if "prediction" in row)
    a=tail()
    work.counts[:,:,a["start"]:a["stop"]] += 3
    b=tail()
    assert b["measured"]>a["measured"] and b["predicted"]==a["predicted"]


def test_reference_window_screen_counts_each_pixel_once(work):
    # Per-pixel split has a small change. Pooling independent raw pixels
    # reveals nonstationarity; overlapping neighborhoods must NOT be summed.
    work.counts[:,:,4:12]=5
    work.counts[:,:,12:20]=2
    cfg = case(work,radius=0,background_start=4,background_stop=20)
    updated = Analysis(work.dataset)
    point = updated.point({"x":2,"y":1},cfg)
    q=point["background_check"]
    assert q["pooled_reference"]["drift"] and not q["reference"]["drift"]
    assert q["pooled_reference"]["counts"]==42*(5+2)*8
    assert q["low_groups"] == sum(t<5 for t in point["obs"])
    assert sensitivity(updated,{"x":1,"y":2},cfg)["pooled_reference"]==q["pooled_reference"]


def test_native_manual_partial_group_is_preserved(work):
    cfg = case(work,rebin=5,export_axis=False,start=31,stop=174)
    run = work.run(cfg)
    point={"x":1,"y":1}
    a,b = work.point(point,cfg), work.map_point(point,run)
    assert a["values"]["valid"] and b["values"]["valid"]
    assert a["obs"][-1] == work.counts[:6,:6,171:174].sum()
    np.testing.assert_allclose(a["obs"],b["obs"])
    np.testing.assert_allclose(a["model"],b["model"],rtol=1.e-6)
    with pytest.raises(ValueError):
        case(work,rebin=5,start=31,stop=174)


def test_trace_csv_wls_and_derived_time_not_replacing_physical_clock(work,tmp_path):
    cfg=case(work)
    run=work.run(cfg)
    t=work.map_point({"x":2,"y":2},run)
    p=write_point_zip(tmp_path/"p.zip",work,t)
    with zipfile.ZipFile(p) as z:
        d=json.loads(z.read("trace.json"))
        for key in ("channel_index_0based","frame_index_0based","series_index_0based"):
            assert key in d
        rows=list(csv.DictReader(z.read("trace.csv").decode("utf-8-sig").splitlines()))
        row=rows[28]
        assert float(row["time_ns"])==pytest.approx(5.6)
        assert float(row["group_time_ns"])==pytest.approx(5.9)
        assert float(row["export_time_ns"])==pytest.approx(7*192*.2/47)
        assert float(row["residual_over_sqrt_max_measured_1"])==pytest.approx(
            t["residual"][0]/np.sqrt(max(t["obs"][0],1)))
        assert rows[29]["export_time_ns"]=="" and rows[27]["model_counts"]==""
    write_results(tmp_path/"run",work,run,trace=t)
    assert json.loads((tmp_path/"run"/"fit_recipe.json").read_text())==recipe(work,cfg)
    assert not (tmp_path/"run"/"bic.tif").exists()
    assert (tmp_path/"run"/"wls_reduced.tif").exists()


def test_cli_recipe_replay_and_conflicts(tmp_path):
    counts = sample()[None]
    path=tmp_path/"sample.iss-tdflim"
    with zipfile.ZipFile(path,"w",zipfile.ZIP_DEFLATED) as z:
        z.writestr("dataProps/Core.xml",_xml(counts.shape,38.4))
        z.writestr("data/PrimaryDecayData.bin",counts.tobytes())
    path.with_suffix(".set").write_bytes(_setup(counts.shape,38.4))
    def call(out,*args):
        return subprocess.run([sys.executable,"-m","pl1","run",str(path),"-o",str(tmp_path/out),
                               "--backend","cpu",*args],capture_output=True)
    first=call("m1","--components","2","--start","28","--stop","172","--rebin","4",
               "--loss","measured_wls","--export-axis","--radius","2")
    assert first.returncode==0,first.stderr[-260:]
    spec=str(tmp_path/"m1"/"fit_recipe.json")
    second=call("m2","--recipe",spec)
    assert second.returncode==0,second.stderr[-260:]
    for key in ("tau_int.csv","tau_export_int.csv","status.csv","fit_recipe.json"):
        assert (tmp_path/"m1"/key).read_bytes()==(tmp_path/"m2"/key).read_bytes()
    assert call("m3","--recipe",spec,"--start","28").returncode!=0
    assert not (tmp_path/"m3").exists()


@pytest.mark.parametrize("loss,choice", [
    ("measured_wls", "strict"), ("poisson", "strict"), ("poisson", "bic")])
def test_local_aligned_uses_absolute_grid_for_point_map_and_holdout(work,loss,choice):
    point = {"x":0,"y":2}
    cfg = case(work,gate_mode="local_aligned",export_axis=False,loss=loss,
               model_choice=choice,start=29,stop=173,radius=1)
    assert load_recipe(work,recipe(work,cfg),backend="cpu")==cfg
    live = work.point(point,cfg)
    stored = work.map_point(point,work.run(cfg))
    report = sensitivity(work,point,cfg)
    for d in (live,stored):
        assert d["gate_check"]["local_peak"]==25 and d["gate_check"]["start"]==28
        counts = work.counts[1:4,:2].sum((0,1))
        np.testing.assert_array_equal(d["obs"],np.add.reduceat(counts[28:173],np.arange(0,145,4)))
        np.testing.assert_allclose(d["values"]["tau_int"],report["rows"][0]["tau_int"],rtol=1e-6)
    held = next(row["prediction"] for row in report["rows"] if "prediction" in row)
    assert (held["start"]-28)%4 == 0 and held["stop"] == 173
    assert held["measured"] == int(counts[held["start"]:173].sum())
