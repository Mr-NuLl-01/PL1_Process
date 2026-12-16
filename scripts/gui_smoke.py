"""Exercise the actual localhost GUI using generated data only.

Optional developer QA: pip install playwright && playwright install chromium
Example: python scripts/gui_smoke.py --screenshots out/gui
Use --executable path/to/PL1_Process.exe to smoke-test a frozen bundle.
"""
from __future__ import annotations

import argparse
import csv
import io
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory
import zipfile

import numpy as np
from PIL import Image
from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from pl1.examples import make_examples, _archive, _setup
from pl1.reader import load_dataset


def drag(page, selector, x0, y0, x1, y1):
    box = page.locator(selector).bounding_box()
    assert box
    page.mouse.move(box["x"] + x0 * box["width"], box["y"] + y0 * box["height"])
    page.mouse.down()
    page.mouse.move(box["x"] + x1 * box["width"], box["y"] + y1 * box["height"], steps=8)
    page.mouse.up()


def wait_run(page, denominator, timeout=60000):
    page.wait_for_function(
        'text => !document.querySelector("#blocker").offsetWidth && '
        '!document.querySelector("#export").disabled && '
        'document.querySelector("#run-note").textContent.includes(text)',
        arg=denominator, timeout=timeout,
    )


def legacy_setup(page, *, order=1, follow=True):
    """Select the old synthetic scenario via the current desktop controls.

    WLS, strict orders and the common ns gate are tested separately by
    gui_workbench_v28.py. Never substitute a server call for the UI here.
    """
    page.click('#units [data-value="bin"]')
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.select_option("#p-loss", "poisson")
    page.select_option("#p-order", str(order))
    if follow:
        page.select_option("#p-gate", "local_after")
    if order > 1:
        page.check("#p-bic")
    with page.expect_response("**/api/point") as response:
        page.click("#p-use")
    trace = response.value.json()
    assert response.value.ok and trace["settings"]["loss"] == "poisson", trace.get("error")
    page.wait_for_selector("#dialog", state="hidden")
    page.evaluate("() => new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve)))")
    return trace


def diagnostics(page):
    page.click("#experiment-menu")
    page.click("#exp-diagnostics")


def download(page, temp, kind, slot=None, *, numeric_normalized=False):
    page.click("#export")
    if slot is not None:
        page.select_option("#ex-layer", str(slot))
    if kind in ("csv", "tif"):
        assert not page.is_checked("#ex-numeric-normalize")
        if numeric_normalized:
            page.check("#ex-numeric-normalize")
    with page.expect_download(timeout=60000) as record:
        page.click("#dl-" + kind)
    path = temp / record.value.suggested_filename
    record.value.save_as(path)
    return path


def exercise(page, temp, screens):
    wait_run(page, "/6,912")
    assert "合成示例" in page.inner_text("#synthetic")
    assert page.locator("#layer").input_value() == "tau_int"

    def view(name, width, height):
        page.set_viewport_size({"width": width, "height": height})
        page.wait_for_function("() => document.querySelector('#map0').width > 200")
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        for plot in ("map0", "map1", "trace", "hist"):
            box = page.locator("#" + plot).bounding_box()
            assert box["width"] > 150 and box["height"] > 75, (plot, box)
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.mouse.move(0, 0)
            page.screenshot(path=screens / (name + ".png"))

    view("01-compact", 1280, 720)
    view("02-default", 1500, 950)
    page.click("#map0", position={"x": 180, "y": 120})
    x = int(page.input_value("#px"))
    assert x != 48
    page.keyboard.press("ArrowRight")
    assert int(page.input_value("#px")) == x + 1
    page.click("#zoom-in")
    assert page.inner_text("#fit-view") == "200%"
    page.click("#fit-view")
    page.keyboard.down("Shift")
    with page.expect_response("**/api/point") as roi_response:
        drag(page, "#map0", .38, .30, .56, .54)
    page.keyboard.up("Shift")
    assert "×" in page.inner_text("#area-text")
    page.wait_for_function("() => document.querySelector('#trace-desc').textContent.includes('选区')")
    with page.expect_response("**/api/point"):
        page.keyboard.press("Escape")
    page.wait_for_function("() => document.querySelector('#area-text').hidden")
    assert roi_response.value.ok
    page.click('#units [data-value="ns"]')
    assert float(page.input_value("#stop")) == 32
    page.click('#units [data-value="bin"]')
    drag(page, "#trace", .22, .55, .80, .4)
    assert 26 < int(page.input_value("#start")) < int(page.input_value("#stop")) < 255
    page.click("#export")
    assert page.is_disabled("#dl-bundle")
    page.click("#d-close")
    page.click("#reset")
    page.click('#yscale [data-value="linear"]')
    page.select_option("#hist-bins", "32")
    page.click('#hist-source [data-value="1"]')
    page.click('.color-btn[data-slot="1"]')
    page.click('[data-cmap="magma"]')
    page.check("#normalize")
    page.click("#color-apply")
    page.wait_for_selector("#dialog", state="hidden")
    # Display normalization is not permission to transform numeric output.
    # Check both formats, including the UI checkbox's default on every open.
    raw = np.loadtxt(download(page, temp, "csv", 1), delimiter=",")
    assert raw.shape == (72, 96) and np.nanmax(raw) > 1
    with Image.open(download(page, temp, "tif", 1)) as im:
        assert im.mode == "F"
        np.testing.assert_allclose(np.asarray(im), raw, equal_nan=True, rtol=1e-6)
    matrix = np.loadtxt(download(page, temp, "csv", 1, numeric_normalized=True), delimiter=",")
    expected = (raw-np.nanmin(raw))/(np.nanmax(raw)-np.nanmin(raw))
    np.testing.assert_allclose(matrix, expected, equal_nan=True, atol=1e-12)
    with Image.open(download(page, temp, "tif", 1, numeric_normalized=True)) as im:
        assert im.mode == "F"
        np.testing.assert_allclose(np.asarray(im), matrix, equal_nan=True, atol=1e-7)
    again = np.loadtxt(download(page, temp, "csv", 1), delimiter=",")
    np.testing.assert_array_equal(again, raw)
    with Image.open(download(page, temp, "png")) as im:
        assert im.width > 256 and im.height > 256
        im.verify()
    hist = download(page, temp, "hist")
    assert len(hist.read_text(encoding="utf-8-sig").splitlines()) == 33
    tr = download(page, temp, "trace")
    assert len(tr.read_text(encoding="utf-8-sig").splitlines()) == 257
    page.click('.color-btn[data-slot="1"]')
    page.uncheck("#normalize")
    assert float(page.input_value("#vmax")) > 1
    page.click('#range-mode [data-value="manual"]')
    page.fill("#vmin", "2")
    page.fill("#vmax", "5")
    page.click("#color-apply")
    page.wait_for_selector("#dialog", state="hidden")
    page.click("#settings")
    page.check("#experiment")
    page.click("#apply-settings")
    page.wait_for_selector("#dialog", state="hidden")
    assert page.input_value("#layer") == "mean_arrival"
    with page.expect_response("**/api/image"):
        page.select_option("#layer", "phasor_g")
    page.wait_for_function("() => document.querySelector('#r-unit').textContent === ''")
    native = download(page, temp, "tif", 0)
    page.click("#compare")
    page.select_option("#ref-target", "intensity")
    with page.expect_file_chooser() as choice:
        page.click("#ref-choose")
    choice.value.set_files(native)
    page.wait_for_selector("#compare-status", state="visible")
    assert "MAE 0 " in page.inner_text("#compare-status")
    assert page.input_value("#layer") == "delta__intensity"
    view("03-reference", 1430, 900)
    page.click("#clear-reference")
    page.wait_for_selector("#compare-status", state="hidden")

    raw = make_examples(temp / "samples")[1]
    page.click("#open")
    with page.expect_file_chooser() as choice:
        page.click("#choose")
    choice.value.set_files([raw, raw.with_suffix(".set")])
    wait_run(page, "/5,120")
    assert page.locator("#channel option").count() == 2
    with page.expect_response("**/api/select"):
        page.select_option("#channel", "1")
    wait_run(page, "/5,120")
    assert page.input_value("#channel") == "1"
    legacy_setup(page, order=2)
    assert page.inner_text("#components .active") == "双指数"
    view("04-dual", 1440, 900)
    page.select_option("#rebin", "2")
    page.select_option("#radius", "1")
    page.click("#gate-policy")
    page.click("#peak")
    page.click("#fit-map")
    page.wait_for_selector("#cancel", state="visible")
    page.click("#cancel")
    page.wait_for_selector("#fit-map", state="visible", timeout=45000)
    page.click("#fit-map")
    wait_run(page, "/5,120")
    page.click("#details")
    page.wait_for_selector("#dialog[open]")
    if screens:
        page.screenshot(path=screens / "05-components.png")
    page.click("#d-close")
    out = download(page, temp, "bundle")
    with zipfile.ZipFile(out) as bundle:
        assert bundle.testzip() is None
        report = json.loads(bundle.read("analysis.json"))
        assert report["channel_index_0based"] == 1
        assert report["fit"]["parameters"]["rebin"] == 2
        assert report["fit"]["parameters"]["radius"] == 1
        for line in bundle.read("SHA256SUMS.txt").decode().splitlines():
            expected, name = line.split("  ")
            assert hashlib.sha256(bundle.read(name)).hexdigest() == expected
        with bundle.open("intensity.csv") as source:
            np.testing.assert_array_equal(np.loadtxt(source, delimiter=","), load_dataset(raw).intensity(1))
    exercise_v2(page,temp,screens)
    exercise_v21(page, temp, screens)
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")
    page.wait_for_selector("#blocker", state="visible")


def exercise_v2(page, temp, screens):
    def screenshot(name):
        if screens:
            page.mouse.move(0,0)
            page.screenshot(path=screens / (name+".png"))

    # A click on a fitted layer obtains the immutable map snapshot, even
    # while a changed live threshold marks the old color layer as stale.
    assert page.input_value("#min-counts")=="0"
    page.fill("#min-counts","100000")
    page.locator("#min-counts").press("Tab")
    page.wait_for_function("() => document.querySelector('#run-note').textContent.includes('新参数')")
    with page.expect_response("**/api/point") as old:
        page.click("#map1",position={"x":275,"y":150})
    trace = old.value.json()
    assert trace["source"]=="map" and trace["settings"]["min_counts"]==0
    page.wait_for_function("() => document.querySelector('#trace-desc').textContent.includes('整图原结果')")
    zipped=download(page,temp,"trace_bundle",1)
    with zipfile.ZipFile(zipped) as z:
        assert json.loads(z.read("trace.json"))["source"]=="map"
        assert set(z.namelist())=={"parameters.csv","trace.csv","trace.json","SHA256SUMS.txt"}
    page.fill("#min-counts","0")
    page.locator("#min-counts").press("Tab")
    page.wait_for_function("() => !document.querySelector('#run-note').textContent.includes('新参数')")

    page.click("#view-range")
    page.fill("#viewport-x0","8")
    page.fill("#viewport-x1","67")
    page.fill("#viewport-y0","7")
    page.fill("#viewport-y1","55")
    page.click("#view-apply")
    assert "attention" in page.get_attribute("#view-range","class")

    page.click('#hist-source [data-value="1"]')
    page.click("#hist-settings")
    page.select_option("#hist-xmode","normalized")
    page.select_option("#hist-ymode","density")
    page.check("#hist-manual")
    page.fill("#hist-xmin","0.25")
    page.fill("#hist-xmax","0.75")
    page.fill("#hist-ymax","4")
    page.click("#hist-apply")
    page.wait_for_selector("#dialog",state="hidden")
    with download(page,temp,"hist",1).open(encoding="utf-8-sig") as f:
        hist=list(csv.DictReader(f))
    assert float(hist[0]["left"])==0.25 and float(hist[-1]["right"])==0.75
    assert hist[0]["x_normalized"]=="True"
    assert abs(1-sum(float(r["display_height"])*(float(r["right"])-float(r["left"])) for r in hist))<1e-12
    assert "Probability density" in download(page,temp,"hist_svg",1).read_text(encoding="utf-8")

    page.click('.figure-btn[data-slot="1"]')
    page.fill("#fig-title","Synthetic lifetime field")
    page.fill("#fig-label","Lifetime (ns)")
    page.uncheck("#fig-axes")
    page.check("#fig-crop")
    page.click("#fig-current")
    assert page.input_value("#fig-x0")=="8" and page.input_value("#fig-y1")=="55"
    page.select_option("#fig-cal","scan")
    page.fill("#fig-dx","40");page.fill("#fig-dy","32");page.fill("#fig-scale","5")
    page.select_option("#fig-mode","pair")
    page.click("#fig-show")
    page.locator("#fig-proof").wait_for(state="visible")
    page.wait_for_function("() => document.querySelector('#fig-proof').naturalWidth > 100")
    screenshot("06-figure-preview")
    with page.expect_download() as d:
        page.click("#fig-svg")
    path=temp/d.value.suggested_filename;d.value.save_as(path)
    with zipfile.ZipFile(path) as z:
        plain, scaled=(z.read(n).decode("utf-8") for n in z.namelist())
    assert "Synthetic lifetime field" in plain and 'id="scale-bar"' not in plain
    assert 'id="scale-bar"' in scaled and "5 µm" in scaled

    page.click("#experiment-menu")
    page.click("#exp-phasor")
    page.wait_for_selector("#ph-stage",state="visible")
    assert "5,120" in page.inner_text("#ph-count")
    assert "未校正" in page.inner_text("#ph-info")
    assert np.isclose(float(page.input_value("#ph-period")) * float(page.input_value("#ph-frequency")),1000.)
    page.click("#ph-suggest")
    gate_summary=page.inner_text("#ph-summary")
    page.click("#ph-focus")
    assert page.inner_text("#ph-summary")==gate_summary
    page.click("#ph-focus")
    screenshot("07-phasor")
    for scope, dims in (("full",(2304,976)), ("density",(1388,1016))):
        page.select_option("#ph-scope",scope)
        for ext in ("svg","png"):
            with page.expect_download() as recording:
                page.click("#ph-"+ext)
            asset = temp/recording.value.suggested_filename
            recording.value.save_as(asset)
            if ext=="png":
                with Image.open(asset) as image:
                    assert image.size==dims
                    image.verify()
            else:
                from xml.etree import ElementTree as ET
                root = ET.parse(asset).getroot()
                record = json.loads(root.find("{*}metadata").text)
                assert record["scope"]==scope and all(record["gates"])
                assert record["config"]["measured"] and not record["config"]["irf_corrected"]
                assert record["display"]["shown"]==record["display"]["valid"]==5120
                if record["config"]["period_source"]=="provisional":
                    assert "UNCONFIRMED" in "".join(root.itertext())
                assert len(root.findall(".//{*}circle"))>=3
                assert (root.find(".//*[@id='ph-spatial']") is None)==(scope=="density")
                assert (root.find(".//*[@id='ph-window']") is None)==(scope=="density")
                assert root.find(".//*[@id='ph-plot']") is not None
    with page.expect_download() as d:
        page.click("#ph-csv")
    path=temp/d.value.suggested_filename;d.value.save_as(path)
    assert len(path.read_text(encoding="utf-8-sig").splitlines())>=5121
    # This is a synthetic numerical reference, not a physical instrument.
    # Never touch the user's saved periods in the smoke script.
    page.fill("#ph-period","32")
    assert page.input_value("#ph-frequency")=="31.25"
    with page.expect_response("**/api/phasor") as resp:
        page.click("#ph-run")
    cfg=resp.value.json()["config"]
    assert cfg["coverage_status"]=="integer"
    page.click("#ph-setup")
    page.click("#ph-hold")
    page.click("#ph-recall")
    assert float(page.input_value("#ph-origin"))==0 and page.is_disabled("#ph-peak")
    page.fill("#ph-ref-tau","0")
    page.check("#ph-confirm")
    with page.expect_response("**/api/phasor") as resp:
        page.click("#ph-run")
    ratio=resp.value.json()
    assert ratio["config"]["irf_corrected"] and "g_uncorrected" in ratio
    page.wait_for_function("() => !document.querySelector('#ph-csv').disabled")
    with page.expect_download() as d:
        page.click("#ph-csv")
    path=temp/d.value.suggested_filename;d.value.save_as(path)
    with path.open(encoding="utf-8-sig") as file:
        row=next(csv.DictReader(file))
    assert row["irf_corrected"]=="1" and row["reference_tau_ns"]=="0"
    sample=complex(float(row["g_uncorrected"]),float(row["s_uncorrected"]))
    ref=complex(float(row["reference_g"]),float(row["reference_s"]))
    np.testing.assert_allclose(complex(float(row["g"]),float(row["s"])),sample/ref,atol=1e-13)
    page.fill("#ph-stop","250")
    assert not page.is_checked("#ph-confirm") and page.is_disabled("#ph-csv")
    page.check("#ph-confirm")
    page.click("#ph-run")
    assert "暂存标准" in page.inner_text("#ph-alert")
    page.click("#ph-discard")
    page.click("#d-close")

    page.click("#experiment-menu");page.click("#exp-ffs")
    page.click("#ffs-demo")
    page.wait_for_selector("#ffs-output",state="visible")
    assert "合成演示" in page.inner_text("#ffs-info")
    screenshot("08-ffs")
    page.click("#d-close")

    a=np.arange(63*41,dtype=np.float32).reshape(41,63)/521
    a[20,14]=np.nan
    src=temp/"synthetic lifetime.tif"
    Image.fromarray(a).save(src)
    page.click("#file-menu");page.click("#file-open")
    with page.expect_file_chooser() as chooser:
        page.click("#choose")
    chooser.value.set_files(src)
    page.select_option("#tiff-kind","lifetime")
    page.click("#tiff-open")
    page.wait_for_selector("#tiff-controls",state="visible")
    page.wait_for_function("() => !document.querySelector('#blocker').offsetWidth")
    assert page.is_hidden("#fit-map") and page.is_hidden("#trace")
    screenshot("09-tiff")
    saved=download(page,temp,"csv",0)
    np.testing.assert_array_equal(np.loadtxt(saved,delimiter=","),a)
    page.click("#experiment-menu")
    assert not page.is_disabled("#exp-phasor") and page.is_disabled("#exp-moments")
    page.click("#exp-phasor")
    page.wait_for_selector("#ph-stage",state="visible")
    assert page.query_selector("#ph-bg") is None and page.query_selector("#ph-correct") is None
    default_period=float(page.input_value("#ph-period"))
    assert np.isclose(default_period*float(page.input_value("#ph-frequency")),1000.)
    if "暂定" in page.inner_text("#ph-source"):
        assert default_period==100 and page.input_value("#ph-frequency")=="10"
    assert "一段弧" in page.inner_text(".ph-path")
    page.fill("#ph-period","")
    page.click("#ph-run")
    assert "任选" in page.inner_text("#ph-alert")
    page.fill("#ph-frequency","80")
    assert page.input_value("#ph-period")=="12.5"
    with page.expect_response("**/api/phasor") as resp:
        page.click("#ph-run")
    eq=resp.value.json()
    assert eq["config"]["period_ns"]==12.5 and "count" not in eq
    page.wait_for_selector("#ph-stage",state="visible")
    assert "非实测" in page.inner_text("#ph-info")
    assert "2,581" in page.inner_text("#ph-count")
    page.click("#ph-suggest")
    screenshot("09b-equivalent")
    with page.expect_download() as d:
        page.click("#ph-csv")
    f=temp/d.value.suggested_filename
    d.value.save_as(f)
    rows=list(csv.DictReader(io.StringIO(f.read_text(encoding="utf-8-sig"))))
    assert len(rows)==a.size and "raw_window_counts" not in rows[0]
    assert rows[0]["valid"]=="0" and rows[0]["source_lifetime_ns"]=="0"
    assert rows[20*63+14]["g"]==rows[20*63+14]["source_lifetime_ns"]==""
    for x,y in ((3,5),(54,3),(42,39)):
        row=rows[y*63+x]
        assert row["method"]=="monoexponential_equivalent" and row["measured"]=="0"
        assert float(row["source_lifetime_ns"])==a[y,x]
        z = 1 / (1 - 2j * np.pi * float(a[y,x]) / 12.5)
        np.testing.assert_allclose(complex(float(row["g"]),float(row["s"])),z,atol=1e-14)
    assert all(any(row["gate_"+l]=="1" for row in rows) for l in "ABC")
    for scope,dims in (("full",(2304,976)),("density",(1388,1016))):
        page.select_option("#ph-scope",scope)
        for ext in ("svg","png"):
            with page.expect_download() as got:
                page.click("#ph-"+ext)
            asset = temp/got.value.suggested_filename
            got.value.save_as(asset)
            if ext=="png":
                with Image.open(asset) as image:
                    assert image.size==dims
                    image.verify()
            else:
                root = ET.parse(asset).getroot()
                rec = json.loads(root.find("{*}metadata").text)
                assert all(rec["gates"]) and rec["scope"]==scope
                assert rec["config"]["measured"] is False and "channel" not in rec
                svg_text = asset.read_text(encoding="utf-8")
                assert "not measured" in svg_text and "counts" not in svg_text
                assert ("Lifetime (ns)" in svg_text) == (scope == "full")
    page.fill("#ph-period","25")
    assert page.input_value("#ph-frequency")=="40" and page.is_disabled("#ph-csv")
    page.fill("#ph-h","2")
    with page.expect_response("**/api/phasor") as resp:
        page.click("#ph-run")
    alternate=resp.value.json()
    assert alternate["config"]["frequency_mhz"]==80 and alternate["g"]==eq["g"]
    page.wait_for_function("() => !document.querySelector('#ph-csv').disabled")
    page.click("#d-close")
    page.click("#tiff-phasor")
    page.wait_for_selector("#ph-stage",state="visible")
    assert float(page.input_value("#ph-period"))==default_period
    page.click("#ph-open-raw")
    page.wait_for_selector("#choose")
    page.click("#d-close")


def exercise_v21(page, temp, screens):
    """Drive actual pixels, resolution changes and read-only display transforms."""
    x = np.arange(1024)
    t = x-140
    profile = 1.3*np.where(t<0,np.exp(-.5*(t/2.3)**2),np.exp(-t/31))+.122
    # 159 photons at the centre; a bright synthetic arc on its left arrives
    # earlier, so the two gate policies must give different origins.
    xx, yy = np.meshgrid(np.arange(16), np.arange(12))
    early = (xx-2)**2 + (yy-6)**2 < 9
    onset = np.where(early,122,140)[...,None]
    u = x-onset
    signal = np.where(u<0,np.exp(-.5*(u/2.3)**2), np.exp(-u/(21+yy[...,None])))
    counts = np.random.default_rng(260).poisson(
        np.where(early,120,6+xx)[...,None]*signal+.122)[None].astype("<u2")
    counts[0,6,8] = np.random.default_rng(95).poisson(profile)
    raw = temp/"Pulse_1024.iss-tdflim"
    raw.write_bytes(_archive(counts,102.4))
    raw.with_suffix(".set").write_bytes(_setup(counts.shape,102.4))
    page.click("#open")
    with page.expect_file_chooser() as choice:
        page.click("#choose")
    choice.value.set_files([raw,raw.with_suffix(".set")])
    wait_run(page, "/192")
    # The common desktop gate starts at the pooled maximum. Following an
    # individual pixel is opt-in; the supported peak is a separate choice.
    pooled = int(counts.sum(axis=(0,1,2)).argmax())
    assert pooled == 140 and page.input_value("#gate-mode") == "manual"
    assert np.isclose(float(page.input_value("#start")), pooled*.1)
    assert np.isclose(float(page.input_value("#stop")), 102.4)
    trace = legacy_setup(page)
    q = trace["gate_check"]
    peak = int(counts[0,6,8].argmax())
    assert q["raw_peaks"] == [155,164] and q["global_peak"] == pooled
    assert q["measured_max"] == q["local_peak"] == trace["values"]["peak_bin"] == peak
    assert q["pulse_peak"] == 142 and trace["settings"]["start"] == peak+4
    page.click("#gate-policy")
    assert page.input_value("#gate-mode")=="local_after"
    assert page.input_value("#rebin")=="4" and int(page.input_value("#start"))==peak+4
    assert "159" in page.inner_text("#trace-desc")
    page.click('#yscale [data-value="linear"]')
    def shot(stem, width=1500, height=950):
        page.set_viewport_size({"width":width, "height":height})
        page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        page.mouse.move(0,0)
        if screens:
            page.screenshot(path=screens/(stem+".png"))
        assert page.evaluate("()=>document.documentElement.scrollWidth<=innerWidth")
    shot("10-res256",1280,720)
    for rebin, name, size in [("2","11-res512",(1366,768)),("1","12-res1024",(1500,950))]:
        # Res now locks the displayed physical window. Opt back into peak
        # following to re-exercise the previous native-bin gate policy.
        before = int(page.input_value("#start"))
        with page.expect_response("**/api/point") as held:
            page.select_option("#rebin",rebin)
        assert held.value.json()["settings"]["start"] == before
        with page.expect_response("**/api/point") as reply:
            page.click("#peak")
        trace = reply.value.json()
        assert trace["settings"]["start"]==peak+int(rebin)
        assert trace["values"]["valid"] and .08<trace["values"]["background"]<.18
        assert trace["background_check"]["zero_bins"]>700
        page.wait_for_function("()=>document.querySelector('#trace-density').textContent.includes('均值')")
        shot(name,*size)
    assert trace["raw"]==counts[0,6,8].tolist()
    assert trace["settings"]["start"]==peak+1
    # Test the display transformation itself inside the real frontend bundle.
    # Reconstruct every aggregate from the unmodified binned data.
    status = page.evaluate("""async t=>{
      const {traceDisplay}=await import('./plots.js');
      for(const width of [256,480,800,1200])
        for(const mode of ['auto','fit','native','mean4','mean16']){
          const d=traceDisplay(t,[0,1024],width,{mode});
          if (d.bins.length!==1024 || (mode==='auto' && d.block<=1))return false;
          let n=0;
          for(const v of d.groups){
            if(v.i!==n || v.stop-v.i!==v.size)return false;
            const obs=t.raw.slice(v.i,v.stop);
            if(Math.abs(obs.reduce((a,b)=>a+b,0)/v.size-v.y)>1e-9)return false;
            if(v.role==='fit'){
              const mu=t.native_model.slice(v.i,v.stop).reduce((a,b)=>a+b,0)/v.size;
              if(Math.abs(mu-v.mu)>1e-8 || Math.abs(v.y-v.mu-v.residual)>1e-8)return false;
            }
            n=v.stop;
          }
          if(n!==1024)return false;
        }
      return true;
    }""",trace)
    assert status
    page.click("#trace-expand")
    page.wait_for_selector("#trace-detail")
    shot("13-mean-overview",1366,768)
    page.select_option("#trace-view","native")
    page.select_option("#trace-zoom","16")
    page.select_option("#trace-scale","log")
    page.fill("#trace-from","800")
    page.locator("#trace-from").press("Tab")
    assert "[800, 864)" in page.inner_text("#trace-window")
    page.focus("#trace-detail")
    page.keyboard.press("ArrowRight")
    assert "原生计数" in page.inner_text("#trace-probe")
    shot("14-native-log",1280,720)
    page.click("#trace-center")
    assert "[123, 187)" in page.inner_text("#trace-window")
    page.select_option("#trace-mark","pulse_peak")
    assert "[110, 174)" in page.inner_text("#trace-window")
    page.select_option("#trace-mark","local_peak")
    assert "[123, 187)" in page.inner_text("#trace-window")
    page.click("#d-close")
    with download(page,temp,"trace").open(encoding="utf-8-sig") as f:
        lines=list(csv.DictReader(f))
    assert len(lines)==1024
    assert [float(line["raw_counts"]) for line in lines]==trace["raw"]
    with page.expect_response("**/api/point") as resp:
        page.select_option("#gate-mode","pulse")
    assert resp.value.json()["settings"]["start"]==q["pulse_peak"]
    with page.expect_response("**/api/point") as resp:
        page.select_option("#gate-mode","local_peak")
    assert resp.value.json()["settings"]["start"]==peak
    with page.expect_response("**/api/point") as resp:
        page.select_option("#gate-mode","shared")
    shared = resp.value.json()
    assert shared["gate_check"]["before_peak"] and shared["settings"]["start"] == pooled+1
    with page.expect_response("**/api/point") as resp:
        page.fill("#start","151")
        page.locator("#start").press("Tab")
    assert resp.value.json()["settings"]["gate_mode"]=="manual"
    if not page.is_visible("#bg-mode"):
        page.click("#background-options > summary")
    page.select_option("#bg-mode","reference")
    with page.expect_response("**/api/point") as resp:
        page.click("#bg-tail")
    dark = resp.value.json()
    assert dark["settings"]["stop"]==896
    assert dark["background_check"]["reference"]["zeros"]>70
    diagnostics(page)
    assert "参考暗窗" in page.inner_text("#bg-diagnostics")
    shot("15-background-check",1500,950)
    page.click("#d-close")
    page.select_option("#bg-mode","fixed")
    with page.expect_response("**/api/point") as resp:
        page.fill("#background","0.122")
        page.locator("#background").press("Tab")
    assert resp.value.json()["values"]["background"]==.122
    page.click("#fit-map")
    wait_run(page,"/192")
    page.keyboard.down("Shift")
    with page.expect_response("**/api/point") as resp:
        drag(page,"#map0",.31,.38,.66,.61)
    page.keyboard.up("Shift")
    roi=resp.value.json()
    assert roi["background_check"]["pixels"]>1
    assert abs(roi["background_check"]["per_pixel"]-.122)<1e-10
    shot("16-region",1500,950)
    page.keyboard.press("Escape")
    page.click("#advanced summary")
    page.click("#cuda-guide")
    assert "install_cuda12.cmd" in page.inner_text("#d-body")
    shot("17-cuda-help",1366,768)
    page.click("#d-close")
    page.click("#help-menu")
    assert "拟合全图" in page.inner_text("#d-body")
    assert "CUDA" in page.inner_text("#d-body")
    page.click("#d-close")


def run(options, scenario=exercise, label=None):
    command = [str(options.executable.resolve())] if options.executable else [sys.executable, "-m", "pl1"]
    with TemporaryDirectory(prefix="PL1-QA-") as tmp:
        app = subprocess.Popen([*command, "gui", "--no-browser"], cwd=ROOT,
                               stdout=subprocess.PIPE, text=True, encoding="utf-8",
                               env={**os.environ, "XDG_CONFIG_HOME":tmp, "LOCALAPPDATA":tmp})
        try:
            app.stdout.readline()
            url = app.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:") and "/#" in url
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=options.browser,
                                             headless=True, args=["--disable-gpu"])
                errors, outgoing = [], []
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900},
                                            device_scale_factor=getattr(options, "scale", 1))
                    page.set_default_timeout(15000)
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("request", lambda req: outgoing.append(req.url)
                            if not req.url.startswith(("http://127.0.0.1:", "blob:", "data:")) else None)
                    page.goto(url)
                    try:
                        scenario(page, Path(tmp), options.screenshots)
                    except Exception:
                        print("GUI failure:", page.locator("body").inner_text()[-1100:], "Errors:", errors)
                        if options.screenshots:
                            options.screenshots.mkdir(exist_ok=True, parents=True)
                            page.screenshot(path=options.screenshots/"failed.png")
                        raise
                    assert not errors and not outgoing, (errors, outgoing)
                    assert app.wait(timeout=10) == 0
                    if label:
                        print(f"Chromium {browser.version}: {label}: PASS")
                        return
                    print(f"Chromium {browser.version}: linked maps / point / ROI / gate / channels / "
                          "cancel / reference / TIFF-only mode / calibrated PNG+SVG / distributions / "
                          "map snapshot / measured and lifetime-equivalent phasor CSV+PNG+SVG (full and g-s) / FFS / 1024-bin sparse data / "
                          "adaptive and manual gates / dark reference / CUDA help / no external page requests: PASS")
                finally:
                    browser.close()
        finally:
            if app.poll() is None:
                app.terminate()
                app.wait(timeout=10)


if __name__ == "__main__":
    # UI diagnostics can contain CJK characters and scientific symbols. Keep
    # them readable in redirected Windows CI logs regardless of its code page.
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(encoding="utf-8", errors="backslashreplace")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="Path to an installed Chrome/Edge/Chromium")
    parser.add_argument("--executable", type=Path, help="Test this PL1 binary instead of Python sources")
    parser.add_argument("--screenshots", type=Path, help="Optional directory for synthetic screenshots")
    parser.add_argument("--core-only", action="store_true", help="Skip the focused interaction checks")
    opts = parser.parse_args()
    run(opts)
    if not opts.core_only:
        # CI passes the same Windows executable here. Each scenario gets a
        # fresh process and an isolated preferences directory, no user data.
        from gui_model_v22 import exercise as model_checks
        from gui_trace_v22 import exercise as trace_checks
        from gui_protocol_v23 import exercise as protocol_checks
        from gui_text_v23 import exercise as text_checks
        from gui_frames_v23 import exercise as frame_checks
        for name, check in (("model", model_checks), ("trace", trace_checks),
                            ("protocol", protocol_checks), ("text", text_checks),
                            ("frames", frame_checks)):
            extra = argparse.Namespace(**vars(opts))
            if opts.screenshots:
                extra.screenshots = opts.screenshots/name
            run(extra, check, "v2.3 " + name + " interaction checks")
