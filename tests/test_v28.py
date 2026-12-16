"""Workflow contracts using generated observations only."""
import csv
import io
import json
from pathlib import Path
import subprocess
import sys
import zipfile
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image
import pytest

from pl1 import exports, fit, paper
from pl1.analysis import Analysis, make_settings
from pl1.examples import _archive, make_examples
from pl1.protocol import load_recipe, recipe
from pl1.reader import load_dataset
from pl1.workspace import Workspace


def test_new_default_cli_wls_and_explicit_solver(tmp_path):
    helix = make_examples(tmp_path/"samples")[0]
    out = tmp_path/"results"
    r = subprocess.run([sys.executable, "-m", "pl1", "run", str(helix), "--res", "128",
                        "--point", "27", "19", "-o", str(out)], capture_output=True, encoding="utf8")
    assert r.returncode == 0, r.stderr[-500:]
    result = json.loads(r.stdout)
    assert result["backend"] == "cpu" and result["gate_mode"] == "manual"
    assert result["loss"] == "measured_wls" and result["valid_pixels"] > .98*6912
    q = json.loads((out/"analysis.json").read_text(encoding="utf8"))["fit"]["parameters"]
    assert q["components"] == 1 and q["model_choice"]=="strict" and q["radius"]==0
    work = Analysis(load_dataset(helix))
    ref = fit.fit_map(work.counts, fit.FitConfig(work.dataset.bin_ns, backend="cpu",
                      start=work.desktop_defaults()["start"], stop=work.n, rebin=2, loss="measured_wls"))
    for field in ("tau_amp", "wls_reduced", "background", "status"):
        actual = np.loadtxt(out/f"{field}.csv",delimiter=",")
        np.testing.assert_allclose(actual, ref.maps[field], equal_nan=True, rtol=1.e-7)
    assert not (out/"bic.csv").exists()


def make_file(tmp_path, height=5, width=6):
    p = tmp_path/"fixture.iss-tdflim"
    c,y,x,t = np.ogrid[:2,:height,:width,:256]
    a = 650 + 10*x + y + c
    data = np.rint(3 + a*np.exp(-t/12.) + 160*np.exp(-t/60.)).astype("<u2")
    data[:,0,0] = 0
    p.write_bytes(_archive(data,25.6))
    return p


def setup_run(tmp_path):
    path = make_file(tmp_path)
    ws = Workspace(tmp_path, path)
    ws.select(dict(epoch=ws.description()["epoch"],channel=1))
    cfg = dict(ws.description()["defaults"], start=0, stop=242, rebin=4, components=2,
               tau_init=[1.2,6.], amp_init=[None,160.], tau_fix=[True,False], amp_fix=[False,True])
    record = ws.description()
    data = dict(epoch=record["epoch"], rev=record["rev"], point=dict(x=3,y=2), settings=cfg)
    live=ws.point(data)
    job=ws.launch(data)
    ws._thread.join(15)
    state=ws.progress(dict(data,job=job["job"]))
    assert state["stage"]=="done"
    data.update(rev=state["rev"],trace_source="map",key="tau_int")
    return path, ws, live, data


def test_workbench_recipe_snapshot_and_source(tmp_path):
    path, ws, live, data=setup_run(tmp_path)
    saved = ws.point(data)
    assert saved["source"]=="map" and saved["settings"]==live["settings"]
    assert saved["values"]["valid"] and saved["values"]["amp_2"]==160
    assert saved["values"]["tau_1"]==1.2
    assert saved["values"]["dof"]==61-3
    assert not ws.run.result.maps["valid"][0,0]
    np.testing.assert_allclose(saved["model"],live["model"],rtol=1.e-9)
    for k in ("tau_1","tau_2","amp_1","amp_2","fraction_1","alpha_2","background","tau_int"):
        assert saved["values"][k]==pytest.approx(live["values"][k],rel=1.e-8)
    cfg=ws.run.settings
    config = recipe(ws.work,cfg)
    assert config["format"]=="PL1.TRPL/3"
    assert cfg==load_recipe(ws.work,json.dumps(config),backend="cpu")
    opts=dict(styles=dict(tau_int=dict(cmap="reverse:custom:000000,98abcd,ffffff",
                                       mode="manual",vmin=2,vmax=6)),paperStyle=dict(font="Arial"))
    record = ws.studio(dict(data,action="save",display=opts,layer="tau_int"))
    ws.close()
    fresh = Workspace(tmp_path,path)
    state=fresh.description()
    bad=dict(record,map_digest="bad")
    with pytest.raises(ValueError):
        fresh.studio(dict(epoch=state["epoch"],rev=state["rev"],record=bad,action="restore"))
    assert fresh.work.channel==0 and fresh.run is None
    new=fresh.studio(dict(epoch=state["epoch"],rev=state["rev"],record=json.loads(json.dumps(record)),
                          action="restore"))
    assert new["display"]==opts and new["trace_source"]=="map" and fresh.work.channel==1
    assert fresh.point(dict(data,epoch=new["workspace"]["epoch"],rev=new["workspace"]["rev"]))==saved
    fresh.close()


def test_publication_exports(tmp_path):
    path, ws, live, data=setup_run(tmp_path)
    opts=dict(style=dict(width_mm=145, font="Arial", title="Decay & response",dpi=300),
              points=[data["point"],dict(x=0,y=0)])
    z=ws.export(dict(data,format="paper_zip",paper=opts),tmp_path)
    with zipfile.ZipFile(z) as archive:
        assert archive.testzip() is None
        pic=Image.open(io.BytesIO(archive.read("TRPL.png")))
        assert pic.width==round(145*300/25.4)
        svg=ET.fromstring(archive.read("TRPL.svg"))
        assert svg.attrib["font-family"].startswith("Arial")
        assert svg.find(".//{*}g[@id='p1-component-2']") is not None
        assert svg.find(".//{*}g[@id='p1-residual']") is not None
        assert svg.find(".//{*}g[@id='p2-fit']/{*}polyline") is None
        rows=list(csv.DictReader(archive.read("Origin.csv").decode("utf-8-sig").splitlines()))
        assert len(rows)==256 and rows[-1]["P1_X3_Y2_model_counts"]==""
        np.testing.assert_array_equal([float(r["P1_X3_Y2_observed_counts"]) for r in rows], live["raw"])
        table=list(csv.DictReader(archive.read("parameters.csv").decode("utf-8-sig").splitlines()))
        assert table[0]["tau_fix_1"]=="True" and table[0]["amp_fix_2"]=="True"
        assert table[0]["source"]=="map" and table[1]["tau_int"]==""
    view=dict(vmin=0,vmax=8,cmap="reverse:custom:000000,98abcd,ffffff")
    opts.update(crop=[1,0,4,4],pitch=[.5,.5],scale=True,scale_um=.5)
    for kind in ("map","bar"):
        svg=ws.export(dict(data,format=f"paper_{kind}_svg",paper=opts,view=view),tmp_path)
        tree=ET.parse(svg)
        assert bool(tree.findall(".//{*}g[@id='map']"))==(kind=="map")
        assert bool(tree.findall(".//{*}g[@id='scale-bar']"))==(kind=="map")
        assert tree.find(".//{*}g[@id='colorbar']") is not None
    region=ws.export(dict(data,format="paper_roi",paper=opts),tmp_path)
    assert len(region.read_text(encoding="utf-8-sig").splitlines())==21
    ws.close()


def test_parallel_map_complete_and_cancel(tmp_path):
    work=Analysis(load_dataset(make_file(tmp_path,82,100)))
    cfg=make_settings(work.dataset,dict(work.desktop_defaults(), start=0,rebin=4))
    result=work.run(cfg)
    direct=fit.fit_map(work.counts,cfg.fit)
    for key in ("counts","tau_int","wls_reduced","status","background"):
        np.testing.assert_allclose(result.result.maps[key],direct.maps[key],equal_nan=True,rtol=1.e-8)
    with pytest.raises(fit.FitCancelled):
        work.run(cfg,cancel=lambda:True)


@pytest.mark.parametrize("code",["custom:aaa,ff00cc","reverse:undefined","custom:000000","custom:"+",".join(["abcdef"]*13)])
def test_reject_bad_palettes(code):
    with pytest.raises(ValueError):
        exports.color_lut(code)


def test_visible_log_range_uses_data_and_clips_lines_only(tmp_path):
    path,ws,live,data=setup_run(tmp_path)
    traces=[live,ws.point(dict(data,point=dict(x=2,y=2)))]
    untouched=json.dumps(traces, allow_nan=False)
    meta={}
    for mode in ("auto","full","manual"):
        s=paper.style(dict(log=True,y_mode=mode,y_min=4.,y_max=400.))
        tree=ET.fromstring(paper.trace_figure(traces,ws.work.active,s,"svg"))
        info=json.loads(tree.find("{*}metadata").text)
        png=Image.open(io.BytesIO(paper.trace_figure(traces,ws.work.active,s,"png")))
        assert json.loads(png.info["PL1"])==info
        meta[mode]=info
        bottom=info["axes_xyxy"][-1]
        group=tree.find(".//{*}g[@id='p1-component-1']")
        segments=group.findall("{*}polyline")
        assert segments
        for line in segments:
            ys=[float(p.split(",")[1]) for p in line.attrib["points"].split()]
            assert max(ys)<=bottom+1.e-6
            assert sum(abs(y-bottom)<1.e-6 for y in ys)<=1
        if mode!="full":
            assert info["clipped_below"]>0 and tree.find(".//{*}g[@id='display-limits']") is not None
    assert meta["full"]["y_limits"][0]<.001 and meta["full"]["clipped_below"]==0
    assert meta["auto"]["y_limits"][0]==1
    assert meta["manual"]["y_limits"]==[4.,400.] and meta["manual"]["clipped_above"]>0
    assert json.dumps(traces, allow_nan=False)==untouched
    with pytest.raises(ValueError):
        paper.style(dict(y_mode="manual",y_min=0,y_max=1))
    ws.close()

def test_local_bridge_uses_browser_range_and_retries_occupied_port(monkeypatch):
    from pl1 import server
    with server.Bridge(None) as first:
        assert first.host == "127.0.0.1:"+str(first.server_port)
        assert 49152 <= first.server_port <= 65535
        occupied = first.server_port
        actual = server.secrets.randbelow
        calls = []
        def draw(n):
            calls.append(n)
            return occupied-49152 if len(calls)==1 else actual(n)
        monkeypatch.setattr(server.secrets, "randbelow", draw)
        with server.Bridge(None) as another:
            assert len(calls) >= 2 and another.server_port != occupied
            assert 49152 <= another.server_port <= 65535
    with server.Bridge(None,port=occupied) as explicit:
        assert explicit.server_port == occupied

