"""Real browser, fresh server sessions and synthetic data only."""
import argparse
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from gui_smoke import run, wait_run
from pl1.kinetics import calibration


def exercise(page, tmp, screens):
    wait_run(page, "/6,912")
    page.click("#experiment-menu")
    page.click("#studio")
    page.fill("#ks-start","25")
    page.fill("#ks-width","3")
    page.click("#ks-fit")
    page.wait_for_selector("#ks-preview")
    page.wait_for_function("document.querySelector('#ks-preview').naturalWidth>0")
    if screens:
        screens.mkdir(parents=True, exist_ok=True)
        page.screenshot(path=screens/"study.png")
    for kind, suffix in [("json","json"),("svg","svg"),("csv","csv")]:
        with page.expect_download() as dl:
            page.click("#ks-"+kind)
        dl.value.save_as(tmp/("report."+suffix))
    record=json.loads((tmp/"report.json").read_text())
    assert record["valid"] and 1<record["parameters"]["tau_1_ns"]<8
    trace=record["curves"][0]
    assert trace["independent_tail"]["valid"]
    with (tmp/"report.csv").open(encoding="utf-8-sig") as f:
        assert [float(r["observed_counts"]) for r in csv.DictReader(f)] == trace["observed"]
    assert len(ElementTree.parse(tmp/"report.svg").findall(".//{*}circle")) == len(trace["observed"])
    page.select_option("#ks-model","reconvolution")
    page.click("#ks-fit")
    page.wait_for_function("document.querySelector('#dialog-error').textContent.includes('JSON')")
    response = [0]*256
    response[24]=100
    file=tmp/"irf.json"
    file.write_text(json.dumps(calibration(response,.125,"synthetic delta",0,synthetic=True)))
    page.set_input_files("#ks-irf",file)
    page.fill("#ks-start","0")
    page.fill("#ks-period","32")
    page.fill("#ks-shift","0.1")
    with page.expect_response("**/api/studio") as reply:
        page.click("#ks-fit")
    study=reply.value.json()["report"]
    assert study["calibration"]["kind"]=="synthetic" and study["period_ns"]==32
    page.wait_for_selector("#ks-preview")
    page.click("#d-close")
    page.select_option("#layer","gate_start")
    page.fill("#px","31")
    page.press("#px","Enter")
    page.click("#experiment-menu")
    page.click("#studio")
    page.click("#ks-session summary")
    with page.expect_download() as dl:
        page.click("#ks-save")
    dl.value.save_as(state)
    record=json.loads(state.read_text())
    assert record["point"]["x"]==31 and record["map_digest"]
    close(page)


def close(page):
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


def reopen(page, tmp, screens):
    wait_run(page, "/6,912")
    assert page.input_value("#px")!="31"
    page.click("#experiment-menu")
    page.click("#studio")
    page.click("#ks-session summary")
    page.set_input_files("#ks-file",state)
    with page.expect_response("**/api/studio",timeout=60000) as response:
        page.click("#ks-open")
    assert response.value.ok, response.value.json()
    page.wait_for_selector("#dialog",state="hidden")
    assert page.input_value("#px")=="31" and page.input_value("#layer")=="gate_start"
    with page.expect_response("**/api/point") as reply:
        page.click('#trace-source [data-value="map"]')
    assert reply.value.json()["source"]=="map" and reply.value.json()["center"][0]==31
    page.click("#experiment-menu")
    page.click("#studio")
    close(page)


if __name__=="__main__":
    p=argparse.ArgumentParser()
    p.add_argument("--browser")
    p.add_argument("--executable",type=Path)
    p.add_argument("--screenshots",type=Path)
    opts=p.parse_args()
    with TemporaryDirectory() as folder:
        state=Path(folder)/"saved.json"
        run(opts,exercise,"study, calibration, SVG, CSV, session")
        run(opts,reopen,"new process, verified map and point replay")

