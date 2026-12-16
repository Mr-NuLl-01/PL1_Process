"""Quantitative import, histogram normalization, and snapshot export regressions."""
from __future__ import annotations

import csv
import io
import json
import struct
import zipfile
from pathlib import Path

import numpy as np
import pytest
from PIL import Image

from pl1 import fit
from pl1.distribution import distribution
from pl1.exports import export_array
from pl1.tiff import read_plane
from pl1.workspace import Workspace, Outdated


def fixtures(tmp_path):
    dest = tmp_path / "temporary"
    dest.mkdir()
    return Workspace(dest)


def state_request(w, **kwargs):
    data = w.description()
    return dict(epoch=data["epoch"], rev=data["rev"], **kwargs)


def test_static_tiff_keeps_nulls_calibration_and_unsupported_routes(tmp_path):
    a = np.array([[1,2,3],[np.nan,5,6],[7,8,9]], dtype="float32")
    source = export_array(tmp_path / "numeric.tif", a, pixel_size_um=[.25,.35], units="ns")
    w = fixtures(tmp_path)
    try:
        desc = w.open(source, kind="lifetime")
        assert desc["has_trace"] is False
        assert desc["source_kind"] == "tiff"
        assert desc["meta"]["pixel_size_um"] == [.25,.35]
        assert desc["metrics"][0]["key"] == "tiff_lifetime"
        assert desc["metrics"][0]["units"] == "ns"
        params = state_request(w, key="tiff_lifetime")
        assert w.image(params)["histogram"]["n_invalid"] == 1
        with pytest.raises(ValueError, match="静态数值 TIFF"):
            w.launch(params | {"settings": {}})
        with pytest.raises(ValueError, match="静态数值 TIFF"):
            w.point(params | {"point": {"x":1,"y":1}})
        with pytest.raises(ValueError, match="没有原始时间道"):
            w.export(params | {"format":"trace"}, tmp_path)
        with Image.open(w.export(params | {"format":"tif"}, tmp_path)) as tif:
            np.testing.assert_array_equal(np.asarray(tif), a)
        mat = np.loadtxt(w.export(params | {"format":"csv", "view":{"normalized":True}}, tmp_path), delimiter=",")
        np.testing.assert_array_equal(mat, a)
        selected = w.export(params | {"format":"csv", "numeric_normalized": True}, tmp_path)
        norm = np.loadtxt(selected, delimiter=",")
        np.testing.assert_array_equal(np.isnan(norm), np.isnan(a))
        np.testing.assert_allclose(norm, (a-np.nanmin(a))/(np.nanmax(a)-np.nanmin(a)))

        bundle = w.export(params | {"format":"bundle"}, tmp_path)
        with zipfile.ZipFile(bundle) as z:
            assert z.testzip() is None
            assert "trace.csv" not in z.namelist()
            record = json.loads(z.read("analysis.json"))
            assert record["shape_yxt"] is None and record["shape_yx"] == [3,3]
        assert w.comparison is None
        comp = w.compare(params, source)
        assert comp["comparison"]["exact"] == 8
        assert comp["comparison"]["excluded"] == 1
    finally:
        w.close()


def test_tiff_rejects_rgb_multipage_and_oriented(tmp_path):
    def reject(name, im, message, **kwargs):
        file = tmp_path / name
        im.save(file, **kwargs)
        with pytest.raises(ValueError, match=message):
            read_plane(file)
    reject("rgb.tif", Image.new("RGB", (3,4)), "单页、单通道")
    mono = Image.new("L", (3,4), 5)
    reject("many.tif", mono, "单页、单通道", save_all=True, append_images=[mono])
    reject("rotated.tif", mono, "左上原点", tiffinfo={274:3})
    normal = tmp_path / "print-dpi.tif"
    mono.save(normal, dpi=(600,600))
    assert read_plane(normal).pixel_size_um is None


def test_tiff_uint32_values_not_signed(tmp_path):
    # Signed Pillow storage with unsigned-TIFF metadata emulates the exact
    # two's-complement bytes from a scanner's unsigned 32-bit result.
    values = np.array([[1,0xffffffff],[0x80000000,4]], dtype=np.uint32)
    name = tmp_path / "u32.tif"
    Image.fromarray(values.view(np.int32)).save(name)
    blob = bytearray(name.read_bytes())
    order = "<" if blob[:2] == b"II" else ">"
    start = struct.unpack_from(order + "I", blob, 4)[0]
    count = struct.unpack_from(order + "H", blob, start)[0]
    for offset in range(start + 2, start + 2 + 12*count, 12):
        tag, dtype, n = struct.unpack_from(order + "HHI", blob, offset)
        if (tag, dtype, n) == (339, 3, 1):
            struct.pack_into(order + "H", blob, offset + 8, 1)
            break
    else:
        pytest.fail("expected SampleFormat in signed 32-bit test fixture")
    name.write_bytes(blob)
    plane = read_plane(name)
    assert plane.metadata["sample_format"] == "unsigned"
    np.testing.assert_array_equal(plane.values, values)


def test_histogram_coverage_probabilities_and_density():
    raw = np.array([[0,2,4],[6,8,np.nan]])
    spec = {"bins":4,"range":[.25,.75],"xmode":"normalized","ymode":"probability"}
    h = distribution(raw,spec,units="ns")
    assert h["normalized"] and h["units"] == "0–1"
    assert (h["n"],h["n_finite"],h["n_under"],h["n_over"],h["n_invalid"]) == (3,5,1,1,1)
    assert h["counts"] == [1,0,1,1]  # upper endpoint included
    assert sum(h["values"]) == 1 and h["median"] == .5
    density = distribution(raw,spec|{"ymode":"density"})
    assert np.dot(density["values"],np.diff(density["edges"])) == pytest.approx(1)
    empty = distribution(raw,spec|{"range":[2,3]})
    assert empty["n"] == 0 and empty["mean"] is None and empty["values"] == [0]*4
    normal = distribution(raw, {"xmode":"original","bins":4}, display_normalized=True)
    assert normal["max"] == 8 and not normal["normalized"]
    with pytest.raises(ValueError, match="大于"):
        distribution(raw, {"range":[1,1]})


def test_full_map_pixel_exports_stored_parameters_without_refit(tmp_path, monkeypatch):
    w = fixtures(tmp_path)
    try:
        cfg = w.description()["defaults"] | {"backend":"cpu","radius":1,"rebin":3,"background":.2}
        first = w.launch(state_request(w,settings=cfg))
        w._thread.join(timeout=20)
        assert w.progress(state_request(w,job=first["job"]))["stage"] == "done"
        point = {"x":0,"y":0}
        r = state_request(w,point=point,trace_source="map",settings=cfg|{"min_counts":1e9})
        def must_not_fit(*a, **k):
            pytest.fail("snapshot replay must not call the optimizer")
        monkeypatch.setattr(fit, "fit_trace", must_not_fit)
        trace = w.point(r)
        assert trace["source"] == "map" and trace["bounds"] == [0,0,1,1]
        assert trace["settings"]["min_counts"] != r["settings"]["min_counts"]
        assert trace["values"]["background"] == pytest.approx(.8)
        np.testing.assert_array_equal(trace["raw"],w.work.counts[:2,:2].sum(axis=(0,1)))
        assert trace["values"]["tau_amp"] == w.run.result.maps["tau_amp"][0,0]
        assert trace["values"]["alpha_1"] == 1.0
        start,stop=trace["settings"]["start"],trace["settings"]["stop"]
        estimated = np.asarray(trace["native_model"][start:stop], dtype=float)
        groups = np.add.reduceat(estimated, np.arange(0, stop-start, 3))
        np.testing.assert_allclose(groups,trace["model"],rtol=1e-12)
        assert all(v is None for v in trace["native_model"][:start] + trace["native_model"][stop:])
        target = w.export(r | {"key":"tau_int","format":"trace_bundle"}, tmp_path)
        with zipfile.ZipFile(target) as z:
            assert z.testzip() is None
            assert set(z.namelist()) == {"trace.csv","parameters.csv","trace.json","SHA256SUMS.txt"}
            with io.TextIOWrapper(z.open("trace.csv"),encoding="utf-8-sig") as f:
                rows=list(csv.DictReader(f))
                assert len(rows)==w.work.n
                assert rows[0]["native_model_counts"]==""
                assert float(rows[start]["native_model_counts"]) == trace["native_model"][start]
                assert float(rows[start]["native_component_1_counts"]) == trace["native_components"][0][start]
            params = z.read("parameters.csv").decode("utf-8-sig")
            assert "settings.start" in params and "tau_int" in params
            assert json.loads(z.read("trace.json"))["source"] == "map"
        with pytest.raises(Outdated):
            w.export(r | {"key":"tau_int","format":"csv"}, tmp_path)
        with pytest.raises(Outdated):
            w.point(r | {"rev":r["rev"]-1})
    finally:
        w.close()


def test_figures_pair_colorbar_histogram_and_manual_cal(tmp_path):
    out = tmp_path / "source.tif"
    Image.fromarray(np.arange(60,dtype=np.float32).reshape(6,10)).save(out)
    w = fixtures(tmp_path)
    try:
        w.open(out, kind="intensity")
        req = state_request(w,key="tiff_intensity",view={"cmap":"viridis","vmin":0,"vmax":50})
        spec = {"type":"svg","axes":False,"colorbar_title":"I < 20 & 32","title":"test",
                "calibration":{"mode":"scan","values":[50,30]},"crop":[2,1,7,4],"scale_um":10}
        zipped = w.export(req|{"format":"figure_pair","figure":spec},tmp_path)
        with zipfile.ZipFile(zipped) as z:
            assert z.testzip() is None
            contents = [z.read(n).decode("utf-8") for n in z.namelist()]
            assert len(contents)==2
            for value in contents:
                assert "I &lt; 20 &amp; 32" in value
            assert 'id="scale-bar"' not in contents[0] and 'id="scale-bar"' in contents[1]
        one = w.export(req|{"format":"svg","figure":{"colorbar_only":True}},tmp_path)
        assert "Intensity" in one.read_text()
        hn = {"xmode":"normalized","ymode":"probability","bins":12,"range":[0,.8],"ymax":.3}
        hist = w.export(req|{"format":"hist","histogram":hn}, tmp_path)
        with hist.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        assert len(rows)==12 and len(rows[0])==12
        assert sum(float(row["probability_in_range"]) for row in rows)==pytest.approx(1)
        assert w.export(req|{"format":"hist_svg","histogram":hn}, tmp_path).read_text().startswith("<?xml")
    finally:
        w.close()
