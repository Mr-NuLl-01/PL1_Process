"""Synthetic TXT overlays and independent decay refits in the actual application.

    python scripts/gui_text_v23.py --screenshots out/txt
Optional --browser path/to/chrome or --executable path/to/PL1_Process.exe.
"""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
from xml.etree import ElementTree

import numpy as np
from PIL import Image

from gui_smoke import wait_run, run, drag


def signals(folder):
    """Build all inputs from analytic expressions; no instrument exports."""
    files = []
    x = np.linspace(0, 14., 141)
    for i, center in enumerate([2.8, 4.4]):
        path = folder / f"distribution-{i}.txt"
        y = np.rint((180+40*i)*np.exp(-((x-center)/.7)**2))
        path.write_text("X-Value,\tHistogram\n" + "".join(f"{t},\t{n}\n" for t, n in zip(x, y)),
                        encoding="utf-8-sig")
        files.append(path)
    trace = folder / "beam.txt"
    n = 180
    t = np.arange(n) - 22
    ideal = 3900*np.exp(-np.maximum(t, 0)*.125/1.75) + 6
    counts = np.where(t < 0, 6, np.rint(ideal))
    counts[:4] = .1
    counts[-5:] = .1
    ref = np.where((t >= 0) & (t < 140), ideal + 4, .1)
    # Intentionally inconsistent residual and independent timing markers.
    transfer = np.column_stack((np.linspace(0, n*.125, n), counts, ref, t/10, np.exp(-.004*t*t)))
    np.savetxt(trace, transfer, delimiter=",\t", fmt="%.12g", comments="",
               header="X-Value,\tMeasured,\tFitted,\tResidual,\tIRF")
    bad = folder / "mixed.txt"
    bad.write_text("X-Value,Histogram\n0,7\n1,10\n2,-1\n", encoding="utf-8")
    return files, trace, bad


def exercise(page, tmp, screens):
    wait_run(page, "/6,912")
    hist, trace, bad = signals(tmp)
    old_layer = page.input_value("#layer")

    def pick(files, summary, selector="#txt-open"):
        with page.expect_file_chooser() as event:
            page.click(selector)
        event.value.set_files(files)
        page.wait_for_selector(summary)

    def shot(name, width=1472, height=966):
        page.set_viewport_size({"width": width, "height": height})
        page.mouse.move(0, 0)
        page.evaluate("() => new Promise(r => requestAnimationFrame(() => requestAnimationFrame(r)))")
        oversize = page.evaluate("""() =>
            [...document.querySelectorAll('#dialog,#d-body,#txt-panel,#txt-body,#txt-sidebar,.txt-line')]
            .filter(n=>n.clientWidth && n.scrollWidth>n.clientWidth+2)
            .map(n=>[n.id||n.className,n.clientWidth,n.scrollWidth])""")
        assert not oversize, oversize
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens / (name+".png"))

    def save(suffix):
        with page.expect_download() as download:
            page.click("#txt-"+suffix)
        target = tmp / download.value.suggested_filename
        download.value.save_as(target)
        assert target.suffix == "."+suffix
        return target

    def record():
        return json.loads(save("json").read_text(encoding="utf-8"))["series"]

    page.click("#open")
    pick(hist, "#txt-histunit", "#choose")
    assert page.locator("#txt-fit").count() == 0
    assert "不能还原" in page.inner_text("#txt-warnings")
    assert all(t["kind"] == "histogram" for t in record())
    page.select_option("#txt-histunit", "ns")
    assert page.locator("#txt-distances").count() == 1
    delta = json.loads(save("json").read_text(encoding="utf-8"))["histogram_difference"]
    assert 0 < delta["max_abs_cdf"] <= delta["total_variation"] + 1e-12
    page.select_option("#txt-mode", "cdf")
    assert "累计概率" in page.inner_text("#txt-plot")
    drag(page, "#txt-plot svg", .18, .5, .55, .5)
    assert page.is_enabled("#txt-reset")
    page.click("#txt-reset")
    assert not page.is_enabled("#txt-reset")
    shot("01-curves")
    csv_data = list(csv.DictReader(save("csv").read_text(encoding="utf-8-sig").splitlines()))
    assert len(csv_data) == 282 and csv_data[141]["series"] == "B"
    assert float(csv_data[140]["cdf"]) == float(csv_data[-1]["cdf"]) == 1.
    xml = save("svg").read_bytes()
    assert ElementTree.fromstring(xml).tag.endswith("}svg") and b"txt-guides" not in xml
    with Image.open(save("png")) as im:
        assert im.size == (2700, 1350) and np.asarray(im).min() < 145
    pick(hist[0], "#txt-compare")
    assert page.is_disabled("#txt-compare")
    page.select_option("#txt-histunit", "ns")
    page.select_option("#txt-layer", "tau_int")
    with page.expect_response("**/api/text") as resp:
        page.click("#txt-compare")
    assert resp.value.ok, resp.value.text()
    page.wait_for_selector("#txt-result .txt-stats")
    report = json.loads(save("json").read_text(encoding="utf-8"))
    a, b = report["series"]
    compare = b["map"]
    assert compare["synthetic"] and compare["pixels"] == 96*72
    assert page.locator("#txt-distances").count() == 1
    assert compare["pixels"] == sum(compare[k] for k in ("binned", "below", "above", "nonfinite"))
    u = np.r_[0., a["columns"]["Histogram"], 0.]
    v = np.r_[compare["below"], b["columns"]["Histogram"], compare["above"]]
    error = u / u.sum() - v / v.sum()
    all_finite = report["histogram_difference_with_overflow"]
    assert abs(all_finite["total_variation"] - np.abs(error).sum()/2) < 1e-12
    assert abs(all_finite["max_abs_cdf"] - np.abs(error.cumsum()).max()) < 1e-12
    assert "原始单位" in page.inner_text("#txt-map-hint")
    shot("02-map")
    # A disjoint grid has no conditional result. Do not hide the overflow.
    far = tmp / "outside.txt"
    far.write_text("X-Value, Histogram\n1000000,4\n1000010,1\n", encoding="utf-8")
    pick(far, "#txt-compare")
    page.wait_for_function("() => document.querySelector('#txt-name').innerText.includes('outside.txt')")
    # A large X offset must not collapse the six labels to one number.
    assert "相对 1000000 的增量" in page.inner_text("#txt-plot")
    # Distinct nearest neighbours are not evidence of points inside a drag.
    drag(page, "#txt-plot svg", .25, .5, .75, .5)
    assert page.is_disabled("#txt-reset")
    page.select_option("#txt-histunit", "ns")
    page.select_option("#txt-layer", "tau_int")
    page.click("#txt-compare")
    page.wait_for_selector("#txt-all-distances")
    assert "全部有限值" in page.inner_text("#txt-all-distances")
    report = json.loads(save("json").read_text(encoding="utf-8"))
    assert report["histogram_difference"] is None
    assert report["histogram_difference_with_overflow"] == {"total_variation": 1, "max_abs_cdf": 1}
    page.select_option("#txt-histunit", "counts")
    assert page.locator("#txt-all-distances").count() == 0
    assert page.locator("#txt-distances").count() == 0
    assert len(record()) == 1 and "tau_int" not in page.inner_html("#txt-layer")
    pick(trace, "#txt-unit")
    assert "仅" in page.inner_text("#txt-plot") or "只供对照" in page.inner_text("#txt-warnings")
    assert page.is_disabled("#txt-fit")
    page.select_option("#txt-unit", "ns")
    assert page.is_disabled("#txt-fit") and page.input_value("#txt-clock") == "tac"
    page.check("#txt-exclude")
    page.select_option("#txt-loss", "measured_wls")
    assert page.is_disabled("#txt-choice")
    page.click("#txt-original")
    assert page.input_value("#txt-a") == "22" and page.input_value("#txt-z") == "162"
    page.select_option("#txt-bg", "fixed")
    page.fill("#txt-b", "6")
    page.check("#txt-ref")
    with page.expect_response("**/api/text") as resp:
        page.click("#txt-fit")
    assert resp.value.ok, resp.value.text()
    page.wait_for_selector("#txt-result table")
    f = record()[0]["refit"]
    assert f["settings"]["loss"] == "measured_wls"
    assert abs(f["values"]["tau_1"] - 1.75) < .01
    assert f["table"]["PL1_counts"][21] is None
    assert f["table"]["PL1_counts"][22] > 3000
    assert f["comparison"]["span_decades"] == 0.
    shot("03-refit")
    # A zoom into pre-peak data must not make the residual chart blank.
    drag(page, "#txt-plot svg", .14, .5, .19, .5)
    assert page.is_enabled("#txt-reset")
    page.select_option("#txt-mode", "residual")
    assert page.is_disabled("#txt-reset")
    assert "实测 − PL1" in page.inner_text("#txt-plot")
    shot("04-residual", 1272, 722)
    # Changes invalidate a prior model and residual before the next fit.
    page.fill("#txt-z", "19")
    assert page.locator("#txt-result table").count() == 0
    assert page.input_value("#txt-mode") == "measured" and "refit" not in record()[0]
    page.click("#txt-fit")
    page.wait_for_selector("#txt-message.txt-error")
    assert "refit" not in record()[0]
    pick([trace, hist[1]], "#txt-message.txt-error")
    assert page.is_hidden("#txt-exports") and page.locator("#txt-plot svg").count() == 0
    pick(bad, "#txt-message.txt-error")
    page.wait_for_function("() => document.querySelector('#txt-message').innerText.includes('非负')")
    assert page.is_hidden("#txt-exports")
    page.click("#d-close")
    assert page.input_value("#layer") == old_layer
    wait_run(page, "/6,912")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--browser")
    ap.add_argument("--executable", type=Path)
    ap.add_argument("--screenshots", type=Path)
    run(ap.parse_args(), exercise, "TXT distributions, map overlays, refit and table/figure exports")

