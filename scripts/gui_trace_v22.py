"""Exercise PL1's real trace editor with synthetic photon counts only.

python scripts/gui_trace_v22.py --browser /path/to/chrome --screenshots out/trace
Optional: --executable /path/to/PL1_Process.exe --scale 1.25
"""
from __future__ import annotations

import argparse
import csv
import math
from pathlib import Path

import numpy as np

from gui_smoke import download, drag, legacy_setup, run, wait_run
from pl1.examples import _archive, _setup


def synthetic(path):
    x = np.arange(1024)-126
    rate = 24*np.where(x < 0, np.exp(-.5*(x/2.5)**2), np.exp(-x/125))
    rng = np.random.default_rng(2027)
    counts = rng.poisson(rate+.12, size=(1, 12, 16, 1024)).astype("<u2")
    # This centre trace has a joint maximum at B=0, but a positive,
    # still-decreasing fitted signal all the way through the right gate.
    counts[0, 6, 8] = np.random.default_rng(3).poisson(rate)
    path.write_bytes(_archive(counts, 102.4))
    path.with_suffix(".set").write_bytes(_setup(counts.shape, 102.4))
    return counts[0, 6, 8].tolist()


def frames(page):
    page.evaluate("() => new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")


def chart(page, trace, selector="#trace"):
    """Get the public chart geometry in a separate same-size canvas, then
    independently inspect actual rendered pixels in the user-facing canvas."""
    return page.locator(selector).evaluate("""async (canvas,t)=>{
        const {drawTrace}=await import('./plots.js');
        const $=id=>document.getElementById(id);
        const c=document.createElement('canvas');
        Object.defineProperties(c,{clientWidth:{value:canvas.clientWidth},clientHeight:{value:canvas.clientHeight}});
        const detail=canvas.id==='trace-detail', n=t.raw.length;
        const from=detail?+$('trace-from').value:0;
        const view=detail?{from,to:from+Math.ceil(n/+$('trace-zoom').value),
           mode:$('trace-view').value,scale:$('trace-scale').value}:{};
        const g=drawTrace(c,{trace:t,ws:{n,dt:.1,meta:{}},traceSource:t.source,
             yscale:$('yscale').querySelector('.active').dataset.value},null,view);
        const {l,r,top,bottom,left,right,minimum,maximum,split,baseline:b,logarithmic,
              residualY,unit,block,native}=g;
        const fit=g.groups.filter(v=>v.role==='fit'),end=fit.at(-1),prev=fit.at(-2);
        const sx=canvas.width/canvas.clientWidth,sy=canvas.height/canvas.clientHeight;
        const p=canvas.getContext('2d').getImageData(0,0,canvas.width,canvas.height).data;
        const colour=(x,y)=>p.slice(4*(canvas.width*y+x),4*(canvas.width*y+x)+3);
        let teal=0,bridge=0;
        if(b)for(let x=Math.ceil(l*sx);x<Math.floor(r*sx);x++){
          for(let y=Math.floor(b.y*sy)-2;y<=Math.ceil(b.y*sy)+2;y++){
            const [R,G,B]=colour(x,y);
            if(G>R+50&&G>B+1){teal++;break;}
          }
        }
        // The shorter exposure must not be joined to the previous full one.
        if(prev&&end.u<unit){
          const mid=(prev.x+end.x)/2;
          const x=Math.round(sx*(l+(mid-g.from)*(r-l)/(g.to-g.from)));
          for(let y=Math.ceil(top*sy);y<Math.floor(split*sy);y++){
            const [R,G,B]=colour(x,y);if(R>G+45&&G>B+15)bridge++;
          }
        }
        return {l,r,top,bottom,left,right,minimum,maximum,split,b,logarithmic,residualY,
                minSplit:g.minSplit,unit,block,native,coverage:teal/((r-l)*sx),end,prev,bridge};
    }""", trace)


def exercise(page, tmp, screens):
    requests = []
    page.on("request", lambda req: requests.append(req.url) if req.url.endswith("/api/point") else None)
    page.evaluate("""()=>{
      window.pointerLog=[];
      for(const kind of ['pointerdown','pointerup'])document.addEventListener(kind,
        e=>window.pointerLog.push([e.offsetX,e.offsetY]),true);
    }""")

    def point(action):
        before = len(requests)
        with page.expect_response("**/api/point") as reply:
            action()
        response = reply.value
        t = response.json()
        assert response.ok, t.get("error")
        frames(page)
        assert len(requests) == before+1
        return t

    def field(selector, value):
        page.fill(selector, str(value))
        page.locator(selector).press("Tab")

    def shot(name, width, height):
        page.set_viewport_size(dict(width=width, height=height))
        frames(page)
        page.mouse.move(0, 0)
        assert page.evaluate("""()=>{
          const boxes=document.querySelectorAll('.decay .panel-head,#details,.inspect-top');
          return document.documentElement.scrollWidth<=innerWidth &&
            [...boxes].every(n=>n.scrollWidth<=n.clientWidth+1&&n.scrollHeight<=n.clientHeight+1);
        }"""), name
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens/(name+".png"))

    def gesture(selector, x, y, dx, dy, cursor=None, cancel=False):
        box = page.locator(selector).bounding_box()
        assert box
        mouse = page.mouse
        before = len(requests)
        px, py = box["x"]+x, box["y"]+y
        mouse.move(px, py)
        if cursor:
            assert page.locator(selector).evaluate("e=>e.style.cursor")==cursor, (cursor, x, y)
        mouse.down()
        mouse.move(px+dx, py+dy, steps=6)
        if cancel:
            page.keyboard.press("Escape")
        assert len(requests) == before, "preview unexpectedly fitted"
        mouse.up()

    def change_b(trace, dy, selector="#trace", grip=True):
        g = chart(page, trace, selector)
        b = g["b"]
        assert b is not None and g["coverage"]>.11, g
        x = g["r"]+23 if grip else (g["l"]+g["r"])/2
        updated = point(lambda: gesture(selector, x, b["y"], 0, dy, "ns-resize"))
        down, up = page.evaluate("pointerLog.slice(-2)")
        y = max(g["top"], b["y"]+up[1]-down[1])
        v = g["minimum"]+(g["maximum"]-g["minimum"])*(g["split"]-y)/(g["split"]-g["top"])
        counts = 0 if y>g["split"] else 10**v if g["logarithmic"] else max(0,v)
        pixels = trace["background_check"]["pixels"]
        # Independent inverse: divide by the real support and nominal group
        # exposure, NOT by the mean-block size or the last short group.
        expected = counts/pixels/(1 if g["native"] else trace["settings"]["rebin"])
        assert math.isclose(updated["settings"]["background"], expected, rel_tol=1e-8)
        assert math.isclose(float(page.input_value("#background")), expected, rel_tol=1e-8)
        assert page.input_value("#bg-mode")=="fixed"
        assert updated["raw"] == trace["raw"] and updated["obs"] == trace["obs"]
        if updated["values"]["valid"]:
            assert math.isclose(updated["values"]["background"], expected*pixels, rel_tol=1e-8)
        return updated

    wait_run(page, "/6,912")
    raw = tmp / "SyntheticTail.iss-tdflim"
    original = synthetic(raw)
    page.click("#open")
    with page.expect_file_chooser() as choice:
        page.click("#choose")
    choice.value.set_files([raw, raw.with_suffix(".set")])
    wait_run(page, "/192")
    legacy_setup(page, follow=False)
    t = point(lambda: field("#start", 131))
    assert t["raw"] == original and t["settings"]["rebin"]==4
    assert t["values"]["valid"] and t["values"]["background"]==0
    assert 0<t["model"][-1]<t["model"][-2]<1
    shot("01-log-zero", 1920,1080)
    g = chart(page,t)
    assert g["b"]["value"]==0 and g["b"]["y"]>g["split"] and g["coverage"]>.25, g
    before=len(requests)
    gesture("#trace",g["r"]+23,g["b"]["y"],0,-4,"ns-resize")
    gesture("#trace",g["r"]+23,g["b"]["y"],0,-50,"ns-resize",cancel=True)
    assert page.input_value("#bg-mode")=="joint" and len(requests)==before
    fixed = change_b(t,-55,grip=False)
    assert 0<fixed["settings"]["background"]<1
    shot("02-fixed",1366,768)
    shot("03-narrow",1024,660)
    t = point(lambda:page.click("#trace-actions .trace-undo"))
    assert t["settings"]["background"] is None and t["values"]["background"]==0
    shot("04-compact",1280,720)
    g = chart(page,t)
    before=len(requests)
    gesture("#trace",g["r"]+22,g["residualY"],0,-9,"row-resize")
    box = page.locator("#trace").bounding_box()
    dx = box["x"]+(g["l"]+g["r"])/2
    y0 = box["y"]+g["residualY"]
    shifted = y0+max(g["minSplit"]-g["split"],-18)/2
    for y, expected in [(y0,False),(shifted,True)]:
        page.mouse.move(dx,y)
        assert (page.locator("#trace").evaluate("e=>e.style.cursor")=="row-resize")==expected
    page.mouse.dblclick(dx,shifted)
    page.mouse.move(dx,y0)
    assert page.locator("#trace").evaluate("e=>e.style.cursor")=="row-resize"
    assert len(requests)==before

    # Very small but nonzero B is on the log axis, not in its zero strip.
    if not page.is_visible("#bg-mode"):
        page.click("#background-options > summary")
    page.select_option("#bg-mode","fixed")
    tiny = point(lambda:field("#background",.00003))
    g = chart(page,tiny)
    assert g["top"]<g["b"]["y"]<g["split"] and g["coverage"]>.2
    assert math.isclose(g["b"]["value"],.00012)
    # A reference gate remains physically independent of the decay fit.
    page.select_option("#bg-mode","reference")
    field("#bg-start",0)
    reference = point(lambda:field("#bg-stop",64))
    page.click("#trace-expand")
    frames(page)
    g = chart(page,reference,"#trace-detail")
    before=len(requests)
    gesture("#trace-detail",g["left"],g["bottom"],g["l"]-g["left"]+20,0,"ew-resize")
    assert "重叠" in page.inner_text("#trace-probe") and len(requests)==before
    fixed = change_b(reference,-24,"#trace-detail")
    assert fixed["settings"]["background_start"] is None
    ref = point(lambda:page.click("#dialog .trace-undo"))
    assert ref["settings"]==reference["settings"] and ref["obs"]==reference["obs"]
    t = point(lambda:page.click("#dialog .trace-auto"))
    assert t["settings"]["background_start"] is None and t["values"]["background"]==0
    page.click("#d-close")
    shot("05-summed",1600,960)
    t = point(lambda:page.select_option("#radius","1"))
    t = point(lambda:field("#px",0))
    t = point(lambda:field("#py",0))
    assert t["background_check"]["pixels"]==4
    t = change_b(t,-7)
    page.click('#yscale [data-value="linear"]')
    t = change_b(t,24)
    assert t["settings"]["background"]==0
    t = point(lambda:page.click("#trace-actions .trace-auto"))
    assert t["settings"]["background"] is None
    page.click('#yscale [data-value="log"]')
    page.keyboard.down("Shift")
    t = point(lambda:drag(page,"#map0",.4,.40,.59,.6))
    page.keyboard.up("Shift")
    assert t["background_check"]["pixels"]>4
    t=change_b(t,-6)
    page.click('#units [data-value="ns"]')
    before=len(requests)
    page.click("#trace-expand")
    page.select_option("#trace-view","mean16")
    page.select_option("#trace-zoom","4")
    field("#trace-from",768)
    assert len(requests)==before
    g=chart(page,t,"#trace-detail")
    assert g["block"]==16 and g["unit"]==4
    t=change_b(t,8,"#trace-detail",grip=False)
    page.select_option("#trace-view","native")
    g=chart(page,t,"#trace-detail")
    assert g["unit"]==1 and g["native"]
    gesture("#trace-detail",g["r"]+25,g["b"]["y"],0,-13,"ns-resize",cancel=True)
    assert page.is_visible("#dialog") and page.is_visible("#area-text")
    t=change_b(t,9,"#trace-detail")
    shot("06-native",1366,768)
    g=chart(page,t,"#trace-detail")
    # Both gates must remain grabbable at the *lower* end of their strokes.
    right=point(lambda:gesture("#trace-detail",g["right"],g["bottom"]+2,-65,0,"ew-resize"))
    assert right["settings"]["start"]==131 and 1004<right["settings"]["stop"]<1020
    assert math.isclose(float(page.input_value("#stop")),right["settings"]["stop"]*.1)
    t=point(lambda:page.keyboard.press("Control+z"))
    assert t["settings"]["stop"]==1024
    field("#trace-from",65)
    g=chart(page,t,"#trace-detail")
    left=point(lambda:gesture("#trace-detail",g["left"],g["bottom"],42,0,"ew-resize"))
    assert left["settings"]["stop"]==1024 and 135<left["settings"]["start"]<148
    t=point(lambda:page.click("#dialog .trace-undo"))
    assert t["settings"]["start"]==131
    page.select_option("#trace-view","fit")
    page.select_option("#trace-zoom","16")
    field("#trace-from",960)
    frames(page)
    g=chart(page,t,"#trace-detail")
    assert g["prev"]["u"]==4 and g["end"]["u"]==1 and not g["bridge"],g
    assert g["end"]["mu"]==t["model"][-1]
    assert math.isclose(g["end"]["bg"]*4,g["b"]["value"])
    shot("07-short-group",1540,960)
    page.click("#d-close")
    with download(page,tmp,"trace").open(encoding="utf-8-sig") as f:
        rows=list(csv.DictReader(f))
    assert len(rows)==1024 and [float(r["raw_counts"]) for r in rows]==t["raw"]
    assert math.isclose(float(rows[-1]["group_background_counts"]),g["end"]["bg"],rel_tol=1e-8)
    point(lambda:page.keyboard.press("Escape"))
    t=point(lambda:page.click('#trace-source [data-value="map"]'))
    assert t["source"]=="map"
    g=chart(page,t)
    before=len(requests)
    gesture("#trace",g["r"]+22,g["b"]["y"],0,-13)
    gesture("#trace",g["left"],g["bottom"],18,0)
    page.click("#trace-expand")
    g=chart(page,t,"#trace-detail")
    gesture("#trace-detail",g["r"]+22,g["b"]["y"],0,18)
    assert page.is_hidden("#dialog .trace-actions") and len(requests)==before
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable", type=Path)
    parser.add_argument("--screenshots", type=Path)
    parser.add_argument("--scale", type=float, default=1.)
    opts = parser.parse_args()
    if not math.isfinite(opts.scale) or opts.scale <= 0:
        parser.error("--scale must be a positive finite number")
    run(opts, exercise, f"trace at {opts.scale:g}x / log zero / tiny B / physical units / linear / reference / "
        "corner / ROI / mean block / native zoom / gates / cancel / undo / auto / residual resize / "
        "short exposure / CSV / map replay")
