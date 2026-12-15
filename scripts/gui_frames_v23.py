"""Exercise XY frame import, navigation and exports in an isolated browser.

python scripts/gui_frames_v23.py --screenshots out/frames
Add --executable path/to/PL1_Process.exe to check a frozen build.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from xml.etree import ElementTree as ET
import zipfile

import numpy as np
from PIL import Image

from gui_smoke import download, wait_run, run
from pl1.examples import _setup, _xml


def synthetic(path):
    # Off-axis expanding wavefronts in several XY frames. The peak position,
    # intensity and time constant change independently, no file inputs.
    nf, h, w, bins = 4, 28, 40, 192
    i, y, x, k = np.ogrid[:nf, :h, :w, :bins]
    r = np.hypot(x-14-i*3, y-14+.18*x)
    rings = np.exp(-((r-6-i*.65)/2.7)**2)
    amp = (400 + 1200*rings + 86*i + 25*x) * np.exp(-r/23)
    t = k-(16+5*i)
    tau = 10 + 7*rings + .32*y + 2*i
    data = np.rint(1.75 + amp*(t>=0)*np.exp(-np.maximum(t, 0)/tau)).astype("<u2")
    shape = (1, h, w, bins)
    core = _xml(shape, 24.).replace(b"<FrameCount>1", f"<FrameCount>{nf}".encode())
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("dataProps/Core.xml", core)
        z.writestr("data/PrimaryDecayData.bin", data.tobytes())
    path.with_suffix(".set").write_bytes(_setup(shape, 24.))
    return data


def exercise(page, tmp, screens):
    def settle():
        page.wait_for_selector("#blocker", state="hidden")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")

    def frame(fn, index, radius=0):
        with page.expect_response("**/api/point") as reply:
            fn()
        trace = reply.value.json()
        assert reply.value.ok, trace.get("error")
        settle()
        assert page.input_value("#frame-index") == str(index+1)
        assert f"{index+1} / {len(a)}" in page.inner_text("#frame-caption")
        assert trace["settings"]["radius"] == radius
        x, y = int(page.input_value("#px")), int(page.input_value("#py"))
        raw = a[index, y-radius:y+radius+1, x-radius:x+radius+1].sum((0,1))
        np.testing.assert_array_equal(trace["raw"], raw)
        assert np.argmax(raw) == 16 + 5*index

    def shot(name, width, height):
        page.set_viewport_size({"width":width,"height":height})
        page.mouse.move(0,0)
        page.locator("#frame-index").scroll_into_view_if_needed()
        settle()
        assert page.evaluate("""() => {
          const selectors = ['#frame-controls','.frame-stepper','#frame-caption'];
          return document.documentElement.scrollWidth<=innerWidth &&
              selectors.every(key => {const el = document.querySelector(key);
                return el.offsetWidth && el.scrollWidth<=el.clientWidth+1;});
        }""")
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens / (name+".png"))

    wait_run(page, "/6,912")
    assert not page.is_visible("#frame-controls")
    source = tmp / "Synthetic_Rings.iss-tdflim"
    a = synthetic(source)
    page.click("#open")
    with page.expect_file_chooser() as picked:
        page.click("#choose")
    frame(lambda:picked.value.set_files([source, source.with_suffix(".set")]), 0)
    assert page.is_disabled("#frame-prev") and page.is_hidden("#channel-row")
    assert page.is_visible("#empty-map")
    for bad in ["0", "5", "1.5"]:
        page.fill("#frame-index", bad)
        page.press("#frame-index", "Enter")
        assert page.input_value("#frame-index") == "1" and "帧号" in page.inner_text("#toast")
    frame(lambda:page.click("#frame-next"), 1)
    frame(lambda:page.select_option("#radius", "1"), 1, 1)
    page.fill("#frame-index", "4")
    frame(lambda:page.press("#frame-index","Enter"), 3, 1)
    assert page.is_disabled("#frame-next")
    page.click("#fit-map")
    wait_run(page,"/1,120")
    shot("01-frame-map",1440,900)
    shot("02-frame-compact",1024,650)
    page.click("#about-file")
    assert "4 / 4" in page.inner_text("#d-body")
    page.click("#d-close")
    archive = download(page, tmp, "bundle")
    assert "_frame4_" in archive.name
    with zipfile.ZipFile(archive) as z:
        assert z.testzip() is None
        info=json.loads(z.read("analysis.json"))
        assert info["source"]["frame"]==3 and info["frame_count"]==4
        with z.open("intensity.csv") as f:
            np.testing.assert_array_equal(np.loadtxt(f,delimiter=","),a[3].sum(-1))
    with Image.open(download(page,tmp,"tif",0)) as tif:
        assert json.loads(tif.tag_v2[270])["frame_index_0based"]==3
        np.testing.assert_array_equal(np.asarray(tif),a[3].sum(-1))
    page.click("#experiment-menu")
    page.click("#exp-phasor")
    page.wait_for_selector("#ph-stage",state="visible")
    assert "帧 4" in page.inner_text("#ph-count")
    for ext in ["csv","svg"]:
        with page.expect_download() as d:
            page.click("#ph-"+ext)
        asset = tmp / d.value.suggested_filename
        assert "_frame4" in asset.name
        d.value.save_as(asset)
        if ext=="svg":
            record = json.loads(ET.parse(asset).getroot().find("{*}metadata").text)
            assert record["frame_1based"]==4 and record["frame_count"]==4
        else:
            with asset.open(encoding="utf-8-sig") as data:
                rows=list(csv.DictReader(data))
            assert len(rows)==a.shape[1]*a.shape[2]
            assert all(r["frame_1based"]==r["frame_count"]=="4" for r in rows)
    page.click("#d-close")
    page.click("#frame-prev")
    page.click("#frame-stay")
    assert page.input_value("#frame-index")=="4" and page.is_hidden("#empty-map")
    page.click("#frame-prev")
    frame(lambda:page.click("#frame-apply"), 2, 1)
    assert page.is_visible("#empty-map") and page.is_disabled("#layer")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--browser")
    ap.add_argument("--executable", type=Path)
    ap.add_argument("--screenshots", type=Path)
    run(ap.parse_args(), exercise, "XY frame navigation / selected frame exports / fit reset")
