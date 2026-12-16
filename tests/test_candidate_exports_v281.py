"""End-to-end export checks using synthetic fits, including retained last iterates."""
import csv
import io
import json
import zipfile
from xml.etree import ElementTree as ET

import numpy as np
from PIL import Image
import pytest

from pl1.examples import _archive
from pl1.workspace import Workspace


@pytest.fixture
def desktop(tmp_path):
    t=np.arange(128)
    row=np.rint([0*t, 3+700*np.exp(-t/2), 3+700*np.exp(-t/25),
                 3+700*np.exp(-t/7), 3+700*np.exp(-t/3)]).astype("<u2")
    path=tmp_path/"synthetic.iss-tdflim"
    path.write_bytes(_archive(np.tile(row,(1,3,1,1)),12.8))
    ws=Workspace(tmp_path,path)
    try:
        yield ws
    finally:
        ws.close()


def launch(ws,**overrides):
    state=ws.description()
    cfg=dict(state["defaults"],start=0,stop=125,rebin=2,background=3.,backend="cpu")
    cfg.update(overrides)
    data=dict(epoch=state["epoch"],rev=state["rev"],key="tau_int",point=dict(x=1,y=0),
              settings=cfg,trace_source="map")
    job=ws.launch(data)
    ws._thread.join(10)
    state=ws.progress(dict(data,job=job["job"]))
    assert state["stage"]=="done",state
    return dict(data,rev=state["rev"])


def csv_rows(contents):
    return list(csv.DictReader(io.StringIO(contents.decode("utf-8-sig"))))


@pytest.mark.parametrize("source",["live","map"])
@pytest.mark.parametrize("steps",[2,80])
def test_boundary_trace_and_paper_preserve_model_and_se(desktop,tmp_path,steps,source):
    data=launch(desktop,tau_min_ns=.7,max_iter=steps)
    data["trace_source"]=source
    trace=desktop.point(data)
    c=trace["candidate"]
    assert c["available"] and c["status"]==4 and c["last_iteration"]==(steps==2)
    err = trace["values"]["tau_se_1"]
    assert np.isfinite(err) and trace["values"]["valid"]
    expected=c["amp_1"]*np.exp(-np.arange(125)*.1/c["tau_1"])+3.
    with zipfile.ZipFile(desktop.export(dict(data,format="trace_bundle"),tmp_path)) as archive:
        details=json.loads(archive.read("trace.json"))
        assert details["candidate"]==c and details["solution_kind"]=="valid"
        assert details["valid"] and details["converged"]==(steps!=2)
        pars={r["parameter"]:r["value"] for r in csv_rows(archive.read("parameters.csv"))}
        assert pars["candidate_available"]=="False" and float(pars["tau_se_1"])==pytest.approx(err)
        assert pars["last_iteration"]==str(steps==2)
        assert pars["candidate_component_reasons_1"]==c["component_reasons"][0][0]
        rows=csv_rows(archive.read("trace.csv"))
        assert {r["valid"] for r in rows}=={"True"}
        assert {r["trace_source"] for r in rows}=={source}
        assert {r["solution_kind"] for r in rows}=={"valid"}
        assert rows[124]["group_background_counts"]=="3.0"
        np.testing.assert_allclose([float(r["native_model_counts"]) for r in rows[:125]],expected)
        assert all(not r["native_model_counts"] for r in rows[125:])
    opts=dict(style=dict(legend=False,log=False),points=[data["point"],dict(x=0,y=0)])
    with zipfile.ZipFile(desktop.export(dict(data,format="paper_zip",paper=opts),tmp_path)) as archive:
        meta=json.loads(archive.read("settings.json"))
        assert meta["trace_states"][0]["candidate"]==c
        svg=ET.fromstring(archive.read("TRPL.svg"))
        stamp=" ".join(svg.find(".//*[@id='fit-screening']").itertext())
        assert "Returned fit" in stamp and "No model" in stamp and "Rejected" not in stamp
        assert ("last iteration" in stamp)==(steps==2)
        with Image.open(io.BytesIO(archive.read("TRPL.png"))) as im:
            assert json.loads(im.info["PL1"])==json.loads(svg.find("{*}metadata").text)
        for element in ("fit","component-1","background","residual"):
            assert len(svg.find(f".//*[@id='p1-{element}']"))>0
            missing=svg.find(f".//*[@id='p2-{element}']")
            assert missing is None or len(missing)==0
        table=csv_rows(archive.read("parameters.csv"))
        assert [r["solution_kind"] for r in table]==["valid","unavailable"]
        assert float(table[0]["tau_se_1"])==pytest.approx(err) and table[1]["tau_1"]==""
        rows=csv_rows(archive.read("Origin.csv"))
        assert rows[0]["P1_valid"]=="True" and rows[0]["P1_status"]=="4"
        assert all(r["P2_X0_Y0_model_counts"]=="" for r in rows)
        for key,values in {"model":expected,"C1":expected-3,"background":np.full(125,3.),
                           "residual":np.asarray(trace["raw"][:125])-expected}.items():
            name="P1_X1_Y0_"+key+"_counts"
            np.testing.assert_allclose([float(r[name]) for r in rows[:125]],values,atol=1.e-11)
            assert all(not r[name] for r in rows[125:])
    hidden=desktop.export(dict(data,format="paper_svg",paper={"style":{"background":False}}),tmp_path)
    tree=ET.parse(hidden)
    assert tree.find(".//*[@id='p1-background']") is None
    assert tree.find(".//*[@id='p1-fit']/{*}polyline") is not None


@pytest.mark.parametrize("settings,status", [({"tau_init":[450.]},4),({"max_iter":2},6)])
def test_no_model_before_solve_but_returned_final_iterate_is_exported(desktop,tmp_path,settings,status):
    # The limit can be hit before solving. A status code alone cannot
    # license plotting initial guesses as a rejected, evaluated curve.
    data=launch(desktop,**settings)
    point=desktop.point(data)
    assert point["values"]["status"]==status and point["candidate"] is None
    with zipfile.ZipFile(desktop.export(dict(data,format="paper_zip"),tmp_path)) as archive:
        state=json.loads(archive.read("settings.json"))["trace_states"][0]
        has_return = status == 6
        assert state["solution_kind"] == ("valid" if has_return else "unavailable")
        assert state["last_iteration"] == has_return
        summary=csv_rows(archive.read("parameters.csv"))[0]
        assert bool(summary["tau_1"]) == bool(summary["background"]) == has_return
        trace=csv_rows(archive.read("point_1.csv"))
        assert any(r["native_model_counts"] for r in trace) == has_return
        assert any(r["residual_counts"] for r in trace) == has_return
        if has_return:
            np.testing.assert_allclose([float(r["native_model_counts"]) for r in trace[:125]], point["native_model"][:125])
        tree=ET.fromstring(archive.read("TRPL.svg"))
        assert (tree.find(".//*[@id='p1-fit']/{*}polyline") is not None) == has_return
        assert (tree.find(".//*[@id='p1-residual']") is not None) == has_return


def test_fixed_model_multiple_advisories(desktop,tmp_path):
    data=launch(desktop,components=2,tau_init=[1.,1.01],tau_fix=[True,True],
                amp_init=[50.,.0001],amp_fix=[True,True])
    record=desktop.point(data)
    c=record["candidate"]
    assert c["status"]==5 and c["evaluation_only"] and not c["last_iteration"]
    assert c["component_flags_2"]==48 and record["values"]["valid"]
    rows=csv_rows(desktop.export(dict(data,format="paper_summary"),tmp_path).read_bytes())
    row=rows[0]
    assert row["candidate_pairs"]=="1+2" and row["candidate_component_flags_2"]=="48"
    assert row["candidate_component_reasons_2"]==" | ".join(c["component_reasons"][1])
    assert row["evaluation_only"]=="True" and row["converged"]=="False"
    assert row["used_components"]=="2" and row["candidate_components"]=="2"
    assert not any(row[k] for k in ("tau_se_1","tau_se_2","amp_se_1","amp_se_2"))
    tree=ET.parse(desktop.export(dict(data,format="paper_svg"),tmp_path))
    stamp=" ".join(tree.find(".//*[@id='fit-screening']").itertext())
    assert "evaluation only" in stamp and "C1/C2 close" in stamp and "weak area" in stamp


@pytest.mark.parametrize("steps",[2,80])
def test_current_map_policy_and_unavailable_pixels(desktop,tmp_path,steps):
    data=launch(desktop,tau_min_ns=.7,max_iter=steps)
    for include in (False,True):
        state=desktop.candidates(dict(data,include_candidates=include))
        data["rev"]=state["rev"]
        policy=desktop.run.policy()
        assert not policy["include_candidates"]
        assert policy["valid"] == 12 and policy["unavailable_count"] == 3
        assert policy["candidate_count"]==0 and policy["last_iteration_count"]==(12 if steps==2 else 0)
        folder=tmp_path/str(include)
        folder.mkdir()
        with zipfile.ZipFile(desktop.export(dict(data,format="bundle"),folder)) as archive:
            meta=json.loads(archive.read("analysis.json"))
            assert meta["fit"]["candidate_policy"]==policy
            assert meta["trace"]["solution_kind"]=="valid"
            diagnostics=csv_rows(archive.read("candidate_diagnostics.csv"))
            assert len(diagnostics)==9 and all(r["valid"]=="True" for r in diagnostics)
            assert all(r["last_iteration"]==str(steps==2) for r in diagnostics)
            matrix=np.loadtxt(io.BytesIO(archive.read("tau_int.csv")),delimiter=",")
            assert np.isnan(matrix[0,0]) and np.isfinite(matrix[0,1])
            assert np.isfinite(np.loadtxt(io.BytesIO(archive.read("tau_se_1.csv")),delimiter=",")[0,1])
            with Image.open(io.BytesIO(archive.read("tau_int.tif"))) as im:
                assert json.loads(im.tag_v2[270])["candidate_policy"]==policy
                np.testing.assert_allclose(np.asarray(im),matrix,equal_nan=True,rtol=1.e-6)
        region=csv_rows(desktop.export(dict(data,format="paper_roi"),folder).read_bytes())
        assert region[1]["fit_valid"]=="1" and region[1]["solution_kind"]=="valid"
        assert region[1]["candidate_included"]=="0"
        assert float(region[1]["tau_int"]) == pytest.approx(matrix[0,1])
        assert region[1]["last_iteration"]==str(int(steps==2))
        assert region[0]["solution_kind"]=="unavailable" and region[0]["tau_int"]==""
        if include:
            svg=ET.parse(desktop.export(dict(data,format="paper_map_svg"),folder))
            assert json.loads(svg.find("{*}metadata").text)["candidate_policy"]==policy
            stamp = " ".join(svg.getroot().itertext())
            assert "rejected candidates" not in stamp
            assert ("unconverged final iterates" in stamp) == (steps == 2)


def test_final_iteration_is_not_a_legacy_filter_and_display_is_not_numeric_normalization(desktop,tmp_path):
    data=launch(desktop,max_iter=2)
    maps=desktop.run.result.maps
    policy=desktop.run.policy()
    last=maps["valid"] & ~maps["converged"]
    assert maps["status"][0,1]==6 and last[0,1]
    assert policy["candidate_count"]==0 and policy["last_iteration_count"]==int(last.sum())
    np.testing.assert_array_equal(maps["last_iteration_mask"],last)
    raw=maps["tau_int"].copy()
    assert np.isnan(raw[0,0]) and np.isfinite(raw[0,1])
    norm=(raw-np.nanmin(raw))/(np.nanmax(raw)-np.nanmin(raw))
    for explicit in (False,True):
        payload=dict(data,view={"normalized":not explicit})
        if explicit:
            payload["numeric_normalized"]=True
        expected=norm if explicit else raw
        csvfile=desktop.export(dict(payload,format="csv"),tmp_path)
        tiffile=desktop.export(dict(payload,format="tif"),tmp_path)
        assert csvfile.stem.endswith("_norm")==tiffile.stem.endswith("_norm")==explicit
        np.testing.assert_allclose(np.loadtxt(csvfile,delimiter=","),expected,equal_nan=True)
        with Image.open(tiffile) as im:
            meta=json.loads(im.tag_v2[270])
            assert meta["normalized"]==explicit and meta["candidate_policy"]==policy
            np.testing.assert_allclose(np.asarray(im),expected,equal_nan=True,rtol=1.e-6)
    with zipfile.ZipFile(desktop.export(dict(data,format="bundle",display={"tau_int":{"normalized":True}}),tmp_path)) as z:
        meta=json.loads(z.read("analysis.json"))
        assert meta["fit"]["candidate_policy"]==policy and meta["trace"]["last_iteration"]
        np.testing.assert_allclose(np.loadtxt(io.BytesIO(z.read("tau_int.csv")),delimiter=","),raw,equal_nan=True)
        np.testing.assert_array_equal(np.loadtxt(io.BytesIO(z.read("last_iteration_mask.csv")),delimiter=","),last)
        with Image.open(io.BytesIO(z.read("last_iteration_mask.tif"))) as im:
            np.testing.assert_array_equal(np.asarray(im),last)
        point=csv_rows(z.read("trace.csv"))
        assert len(point)==128 and {r["last_iteration"] for r in point}=={"True"}
        assert {r["status"] for r in point}=={"6"}
        assert [int(float(r["raw_counts"])) for r in point]==desktop.point(data)["raw"]
    # The ROI table records final-iterate information separately from the old candidate flag.
    region=csv_rows(desktop.export(dict(data,format="paper_roi"),tmp_path).read_bytes())
    assert (region[1]["fit_status"],region[1]["last_iteration"],region[1]["candidate_available"])==("6","1","0")
    np.testing.assert_array_equal(maps["tau_int"],raw)
