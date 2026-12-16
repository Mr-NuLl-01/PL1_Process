import csv
import json
import numpy as np
import pytest

from pl1.analysis import Analysis, make_settings
from pl1.protocol import recipe, load_recipe, photon_holdout
from pl1.reader import Dataset
from pl1.results import write_trace


def dataset():
    i = np.arange(160)
    y = np.rint(2+np.where(i >= 27, 450*np.exp(-(i-27)/18), 0))
    counts = np.tile(y.astype("u2"), (1, 3, 4, 1))
    counts[0, 0, 0, [65, 83]] = 550
    return Dataset(counts, .15*i, .15, ["Synthetic"], {"active_bins": [3, 157]})


@pytest.mark.parametrize("mode, expected", [("raw_peak", 65), ("group_peak", 28),
                                            ("pulse", 27), ("near_reference", 27)])
def test_independent_search_and_replay(mode, expected, tmp_path):
    work = Analysis(dataset())
    params = dict(gate_mode=mode, peak_start=5, peak_stop=90, peak_rebin=4,
                  rebin=3, peak_offset=1, stop=152, backend="cpu")
    cfg = make_settings(work.dataset, params)
    data = recipe(work, cfg)
    assert data["format"] == "PL1.TRPL/2"
    assert load_recipe(work, json.dumps(data), backend="cpu") == cfg
    pt = dict(x=0, y=0)
    tr = work.point(pt, cfg)
    saved = work.map_point(pt, work.run(cfg))
    assert tr["gate_check"] == saved["gate_check"]
    assert tr["gate_check"]["raw_peaks"] == [65, 83]
    assert tr["gate_check"]["start"] == expected+1
    assert tr["values"]["peak_ties"] == 2
    assert tr["values"]["support_pixels"] == 1
    assert tr["values"]["group_peak_bin"] == 28
    assert tr["obs"] == saved["obs"]
    assert sum(tr["obs"]) == sum(tr["raw"][expected+1:152])
    changed = work.point(pt, make_settings(work.dataset, dict(params, stop=80, rebin=1)))
    assert changed["gate_check"]["raw_peaks"] == [65, 83]
    assert changed["gate_check"]["start"] == expected+1
    assert changed["raw"] == tr["raw"]
    out = tmp_path/"trace.csv"
    write_trace(out, saved, .15, work=work)
    with out.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    assert [float(row["raw_counts"]) for row in rows] == tr["raw"]
    assert sum(float(row["observed_counts"] or 0) for row in rows) == sum(tr["obs"])


def test_holdout_diagnostics_and_area():
    work = Analysis(dataset())
    params = dict(start=30, stop=151, radius=1, rebin=4, background=2, backend="cpu")
    cfg = make_settings(work.dataset, params)
    pt = dict(x=0, y=2)
    run = work.run(cfg)
    tr = work.map_point(pt, run)
    assert tr["values"]["support_pixels"] == 4
    assert run.result.maps["support_pixels"][1, 2] == 9
    r = tr["residuals"]
    y, mu = np.array(tr["obs"]), np.array(tr["model"])
    np.testing.assert_allclose(r["pearson"], (y-mu)/np.sqrt(mu))
    np.testing.assert_allclose(r["device"], (y-mu)/np.sqrt(np.maximum(1, y)))
    assert np.square(r["deviance"]).sum() == pytest.approx(tr["values"]["quality"]*(len(y)-2))
    assert sum(t["observed"] for t in tr["segments"]) == sum(y)
    h = photon_holdout(work, pt, cfg)
    assert h["valid"] and h["train_counts"] + h["test_counts"] == sum(y)
    assert h == photon_holdout(work, pt, cfg)


def test_no_fallback_to_unmeasured_bins():
    w = Analysis(dataset())
    cfg = make_settings(w.dataset, dict(gate_mode="raw_peak", peak_offset=-80))
    t = w.point(dict(x=0, y=0), cfg)
    assert t["gate_check"]["start"] is None and not t["obs"]
    assert not t["values"]["valid"] and sum(t["raw"]) > 0
    with pytest.raises(ValueError):
        make_settings(w.dataset, dict(peak_start=51, peak_stop=12))


def test_cli_diagnostics_same_search_and_no_reuse_in_fit(tmp_path):
    from pl1.cli import main
    from pl1.examples import _archive
    source = tmp_path/"sample.iss-tdflim"
    source.write_bytes(_archive(dataset().counts,24.))
    out = tmp_path/"check"
    assert main(["run",str(source),"--backend","cpu","--point","0","0","--gate","near-reference",
                 "--peak-offset","2","--peak-start","15","--peak-stop","45","--peak-rebin","3",
                 "--diagnostics","--rebin","3","-o",str(out)]) == 0
    report = json.loads((out/"sensitivity.json").read_text(encoding="utf8"))
    assert [row["seed"] for row in report["photon_splits"]] == [2405,2406,2407]
    assert report["rows"][0]["start"] == 29
    assert report["holdout"]["train_total"]+report["holdout"]["test_total"] == int(dataset().counts[0,0,0].sum())
    assert "sensitivity.json" in (out/"SHA256SUMS.txt").read_text()

