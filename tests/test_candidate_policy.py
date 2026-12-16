"""The legacy switch is a typed no-op: no refit or masking, no change to photons."""
from __future__ import annotations

import base64
import hashlib
import json
from xml.etree import ElementTree

import numpy as np
import pytest

from pl1 import fit, studio
from pl1.analysis import Analysis, make_settings
from pl1.cli import main
from pl1.examples import _archive
from pl1.reader import load_dataset
from pl1.workspace import Workspace


def source(tmp_path):
    t = np.arange(192)*.125
    data = np.rint([4 + 430*np.exp(-t/.4), 4 + 420*np.exp(-t/3.4), 0*t])
    path = tmp_path/"Sample.iss-tdflim"
    path.write_bytes(_archive(np.tile(data,(1,3,1,1)).astype("<u2"),24.))
    return path


def options(work):
    return dict(work.desktop_defaults(), start=0, stop=189, rebin=4, background=4.,
                tau_min_ns=1., backend="cpu")


def legacy_digest(run):
    h = hashlib.sha256()
    for key, value in sorted(run.result.maps.items()):
        if key not in {"candidate_mask","candidate_included","last_iteration_mask"}:
            h.update(key.encode())
            h.update(np.ascontiguousarray(value).view("u1"))
    return h.hexdigest()


def test_noop_policy_and_workspace_sources(tmp_path, monkeypatch):
    path = source(tmp_path)
    ws = Workspace(tmp_path, path)
    cfg = options(ws.work)
    req = dict(settings=cfg, point=dict(x=0,y=0), key="tau_int", trace_source="map",
               epoch=ws.description()["epoch"],rev=ws.description()["rev"])
    job = ws.launch(req)
    ws._thread.join(15)
    done = ws.progress(dict(req,job=job["job"]))
    req["rev"] = done["rev"]
    base = ws.run
    assert done["fit"]["valid"]==6 and done["fit"]["candidate_count"]==0
    assert done["fit"]["unavailable_count"]==3 and not done["fit"]["include_candidates"]
    before = ws.point(req)
    assert before["candidate"]["available"] and before["values"]["valid"]
    assert ws.histogram(req)["n"]==6
    intensity = ws.work.intensity.copy()
    old = ws.studio(dict(req,action="save",layer="tau_int"))
    old.update(format="PL1.Workspace/2",version="2.8.0.dev0",map_digest=legacy_digest(base))
    del old["include_candidates"]
    assert studio.restore(ws.work,old)[2].include_candidates is False
    with monkeypatch.context() as patch:
        def forbidden(*a,**kw):
            raise AssertionError("changing the map view must not refit")
        patch.setattr(fit,"fit_map",forbidden)
        with pytest.raises(ValueError):
            ws.candidates(dict(req,include_candidates=1))
        state=ws.candidates(dict(req,include_candidates=True))
        assert state["rev"] == req["rev"]
        assert ws.image(req)["histogram"]["n"] == 6
        inside=ws.run
        assert inside.result.candidates is base.result.candidates
        assert ws.point(req)==before
        assert ws.histogram(req)["n"]==6
        assert ws.histogram(req)["candidate_policy"]==inside.policy()
        assert ws.histogram(dict(req,key="intensity"))["n"]==9
        assert ws.image(req)["histogram"]["n"]==6
        assert np.frombuffer(base64.b64decode(ws.image(req)["candidate_mask"]),dtype="u1").sum()==0
        for k in ("status","valid","converged","tau_se_1","counts","gate_start"):
            assert base.result.maps[k] is inside.result.maps[k]
        for k in ("tau_1","tau_amp","tau_int","amp_1","alpha_1","fraction_1","window_fraction_1","background",
                  "quality","wls_reduced"):
            values=inside.result.maps[k]
            assert not values.flags.writeable
            assert np.isfinite(values[:,0]).all() and np.isnan(values[:,2]).all()
            np.testing.assert_array_equal(base.result.maps[k], values)
        for kind in ("csv","tif","png","svg","hist","hist_svg"):
            f=ws.export(dict(req,format=kind),tmp_path)
            assert "with_candidates" not in f.name
            if kind.endswith("svg"):
                metadata=json.loads(ElementTree.parse(f).find("{*}metadata").text)
                assert metadata["candidate_policy"]==inside.policy()
        rec=ws.studio(dict(req,action="save",display={"traceView":{"showBackground":False}}))
        state=ws.candidates(dict(req,include_candidates=False))
        assert ws.run.result.maps is base.result.maps
        np.testing.assert_array_equal(ws.work.intensity,intensity)
    ws.close()
    new=Workspace(tmp_path,path)
    data=dict(action="restore",record=rec,epoch=new.description()["epoch"],rev=new.description()["rev"])
    with pytest.raises(ValueError):
        new.studio(dict(data,record=dict(rec,map_digest="0"*64)))
    restored=new.studio(data)
    assert not restored["workspace"]["fit"]["include_candidates"]
    assert restored["display"]["traceView"]["showBackground"] is False
    assert restored["trace_source"]=="map"
    assert new.work.map_point(req["point"],new.run)==before
    new.close()


def test_clipped_spatial_selection_carries_candidate_fields(tmp_path):
    work=Analysis(load_dataset(source(tmp_path)))
    cfg=make_settings(work.dataset,dict(options(work),radius=1,tau_min_ns=6.))
    run=work.run(cfg)
    assert run.policy()["candidate_count"] == 0
    assert run.policy()["valid"] == 9 and run.result.candidates["available"].all()
    for x,y in ((0,0),(1,1),(2,1)):
        p=dict(x=x,y=y)
        live=work.point(p,cfg)
        saved=work.map_point(p,run)
        assert live["bounds"]==saved["bounds"]
        assert live["values"]["status"]==saved["values"]["status"]==4
        assert saved["candidate"]["component_flags_1"]==1
        np.testing.assert_allclose(live["model"],saved["model"],rtol=1.e-7)


def test_legacy_cli_switch_preserves_all_estimates(tmp_path):
    p=source(tmp_path)
    args=["run",str(p),"--start","0","--stop","189","--rebin","4","--background","4",
          "--tau-min-ns","1","--point","0","0"]
    for name,extra in (("out",[]),("in",["--include-candidates"])):
        dest=tmp_path/name
        assert main([*args,*extra,"-o",str(dest)])==0
        metadata=json.loads((dest/"analysis.json").read_text(encoding="utf8"))
        assert not metadata["fit"]["candidate_policy"]["include_candidates"]
        assert metadata["trace"]["candidate"]["status"]==4
        assert np.isfinite(np.loadtxt(dest/"tau_int.csv",delimiter=",")).sum()==6
    for key in ("valid","status","intensity","counts","converged","tau_se_1","tau_int","tau_1","amp_1"):
        assert (tmp_path/"in"/f"{key}.csv").read_bytes()==(tmp_path/"out"/f"{key}.csv").read_bytes()

