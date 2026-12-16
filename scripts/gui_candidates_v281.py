"""Exercise accepted, rejected and missing pixels in the real desktop GUI."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path

import numpy as np

from gui_smoke import run, wait_run
from pl1.examples import _archive, _setup


def synthetic(path):
    t = np.arange(256)*.1
    tau = np.where(np.arange(8)<4, .65, 4.)[:, None]
    y = np.rint(2+250*np.exp(-t/tau))
    raw = np.broadcast_to(y, (1, 6, 8, len(t))).astype("<u2")
    raw[0, 0, 0] = 0
    path.write_bytes(_archive(raw, 25.6))
    path.with_suffix(".set").write_bytes(_setup(raw.shape, 25.6))
    return raw[0]


def exercise(page, tmp, screens):
    events = []
    page.on("request", lambda r: events.append(r.url.split("/")[-1]) if "/api/" in r.url else None)

    def settle():
        page.wait_for_selector("#blocker", state="hidden")
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")

    def shot(name, width=1440, height=900):
        page.set_viewport_size({"width":width,"height":height})
        page.mouse.move(0,0)
        settle()
        errors = page.evaluate("""()=>{
          const selectors=['.panel-head','.trace-info','.map-foot','#parameter-panel',
            '#parameter-table','#candidate-controls','.inspect-top','#d-body','#parameter-state'];
          return [...document.querySelectorAll(selectors.join(','))].filter(e=>
            e.clientWidth&&e.scrollWidth>e.clientWidth+2).map(e=>[e.id||e.className,e.scrollWidth,e.clientWidth]);
        }""")
        assert not errors, (name,errors)
        if screens:
            screens.mkdir(exist_ok=True,parents=True)
            page.screenshot(path=screens/(name+".png"))

    def point(fn):
        with page.expect_response("**/api/point") as response:
            fn()
        t = response.value.json()
        assert response.value.ok, t.get("error")
        settle()
        return t

    def field(key, value):
        def edit():
            page.fill("#"+key,str(value))
            page.press("#"+key,"Tab")
        return point(edit)

    def frame():
        page.click("#fit-map")
        wait_run(page,"/48")
        assert not page.is_checked("#include-candidates")
        assert page.input_value("#layer")=="tau_int"

    def layer(key):
        with page.expect_response("**/api/image") as response:
            page.select_option("#layer",key)
        packet = response.value.json()
        assert response.value.ok and packet["key"]==key, packet.get("error")
        settle()
        return np.frombuffer(base64.b64decode(packet["data"]),"<f8").reshape(6,8)

    def toggle(enabled):
        before=len(events)
        with page.expect_response("**/api/candidates") as result:
            page.set_checked("#include-candidates",enabled)
        assert result.value.ok, result.value.text()
        settle()
        changes=events[before:]
        assert changes.count("candidates")==1 and "image" in changes and "histogram" in changes
        assert "run" not in changes and "point" not in changes
        fit=result.value.json()["fit"]
        assert fit["include_candidates"] is enabled
        assert fit["valid"]+fit["candidate_count"]+fit["unavailable_count"]==48
        assert page.is_checked("#include-candidates")==enabled
        return fit

    def painted(selector):
        # Count the green guide and orange model directly on the displayed
        # canvas, independently of the renderer's reported visibility.
        return page.locator(selector).evaluate("""c=>{
          const p=c.getContext('2d').getImageData(0,0,c.width,c.height).data;
          let green=0,orange=0;
          for(let i=0;i<p.length;i+=4){
            const r=p[i],g=p[i+1],b=p[i+2];
            if(g>r+55&&g>b+1)green++;
            if(r>g+48&&g>b+16)orange++;
          }
          return [green,orange];
        }""")

    def candidate(t,status):
        v,c=t["values"],t["candidate"]
        assert not v["valid"] and c["available"] and c["status"]==v["status"]==status
        assert c["components"]==t["settings"]["components"]
        assert page.locator("#parameter-rows tr").count()==c["components"]
        assert "候选" in page.inner_text("#details") and "未通过" in page.inner_text("#parameter-state")
        assert not page.is_enabled("#seed-point")
        assert painted("#trace")[1]>10
        for i in range(1,c["components"]+1):
            assert v.get("tau_se_"+str(i)) is None and v.get("amp_se_"+str(i)) is None
            for key in ("tau","amp","fraction","alpha"):
                assert float(page.get_attribute(f"#{key}-result-{i}","title").split(" · ")[0])==v[f"{key}_{i}"]
        assert np.isfinite(t["model"]).all() and len(t["model"])==len(t["obs"])
        np.testing.assert_allclose(t["residual"],np.array(t["obs"])-t["model"])

    wait_run(page,"/6,912")
    source=tmp/"SyntheticCandidates.iss-tdflim"
    raw=synthetic(source)
    page.click("#open")
    with page.expect_file_chooser() as picked:
        page.click("#choose")
    picked.value.set_files([source,source.with_suffix(".set")])
    wait_run(page,"/48")
    assert page.is_checked("#show-background")
    point(lambda:page.select_option("#rebin","4"))
    field("start",.3)
    field("stop",25.4)
    page.click("#advanced summary")
    short=field("iterations",2)
    assert short["values"]["status"]==6 and short["candidate"] is None
    assert page.inner_text("#tau-result-1")=="—" and painted("#trace")[1]==0
    last=field("tau-max",1.5)
    candidate(last,4)
    assert last["candidate"]["last_iteration"] and not last["candidate"]["converged"]
    for key in ("#details","#parameter-state"):
        assert "未收敛·末次迭代" in page.inner_text(key)
    assert "τ上限" in page.inner_text("#issue-1")
    frame()
    replay=point(lambda:page.click('#trace-source [data-value="map"]'))
    candidate(replay,4)
    assert replay["candidate"]==last["candidate"]
    assert "未收敛·末次迭代" in page.inner_text("#foot1")
    assert np.isnan(layer("tau_1")[3,4])
    mask=layer("last_iteration_mask")
    fit=toggle(True)
    assert mask[3,4]==1 and mask.sum()==fit["last_iteration_count"]
    assert layer("tau_int")[3,4]==last["values"]["tau_int"]
    assert layer("valid")[3,4]==0 and layer("status")[3,4]==4
    assert np.isnan(layer("tau_se_1")[3,4])
    shot("01-last-iteration",1024,650)
    page.click("#details")
    assert "未收敛·末次迭代" in page.inner_text("#d-body")
    assert page.locator("#detail-components tbody tr td").nth(2).inner_text()=="—"
    page.click("#d-close")
    page.click("#trace-expand")
    assert "未收敛·末次迭代" in page.inner_text("#trace-candidate")
    assert painted("#trace-detail")[1]>10
    page.click("#d-close")
    toggle(False)
    point(lambda:page.click('#trace-source [data-value="live"]'))
    ill=point(lambda:page.click('#components [data-value="3"]'))
    candidate(ill,4)
    assert ill["candidate"]["ill_conditioned"] and ill["candidate"]["last_iteration"]
    assert "整体信息矩阵病态" in page.inner_text("#parameter-state")
    assert "病态" not in page.inner_text("#parameter-rows")
    shot("01b-matrix",1024,650)
    point(lambda:page.click('#components [data-value="1"]'))
    page.select_option("#bg-mode","fixed")
    field("background",2)
    bound=field("iterations",80)
    candidate(bound,4)
    assert bound["candidate"]["converged"] and not bound["candidate"]["last_iteration"]
    assert bound["raw"]==raw[3,4].tolist()
    # No point or map request while adjusting either synchronized control.
    before=len(events)
    visible=painted("#trace")
    assert visible[0]>20
    page.uncheck("#show-background")
    hidden=painted("#trace")
    assert hidden[0]==0 and hidden[1]>10
    handle=page.locator("#trace").evaluate("""async (canvas,t)=>{
      const {drawTrace}=await import('./plots.js'),c=document.createElement('canvas');
      Object.defineProperties(c,{clientWidth:{value:canvas.clientWidth},clientHeight:{value:canvas.clientHeight}});
      const state={trace:t,ws:{dt:.1,n:256},yscale:'log',traceView:{grid:1}};
      const a=drawTrace(c,state),b=drawTrace(c,state,null,{showBackground:false});
      for(const key of ['minimum','maximum','bottom','split','left','right','bins','stems'])
        if(JSON.stringify(a[key])!==JSON.stringify(b[key]))throw Error('Changed '+key);
      if(b.baseline||!a.baseline)throw Error('Invisible handle remains interactive');
      return [a.r+24,a.baseline.y];
    }""",bound)
    box=page.locator("#trace").bounding_box()
    x,y=box["x"]+handle[0],box["y"]+handle[1]
    page.mouse.move(x,y)
    assert page.locator("#trace").evaluate("e=>e.style.cursor")!="ns-resize"
    page.mouse.down()
    page.mouse.move(x,y-35,steps=5)
    page.mouse.up()
    page.click("#trace-expand")
    assert not page.is_checked("#detail-show-background")
    page.select_option("#trace-view","fit")
    page.select_option("#trace-residual","pearson")
    assert painted("#trace-detail")[0]==0
    page.check("#detail-show-background")
    assert page.is_checked("#show-background") and painted("#trace-detail")[0]>20
    assert "末拟合组 3 道" in page.inner_text("#trace-note")
    page.uncheck("#detail-show-background")
    assert not page.is_checked("#show-background") and painted("#trace-detail")[0]==0
    shot("02-hidden-background")
    page.click("#d-close")
    assert not {"run","point","candidates"}.intersection(events[before:])
    assert float(page.input_value("#background"))==2
    frame()
    stored=point(lambda:page.click('#trace-source [data-value="map"]'))
    candidate(stored,4)
    assert stored["candidate"]==bound["candidate"]
    excluded=layer("tau_1")
    assert np.isfinite(excluded).sum()==23 and np.isnan(excluded[3,4])
    fit=toggle(True)
    assert (fit["valid"],fit["candidate_count"],fit["unavailable_count"])==(23,24,1)
    assert "47 / 48" in page.get_attribute("#hist-stats","title")
    assert layer("candidate_included").sum()==24
    included=layer("tau_int")
    assert np.isfinite(included).sum()==47 and np.isnan(included[0,0])
    page.click("#workspace")
    with page.expect_download() as saved:
        page.click("#ks-save")
    record=tmp/"workspace.json"
    saved.value.save_as(record)
    data=json.loads(record.read_text(encoding="utf-8"))
    assert data["include_candidates"] and not data["display"]["traceView"]["showBackground"]
    page.click("#d-close")
    toggle(False)
    assert "23 / 48" in page.get_attribute("#hist-stats","title")
    page.check("#show-background")
    page.reload()
    settle()
    page.click("#workspace")
    page.set_input_files("#ks-file",record)
    page.click("#ks-open")
    page.wait_for_selector("#dialog",state="hidden")
    assert page.is_checked("#include-candidates") and not page.is_checked("#show-background")
    assert "候选" in page.inner_text("#parameter-state") and painted("#trace")[0]==0
    shot("03-reopened")
    point(lambda:page.click('#trace-source [data-value="live"]'))
    page.click("#advanced summary")
    field("tau-max","")
    for key,val,label in (("tau-min",6,"τ下限"),("amp-min",400,"A下限"),("amp-max",120,"A上限")):
        hit=field(key,val)
        candidate(hit,4)
        assert label in page.inner_text("#issue-1")
        field(key,"")
    point(lambda:page.click('#components [data-value="3"]'))
    for i,(tau,amp) in enumerate(((6.1,30),(.8,500),(6.,1.e-5)),1):
        for param,value in (("tau",tau),("amp",amp)):
            field(f"{param}-init-{i}",value)
            fixed=point(lambda:page.check(f"#{param}-fix-{i}"))
    candidate(fixed,5)
    assert fixed["candidate"]["evaluation_only"] and not fixed["candidate"]["last_iteration"]
    assert fixed["candidate"]["pairs"]==[[1,3]]
    assert "与 3 近重合" in page.inner_text("#issue-1") and "低贡献" in page.inner_text("#issue-3")
    assert page.inner_text("#issue-2")=="—"
    assert fixed["values"]["tau_1"]>fixed["values"]["tau_2"]
    frame()
    checked=point(lambda:page.click('#trace-source [data-value="map"]'))
    candidate(checked,5)
    assert checked["values"]["used_components"]==0 and checked["candidate"]==fixed["candidate"]
    shot("04-degenerate",1024,650)
    page.click("#details")
    assert "低贡献" in page.inner_text("#detail-components") and "近重合" in page.inner_text("#detail-components")
    shot("05-details")
    page.click("#d-close")
    page.click("#trace-expand")
    assert "近重合" in page.inner_text("#trace-candidate")
    page.click("#d-close")
    field("px",0)
    dark=field("py",0)
    assert dark["values"]["status"]==1 and dark["candidate"] is None
    assert "无解" in page.inner_text("#parameter-state") and page.inner_text("#tau-result-1")=="—"
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable",type=Path)
    parser.add_argument("--screenshots",type=Path)
    run(parser.parse_args(),exercise,"rejected candidates / last iteration / map policy / background / workspace")
