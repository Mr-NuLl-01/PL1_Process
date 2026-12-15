"""Tests at the pixel / spatial-support / reference boundary."""
from __future__ import annotations

import base64
import json

import numpy as np
from PIL import Image
import pytest

from pl1.analysis import Analysis, _box_sum, make_settings, map_payload
from pl1.reader import Dataset
from pl1.reference import compare_reference


@pytest.fixture
def work():
    t = np.arange(72) * .25
    amplitude = 1000 + np.arange(30).reshape(5, 6, 1)
    data = np.rint(4 + amplitude * np.exp(-t / 3)).astype(np.uint16)[None]
    return Analysis(Dataset(data, t, .25, ["A"], {"active_bins": [0, 70]}))


@pytest.mark.parametrize("r", [0, 1, 2, 4])
def test_clipped_box_count_conservation(r):
    a = np.random.default_rng(972).integers(0, 2**32, (3, 6, 7), dtype=np.uint32)
    out = _box_sum(a, r)
    for y, x in np.ndindex(a.shape[:2]):
        clipped = a[max(y-r, 0):y+r+1, max(x-r, 0):x+r+1]
        np.testing.assert_array_equal(out[y, x], clipped.sum(axis=(0, 1)))


def test_free_or_fixed_background_units_and_border(work):
    assert work.defaults["stop"] == 70
    settings = make_settings(work.dataset, {
        **work.defaults, "backend": "cpu", "radius": 1, "background": 4,
        "rebin": 4, "start": 3, "stop": 70,
    })
    progress = []
    run = work.run(settings, lambda d, n: progress.append((d, n)))
    got = run.result.maps
    assert progress[-1] == (30, 30)
    assert all(a[0] <= b[0] for a, b in zip(progress, progress[1:]))
    assert got["valid"].all()
    np.testing.assert_allclose(got["tau_int"], 3, rtol=.003)
    for x, y, area in ((0, 0, 4), (4, 2, 9), (5, 3, 6)):
        result = work.point({"x": x, "y": y}, settings)
        assert got["background"][y, x] == 4 * area == result["values"]["background"]
        assert got["counts"][y, x] == sum(result["raw"][3:70])
        assert result["obs"][-1] == sum(result["raw"][67:70])
        assert result["values"]["tau_int"] == pytest.approx(got["tau_int"][y, x])
        assert result["settings"]["background"] == 4
    roi = work.point({"x": 2, "y": 2, "roi": [1, 1, 4, 3]}, settings)
    assert roi["values"]["background"] == 4 * 12
    assert sum(roi["raw"]) == work.intensity[1:4, 1:5].sum()
    np.testing.assert_array_equal(work.native["intensity"], work.dataset.intensity(0))


def test_settings_validate_before_run(work):
    for invalid in ({"start": .3}, {"start": 8, "stop": 8}, {"components": 4},
                    {"components": 3, "stop": 7}, {"min_counts": float("nan")},
                    {"tau_min_ns": 3, "tau_max_ns": 1}, {"tau_max_ns": 0},
                    {"backend": "bad"}, {"radius": 5}, {"radius": False}, {"rebin": 0}):
        with pytest.raises(ValueError):
            make_settings(work.dataset, invalid)
    for invalid in ({"x": 6, "y": 1}, {"x": 1, "y": 0, "roi": [1, 0, 0, 2]},
                    {"x": 1, "y": 0, "roi": [1, 1]}):
        with pytest.raises(ValueError):
            work.selection(invalid, 0)


def test_raw_phasor_centres_and_normalized_layer(work):
    layers = work.experimental()
    wt = work.counts[0, 0].astype(float)
    expected = np.average(work.dataset.time_ns + .125, weights=wt)
    assert layers["mean_arrival"][0, 0] == pytest.approx(expected)
    sample = np.array([[3, 4], [5, np.nan]])
    encoded = map_payload("tau_amp", sample, normalized=True)
    json.dumps(encoded, allow_nan=False)
    raw = np.frombuffer(base64.b64decode(encoded["data"]), dtype="<f8")
    np.testing.assert_allclose(raw, [0, .5, 1, np.nan])
    assert encoded["raw_histogram"]["max"] == 5
    assert encoded["histogram"]["n_invalid"] == 1


def test_explicit_reference_no_flip_or_resampling(tmp_path):
    f = tmp_path / "ref.tif"
    ref = np.array([[1., 2, 4], [8., np.nan, 32]], dtype="f4")
    Image.fromarray(ref).save(f)
    arr = ref.copy()
    arr[0, 0] = 4
    arr[1, 2] = np.nan
    layers, summary = compare_reference(f, "tau_amp", arr)
    assert summary["exact"] == 3 and summary["n"] == 4 and summary["excluded"] == 2
    assert summary["mae"] == .75
    assert summary["rmse"] == 1.5
    np.testing.assert_allclose(layers["delta__tau_amp"], arr - ref)
    with pytest.raises(ValueError):
        compare_reference(f, "tau_amp", arr.T)
    with pytest.raises(ValueError):
        compare_reference(f, "tau_amp", np.full_like(arr, np.nan))
    Image.fromarray(ref).save(f, tiffinfo={274: 3})
    with pytest.raises(ValueError):
        compare_reference(f, "tau_amp", arr)
    Image.new("RGB", (3, 2)).save(f)
    with pytest.raises(ValueError):
        compare_reference(f, "tau_amp", arr)


def test_all_rejected_preserves_counts(work):
    cfg = make_settings(work.dataset, {**work.defaults, "min_counts": 1e12, "backend": "cpu"})
    result = work.run(cfg).result.maps
    assert not result["valid"].any()
    assert np.isnan(result["tau_int"]).all()
    assert (result["counts"] > 0).all()
    pt = work.point({"x": 1, "y": 2}, cfg)
    assert pt["values"]["tau_int"] is None
    json.dumps(pt, allow_nan=False)
