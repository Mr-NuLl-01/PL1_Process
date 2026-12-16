"""Synthetic end-to-end order selection, missing-value and import checks.

Invoked by scripts/gui_smoke.py, or independently:
    python scripts/gui_model_v22.py --screenshots out/model
Use --executable path/to/PL1_Process.exe for the portable runtime.
"""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import zipfile

import numpy as np
from PIL import Image

from gui_smoke import diagnostics, download, legacy_setup, wait_run, run
from pl1.examples import _archive


def synthetic(path):
    # A controlled three-zone phantom: one, two and three time constants.
    # A small dark aperture has no fit. All counts are generated analytically.
    h, w, n = 24, 32, 512
    y, x = np.mgrid[:h, :w]
    t = np.arange(n) - 24
    side = x + 2.5*np.sin(y/4)
    amp = 1 + .19*np.sin(x/6)*np.cos(y/4)
    signal = np.exp(-np.maximum(t, 0)[None, :] * .1 / np.array([.6, 3.3, 11.])[..., None])
    field = (7800*signal[0] + 1600*(side>9)[..., None]*signal[1]
             + 410*(side>21)[..., None]*signal[2])
    profiles = amp[..., None]*field*np.exp(-.5*(np.minimum(t, 0)/1.75)**2)
    a = np.rint(profiles + 3).astype("<u2")
    a[(x-5)**2 + (y-4)**2 < 6] = 0
    a[..., :10] = 0
    a[..., -24:] = 0
    path.write_bytes(_archive(a[None], 51.2))
    return a


def settle(page):
    page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")


def exercise(page, tmp, screens):
    def choose(path):
        page.click("#open")
        with page.expect_file_chooser() as picked:
            page.click("#choose")
        picked.value.set_files(path)

    def point(fn):
        with page.expect_response("**/api/point") as response:
            fn()
        data = response.value.json()
        assert response.value.ok, data.get("error")
        settle(page)
        return data

    def layer(key):
        with page.expect_response("**/api/image") as response:
            page.select_option("#layer", key)
        payload = response.value.json()
        assert response.value.ok and payload["key"] == key
        settle(page)
        return payload

    def shot(name, width=1500, height=924):
        page.set_viewport_size({"width":width, "height":height})
        page.mouse.move(0, 0)
        settle(page)
        # A vertical scroll in the sidebar or an open dialog is fine. An
        # invisible action, clipped value strip or horizontal scroll is not.
        failures = page.evaluate("""() => {
          const sel = ['.topbar','.map-tools','.trace-info','.map-foot','.panel-head',
                      '#edge-hint','#d-body','.trial-row','#order-table'];
          return [...document.querySelectorAll(sel.join(','))].filter(e=>
            e.offsetWidth && e.scrollWidth>e.clientWidth+2).map(e=>[e.id||e.className,e.clientWidth,e.scrollWidth]);
        }""")
        assert not failures, (name, failures)
        assert page.evaluate("() => document.documentElement.scrollWidth <= innerWidth")
        if screens:
            screens.mkdir(parents=True, exist_ok=True)
            page.screenshot(path=screens/(name+".png"))

    wait_run(page, "/6,912")
    source = tmp/"Synthetic_Orders.iss-tdflim"
    counts = synthetic(source)
    choose(source)
    wait_run(page, "/768")
    page.click('#units [data-value="bin"]')
    assert page.input_value("#stop") == "512" and page.is_visible("#edge-use")
    assert page.is_visible("#file-notes")
    edge = point(lambda:page.click("#edge-use"))
    assert edge["settings"]["occupied_stop"] and page.input_value("#stop") == "488"
    assert edge["raw"] == counts[12,16].tolist()
    original = point(lambda:page.click("#edge-use"))
    assert not original["settings"]["occupied_stop"] and original["settings"]["stop"] == 512
    point(lambda: page.click("#edge-use"))
    t = point(lambda:page.click('#components [data-value="3"]'))
    assert t["settings"]["model_choice"] == "strict"
    t = legacy_setup(page, order=3)
    assert t["settings"]["model_choice"] == "bic" and t["values"]["used_components"] == 2
    assert "2/3" in page.inner_text(".chosen-order") and t["values"]["tau_3"] is None
    diagnostics(page)
    assert page.locator("#order-table tbody tr").count() == 3
    assert "双指数" in page.inner_text("#order-table .winner")
    shot("01-model-comparison", 1366, 768)
    t = point(lambda:page.click("#trial-choice"))
    assert t["settings"]["model_choice"] == "strict"
    assert t["values"]["used_components"] in [0, 3]
    assert t["values"]["status"] != 0 or t["values"]["max_relative_se"] > .5
    diagnostics(page)
    t = point(lambda:page.click("#trial-choice"))
    assert t["values"]["used_components"] == 2
    diagnostics(page)
    t = point(lambda:page.click("#trial-radius"))
    assert t["settings"]["radius"] == 2 and t["background_check"]["pixels"] == 25
    diagnostics(page)
    t = point(lambda:page.click("#trial-radius"))
    assert t["settings"]["radius"] == 0 and t["background_check"]["pixels"] == 1
    page.click("#fit-map")
    wait_run(page, "/768")
    assert "弱约束" in page.get_attribute("#run-note", "title")
    payload = layer("tau_3")
    order_bits = np.frombuffer(base64.b64decode(payload["order_bits"]), dtype="u1").reshape(24,32)
    values = np.frombuffer(base64.b64decode(payload["data"]), dtype="<f8").reshape(24,32)
    assert (order_bits[4,5]&3) == 0 and order_bits[4,5]>>2 == 1
    assert (order_bits[12,16]&3) == 2 and (order_bits[12,28]&3) == 3
    assert np.array_equal(np.isfinite(values), (order_bits&3) == 3)
    assert "浅黄未选" in page.inner_text("#foot1") and "未选" in page.inner_text("#foot1")
    shot("02-missing-term")
    shot("03-compact", 1024, 650)
    shot("04-mid", 1280, 720)
    layer("requested_status")
    shot("05-requested-orders", 1366, 768)
    layer("used_components")
    shot("06-model-map")
    layer("tau_int")
    shot("07-mean-lifetime")
    t = point(lambda:page.click('#trace-source [data-value="map"]'))
    assert t["source"] == "map" and t["values"]["used_components"] == 2
    diagnostics(page)
    assert not page.locator("#trial-choice").count() and "双指数" in page.inner_text("#order-summary")
    page.click("#d-close")
    with zipfile.ZipFile(download(page,tmp,"bundle")) as z:
        assert z.testzip() is None
        info = json.loads(z.read("analysis.json"))
        cfg = info["fit"]["parameters"]
        assert cfg["occupied_stop"] and cfg["model_choice"] == "bic" and cfg["stop"] == 488
        assert info["fit"]["order_counts"] == np.bincount((order_bits&3).ravel(),minlength=4).tolist()
        with z.open("tau_3.csv") as f:
            np.testing.assert_allclose(np.loadtxt(f,delimiter=","),values,equal_nan=True,rtol=1e-6)
        with z.open("intensity.csv") as f:
            np.testing.assert_array_equal(np.loadtxt(f,delimiter=","),counts.sum(-1))
    page.click("#help-menu")
    for key, path in [("cuda-download","archive/refs/heads/main.zip"),("release-page","releases")]:
        a = page.locator("#"+key)
        assert a.get_attribute("href") == "https://github.com/Mr-NuLl-01/PL1_Process/"+path
        assert "noreferrer" in a.get_attribute("rel") and a.get_attribute("target") == "_blank"
    assert "install_cuda12.cmd" in page.inner_text("#d-body")
    shot("08-gpu-guide", 1280, 720)
    page.click("#d-close")
    im = tmp/"example_ns.tif"
    Image.fromarray(np.arange(48,dtype="f").reshape(6,8)/7).save(im)
    choose(im)
    assert page.input_value("#tiff-kind") == "generic" and not page.is_checked("#tiff-repeat")
    page.select_option("#tiff-kind","lifetime")
    page.check("#tiff-repeat")
    page.click("#tiff-open")
    page.wait_for_selector("#tiff-controls")
    page.wait_for_function("() => !document.querySelector('#blocker').offsetWidth")
    choose(im)
    assert page.input_value("#tiff-kind") == "lifetime" and page.is_checked("#tiff-repeat")
    page.uncheck("#tiff-repeat")
    with page.expect_response("**/api/tiff"):
        page.click("#tiff-open")
    page.wait_for_function("() => !document.querySelector('#blocker').offsetWidth")
    choose(im)
    assert page.input_value("#tiff-kind") == "generic" and not page.is_checked("#tiff-repeat")
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--browser")
    ap.add_argument("--executable", type=Path)
    ap.add_argument("--screenshots", type=Path)
    run(ap.parse_args(), exercise, "order selection / missing values / trial T2 / import / CUDA links")
