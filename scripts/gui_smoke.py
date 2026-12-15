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
from pl1.examples import make_examples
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


def download(page, temp, kind, slot=None):
    page.click("#export")
    if slot is not None:
        page.select_option("#ex-layer", str(slot))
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
    matrix = np.loadtxt(download(page, temp, "csv"), delimiter=",")
    assert matrix.shape == (72, 96) and np.nanmin(matrix) == 0 and np.nanmax(matrix) == 1
    with Image.open(download(page, temp, "tif")) as im:
        assert im.mode == "F"
        np.testing.assert_allclose(np.asarray(im), matrix, atol=1e-7)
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
    assert page.inner_text("#components .active") == "双指数"
    view("04-dual", 1440, 900)
    page.select_option("#rebin", "2")
    page.select_option("#radius", "1")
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
    page.fill("#min-counts","100000")
    page.locator("#min-counts").press("Tab")
    page.wait_for_function("() => document.querySelector('#run-note').textContent.includes('新参数')")
    with page.expect_response("**/api/point") as old:
        page.click("#map1",position={"x":275,"y":150})
    trace = old.value.json()
    assert trace["source"]=="map" and trace["settings"]["min_counts"]==50
    page.wait_for_function("() => document.querySelector('#trace-desc').textContent.includes('整图原结果')")
    zipped=download(page,temp,"trace_bundle",1)
    with zipfile.ZipFile(zipped) as z:
        assert json.loads(z.read("trace.json"))["source"]=="map"
        assert set(z.namelist())=={"parameters.csv","trace.csv","trace.json","SHA256SUMS.txt"}
    page.fill("#min-counts","50")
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
    screenshot("07-phasor")
    with page.expect_download() as d:
        page.click("#ph-csv")
    path=temp/d.value.suggested_filename;d.value.save_as(path)
    assert len(path.read_text(encoding="utf-8-sig").splitlines())>=5121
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
    assert page.is_disabled("#exp-phasor")
    page.click("#d-close")


def run(options):
    command = [str(options.executable.resolve())] if options.executable else [sys.executable, "-m", "pl1"]
    with TemporaryDirectory(prefix="PL1-QA-") as tmp:
        app = subprocess.Popen([*command, "gui", "--no-browser"], cwd=ROOT,
                               stdout=subprocess.PIPE, text=True, encoding="utf-8")
        try:
            app.stdout.readline()
            url = app.stdout.readline().strip()
            assert url.startswith("http://127.0.0.1:") and "/#" in url
            with sync_playwright() as pw:
                browser = pw.chromium.launch(executable_path=options.browser,
                                             headless=True, args=["--disable-gpu"])
                errors, outgoing = [], []
                try:
                    page = browser.new_page(viewport={"width": 1440, "height": 900})
                    page.set_default_timeout(8000)
                    page.on("pageerror", lambda error: errors.append(str(error)))
                    page.on("request", lambda req: outgoing.append(req.url)
                            if not req.url.startswith(("http://127.0.0.1:", "blob:", "data:")) else None)
                    page.goto(url)
                    try:
                        exercise(page, Path(tmp), options.screenshots)
                    except Exception:
                        print("GUI failure:", page.locator("body").inner_text()[-1100:], "Errors:", errors)
                        raise
                    assert not errors and not outgoing, (errors, outgoing)
                    assert app.wait(timeout=10) == 0
                    print(f"Chromium {browser.version}: linked maps / point / ROI / gate / channels / "
                          "cancel / reference / TIFF-only mode / calibrated PNG+SVG / distributions / "
                          "map snapshot / phasor / FFS / no external page requests: PASS")
                finally:
                    browser.close()
        finally:
            if app.poll() is None:
                app.terminate()
                app.wait(timeout=10)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser", help="Path to an installed Chrome/Edge/Chromium")
    parser.add_argument("--executable", type=Path, help="Test this PL1 binary instead of Python sources")
    parser.add_argument("--screenshots", type=Path, help="Optional directory for synthetic screenshots")
    run(parser.parse_args())
