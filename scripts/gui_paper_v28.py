"""Offline paper and verified workspace round trip with a generated two-frame acquisition."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
from PIL import Image
from gui_smoke import run, wait_run
from gui_workbench_v28 import movie


def action_point(page, fn):
    with page.expect_response("**/api/point") as resp:
        fn()
    assert resp.value.ok, resp.value.json()
    return resp.value.json()


def step(page, selector, value):
    page.fill(selector, str(value))
    page.press(selector,"Tab")


def download(page, selector, name):
    with page.expect_download(timeout=30000) as dl:
        page.click(selector)
    path=folder/name
    dl.value.save_as(path)
    return path


def exit_work(page):
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


def start(page):
    wait_run(page,"/6,912")
    page.click("#open")
    with page.expect_file_chooser() as chooser:
        page.click("#choose")
    action_point(page,lambda:chooser.value.set_files([src,src.with_suffix(".set")]))
    page.wait_for_selector("#blocker",state="hidden")


def exercise(page,tmp,screens):
    def shot(name):
        if screens:
            screens.mkdir(parents=True,exist_ok=True)
            page.screenshot(path=screens/(name+".png"))
    def preview():
        with page.expect_response("**/api/export") as resp:
            page.click("#pub-preview")
        assert resp.value.ok,resp.value.json()
        page.wait_for_selector("#pub-image")
        assert page.locator("#pub-image").evaluate("async el=>{await el.decode();return el.naturalWidth>500}")
    start(page)
    action_point(page,lambda:page.click("#frame-next"))
    action_point(page,lambda:page.click('#components [data-value="2"]'))
    action_point(page,lambda:step(page,"#start",15.125))
    action_point(page,lambda:step(page,"#stop",101))
    action_point(page,lambda:step(page,"#tau-init-1",2.15))
    action_point(page,lambda:page.check("#tau-fix-1"))
    amp=301*np.exp(-2./11.5)
    action_point(page,lambda:step(page,"#amp-init-2",amp))
    live=action_point(page,lambda:page.check("#amp-fix-2"))
    assert live["values"]["valid"]
    page.click("#fit-map")
    wait_run(page,"/48")
    replay=action_point(page,lambda:page.click('#trace-source [data-value="map"]'))
    assert replay["values"]["amp_2"]==amp and replay["values"]["tau_1"]==2.15
    assert replay["settings"]==live["settings"]
    np.testing.assert_allclose(live["model"],replay["model"],rtol=2.e-6)
    (folder/"reference.json").write_text(json.dumps(replay))
    page.click("#paper")
    page.fill("#pub-title","TRPL · Position series")
    page.fill("#pub-x","2")
    page.click("#pub-add")
    page.select_option("#pub-font","Times New Roman")
    page.fill("#pub-width_mm","153")
    page.fill("#pub-line_pt","1.4")
    page.fill("#pub-font_pt","9")
    preview()
    shot("01-traces")
    archive=download(page,"#pub-zip","curves.zip")
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        t=list(csv.DictReader(z.read("Origin.csv").decode("utf-8-sig").splitlines()))
        assert len(t)==1024
        np.testing.assert_array_equal([float(x["P1_X4_Y3_observed_counts"]) for x in t], raw[1,3,4])
        np.testing.assert_array_equal([float(x["P2_X2_Y3_observed_counts"]) for x in t], raw[1,3,2])
        pars=list(csv.DictReader(z.read("parameters.csv").decode("utf-8-sig").splitlines()))
        assert all(r["source"]=="map" and r["tau_fix_1"]=="True" and r["amp_fix_2"]=="True" for r in pars)
        assert float(pars[0]["amp_2"])==amp and float(pars[0]["tau_1"])==2.15
        (folder/"trace.png").write_bytes(z.read("TRPL.png"))
        tree=ET.fromstring(z.read("TRPL.svg"))
        assert tree.find(".//{*}g[@id='p2-component-2']/{*}polyline") is not None
        assert tree.find(".//{*}g[@id='p1-residual']") is not None
        assert tree.attrib["font-family"].startswith("Times New Roman")
    page.select_option("#pub-y-mode","full")
    full=ET.parse(download(page,"#pub-svg","full.svg"))
    info=json.loads(full.find("{*}metadata").text)
    assert info["y_limits"][0]<1.e-10 and info["clipped_below"]==0
    page.select_option("#pub-y-mode","manual")
    page.fill("#pub-y-min","3.5")
    page.fill("#pub-y-max","950")
    preview()
    cropped=ET.parse(download(page,"#pub-svg","cropped.svg"))
    info=json.loads(cropped.find("{*}metadata").text)
    assert info["y_limits"]==[3.5,950.] and info["clipped_below"] and info["clipped_above"]
    page.uncheck("#pub-log");page.uncheck("#pub-residual")
    preview()
    svg=download(page,"#pub-svg","linear.svg")
    assert ET.parse(svg).find(".//{*}g[@id='p1-residual']") is None
    page.check("#pub-log")
    page.check("#pub-residual")
    page.select_option("#pub-kind","map")
    page.select_option("#pub-layer","1")
    page.select_option("#pub-cmap","custom")
    page.fill("#pub-title","Weighted lifetime")
    page.fill("#pub-custom","#182e5e, #327c96, #ffdc76")
    page.check("#pub-reverse")
    page.fill("#pub-lo","3");page.fill("#pub-hi","15")
    page.fill("#pub-x0","1");page.fill("#pub-y0","1")
    page.check("#pub-scale")
    page.fill("#pub-scale-um","0.5")
    page.click("#pub-link")
    page.locator("#pub-hint").filter(has_text="已统一").wait_for()
    preview()
    shot("02-map")
    image=download(page,"#pub-png","map.png")
    with Image.open(image) as im:
        info=json.loads(im.info["PL1"])
        assert info["cmap"]=="reverse:custom:182e5e,327c96,ffdc76" and info["scale_um"]==.5
        assert info["crop_xyxy"]==[1,1,7,5]
        assert abs(im.width-153*300/25.4)<1
    region=download(page,"#pub-region","region.csv")
    assert len(region.read_text(encoding="utf-8-sig").splitlines())==1+35
    a=np.loadtxt(download(page,"#pub-matrix","values.csv"),delimiter=",")
    with Image.open(download(page,"#pub-tiff","values.tif")) as im:
        b=np.asarray(im)
    np.testing.assert_allclose(a,b,rtol=1.e-6,equal_nan=True)
    assert np.isnan(b[1,1])
    page.select_option("#pub-kind","bar")
    tree=ET.parse(download(page,"#pub-svg","bar.svg"))
    assert not tree.findall(".//{*}g[@id='map']") and tree.findall(".//{*}g[@id='colorbar']")
    page.click("#d-close")
    page.click("#workspace")
    record=json.loads(download(page,"#ks-save","workspace.json").read_text())
    assert record["trace_source"]=="map" and record["source"]["frame_index_0based"]==1
    assert record["display"]["styles"]["tau_1"]["cmap"]==info["cmap"]
    assert record["display"]["paperStyle"]["style"]["width_mm"]==153
    page.click("#d-close")
    exit_work(page)


def restore(page,tmp,screens):
    start(page)
    page.click("#workspace")
    page.set_input_files("#ks-file",folder/"workspace.json")
    with page.expect_response("**/api/studio") as restored:
        page.click("#ks-open")
    assert restored.value.ok,restored.value.json()
    page.wait_for_selector("#dialog",state="hidden")
    assert page.input_value("#frame-index")=="2"
    assert page.input_value("#layer")=="tau_int"
    assert page.is_checked("#tau-fix-1") and page.is_checked("#amp-fix-2")
    assert page.is_disabled("#tau-init-1")
    assert float(page.input_value("#start"))==15.125 and float(page.input_value("#stop"))==101.
    assert page.input_value("#rebin")=="4"
    assert page.locator('#trace-source [data-value="map"]').get_attribute('aria-pressed')=='true'
    page.click("#details")
    with zipfile.ZipFile(download(page,"#detail-zip","restored.zip")) as z:
        actual=json.loads(z.read("trace.json"))
        expected=json.loads((folder/"reference.json").read_text())
        assert actual["source"]=="map"
        assert actual["values"]==expected["values"] and actual["settings"]==expected["settings"]
    if page.is_visible("#dialog"):
        page.click("#d-close")
    page.click("#paper")
    assert page.input_value("#pub-font")=="Times New Roman"
    assert len(page.locator("#pub-chips button").all())==2
    assert page.input_value("#pub-width_mm")=="153"
    assert page.input_value("#pub-y-mode")=="manual"
    assert page.input_value("#pub-y-min")=="3.5" and page.input_value("#pub-y-max")=="950"
    page.click("#d-close")
    exit_work(page)


if __name__=="__main__":
    ap=argparse.ArgumentParser()
    ap.add_argument("--browser")
    ap.add_argument("--screenshots",type=Path)
    ap.add_argument("--executable",type=Path)
    args=ap.parse_args()
    with TemporaryDirectory() as temp:
        folder=Path(temp)
        src=folder/"series.iss-tdflim"
        raw=movie(src)
        run(args,exercise,"TRPL, multi-point, SVG/PNG, Origin, scale, custom LUT and numerical maps")
        run(args,restore,"new process, frame, fitted row constraints and figure style round-trip")
