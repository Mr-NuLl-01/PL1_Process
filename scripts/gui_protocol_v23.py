"""Non-destructive sensitivity, WLS comparison and recipe round-trip.

Use only procedurally generated examples. No reference image is read.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import zipfile

import numpy as np

from gui_smoke import download, legacy_setup, wait_run, run
from pl1.examples import _setup, _xml


def synthetic(path):
    h, w, bins = 26, 38, 384
    y, x, j = np.ogrid[:h, :w, :bins]
    r = np.hypot(y-h*.48, x-w*.41)
    t = (j-52)*.125
    signal = (1150*np.exp(-np.maximum(t, 0)/(1.+.4*np.cos(r/4)))
              + (280+160*np.cos(r*.45))*np.exp(-np.maximum(t, 0)/(6.+x/8)))
    mu = 2.8 + .04*x + np.where(t>=0, signal, 0.)
    data = np.random.default_rng(2027).poisson(mu).astype("<u2")
    shape = (1, h, w, bins)
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("dataProps/Core.xml", _xml(shape, 48.))
        z.writestr("data/PrimaryDecayData.bin", data.tobytes())
    path.with_suffix(".set").write_bytes(_setup(shape, 48.))
    return data


def exercise(page, tmp, screens):
    def shot(name, width, height):
        page.set_viewport_size({"width": width, "height": height})
        page.mouse.move(0, 0)
        page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")
        assert page.evaluate("""() => ['#dialog','#protocol-panel','#p-examine','#p-form'].every(
            id=>{const el=document.querySelector(id);return el.scrollWidth<=el.clientWidth+2})""")
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens/(name+".png"))
    wait_run(page, "/6,912")
    source = tmp / "Synthetic_Shells.iss-tdflim"
    a = synthetic(source)
    page.click("#open")
    with page.expect_file_chooser() as picked:
        page.click("#choose")
    with page.expect_response("**/api/point") as first:
        picked.value.set_files([source, source.with_suffix(".set")])
    assert first.value.ok
    wait_run(page, "/988")
    initial_layer = page.input_value("#layer")
    legacy_setup(page)
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.click("#p-sparse")
    assert page.input_value("#p-gate") == "local_aligned"
    assert page.is_checked("#p-bic") and page.input_value("#p-radius") == "1"
    assert page.input_value("#p-order") == "3" and page.input_value("#p-bg") == "joint"
    page.click("#p-test")
    page.wait_for_selector("#p-report")
    assert page.input_value("#gate-mode") == "local_after"  # preview only
    page.select_option("#p-loss", "measured_wls")
    page.select_option("#p-rebin", "4")
    page.select_option("#p-order", "2")
    page.select_option("#p-radius", "2")
    page.check("#p-project")
    assert page.is_disabled("#p-bic") and page.is_disabled("#p-gate")
    page.click("#p-align")
    page.wait_for_function("() => document.querySelector('#p-msg').textContent.includes('整组')")
    assert page.input_value("#p-first") == "56"
    page.select_option("#p-unit", "group")
    assert page.input_value("#p-first") == "14"
    page.fill("#p-last", "84")
    page.click("#p-test")
    page.wait_for_selector("#p-report")
    assert "留出的" in page.inner_text("#p-summary")
    shot("protocol-compact", 1024, 650)
    shot("protocol-synthetic", 1440, 900)
    with page.expect_download() as report:
        page.click("#p-report")
    report.value.save_as(tmp/"sensitivity.json")
    preview = json.loads((tmp/"sensitivity.json").read_text(encoding="utf-8"))
    assert preview["rows"][0]["start"] == 56 and preview["common_start"] == 64
    assert preview["rows"][0]["valid"]
    with page.expect_download() as save:
        page.click("#p-save")
    rec = tmp/"fit_recipe.json"
    save.value.save_as(rec)
    data = json.loads(rec.read_text(encoding="utf-8"))
    assert data["format"] == "PL1.TRPL/1" and data["parameters"]["stop"] == 336
    page.click("#d-close")
    assert page.input_value("#layer") == initial_layer
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.set_input_files("#p-file", rec)
    page.wait_for_function("() => document.querySelector('#p-msg').textContent.includes('已读取')")
    with page.expect_response("**/api/point") as fitted:
        page.click("#p-use")
    t = fitted.value.json()
    assert fitted.value.ok and t["values"]["valid"] and t["settings"]["loss"] == "measured_wls", t.get("error")
    x,y = t["center"]
    np.testing.assert_array_equal(t["obs"], a[y-2:y+3, x-2:x+3, 56:336].sum((0,1)).reshape(-1,4).sum(1))
    assert page.is_disabled("#model-choice option[value='bic']")
    page.wait_for_selector(".map-panel.stale")
    page.click("#fit-map")
    wait_run(page, "/988")
    assert page.input_value("#layer") == "tau_export_int"
    if screens:
        page.screenshot(path=screens/"protocol-map.png")
    with page.expect_response("**/api/point") as replay:
        page.click('#trace-source [data-value=map]')
    saved = replay.value.json()
    assert saved["source"] == "map"
    for key in ["tau_int","tau_export_int","tau_export_se","background","wls_reduced"]:
        np.testing.assert_allclose(saved["values"][key],t["values"][key],rtol=2e-5)
    page.click("#details")
    assert "实测加权" in page.inner_text("#d-body") and "外推" in page.inner_text("#d-body")
    page.click("#d-close")
    output = download(page,tmp,"bundle")
    with zipfile.ZipFile(output) as z:
        assert z.testzip() is None
        assert json.loads(z.read("fit_recipe.json")) == data
        assert "tau_export_int.tif" in z.namelist() and "bic.tif" not in z.namelist()
        rows = list(csv.DictReader(z.read("trace.csv").decode("utf-8-sig").splitlines()))
        assert abs(float(rows[56]["export_time_ns"])-14*48/95)<1e-5
    with page.expect_response("**/api/point") as reset:
        page.click("#reset")
    assert reset.value.json()["settings"]["loss"] == "measured_wls"
    with page.expect_response("**/api/point") as poisson:
        page.select_option("#loss","poisson")
    assert poisson.value.json()["settings"]["loss"] == "poisson"
    page.click("#experiment-menu")
    assert "Poisson" in page.inner_text("#protocol-open")
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--browser")
    ap.add_argument("--executable", type=Path)
    ap.add_argument("--screenshots", type=Path)
    run(ap.parse_args(), exercise, "fit recipe / sensitivity / WLS map / replay / export")
