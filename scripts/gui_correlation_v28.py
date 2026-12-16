"""Exercise both gate editors and verify exports on synthetic localhost data."""
import argparse
import base64
import csv
import io
import json
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np
from PIL import Image

from gui_smoke import run, wait_run
from pl1.examples import _simulation


def exercise(page, tmp, screens):
    wait_run(page, "/6,912")
    counts, truth = _simulation(False)
    all_layers = {}

    def collect(response):
        if response.ok and response.url.endswith("/api/image"):
            obj = response.json()
            if not obj["normalized"]:
                all_layers[obj["key"]] = np.frombuffer(base64.b64decode(obj["data"]), "<f8")
    page.on("response", collect)

    def shot(name):
        page.wait_for_function("() => document.querySelector('#ph-graphic').getBoundingClientRect().height>50")
        assert page.evaluate("""() => ['#d-body','#ph-studio','.ph-toolbar','.ph-actions'].every(
            s=>{const e=document.querySelector(s);return e.scrollWidth<=e.clientWidth+2})""")
        if screens:
            screens.mkdir(exist_ok=True, parents=True)
            page.screenshot(path=screens/(name+".png"))

    def ready():
        page.wait_for_selector("#ph-stage", state="visible")
        page.wait_for_function("() => !document.querySelector('#ph-csv').disabled")

    def move(a, b):
        page.locator("#ph-graphic").scroll_into_view_if_needed()
        pts = page.evaluate("""pts=>pts.map(([x,y])=>{
          const pt=new DOMPoint(x,y).matrixTransform(document.querySelector('#ph-graphic').getScreenCTM());
          return [pt.x,pt.y]})""", [a,b])
        page.mouse.move(*pts[0])
        page.mouse.down()
        page.mouse.move(*pts[1], steps=8)
        page.mouse.up()

    def download(key, name):
        with page.expect_download() as dl:
            page.click("#ph-"+key)
        p=(screens or tmp)/(name+Path(dl.value.suggested_filename).suffix)
        dl.value.save_as(p)
        return p

    def table(key, name):
        with download(key,name).open(encoding="utf-8-sig",newline="") as f:
            return list(csv.DictReader(f))

    def values(rows,key):
        return np.array([float(row[key]) if row[key] else np.nan for row in rows])

    def gates(kind, pair):
        ready()
        if page.is_enabled("#ph-clear-all"):
            page.click("#ph-clear-all")
        page.select_option("#ph-mode","scatter")
        page.select_option("#ph-palette","ocean")
        move((345,205),(397,205))
        radius = float(page.input_value("#ph-r"))
        first = float(page.input_value("#ph-g"))
        move((345,205),(365,217))
        moved = float(page.input_value("#ph-g"))
        assert moved>first and np.isclose(float(page.input_value("#ph-r")),radius)
        move((417,217),(456,217))
        assert float(page.input_value("#ph-r")) > 1.5*radius
        assert np.isclose(float(page.input_value("#ph-g")),moved)
        # Deliberately overlap two selections, including areas off the current view.
        page.click('[data-gate="1"]')
        move((350,205),(435,205))
        page.select_option("#ph-mode","density")
        summary = page.inner_text("#ph-summary")
        page.click("#ph-focus")
        assert page.inner_text("#ph-summary")==summary
        page.click("#ph-focus")
        page.click("#ph-range")
        page.fill("#ph-limit0","1")
        page.fill("#ph-limit1","0")
        page.click("#ph-set")
        assert "递增" in page.inner_text("#ph-alert")
        page.click("#ph-reset")
        page.click("#ph-set")
        page.click("#ph-range")
        assert page.inner_text("#ph-summary")==summary
        shot(kind)
        rows=table("csv",kind+"_data")
        n=len(rows)
        assert n==len(pair[0])
        np.testing.assert_array_equal(values(rows,"x"),np.arange(n)%counts.shape[2])
        np.testing.assert_array_equal(values(rows,"y"),np.arange(n)//counts.shape[2])
        corr=kind=="correlation"
        x,y=[values(rows,k) for k in (("x_value","y_value") if corr else ("g","s"))]
        np.testing.assert_allclose(x,pair[0],rtol=1.e-10,atol=1.e-12)
        np.testing.assert_allclose(y,pair[1],rtol=1.e-10,atol=1.e-12)
        valid=np.isfinite(x)&np.isfinite(y)
        np.testing.assert_array_equal(values(rows,"valid"),valid)
        bits=np.zeros(n,np.uint8)
        for j,name in enumerate("AB"):
            if corr:
                cx,cy,rx,ry=(float(rows[0][name+"_"+k]) for k in ("x","y","rx","ry"))
            else:
                cx,cy,rx=(float(rows[0][name+"_"+k]) for k in ("g","s","radius"))
                ry=rx
            inside=valid&(((x-cx)/rx)**2+((y-cy)/ry)**2<=1)
            np.testing.assert_array_equal(values(rows,"gate_"+name),inside)
            bits[inside]|=1<<j
        assert 0<(bits==3).sum() and (bits!=0).sum()<n
        selected=table("selected",kind+"_selected")
        assert selected==[row for i,row in enumerate(rows) if bits[i]]
        assert page.locator("#ph-means span").count()==2
        with Image.open(download("mask",kind+"_mask")) as im:
            metadata=json.loads(im.tag_v2[270])
            assert metadata["gates"][0] and metadata["gates"][1]
            np.testing.assert_array_equal(np.asarray(im),np.where(valid,bits,255).reshape(counts.shape[1:3]))
        tree=ET.parse(download("svg",kind+"_figure"))
        meta=json.loads(tree.find("{*}metadata").text)
        assert meta["display"]["palette"]=="ocean"
        assert meta["display"]["valid"]==valid.sum()
        assert meta["union"]==len(selected)
        for j in range(2):
            sel=(bits&(1<<j))!=0
            assert meta["gate_counts"][j]==sel.sum()
            np.testing.assert_allclose(meta["gate_means"][j],[x[sel].mean(),y[sel].mean()],rtol=1.e-12)
        for key in ("ph-overlay","ph-raw") if corr else ("ph-overlay",):
            url=tree.find(f".//*[@id='{key}']/{{*}}image").get("href")
            with Image.open(io.BytesIO(base64.b64decode(url.split(",")[1]))) as im:
                rgb=np.asarray(im,dtype=float)[...,:3].reshape(-1,3)
                overlap=rgb[bits==3]
                assert np.all(overlap[:,0]>overlap[:,1]) and np.all(overlap[:,1]>overlap[:,2])
        page.select_option("#ph-scope","density")
        page.select_option("#ph-mode","scatter")
        scatter=ET.parse(download("svg",kind+"_scatter"))
        info=json.loads(scatter.find("{*}metadata").text)
        points=scatter.findall(".//*[@id='ph-points']/{*}circle")
        assert info["display"]["vector_points"] and len(points)==info["display"]["shown"]
        assert len(points)>0
        ids=np.array([int(p.get("data-pixel")) for p in points])
        xmin,xmax,ymin,ymax=info["display"]["bounds"]
        np.testing.assert_allclose([float(p.get("cx")) for p in points],
                                   60+(x[ids]-xmin)*596/(xmax-xmin),atol=1.e-10)
        np.testing.assert_allclose([float(p.get("cy")) for p in points],
                                   49+(ymax-y[ids])*316/(ymax-ymin),atol=1.e-10)
        with Image.open(download("png",kind+"_scatter")) as im:
            assert im.size==(1388,1016) and np.asarray(im).std()>5
        page.click("#ph-clear")
        assert page.locator("#ph-means span").count()==1
        page.click("#ph-clear-all")
        assert page.is_disabled("#ph-selected") and page.is_disabled("#ph-mask")
        print(kind,n,"valid",valid.sum(),"selected",len(selected),"overlap",(bits==3).sum(),flush=True)

    page.click("#correlation")
    ready()
    assert page.input_value("#ph-x")=="intensity" and page.input_value("#ph-y")=="tau_int"
    gates("correlation",(truth["intensity"][0].ravel(),all_layers["tau_int"]))
    page.click("#ph-swap")
    ready()
    assert page.input_value("#ph-y")=="intensity"
    page.select_option("#ph-y","tau_int")
    page.wait_for_selector("#ph-alert",state="visible")
    assert "不同" in page.inner_text("#ph-alert")
    page.click("#d-close")
    page.click("#flim-phasor")
    ready()
    with page.expect_response("**/api/phasor") as result:
        page.click("#ph-record")
    assert result.value.json()["config"]["period_source"]=="record"
    ready()
    page.click("#ph-zoom")
    phase=np.exp(2j*np.pi*(np.arange(256)+.5)/256.)
    z=(counts[0]@phase)/counts[0].sum(axis=-1)
    gates("phasor",(z.real.ravel(),z.imag.ravel()))
    page.fill("#ph-period","32")
    assert page.is_disabled("#ph-csv") and page.is_disabled("#ph-mask")
    page.click("#ph-run")
    ready()
    page.click("#ph-setup")
    page.click("#ph-hold")
    page.click("#ph-recall")
    page.fill("#ph-ref-tau","0")
    page.check("#ph-confirm")
    page.click("#ph-run")
    ready()
    row=table("csv","reference")[0]
    assert row["irf_corrected"]=="1"
    ref=complex(float(row["reference_g"]),float(row["reference_s"]))
    np.testing.assert_allclose(complex(float(row["g"]),float(row["s"])),z[0,0]/ref,atol=1.e-12)
    page.click("#ph-discard")
    page.click("#d-close")
    page.click("#open")
    page.click("#demo1")
    wait_run(page,"/5,120")
    with page.expect_response("**/api/point"):
        page.click('#components [data-value="2"]')
    with page.expect_response("**/api/run"):
        page.click("#fit-map")
    wait_run(page,"/5,120")
    page.click("#correlation")
    ready()
    page.select_option("#ph-x","tau_1")
    page.select_option("#ph-y","tau_2")
    ready()
    page.click("#ph-suggest")
    rows=table("csv","lifetimes")
    assert rows[0]["x_units"]==rows[0]["y_units"]=="ns"
    assert rows[0]["x_key"]=="tau_1" and rows[0]["y_key"]=="tau_2"
    for axis,key in (("x_value","tau_1"),("y_value","tau_2")):
        np.testing.assert_allclose(values(rows,axis),all_layers[key],rtol=0,atol=0)
    page.set_viewport_size({"width":1280,"height":720})
    shot("paired_lifetimes")
    page.click("#d-close")

    # No simulation packages or private inputs. Check a non-square TIFF with
    # both nonpositive lifetimes and a different missing location on each axis.
    a=np.linspace(-1,8,99,dtype=np.float32).reshape(9,11)
    a[1,1]=0
    a[2,2]=np.nan
    b=np.full(a.shape,2.,np.float32)
    b[4,5]=np.nan
    for name,data in (("lifetime",a),("constant",b)):
        Image.fromarray(data).save(tmp/(name+".tif"))
    page.click("#open")
    with page.expect_file_chooser() as chooser:
        page.click("#choose")
    chooser.value.set_files(tmp/"lifetime.tif")
    page.select_option("#tiff-kind","lifetime")
    page.click("#tiff-open")
    page.wait_for_selector("#tiff-controls",state="visible")
    page.click("#flim-phasor")
    ready()
    rows=table("csv","equivalent")
    np.testing.assert_array_equal(values(rows,"source_lifetime_ns"),a.ravel())
    ok=np.isfinite(a.ravel())&(a.ravel()>0)
    assert rows[0]["method"]=="monoexponential_equivalent"
    np.testing.assert_array_equal(values(rows,"valid"),ok)
    expected=1/(1-2j*np.pi*a.ravel()[ok].astype(float)/float(rows[0]["period_ns"]))
    np.testing.assert_allclose((values(rows,"g")+1j*values(rows,"s"))[ok],expected,atol=1.e-13)
    page.click("#ph-suggest")
    with Image.open(download("mask","equivalent_mask")) as im:
        assert np.array_equal(np.asarray(im).ravel()==255,~ok)
    page.click("#d-close")
    page.click("#compare")
    with page.expect_file_chooser() as chooser:
        page.click("#ref-choose")
    chooser.value.set_files(tmp/"constant.tif")
    page.wait_for_selector("#dialog",state="hidden")
    page.click("#correlation")
    ready()
    page.select_option("#ph-y","reference__tiff_lifetime")
    ready()
    for field,value in (("g",0),("s",2),("r",1),("ry",.5)):
        page.fill("#ph-"+field,str(value))
        page.locator("#ph-"+field).press("Tab")
    rows=table("csv","paired_missing")
    np.testing.assert_array_equal(values(rows,"x_value"),a.ravel())
    np.testing.assert_array_equal(values(rows,"y_value"),b.ravel())
    valid=np.isfinite(a)&np.isfinite(b)
    np.testing.assert_array_equal(values(rows,"valid"),valid.ravel())
    inside=valid&(abs(a)<=1)
    np.testing.assert_array_equal(values(rows,"gate_A"),inside.ravel())
    with Image.open(download("mask","paired_missing_mask")) as im:
        np.testing.assert_array_equal(np.asarray(im),np.where(valid,inside,255))
    shot("paired_missing")
    print("TIFF equivalent",ok.sum(),"paired finite",valid.sum(),"ellipse",inside.sum(),flush=True)
    page.click("#d-close")
    page.click("#settings")
    page.click("#quit")
    page.click("#exit")


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--browser")
    parser.add_argument("--executable",type=Path)
    parser.add_argument("--screenshots",type=Path)
    run(parser.parse_args(),exercise,"paired layers and FLIM gates / calibrated phasor / masks and exports")
