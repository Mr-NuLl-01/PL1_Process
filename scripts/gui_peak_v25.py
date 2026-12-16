"""Synthetic TRPL checks in the actual localhost GUI, including rendered peaks."""
from __future__ import annotations

import argparse
import base64
import csv
import json
from pathlib import Path
import zipfile

import numpy as np

from gui_smoke import run, wait_run
from pl1.examples import _archive, _setup


def synthetic(path):
    k = np.arange(1024) - 137
    signal = np.where(k < 0, 0., 780*np.exp(-k/18) + 340*np.exp(-k/127))
    counts = np.random.default_rng(2405).poisson(2.5 + signal, (1, 8, 10, 1024)).astype("<u2")
    # Two isolated native maxima before a sustained, frame-wide pulse.
    counts[0, 4, 5, [29, 97]] = 2400
    counts[0, 1, 1] = 0
    path.write_bytes(_archive(counts, 102.4))
    path.with_suffix(".set").write_bytes(_setup(counts.shape, 102.4))
    return counts[0]


def exercise(page, tmp, screens):
    def settle():
        page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")

    def shot(name):
        settle()
        assert page.evaluate("""() => ['.topbar','.panel-head','.trace-info','#d-body','#p-summary']
            .every(s=>[...document.querySelectorAll(s)].every(e=>!e.offsetWidth||e.scrollWidth<=e.clientWidth+2))""")
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens/(name+".png"))

    def point(fn):
        with page.expect_response("**/api/point") as reply:
            fn()
        t = reply.value.json()
        assert reply.value.ok, t.get("error")
        settle()
        return t

    def field(selector, value):
        page.fill(selector, str(value))
        page.locator(selector).press("Tab")

    def gate(mode):
        return point(lambda: page.select_option("#gate-mode", mode))

    def layer(key):
        with page.expect_response("**/api/image") as reply:
            page.select_option("#layer", key)
        payload = reply.value.json()
        assert reply.value.ok and payload["key"] == key, payload.get("error")
        settle()
        return np.frombuffer(base64.b64decode(payload["data"]), "<f8").reshape(8, 10)

    wait_run(page, "/6,912")
    source = tmp/"SyntheticPeaks.iss-tdflim"
    data = synthetic(source)
    page.click("#open")
    with page.expect_file_chooser() as choice:
        page.click("#choose")
    choice.value.set_files([source, source.with_suffix(".set")])
    wait_run(page, "/80")
    page.click('#units [data-value="bin"]')
    point(lambda:page.select_option("#loss","poisson"))
    page.click("#gate-policy")
    raw = data[4, 5]
    trace = gate("raw_peak")
    assert trace["raw"] == raw.tolist() and trace["settings"]["radius"] == 0
    q = trace["gate_check"]
    assert q["raw_peaks"] == [29, 97] and q["start"] == 29
    assert "等 2 道" in page.inner_text("#peak-summary")
    assert q["group_peak"] == int(raw.reshape(-1, 4).sum(1).argmax()) * 4
    assert q["pulse_peak"] >= 137 and q["reference_peak"] >= 137
    assert gate("group_peak")["gate_check"]["start"] == q["group_peak"]
    group = point(lambda: field("#peak-rebin", 8))
    assert group["settings"]["rebin"] == 4
    assert group["gate_check"]["start"] == int(raw.reshape(-1, 8).sum(1).argmax()) * 8
    pulse = gate("pulse")
    assert pulse["gate_check"]["start"] == q["pulse_peak"]
    near = gate("near_reference")
    ref = int(q["reference_peak"])
    local = int(raw[ref-16:ref+17].argmax()) + ref-16
    assert near["gate_check"]["start"] == local
    shifted = point(lambda: field("#peak-offset", -2))
    assert shifted["gate_check"]["start"] == local-2
    point(lambda: field("#peak-start", 113))
    restricted = point(lambda: field("#peak-stop", 201))
    assert restricted["gate_check"]["raw_peaks"] == [int(raw[113:201].argmax())+113]
    shot("01-independent")
    t1 = point(lambda: field("#start", 151))
    assert t1["settings"]["peak_offset"] == 0 and t1["values"]["valid"]
    t2 = point(lambda: field("#start", 158))
    # The public display transform must preserve every measured coordinate
    # and every fixed block mean across changes to the solver's grid phase.
    page.evaluate("""async ([a,b])=>{
      const {traceDisplay}=await import('./plots.js');
      const eq=(x,y)=>Math.abs(x-y)<1e-8;
      for(const width of [275,800])for(const grid of [1,4,11])for(const rate of [true,false]){
        const opts={grid,rate};
        const d=traceDisplay(a,null,width,opts),e=traceDisplay(b,null,width,opts);
        const signature=z=>JSON.stringify(z.map(({i,stop,y})=>[i,stop,y]));
        for(const key of ['bins','groups'])if(signature(d[key])!==signature(e[key]))throw Error('gate changed data');
        for(const g of d.bins){
          const expected=y=>y.slice(g.i,g.stop).reduce((x,v)=>x+v,0)/(rate?g.u:1);
          if(g.i%grid||!eq(g.y,expected(a.raw)))throw Error('wrong ADC support');
          if(g.role==='fit'&&(!eq(g.mu,expected(a.native_model))||
            !eq(g.bg,a.values.background*(rate?1:g.u))))throw Error('model exposure');
          if(g.role!=='fit'&&g.mu!=null)throw Error('model outside fit');
        }
        for(const residual of ['raw','pearson','deviance','device']){
          const z=traceDisplay(a,null,width,{...opts,residual});
          if(z.stems.length!==a.obs.length)throw Error('residual count');
          z.stems.forEach((s,j)=>{
            const v=a.residuals[residual][j]/(rate&&residual==='raw'?s.stop-s.i:1);
            if(!eq(v,s.residual))throw Error('residual exposure');
          });
        }
      }
    }""", [t1, t2])
    requests = []
    page.on("request", lambda r: requests.append(r.url) if r.url.endswith("/api/point") else None)
    page.click("#trace-expand")
    page.select_option("#trace-grid", "1")
    page.select_option("#trace-scale", "linear")
    page.select_option("#trace-mark", "raw")
    settle()
    # Inspect painted pixels on the visible canvas. Both spikes exceed the
    # pulse and every local mean. The mark is purple, not measurement blue.
    visible = page.locator("#trace-detail").evaluate("""async (c,t)=>{
      const {drawTrace}=await import('./plots.js'),aux=document.createElement('canvas');
      Object.defineProperties(aux,{clientWidth:{value:c.clientWidth},clientHeight:{value:c.clientHeight}});
      const g=drawTrace(aux,{trace:t,ws:{dt:.1,n:t.raw.length},yscale:'linear'},null,{grid:1});
      return g.block>1&&[29,97].every(i=>{
        const x=g.l+i*(g.r-g.l)/1024, y=g.split-2400/g.maximum*(g.split-g.top);
        const p=c.getContext('2d').getImageData(x-3,y-3,7,7).data;
        for(let k=0;k<p.length;k+=4)if(p[k]<90&&p[k+2]>185&&p[k+1]>90&&p[k+1]<130)return true;
        return false;
      });
    }""", t2)
    assert visible
    page.select_option("#trace-grid", "8")
    page.select_option("#trace-units", "rate")
    for key, label in (("pearson", "Pearson"), ("device", "设备对照"), ("deviance", "偏差")):
        page.select_option("#trace-residual", key)
        assert label in page.inner_text("#trace-formula")
    assert "计数/原生道" in page.inner_text("#trace-window") and not requests
    shot("02-density")
    page.click("#d-close")
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.click("#p-science")
    page.click("#p-test")
    page.wait_for_selector("#p-report")
    assert "训练拟合有效" in page.inner_text("#p-holdout")
    with page.expect_download() as recipe:
        page.click("#p-save")
    path = tmp/"recipe.json"
    recipe.value.save_as(path)
    assert json.loads(path.read_text(encoding="utf-8"))["format"] == "PL1.TRPL/2"
    page.click("#d-close")
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.set_input_files("#p-file", path)
    page.wait_for_function("()=>document.querySelector('#p-msg').textContent.includes('已读取')")
    live = point(lambda: page.click("#p-use"))
    assert live["settings"]["model_choice"] == "bic" and live["settings"]["components"] == 2
    assert live["settings"]["peak_rebin"] == 8 and live["settings"]["peak_start"] == 113
    assert live["values"]["used_components"] == 2
    page.click("#fit-map")
    wait_run(page, "/80")
    for key in ("raw_peak_bin", "pulse_peak_bin", "group_peak_bin", "reference_peak_bin", "peak_ties",
                "support_pixels", "gate_start", "converged", "warning_flags", "window_fraction_2", "reliability"):
        values = layer(key)
        np.testing.assert_allclose(values[4, 5], live["values"][key], rtol=2e-5)
        if key == "warning_flags":
            page.click(".color-btn[data-slot='1']")
            assert page.is_disabled("#normalize")
            page.click("#d-close")
    assert values[1, 1] == 0
    shot("03-reliability")
    replay = point(lambda: page.click('#trace-source [data-value="map"]'))
    assert replay["gate_check"] == live["gate_check"] and replay["raw"] == raw.tolist()
    page.click("#experiment-menu")
    page.click("#exp-diagnostics")
    assert page.locator("#trace-segments tbody tr").count() == 3
    page.click("#d-close")
    page.click("#details")
    assert "窗内占比" in page.inner_text("#d-body")
    with page.expect_download() as result:
        page.click("#detail-zip")
    result.value.save_as(tmp/"trace.zip")
    with zipfile.ZipFile(tmp/"trace.zip") as archive:
        meta = json.loads(archive.read("trace.json"))
        assert meta["source"] == "map" and meta["gate_check"] == replay["gate_check"]
        rows = list(csv.DictReader(archive.read("trace.csv").decode("utf-8-sig").splitlines()))
        np.testing.assert_array_equal([float(r["raw_counts"]) for r in rows], raw)
        for key in ("pearson", "device", "deviance"):
            v = [float(r["residual_"+key]) for r in rows if r["group_first"]]
            np.testing.assert_allclose(v, replay["residuals"][key])
    if page.is_visible("#dialog"):
        page.click("#d-close")
    point(lambda: page.select_option("#radius", "1"))
    point(lambda: field("#px", 0))
    corner = point(lambda: field("#py", 0))
    assert corner["raw"] == data[:2, :2].sum((0, 1)).tolist()
    assert "边缘裁切" in page.inner_text("#trace-support")
    saved = point(lambda: page.click('#trace-source [data-value="map"]'))
    assert saved["bounds"] == [0, 0, 0, 0] and saved["raw"] == data[0, 0].tolist()
    assert "1 × 1" in page.inner_text("#trace-support")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--screenshots", type=Path)
    run(parser.parse_args(), exercise, "independent peaks / ADC grid / residuals / model selection / replay / ZIP")
