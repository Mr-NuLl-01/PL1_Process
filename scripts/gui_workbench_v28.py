"""Synthetic desktop TRPL workbench. Run via the isolated Playwright environment."""
from __future__ import annotations

import argparse
import base64
import json
from pathlib import Path
import zipfile

import numpy as np

from gui_smoke import run, wait_run
from pl1.examples import _archive, _setup, _xml


def movie(path):
    # Two frames, nonuniform amplitudes, a blank pixel and a 125 ps ADC.
    frame, y, x, k = np.ogrid[:2, :6, :8, :1024]
    t = (k-104-frame)*.125
    model = (950+20*x)*np.exp(-t/2.15)+(250+17*y)*np.exp(-t/11.5)
    counts = np.rint(3.5+np.where(t>=0, model, 0)).astype("<u2")
    counts[:, 1, 1] = 0
    shape = (1, *counts.shape[1:])
    xml = _xml(shape, 128.).replace(b"<FrameCount>1", b"<FrameCount>2")
    with zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("dataProps/Core.xml", xml)
        z.writestr("data/PrimaryDecayData.bin", counts.tobytes())
    path.with_suffix(".set").write_bytes(_setup(shape, 128.))
    return counts


def exercise(page, tmp, screens):
    def settle():
        page.wait_for_selector("#blocker", state="hidden")
        page.evaluate("()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r)))")

    def shot(name, width=1440, height=900):
        page.set_viewport_size({"width": width, "height": height})
        page.mouse.move(0, 0)
        settle()
        clipped = page.evaluate("""() => {
          const list=['.topbar','.map-tools','.panel-head','#parameter-panel','#parameter-table',
                      '#parameter-table td','.trace-info','.map-foot','#controls'];
          return [...document.querySelectorAll(list.join(','))].filter(e=>e.offsetWidth&&
            e.scrollWidth>e.clientWidth+2).map(e=>[e.id||e.className,e.clientWidth,e.scrollWidth]);
        }""")
        assert not clipped, (name, clipped)
        assert page.evaluate("""() => ['#trace','#hist','#map0','#map1','#parameter-panel'].every(s=>{
          const box=document.querySelector(s).getBoundingClientRect();
          return box.top>=0&&box.bottom<=innerHeight&&box.height>=(s==='#parameter-panel'?65:80);
        })"""), name
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens/(name+".png"))

    points = []
    page.on("request", lambda r: points.append(r.url) if r.url.endswith("/api/point") else None)

    def point(action):
        n = len(points)
        with page.expect_response("**/api/point") as reply:
            action()
        result = reply.value.json()
        assert reply.value.ok, result.get("error")
        settle()
        assert len(points)==n+1
        return result

    def value(selector):
        return float(page.input_value(selector))

    def field(selector, v):
        page.fill(selector, str(v))
        page.press(selector, "Tab")

    def ordinals(k):
        t = point(lambda: page.click(f'#components [data-value="{k}"]'))
        assert t["settings"]["components"]==k and t["settings"]["model_choice"]=="strict"
        assert page.locator("#parameter-rows tr").count()==k
        return t

    def coords(t):
        return page.locator("#trace").evaluate("""async (canvas,t)=>{
          const {drawTrace}=await import('./plots.js'),c=document.createElement('canvas');
          Object.defineProperties(c,{clientWidth:{value:canvas.clientWidth},clientHeight:{value:canvas.clientHeight}});
          const {l,r,top,left,right}=drawTrace(c,{trace:t,ws:{n:1024,dt:.125},yscale:'log'});
          return {l,r,top,left,right};
        }""", t)

    def drag(t, edge, dx, cancel=False):
        g=coords(t)
        box=page.locator("#trace").bounding_box()
        x,y=box["x"]+g[edge],box["y"]+g["top"]+7
        n=len(points)
        selector="#start" if edge=="left" else "#stop"
        before=(value("#start"),value("#stop"))
        page.mouse.move(x,y)
        page.mouse.down()
        page.mouse.move(x+dx,y,steps=5)
        preview=(value("#start"),value("#stop"))
        assert preview!=before and len(points)==n, (before,preview)
        assert preview[edge=="left"]==before[edge=="left"]
        if cancel:
            page.keyboard.press("Escape")
            page.mouse.up()
            assert before==(value("#start"),value("#stop")) and len(points)==n
            return
        updated=point(page.mouse.up)
        assert value(selector)==preview[edge=="right"]
        assert [updated["settings"][s]*.125 for s in ("start","stop")]==list(preview)
        return updated

    def layer(key):
        with page.expect_response("**/api/image") as reply:
            page.select_option("#layer",key)
        data=reply.value.json()
        assert reply.value.ok and data["key"]==key, data.get("error")
        settle()
        return np.frombuffer(base64.b64decode(data["data"]),"<f8").reshape(6,8)

    def defaults(t):
        c=t["settings"]
        assert (c["model_choice"],c["loss"],c["components"])==("strict","measured_wls",1)
        assert c["gate_mode"]=="manual" and c["radius"]==0 and c["background"] is None
        assert not any(c[k] for k in ("tau_init","amp_init","tau_fix","amp_fix"))
        assert page.input_value("#loss")=="measured_wls" and page.input_value("#bg-mode")=="joint"
        assert page.locator('#units [data-value="ns"]').get_attribute("aria-pressed")=="true"
        assert page.locator("#parameter-rows tr").count()==1 and page.is_hidden("#order-options")

    wait_run(page, "/6,912")
    defaults(point(lambda: page.click("#fit-point")))
    assert all(page.is_visible(s) for s in ("#paper","#workspace","#flim-phasor","#correlation"))
    assert not page.is_visible("#studio") and not page.is_visible("#protocol-open")
    # Browser and export colors share an sRGB LUT with unchanged endpoints.
    lut=page.evaluate("""async ()=>{
      const {paletteLut}=await import('./plots.js');
      const key='custom:000000,2b80ff,ffffff',v=paletteLut(key,{});
      const rev=paletteLut('reverse:'+key,{}),base={a:{rgb:v}};
      if(JSON.stringify(rev)!==JSON.stringify(paletteLut('reverse:a',base))||v[0][0]!==0)throw Error('reverse');
      return v;
    }""")
    np.testing.assert_array_equal(lut,np.floor(.5+np.array([
        np.interp(np.arange(256),[0,127.5,255],[0,v,255]) for v in [43,128,255]
    ]).T))
    # Test recommendation logic with simulated capabilities. This is not
    # an actual CUDA run and never changes the selected compute backend.
    assert page.evaluate("""async ()=>{
      const {cudaHint}=await import('./workbench.js');
      const ws={width:256,height:256,n:1024};
      const c={components:3,model_choice:'strict',loss:'measured_wls',gate_mode:'manual',radius:0,rebin:4};
      const hint=(available=true,w={},cfg={})=>cudaHint(available,{...ws,...w},{...c,...cfg}).includes('较快');
      return hint()&&!hint(false)&&!hint(true,{height:255})&&!hint(true,{n:512})&&
        [{components:2},{loss:'poisson'},{gate_mode:'local_after'},{radius:1},{rebin:2},
          {tau_init:[1,null,null]}].every(cfg=>!hint(true,{},cfg));
    }""")
    src=tmp/"Workbench.iss-tdflim"
    data=movie(src)
    page.click("#open")
    with page.expect_file_chooser() as chooser:
        page.click("#choose")
    first=point(lambda:chooser.value.set_files([src,src.with_suffix(".set")]))
    defaults(first)
    assert page.locator("#common-res button").all_inner_texts()==["128","256","512","1024"]
    shot("01-default")
    t=drag(first,"left",24)
    t=drag(t,"right",-52)
    drag(t,"left",17,True)
    g=coords(t)
    # While typing the actual blue handle must move before blur or refit.
    n=len(points)
    page.fill("#start","15.14")
    assert page.locator("#trace").evaluate("""(c,g)=>{
      const x=g.l+121*(g.r-g.l)/1024,p=c.getContext('2d').getImageData(x-3,g.top-4,7,8).data;
      for(let j=0;j<p.length;j+=4)if(p[j+2]>160&&p[j]<120&&p[j+1]<140)return true;
      return false;
    }""",g)
    assert len(points)==n
    point(lambda:page.press("#start","Tab"))
    point(lambda:field("#stop",101.03))
    for res in (128,256,512,1024):
        t=point(lambda:page.get_by_role("button",name=str(res),exact=True).click())
        c=t["settings"]
        assert (value("#start"),value("#stop"))==(15.125,101.)
        assert (c["start"],c["stop"],c["rebin"])==(121,808,1024//res)
        assert page.inner_text("#time-step")==("1 ns" if res==128 else f'{125*c["rebin"]} ps')
        y=data[0,3,4,121:808]
        np.testing.assert_array_equal(t["obs"],np.add.reduceat(y,np.arange(0,len(y),c["rebin"])))
        assert sum(t["obs"])==y.sum()
    third=ordinals(3)
    assert third["values"]["used_components"] in (0,3)
    if not third["values"]["valid"]:
        assert "未通过" in page.inner_text("#parameter-state")
    shot("02-compact",1024,650)
    changed=point(lambda:page.click("#frame-next"))
    assert changed["settings"]["components"]==3 and changed["settings"]["model_choice"]=="strict"
    assert changed["raw"]==data[1,3,4].tolist()
    point(lambda:page.click("#frame-prev"))
    point(lambda:page.select_option("#rebin","4"))
    dual=ordinals(2)
    assert dual["values"]["valid"], dual["reason"]
    copied=point(lambda:page.click("#seed-point"))
    for p in ("tau","amp"):
        assert copied["settings"][p+"_init"]==[dual["values"][f"{p}_{i}"] for i in (1,2)]
    point(lambda:page.click("#seed-clear"))
    point(lambda:field("#tau-init-1",2.15))
    point(lambda:page.check("#tau-fix-1"))
    slow_amp=301*np.exp(-(121-104)*.125/11.5)
    point(lambda:field("#amp-init-2",slow_amp))
    fit=point(lambda:page.check("#amp-fix-2"))
    c,v=fit["settings"],fit["values"]
    assert c["tau_init"]==[2.15,None] and c["tau_fix"]==[True,False]
    assert c["amp_init"]==[None,slow_amp] and c["amp_fix"]==[False,True]
    assert v["valid"] and v["used_components"]==2, fit["reason"]
    np.testing.assert_allclose([v["tau_1"],v["amp_2"]],[2.15,slow_amp],rtol=1.e-12)
    a=np.array([v["amp_1"],v["amp_2"]])
    area=a*np.array([v["tau_1"],v["tau_2"]])
    for p,parts in (("fraction",area),("alpha",a)):
        display=[float(page.get_attribute(f"#{p}-result-{i}","title")) for i in (1,2)]
        np.testing.assert_allclose(display,parts/parts.sum(),rtol=1.e-14)
    shot("03-fixed",1366,768)
    page.click("#fit-map")
    wait_run(page,"/48")
    assert page.input_value("#layer")=="tau_int"
    for key in ("tau_amp","tau_1","amp_2","fraction_1","alpha_2"):
        m=layer(key)
        assert np.isnan(m[1,1])
        np.testing.assert_allclose(m[3,4],v[key],rtol=2.e-6)
    replay=point(lambda:page.click('#trace-source [data-value="map"]'))
    assert replay["source"]=="map" and replay["settings"]==c
    assert page.is_disabled("#tau-init-1") and not page.is_visible(".map-panel.stale")
    shot("04-replay")
    point(lambda:page.click('#trace-source [data-value="live"]'))
    assert page.is_enabled("#tau-init-1")
    page.click("#experiment-menu")
    page.click("#protocol-open")
    assert page.is_disabled("#p-science") and page.is_disabled("#p-project")
    with page.expect_download() as recipe:
        page.click("#p-save")
    recipe.value.save_as(tmp/"starts.json")
    saved=json.loads((tmp/"starts.json").read_text(encoding="utf-8"))["parameters"]
    assert all(saved[k]==c[k] for k in ("tau_init","amp_init","tau_fix","amp_fix"))
    page.click("#d-close")
    point(lambda:page.check("#tau-fix-2"))
    point(lambda:page.check("#amp-fix-1"))
    page.select_option("#bg-mode","fixed")
    fixed=point(lambda:field("#background",3.5))
    assert fixed["values"]["evaluation_only"] and not fixed["values"]["converged"]
    assert "固定模型评估" in page.inner_text("#parameter-state")
    assert "评估全图" in page.inner_text("#fit-map")
    shot("05-evaluation")
    defaults(point(lambda:page.click("#reset")))
    poisson=point(lambda:page.select_option("#loss","poisson"))
    assert poisson["settings"]["loss"]=="poisson" and poisson["settings"]["model_choice"]=="strict"
    page.click("#experiment-menu")
    page.click("#protocol-open")
    page.click("#p-science")
    bic=point(lambda:page.click("#p-use"))
    assert bic["settings"]["model_choice"]=="bic"
    ordinals(2)
    defaults(point(lambda:page.click("#reset")))
    # A new two-channel acquisition must not opt into double/BIC by itself.
    channels=tmp/"TwoChannels.iss-tdflim"
    channels.write_bytes(_archive(data,128.))
    channels.with_suffix(".set").write_bytes(_setup(data.shape,128.))
    page.click("#open")
    with page.expect_file_chooser() as picker:
        page.click("#choose")
    defaults(point(lambda:picker.value.set_files([channels,channels.with_suffix(".set")])))
    wait_run(page,"/48")
    other=point(lambda:page.select_option("#channel","1"))
    defaults(other)
    wait_run(page,"/48")
    np.testing.assert_array_equal(other["raw"],data[1,3,4])
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__ == "__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable",type=Path)
    parser.add_argument("--screenshots",type=Path)
    run(parser.parse_args(),exercise,"desktop TRPL / ns / Res / strict / Fix / point / map / replay")
