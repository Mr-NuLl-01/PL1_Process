"""Independent analytical and direct-sum fixtures. No experimental inputs."""
import csv
import json
import subprocess
import sys
import zipfile
from xml.etree import ElementTree

import numpy as np
import pytest

from pl1.analysis import Analysis, make_settings
from pl1.examples import _xml
from pl1.kinetics import calibration, read_irf, joint_fit
from pl1.protocol import recipe
from pl1.reader import load_dataset
from pl1.studio import study, snapshot, restore

N, DT = 160, .125


def write_data(path, matrix):
    data = np.rint(matrix).astype("<u2")
    count, h, w, n = data.shape
    with zipfile.ZipFile(path, "x") as archive:
        archive.writestr("dataProps/Core.xml", _xml((1,h,w,n), DT*n).replace(
            b"<FrameCount>1", f"<FrameCount>{count}".encode()))
        archive.writestr("data/PrimaryDecayData.bin", data.tobytes())
    return Analysis(load_dataset(path))


def command(*args, expected=0):
    p = subprocess.run([sys.executable, "-m", "pl1", *map(str,args)], capture_output=True, encoding="utf8")
    assert p.returncode == expected, (p.stdout, p.stderr)
    return json.loads(p.stdout) if p.stdout else None


@pytest.mark.parametrize("model", ["rise", "stretched", "exp"])
def test_distinct_models_and_precision(model):
    t = np.arange(N)*DT
    truth = {"rise": [.67, 4.1], "stretched": [3.6, .68], "exp": [1.5, 6.]}[model]
    a, b = truth
    if model == "rise":
        shape = np.exp(-t/b)-np.exp(-t/a)
    elif model == "stretched":
        shape = np.exp(-(t/a)**b)
    else:
        shape = np.exp(-t/a)+.25*np.exp(-t/b)
    traces = np.array([110., 230., 650.])[:, None]*shape+np.arange(1,4)[:,None]
    result = joint_fit(traces, DT, 0, N, model=model, components=2 if model=="exp" else 1, rebin=3)
    assert result["valid"] and result["widths"][-1] == 1
    assert list(result["parameters"].values()) == pytest.approx(truth, rel=2.e-5)
    assert all(0 < v < 1 for v in result["local_se"].values())
    assert [c["background"] for c in result["curves"]] == pytest.approx([1,2,3], abs=1.e-5)
    assert [sum(c["observed"]) for c in result["curves"]] == pytest.approx(traces.sum(1))


def irf_counts():
    h = np.zeros(N)
    h[5:10] = [3,10,23,9,2]
    return h


@pytest.mark.parametrize("periodic", [False, True])
def test_direct_reconvolution_with_shift_and_known_period(periodic):
    h = irf_counts()
    kernel = (.7*h+.3*np.roll(h,1))/h.sum()
    expected = np.zeros(N)
    for delay in np.flatnonzero(kernel):
        for pulse in range(30 if periodic else 1):
            j = np.arange(N)+N*pulse-delay
            expected[j>=0] += kernel[delay]*np.exp(-j[j>=0]*DT/4.6)
    traces = np.array([90.,500.])[:,None]*expected+1.
    result = joint_fit(traces, DT, 0, N, model="reconvolution", irf=h/h.sum(),
                       shift=.3, period_ns=N*DT if periodic else None)
    assert result["valid"] and result["parameters"]["tau_1_ns"] == pytest.approx(4.6,rel=1.e-6)
    np.testing.assert_allclose(result["curves"][0]["predicted"], traces[0], rtol=1.e-5)
    with pytest.raises(ValueError):
        joint_fit(traces, DT, 0, N, model="reconvolution", irf=h/h.sum(), period_ns=N*DT+1)


def test_irf_origin_and_validation(tmp_path):
    h = irf_counts()
    a = calibration(h, DT, "cal-1", 0, synthetic=True)
    assert read_irf(a, N, DT, 0, True).sum() == pytest.approx(1)
    for item, dt, channel, synthetic in [(a, DT, 0, False), (a, DT, 1, True), (a, DT*2, 0, True),
            (dict(a, counts=np.roll(h,1).tolist()), DT, 0, True), ({"IRF": h.tolist()},DT,0,True)]:
        with pytest.raises(ValueError):
            read_irf(item, N, dt, channel, synthetic)
    csv_path = tmp_path/"counts.csv"
    csv_path.write_text("counts\n"+"\n".join(map(str,h)))
    out = tmp_path/"cal.json"
    args = ["irf",csv_path,"-o",out,"--channel",1,"--dt-ns",DT,"--source-id","cal-1","--synthetic"]
    command(*args)
    assert json.loads(out.read_text()) == a
    command(*args, expected=2)
    csv_path.write_text("X,Measured,Fitted,IRF\n1,2,3,4")
    command(*args, expected=2)
    data = np.convolve(h/h.sum(), np.exp(-np.arange(N)*DT/2.7))[:N]*600+1.
    source = tmp_path/"cal.iss-tdflim"
    write_data(source, np.tile(data,(1,2,2,1)))
    args = ["study", source, "--point",0,0, "--model","reconvolution",
            "--start",0,"--stop",N,"-o",tmp_path/"study"]
    command(*args, expected=2)
    r = command(*args, "--irf",out)
    assert r["parameters"]["tau_1_ns"] == pytest.approx(2.7,abs=.02)


def test_joint_frame_fit_workspace_and_batch(tmp_path):
    source = tmp_path/"demo.iss-tdflim"
    amplitude = np.arange(1,13).reshape(2,2,3,1)*90
    work = write_data(source, amplitude*np.exp(-np.arange(N)*DT/3.25)+3)
    point = dict(x=0,y=0,roi=[0,0,1,1])
    request = dict(point=point, start=0, stop=N, rebin=3, frames=[0,1])
    result = study(work, source, None, request)
    assert result["valid"] and len(result["curves"]) == 8
    assert result["parameters"]["tau_1_ns"] == pytest.approx(3.25,abs=.01)
    assert all(c["independent_tail"]["valid"] for c in result["curves"])
    assert result["independent_model"]["valid"]
    with pytest.raises(ValueError):
        study(work, source, None, dict(request,frames=[0,0]))
    cfg = make_settings(work.dataset,dict(start=0,stop=N,rebin=2,backend="cpu"))
    run = work.run(cfg)
    state = json.loads(json.dumps(snapshot(work, cfg, point, run, "tau_int")))
    fresh = Analysis(load_dataset(source))
    params, pt, replay = restore(fresh, state)
    assert pt == point and params == cfg
    for key, arr in run.result.maps.items():
        np.testing.assert_array_equal(arr,replay.result.maps[key])
    for wrong in [dict(state,map_digest="wrong"),dict(state,version="wrong")]:
        with pytest.raises(ValueError):
            restore(fresh,wrong)
    with pytest.raises(ValueError):
        restore(Analysis(load_dataset(source,frame=1)),state)
    out = tmp_path/"joint"
    command("study",source,"--frames",1,2,"--roi",0,0,1,1,"--start",0,"--stop",N,"-o",out)
    assert len(ElementTree.parse(out/"trace.svg").findall(".//{*}circle")) == N
    with (out/"curves.csv").open(encoding="utf-8-sig") as f:
        assert len(list(csv.DictReader(f))) == 8*N
    r = tmp_path/"cfg.json"
    r.write_text(json.dumps(recipe(work,cfg)))
    folder = tmp_path/"batch"
    command("batch",source,source,"--recipe",r,"-o",folder)
    rows = [json.loads(row) for row in (folder/"batch.jsonl").read_text().splitlines()]
    assert len(rows)==4 and all(row["valid"] == 6 for row in rows)
    np.testing.assert_allclose(np.loadtxt(folder/"file002_frame0002"/"tau_int.csv",delimiter=",",
                                         encoding="utf-8-sig"), 3.25, atol=.02)


@pytest.mark.parametrize("seed", range(5))
def test_zero_background_face_and_shared_shape_score(seed):
    t = np.arange(192)*.1
    y = np.random.default_rng(seed).poisson(50*np.arange(1,7)[:,None]*np.exp(-t/3.7))
    result = joint_fit(y, .1, 0, 192, rebin=3)
    assert result["valid"] and result["parameters"]["tau_1_ns"] == pytest.approx(3.7, abs=.12)
    assert result["local_boundary"] and result["weak"]
    for curve in result["curves"]:
        # A free background has zero score inside and nonpositive score at zero.
        score = (np.asarray(curve["observed"])/curve["predicted"]-1).sum()*3
        if curve["background"] == 0:
            assert score <= 1.e-4 and curve["background_se"] is None
        else:
            assert abs(score) < .01

