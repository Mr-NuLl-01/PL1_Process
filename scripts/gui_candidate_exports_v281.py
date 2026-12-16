"""Synthetic last-iterate candidate export, publication and correlation smoke test."""
from __future__ import annotations

import argparse
import csv
import io
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
from PIL import Image
from gui_smoke import run, wait_run
from pl1.examples import _archive


def records(data):
    return list(csv.DictReader(io.StringIO(data.decode("utf-8-sig"))))


def exercise(page,tmp,screens):
    destination=screens or tmp
    destination.mkdir(exist_ok=True,parents=True)
    t=np.arange(128)
    row=np.rint([0*t,3+700*np.exp(-t/2),3+700*np.exp(-t/25),
                 3+700*np.exp(-t/7),3+700*np.exp(-t/3)]).astype("<u2")
    src=tmp/"CandidateFixture.iss-tdflim"
    src.write_bytes(_archive(np.tile(row,(1,3,1,1)),12.8))

    def get(selector, filename):
        with page.expect_download() as dl:
            page.click(selector)
        path=destination/filename
        dl.value.save_as(path)
        return path

    def field(selector,value):
        page.fill(selector,str(value))
        page.press(selector,"Tab")

    def ready():
        page.wait_for_selector("#blocker",state="hidden")
        page.wait_for_function("()=>!document.querySelector('#export').disabled")

    def compare(include):
        page.click("#correlation")
        page.wait_for_selector("#ph-stage",state="visible")
        assert page.input_value("#ph-y")=="tau_int"
        assert "未收敛" in page.inner_text("#ph-stat")
        rows=records(get("#ph-csv",f"pair_{include}.csv").read_bytes())
        assert len(rows)==15
        assert rows[0]["solution_kind"]=="unavailable"
        assert rows[1]["valid"]==rows[1]["fit_valid"]=="0" and rows[1]["fit_status"]=="4"
        assert rows[1]["solution_kind"]=="candidate" and rows[1]["last_iteration"]=="1"
        assert rows[1]["x_from_candidate"]=="0"
        assert rows[1]["y_from_candidate"]==rows[1]["pair_finite"]==str(int(include))
        assert rows[1]["candidate_available"]=="1" and rows[1]["candidate_included"]==str(int(include))
        assert rows[2]["solution_kind"]=="unavailable" and rows[2]["fit_status"]=="6"
        assert float(rows[1]["x_value"])==row[1].sum()
        if include:
            page.click("#ph-suggest")
            selected=records(get("#ph-selected","selected.csv").read_bytes())
            assert selected and all(r["last_iteration"]=="1" and r["fit_valid"]=="0" for r in selected)
            with Image.open(get("#ph-mask","selected.tif")) as image:
                assert json.loads(image.tag_v2[270])["config"]["candidate_policy"]["last_iteration_count"]==9
        svg=ET.parse(get("#ph-svg",f"pair_{include}.svg"))
        meta=json.loads(svg.find("{*}metadata").text)
        assert meta["display"]["shown"]==(9 if include else 0)
        policy=meta["config"]["candidate_policy"]
        assert policy["include_candidates"]==include
        assert policy["candidate_pairs"]==policy["last_iteration_pairs"]==(9 if include else 0)
        assert policy["valid"]==0 and policy["unavailable_count"]==6
        assert ("unconverged final iterates" in " ".join(svg.getroot().itertext()))==include
        if screens:
            page.screenshot(path=screens/f"pair_{include}.png")
        page.click("#d-close")

    wait_run(page,"/6,912")
    page.click("#open")
    with page.expect_file_chooser() as chooser:
        page.click("#choose")
    chooser.value.set_files(src)
    wait_run(page,"/15")
    page.select_option("#rebin","2")
    field("#start",0)
    page.select_option("#bg-mode","fixed")
    field("#background",3)
    if not page.is_visible("#iterations"):
        page.click("#advanced summary")
    field("#tau-min",.7)
    field("#iterations",2)
    field("#px",1)
    with page.expect_response("**/api/run"):
        page.click("#fit-map")
    wait_run(page,"0/15")
    with page.expect_response("**/api/point") as resp:
        page.click('#trace-source [data-value="map"]')
    trace=resp.value.json()
    assert trace["candidate"]["last_iteration"] and trace["source"]=="map"
    assert trace["values"]["tau_se_1"] is None and not trace["values"]["valid"]
    page.uncheck("#show-background")
    page.click("#details")
    assert "末次迭代" in page.inner_text("#detail-candidate")
    with zipfile.ZipFile(get("#detail-zip","diagnostic.zip")) as archive:
        assert json.loads(archive.read("trace.json"))["last_iteration"]
        pars={r["parameter"]:r["value"] for r in records(archive.read("parameters.csv"))}
        assert pars["valid"]=="False" and not pars["tau_se_1"]
    page.wait_for_selector("#dialog",state="hidden")
    page.click("#paper")
    assert "末次迭代" in page.inner_text("#pub-screening")
    assert page.is_checked("#pub-background")
    page.uncheck("#pub-legend")
    page.uncheck("#pub-log")
    page.click("#pub-preview")
    page.wait_for_selector("#pub-image")
    page.locator("#pub-image").evaluate("async e=>await e.decode()")
    if screens:
        page.screenshot(path=screens/"paper.png")
    with zipfile.ZipFile(get("#pub-zip","paper.zip")) as archive:
        svg=ET.fromstring(archive.read("TRPL.svg"))
        assert "not converged" in " ".join(svg.find(".//*[@id='fit-screening']").itertext())
        assert svg.find(".//*[@id='p1-background']/{*}polyline") is not None
        series=records(archive.read("Origin.csv"))
        assert series[0]["P1_last_iteration"]=="True" and series[0]["P1_valid"]=="False"
        np.testing.assert_allclose([float(r["P1_X1_Y1_model_counts"]) for r in series],trace["native_model"])
        assert not records(archive.read("parameters.csv"))[0]["tau_se_1"]
    page.uncheck("#pub-background")
    assert ET.parse(get("#pub-svg","no-background.svg")).find(".//*[@id='p1-background']") is None
    page.click("#d-close")
    assert not page.is_checked("#show-background")
    compare(False)
    with page.expect_response("**/api/candidates"):
        page.check("#include-candidates")
    ready()
    compare(True)
    page.click("#paper")
    page.select_option("#pub-kind","map")
    page.select_option("#pub-layer","1")
    assert "末次迭代" in page.inner_text("#pub-stats")
    roi=records(get("#pub-region","roi.csv").read_bytes())
    assert roi[1]["fit_valid"]=="0" and roi[1]["last_iteration"]=="1" and roi[1]["tau_int"]
    svg=ET.parse(get("#pub-svg","map.svg"))
    assert json.loads(svg.find("{*}metadata").text)["candidate_policy"]["last_iteration_count"]==9
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable",type=Path)
    parser.add_argument("--screenshots",type=Path)
    run(parser.parse_args(),exercise,"unconverged candidate / publication / map and correlation provenance")
