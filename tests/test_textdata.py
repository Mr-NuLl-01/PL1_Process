"""TXT round trips, provenance, bad input and fit independence. Synthetic only."""
from __future__ import annotations

from hashlib import sha256
from http.client import HTTPConnection
import json
from threading import Thread
from urllib.parse import quote

import numpy as np
from PIL import Image
import pytest

from pl1 import cli, textdata
from pl1.server import Bridge
from pl1.workspace import Workspace, Outdated


HIST = b"\xef\xbb\xbfX-Value, \tHistogram\r\n-1, \t1\r\n0, \t2\r\n2, \t3\r\n"
MEAS = b"Time [ps];Counts\n0;80\n5;50\n10;40\n15;23\n20;8\n25;2\n"
PARAM = dict(unit="ns", clock="tac", start=18, stop=154, exclude_edges=True, background=8.)


def example(*, alt=False, placeholders=True):
    # Entirely synthetic: one ideal, rounded decay with a known dark count.
    n = 175
    t = np.arange(n)-18
    y = np.where(t < 0, 8., np.rint(8 + 5600*np.exp(-t*.125/1.4)))
    if placeholders:
        y[:2] = .1
        y[-5:] = .1
    f = np.where((t >= 0) & (t < 136), y+.7, .1)
    h = np.maximum(0, 1-np.abs(t/3))
    r = np.where(f > .1, (y-f)/np.sqrt(y), 0.)
    if alt:
        f = np.where(f > .1, f*25, .1)
        h *= 4
        r *= -3
    vals = np.column_stack((np.linspace(0, n*.125, n), y, f, r, h))
    rows = "\n".join(",\t".join(map(str, row)) for row in vals)
    return ("X-Value, \tMeasured, \tFitted, \tResidual, \tIRF\n"+rows+"\n").encode()


def test_histogram_provenance_and_view():
    d = textdata.parse_text(HIST)
    assert d["kind"] == "histogram" and d["axis"] == "x-value" and d["unit"] is None
    assert d["sha256"] == sha256(HIST).hexdigest() and not d["uniform"]
    assert d["total"] == 6 and d["peak_x"] == 2
    assert d["weighted_x"] == pytest.approx(5/6)
    assert d["columns"] == {"X-Value": [-1., 0., 2.], "Histogram": [1., 2., 3.]}
    np.testing.assert_allclose(d["derived"]["cdf"], [1/6, .5, 1.])
    with pytest.raises(ValueError, match="Histogram"):
        textdata.analyze_bytes(HIST, {"clock": "spacing", "unit": "ns"})
    s = "Lifetime (ns)\tHistogram\n0\t2\n3.5\t3\n7\t4\n"
    d = textdata.parse_text(s.encode("utf-16"))
    assert d["unit"] == "ns" and d["uniform"] and d["step"] == 3.5
    assert textdata.parse_text(MEAS)["unit"] == "ps"
    assert textdata.parse_text("Time (µs),Raw_Counts\n0,2\n1,5\n".encode())["unit"] == "us"


@pytest.mark.parametrize("bad", [
    b"", b"\0", b"\xff\xff", b"not,a,table", b"X-Value,Histogram\n0,1",
    b"X-Value,Histogram\n0,10\n0,2", b"Time,Counts\n0,-1\n1,10",
    b"X-Value,Histogram\n0,0\n1,0", b"X-Value,Histogram\n0,8\n1,1.5",
    b"X-Value,Histogram\n0,1\n1,1.00000000000000000001",
    b"X-Value,Histogram\n0,1\n1,1e-200", b"Time,Counts\n0,1\n1,1e-100000",
    b"Time,Counts\n0,1\n2,1e900", b"Time,Counts\nNaN,1\n1,2",
    b"X-Value,Histogram\n0,1\n1,9007199254740991",
    b"X-Value,Histogram\n0,1\n1,=1+1", b"X-Value,Histogram\n0,1\n1,1,2",
    b"X-Value,Histogram\n0,1\n1,", b"Time,Histogram\n0,1\n1,2",
    b"Lifetime (ns),Counts\n0,2\n1,7", b"X-Value,Fitted\n0,2\n1,3",
    b"X-Value,Measured,Fitted\n0,1,5\n1,6,7", b"X-Value,Measured\n0,2\n1,0.1000000000000000001",
    b"Time, Counts\n0,1\n1,3\n" + b"1"*1030,
])
def test_reject_bad_inputs(bad):
    with pytest.raises(ValueError):
        textdata.parse_text(bad)


def test_bounds(monkeypatch, tmp_path):
    monkeypatch.setattr(textdata, "MAX_ROWS", 2)
    with pytest.raises(ValueError, match="超过"):
        textdata.parse_text(HIST)
    monkeypatch.setattr(textdata, "MAX_BYTES", 9)
    file = tmp_path / "long.txt"
    file.write_bytes(HIST)
    with pytest.raises(ValueError, match="MiB"):
        textdata.read_bytes(file)
    with pytest.raises(ValueError, match="MiB"):
        textdata.parse_text(HIST)


def test_clock_and_domain():
    d = textdata.parse_text(example())
    assert d["kind"] == "decay" and d["measured_span"] == [2, 170]
    assert d["peak"] == 18 and d["measured_max"] == 18
    assert d["reference"]["display_span"] == [18, 154]
    assert d["reference"]["tested"] == d["reference"]["matching"] == 136
    assert d["columns"]["Measured"][0] == .1
    assert d["tac_step"] == .125 and d["step"] == pytest.approx(.125*175/174)
    reference = textdata.refit(d, PARAM)
    for c, factor in (("spacing", 175/174), ("tac", 1.)):
        f = textdata.refit(d, {**PARAM, "clock": c})
        assert f["source"] == "Measured" and f["values"]["used_components"] == 1
        assert f["settings"]["dt_ns"] == pytest.approx(.125 * factor)
        assert f["gate_check"]["start"] == 18 and f["gate_check"]["stop"] == 154
        assert f["values"]["tau_1"] == pytest.approx(1.4*factor, abs=.002)
        assert f["comparison"]["tau_export_int"] == pytest.approx(1.4*175/174, abs=.002)
        assert f["reference_delta"]["span"] == [18, 154]
        assert f["table"]["time_from_first_ns"][-1] == pytest.approx(174*.125*factor)
        model = f["table"]["PL1_counts"]
        assert model[:18] == [None]*18 and model[154:] == [None]*21
        assert f["table"]["PL1_residual_counts"][17] is None
        assert f["table"]["PL1_component_1_counts"][18]+8 == pytest.approx(model[18])
        assert "per_pixel" not in f["background_check"] and "pixels" not in f["background_check"]
        assert f["background_check"]["units"] == "counts per Measured row"
        np.testing.assert_allclose(model[18:154], reference["table"]["PL1_counts"][18:154], rtol=2e-6)
    assert d["columns"]["Measured"][0] == .1


@pytest.mark.parametrize("loss", ["poisson", "measured_wls"])
def test_never_use_reference_to_fit(loss):
    spec = dict(PARAM, loss=loss)
    clean = textdata.analyze_bytes(example(), spec)
    bad = textdata.analyze_bytes(example(alt=True), spec)
    assert bad["reference"]["matching"] == 0
    assert bad["reference"]["fitted_to_measured_peak"] > 10
    assert any("倍" in w for w in bad["warnings"])
    assert bad["refit"]["values"] == clean["refit"]["values"]
    assert bad["refit"]["table"] == clean["refit"]["table"]
    assert bad["refit"]["reference_delta"]["max_abs"] > 10000
    if loss == "measured_wls":
        assert bad["refit"]["values"]["wls_reduced"] > 0


def test_gate_choice_missing_counts_dark_interval():
    d = textdata.parse_text(example())
    for choice, shift in (("local_peak", 0), ("local_after", 1)):
        spec = {"gate_mode": choice, "unit": "ns", "clock": "tac", "exclude_edges": True,
                "background_start": 3, "background_stop": 14}
        f = textdata.refit(d, spec)
        assert f["values"]["valid"] and f["gate_check"]["start"] == 18+shift
        assert f["background_check"]["reference"]["mean"] == 8
    for spec in (
        {}, {"clock": "tac"}, {"unit": "ns"},
        dict(PARAM, gate_mode="local_peak"), dict(PARAM, loss="mse"),
        dict(PARAM, start=0), dict(PARAM, stop=171), dict(PARAM, exclude_edges=False),
        dict(PARAM, exclude_edges=1), dict(PARAM, loss="measured_wls", model_choice="bic"),
        dict(PARAM, background=None, background_start=0, background_stop=16),
        dict(PARAM, background=None, background_start=10, background_stop=21),
        dict(PARAM, irf="yes"),
    ):
        with pytest.raises(ValueError):
            textdata.refit(d, spec)
    with pytest.raises(ValueError, match="单位"):
        textdata.analyze_bytes(MEAS, {"unit":"ns", "clock":"spacing"})
    no_data = b"Time_ns,Counts\n" + b"".join(f"{i},0\n".encode() for i in range(99))
    f = textdata.analyze_bytes(no_data, {"clock":"spacing"})["refit"]
    assert not f["values"]["valid"] and f["values"]["used_components"] == 0
    assert "comparison" not in f and all(m is None for m in f["table"]["PL1_counts"])


@pytest.mark.parametrize("table", [
    b"Time,Counts\n0,1\n1,.1\n2,8\n3,7",
    b"Time,Counts\n0,.1\n1,9\n2,8\n3,7",  # two-column .1 is never a vendor sentinel
    b"Time,Counts\n0,1\n1,9\n2,8\n4,7",
    b"Time,Counts\n0,8\n1,3",
    b"Time,Counts\n0,9007199254740991\n1,3\n2,4\n3,5",
])
def test_noninteger_or_uneven_view_only(table):
    assert textdata.parse_text(table)["fit_block"]
    with pytest.raises(ValueError):
        textdata.analyze_bytes(table, {"unit": "ns", "clock": "spacing", "exclude_edges": True})


def test_map_histogram_accounting_and_declared_units():
    data = np.array([np.nan, np.inf, -np.inf, -2., -1., -.01, 0, 1.99999, 2., 2.1])
    metric = dict(key="tau_int", units="ns", label="weighted")
    out = textdata.map_distribution(HIST, data, metric=metric, unit="ns", origin={})
    assert out["columns"]["Histogram"] == [2, 2, 1]
    assert out["derived"]["cdf"] == [.4, .8, 1.]
    assert out["map"]["nonfinite"] == 3 and out["map"]["below"] == 1 and out["map"]["above"] == 1
    assert out["map"]["pixels"] == 10 and out["map"]["binned"] == 5
    out = textdata.map_distribution(HIST, [np.nan, 9], metric=metric, unit="ns", origin={})
    assert out["total"] == 0 and out["derived"]["probability"] == [None]*3
    assert out["peak_x"] is None and out["weighted_x"] is None
    assert out["grid_sha256"] == sha256(HIST).hexdigest()
    for payload, unit in ((MEAS, "ns"), (HIST, "ps"), (HIST, ""),
                          (HIST.replace(b"X-Value", b"Lifetime (ps)"), "ns")):
        with pytest.raises(ValueError):
            textdata.map_distribution(payload, data, metric=metric, unit=unit, origin={})


def test_map_reference_rejects_wrong_epoch_or_normalized_tiff(tmp_path):
    file = tmp_path / "plane.tif"
    Image.fromarray(np.array([[.4, 1.2], [1.5, np.nan]], dtype=np.float32)).save(file)
    work = Workspace(tmp_path, file, kind="lifetime")
    try:
        initial = work.description()
        spec = dict(epoch=initial["epoch"], rev=initial["rev"], key="tiff_lifetime", unit="ns")
        d = work.text_histogram(spec, HIST)
        assert d["map"]["binned"] == 3 and d["map"]["nonfinite"] == 1
        assert work.description() == initial
        with pytest.raises(Outdated):
            work.text_histogram({**spec, "epoch": 0}, HIST)
        with pytest.raises(Outdated):
            work.text_histogram({**spec, "rev": 0}, HIST)
        with pytest.raises(ValueError):
            work.text_histogram({**spec, "key": "background"}, HIST)
        work.work.dataset.metadata["normalized_from_source"] = True
        with pytest.raises(ValueError, match="未归一化"):
            work.text_histogram(spec, HIST)
    finally:
        work.close()


@pytest.mark.parametrize("raw_unit, acceptable", [("counts", "counts"), ("a.u.", "a.u."),
                                                ("", "a.u."), ("ns", None), ("1", None)])
def test_map_reference_honours_tiff_intensity_source_units(tmp_path, raw_unit, acceptable):
    from pl1.exports import export_array
    file = export_array(tmp_path / "signal.tif", [[0, 1], [0, 2]], units=raw_unit)
    work = Workspace(tmp_path, file, kind="intensity")
    try:
        ws = work.description()
        for unit in ("counts", "a.u.", "ns"):
            spec = dict(epoch=ws["epoch"], rev=ws["rev"], key="tiff_intensity", unit=unit)
            if unit == acceptable:
                d = work.text_histogram(spec, HIST)
                assert d["map"]["units"] == unit and d["map"]["binned"] == 4
            else:
                with pytest.raises(ValueError, match="单位"):
                    work.text_histogram(spec, HIST)
        assert work.description() == ws
    finally:
        work.close()


def test_cli_export_and_file_protection(tmp_path, capsys):
    source = tmp_path / "a.txt"
    source.write_bytes(example())
    target = tmp_path / "fit.json"
    assert cli.main(["inspect", str(source)]) == 0
    assert json.loads(capsys.readouterr().out)["kind"] == "decay"
    args = ["text", str(source), "--fit", "--unit", "ns", "--clock", "tac", "--exclude-edges",
            "--gate", "local-peak", "--stop", "154", "--background-window", "2", "12"]
    assert cli.main([*args, "-o", str(target)]) == 0
    result = json.loads(target.read_text(encoding="utf-8"))
    assert result["refit"]["values"]["valid"] and result["refit"]["gate_check"]["start"] == 18
    assert "table" not in json.loads(capsys.readouterr().out)["refit"]
    assert cli.main([*args, "-o", str(target)]) == 2  # never overwrite
    out = tmp_path / "fit.csv"
    assert cli.main([*args, "-o", str(out)]) == 0
    rows = out.read_text(encoding="utf-8-sig").splitlines()
    assert len(rows) == 176 and rows[0].startswith("X-Value (ns),Measured,Fitted,Residual,IRF,time_from_first_ns,")
    assert rows[1].split(",")[1] == "0.1" and source.read_bytes() == example()
    assert cli.main(["text", str(source), "--clock", "tac"]) == 2
    assert cli.main(["text", str(source), "-o", str(source)]) == 2
    assert cli.main(["inspect", str(source), "--channel", "2"]) == 2


def test_http_import_and_once_only_startup(tmp_path):
    work = Workspace(tmp_path)
    bridge = Bridge(work)
    bridge.initial_text = dict(name="local.txt", data="YWJj")
    thread = Thread(target=bridge.serve_forever, kwargs=dict(poll_interval=.05), daemon=True)
    thread.start()

    def call(path, data, spec=None, expect=200):
        conn = HTTPConnection("127.0.0.1", bridge.server_port, timeout=10)
        try:
            headers = {"X-PL-Session": bridge.secret, "Origin": "http://"+bridge.host}
            if spec is not None:
                headers["X-PL-Spec"] = quote(json.dumps(spec))
            conn.request("POST", path, data, headers)
            resp = conn.getresponse()
            body = json.loads(resp.read())
            assert resp.status == expect, body
            return body
        finally:
            conn.close()

    try:
        before = call("/api/startup", b"{}")
        assert before["open_txt"] == dict(name="local.txt", data="YWJj")
        assert "open_txt" not in call("/api/startup", b"{}")
        assert call("/api/text", HIST)["kind"] == "histogram"
        assert call("/api/text", example(), PARAM)["refit"]["values"]["valid"]
        call("/api/text", HIST, PARAM, 400)
        call("/api/text", b"not a file", expect=400)
        call("/api/text", HIST, [], 400)
        assert call("/api/info", b"{}") == before["workspace"]
    finally:
        bridge.shutdown()
        bridge.server_close()
        thread.join(timeout=5)
        work.close()

