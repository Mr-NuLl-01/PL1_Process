"""Independent, non-square, synthetic XY frame stacks. No instrument data."""
from __future__ import annotations

import csv
import json
from pathlib import Path
import subprocess
import sys
import zipfile

import numpy as np
from PIL import Image
import pytest

from pl1 import reader
from pl1.reader import FormatError, load_dataset
from pl1.tiff import open_source
from pl1.workspace import Workspace, Outdated


XML = b"""<Image>
<DataType>TDFlimData</DataType>
<Dimensions><FrameWidth>7</FrameWidth><FrameHeight>3</FrameHeight>
<ChannelCount>1</ChannelCount><TimeSeriesCount>1</TimeSeriesCount><FrameCount>4</FrameCount></Dimensions>
<ChannelIds><ChannelId>2</ChannelId></ChannelIds>
<IssImageSettings><FrameScanPlane>XY</FrameScanPlane></IssImageSettings>
<IntegratedFrameCount>9</IntegratedFrameCount>
<PhotonCountingSettings><AdcResolution>96</AdcResolution><TacTimeRange>24</TacTimeRange></PhotonCountingSettings>
<Boundary><StackTop>-10.5</StackTop><StackBottom>4.3</StackBottom></Boundary>
<Comments>DO_NOT_EXPORT</Comments>
</Image>"""
SET = b"""*SETUP
#SP [SP_ADC_RE,I,96]
#SP [SP_IMG_X,I,7]
#SP [SP_IMG_Y,I,3]
#SP [SP_TAC_R,F,24.0]
#SP [SP_UNRELATED,S,DO_NOT_EXPORT]
*END
"""


def synthetic():
    frame, y, x, h = np.ogrid[:4, :3, :7, :96]
    t = h - (8 + frame * 2)
    a = (1400 + 301*frame + 75*y + x*6) * np.exp(-np.maximum(t, 0)/(6+frame))
    return np.rint(2 + (t >= 0)*a).astype("<u2")


def archive(path, *, xml=XML, payload=None, compression=zipfile.ZIP_DEFLATED):
    with zipfile.ZipFile(path, "w", compression=compression) as z:
        z.writestr("dataProps/Core.xml", xml)
        z.writestr("data/PrimaryDecayData.bin", synthetic().tobytes() if payload is None else payload)
    return path


def test_frame_order_and_streaming(tmp_path, monkeypatch):
    path = archive(tmp_path/"stack.tdflim")
    side = path.with_suffix(".set")
    side.write_bytes(SET)
    a = synthetic()
    monkeypatch.setattr(reader, "_CHUNK", 113)  # split both uint16 and frame boundaries
    monkeypatch.setattr(reader, "_MAX_PLANE", a[0].nbytes)
    monkeypatch.setattr(reader, "_MAX_PAYLOAD", a.nbytes)
    for i in [0, 3, 2, 1]:
        ds = load_dataset(side, frame=np.int32(i))
        assert not ds.counts.flags.writeable and ds.counts.nbytes == a[0].nbytes
        assert ds.bin_ns == .25 and ds.channel_names == ["Ch 3"]
        np.testing.assert_array_equal(ds.counts, a[i:i+1])
        np.testing.assert_array_equal(ds.intensity(0), a[i].sum(-1))
        meta = ds.metadata
        assert meta["series"] == 0 and meta["series_count"] == 1
        assert meta["frame"] == i and meta["frame_count"] == 4
        acq = meta["acquisition"]
        assert acq["integrated_frames"] == 9
        assert acq["axes"]["sizes"] == {"X":7, "Y":3, "F":4}
        assert acq["axes"]["record_order"] == "FYXH"
        assert acq["axes"]["record_shape"] == list(a.shape)
        assert acq["axes"]["loaded_order"] == "CYXH"
        assert acq["axes"]["frame"] == i
        assert "DO_NOT_EXPORT" not in json.dumps(meta)
    np.testing.assert_array_equal(load_dataset(path).counts[0], a[0])


def test_bad_indices_and_static_tiff(tmp_path):
    path = archive(tmp_path/"input.tdflim")
    for ix in [-1, 4, True, np.bool_(False), 1.0, "1", None]:
        with pytest.raises(FormatError):
            load_dataset(path, frame=ix)
    with pytest.raises(FormatError):
        load_dataset(path, series=1)
    tiff = tmp_path/"single.tif"
    Image.fromarray(synthetic()[0, ..., 0]).save(tiff)
    with pytest.raises(ValueError):
        open_source(tiff, frame=1)


def test_ambiguous_axes_not_inferred_from_payload_length(tmp_path):
    path = tmp_path/"sample.iss-tdflim"
    for xml in [
        XML.replace(b"<FrameScanPlane>XY</FrameScanPlane>", b""),
        XML.replace(b">XY<", b">XZ<"),
        XML.replace(b"<FrameCount>4", b"<FrameCount>0"),
        XML.replace(b"<FrameCount>4", b"<FrameCount>2").replace(b"<ChannelCount>1", b"<ChannelCount>2")
           .replace(b"</ChannelIds>", b"<ChannelId>3</ChannelId></ChannelIds>"),
        XML.replace(b"<FrameCount>4", b"<FrameCount>2").replace(b"<TimeSeriesCount>1", b"<TimeSeriesCount>2"),
        XML.replace(b"</Dimensions>", b"<Depth>1</Depth></Dimensions>"),
        XML.replace(b"</Dimensions>", b"<FrameCount>4</FrameCount></Dimensions>"),
        XML.replace(b"</Image>", b"<ExtraDimensions><Z/></ExtraDimensions></Image>"),
        XML.replace(b"</Image>", b"<ExtraDimensions>Yt</ExtraDimensions></Image>"),
        XML.replace(b"</Image>", b"<FileVersion><iVersionNumber>2</iVersionNumber></FileVersion></Image>"),
    ]:
        archive(path, xml=xml)
        with pytest.raises(FormatError):
            load_dataset(path)


def test_last_frame_corruption_length_and_allocation_guards(tmp_path, monkeypatch):
    path = tmp_path/"stack.tdflim"
    data = synthetic()
    payload = data.tobytes()
    archive(path, compression=zipfile.ZIP_STORED)
    blob = bytearray(path.read_bytes())
    blob[blob.index(payload)+len(payload)-1] ^= 1
    path.write_bytes(blob)
    with pytest.raises(FormatError, match="CRC"):
        load_dataset(path, frame=0)
    for chunk in [payload[:-2], payload + b"\0", data[0].tobytes()]:
        archive(path, payload=chunk)
        with pytest.raises(FormatError, match="长度"):
            load_dataset(path)
    archive(path)
    for key, limit in [("_MAX_PLANE",data[0].nbytes-1), ("_MAX_PAYLOAD",len(payload)-1),
                       ("_MAX_PIXELS",data[0,...,0].size-1)]:
        with monkeypatch.context() as guard:
            guard.setattr(reader, key, limit)
            guard.setattr(reader.np, "empty", lambda *a, **kw: pytest.fail("unsafe allocation"))
            with pytest.raises(FormatError):
                load_dataset(path, frame=2)


def test_selection_is_atomic_and_stale_results_are_blocked(tmp_path):
    p = archive(tmp_path/"private_name.tdflim")
    side = p.with_suffix(".set")
    side.write_bytes(SET)
    w = Workspace(tmp_path, p, side)
    try:
        first = w.description()
        req = dict(epoch=first["epoch"], rev=first["rev"])
        w.experimental(req | {"enabled":True})
        for wrong in (-1, 4, 1.2, True):
            with pytest.raises(ValueError):
                w.select(req | {"frame":wrong})
        assert w.description()["epoch"] == first["epoch"] and w.explore
        side.write_bytes(SET.replace(b"SP_IMG_Y,I,3", b"SP_IMG_Y,I,2"))
        with pytest.raises(Outdated):
            w.select(req | {"frame":1})
        assert w.description()["epoch"] == first["epoch"] and w.explore
        side.write_bytes(SET)
        state = w.select(req | {"frame":2})
        assert state["meta"]["frame"] == 2 and not w.explore and not w.run and w.comparison is None
        with pytest.raises(Outdated):
            w.point(req | {"point":{"x":1,"y":2}, "settings":first["defaults"]})
        current = dict(epoch=state["epoch"], rev=state["rev"], key="intensity",
                       point={"x":1,"y":2}, settings=state["defaults"])
        trace = w.point(current)
        assert trace["raw"] == synthetic()[2,2,1].tolist()
        for fmt in ("tif", "csv", "trace", "parameters", "trace_bundle", "bundle"):
            f = w.export(current | {"format":fmt}, tmp_path)
            assert "_frame3_" in f.name and "private_name" not in f.name
            if fmt=="csv":
                np.testing.assert_array_equal(np.loadtxt(f, delimiter=","), synthetic()[2].sum(-1))
            if fmt=="trace":
                with f.open(encoding="utf-8-sig") as fp:
                    rows = list(csv.DictReader(fp))
                assert {row["frame_index_0based"] for row in rows} == {"2"}
                assert {row["frame_count"] for row in rows} == {"4"}
                assert [float(row["raw_counts"]) for row in rows] == trace["raw"]
            if fmt=="parameters":
                assert "frame_index_0based,2," in f.read_text(encoding="utf-8-sig")
            if fmt in ("tif", "trace_bundle", "bundle"):
                if fmt=="tif":
                    with Image.open(f) as im:
                        record = json.loads(im.tag_v2[270])
                else:
                    with zipfile.ZipFile(f) as z:
                        assert z.testzip() is None
                        record = json.loads(z.read("trace.json" if fmt=="trace_bundle" else "analysis.json"))
                assert record["frame_index_0based"] == 2 and record["frame_count"] == 4
                assert all(s not in json.dumps(record) for s in ("private_name", "DO_NOT_EXPORT"))
    finally:
        w.close()


def test_cli_selects_1_based_frame_and_fits_the_selected_signal(tmp_path):
    def cli(*args, code=0):
        p = subprocess.run([sys.executable, "-m", "pl1", *map(str,args)],
                           cwd=Path(__file__).resolve().parents[1],
                           capture_output=True, text=True, encoding="utf-8", timeout=90)
        assert p.returncode==code, p.stderr[-800:]
        return json.loads(p.stdout) if p.stdout else None

    raw = archive(tmp_path/"stack.iss-tdflim")
    inspect = cli("inspect", raw, "--frame", 4)
    assert inspect["meta"]["frame"]==3 and inspect["meta"]["frame_count"]==4
    for invalid in (0,5):
        cli("inspect", raw, "--frame", invalid, code=2)
    out = tmp_path/"cli-out"
    report = cli("run", raw, "--frame", 2, "--point", 2, 1, "--backend", "cpu", "-o", out)
    assert report["frame_1based"]==2 and report["frame_count"]==4
    record = json.loads((out/"analysis.json").read_text(encoding="utf-8"))
    assert record["source"]["frame"]==1 and record["source"]["series"]==0
    np.testing.assert_array_equal(np.loadtxt(out/"intensity.csv", delimiter=","), synthetic()[1].sum(-1))
    tau = np.loadtxt(out/"tau_int.csv", delimiter=",")
    np.testing.assert_allclose(tau, 7*.25, rtol=.05)


def test_window_evidence_is_rechecked_on_each_frame(tmp_path, monkeypatch):
    # The same SET describes a gate. An isolated late photon in one frame
    # contradicts it. Never trim that event or carry the first frame's gate.
    pixels = synthetic()
    pixels[..., :12] = 0
    pixels[..., 84:] = 0
    pixels[1, 0, 2, -1] = 1
    raw = archive(tmp_path / "gate.tdflim", payload=pixels.tobytes())
    sidecar = raw.with_suffix(".set")
    params = SET.replace(b"*END", b"#SP [SP_TAC_LL,F,12.5]\n#SP [SP_TAC_LH,F,87.5]\n*END")
    sidecar.write_bytes(params)
    for i in range(len(pixels)):
        ds = load_dataset(raw, frame=i)
        assert ds.metadata["active_bins"] == (None if i == 1 else [12, 84])
        np.testing.assert_array_equal(ds.intensity(0), pixels[i].sum(-1))
    monkeypatch.setattr(reader, "_MAX_SETUP", len(params)-1)
    with pytest.raises(FormatError, match="SET"):
        load_dataset(raw, sidecar, frame=2)
    fallback = load_dataset(raw, frame=2)
    assert fallback.metadata["active_bins"] is None and not fallback.metadata["set_parameters"]
    assert any("SET" in message for message in fallback.metadata["warnings"])
