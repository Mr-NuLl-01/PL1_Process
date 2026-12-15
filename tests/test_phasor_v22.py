"""Synthetic regressions for the period provenance and the raw/standard paths."""
from __future__ import annotations

import base64
from http.client import HTTPConnection
import json
from threading import Thread

import numpy as np
from PIL import Image
import pytest

from pl1 import workspace
from pl1.examples import _archive
from pl1.phasor import lifetime_phasor_payload, phasor_payload
from pl1.server import Bridge
from pl1.workspace import Outdated, Workspace


def plane(out, name):
    return np.frombuffer(base64.b64decode(out[name]), dtype="<f8").reshape(out["shape"])


def phasors(out, suffix=""):
    return plane(out, "g"+suffix) + 1j*plane(out, "s"+suffix)


def standard(z=1+0j, tau=0.):
    return dict(g=z.real, s=z.imag, tau_ns=tau, confirmed=True)


def test_centres_rotation_does_not_change_pooled_record_reference():
    c = np.zeros((1, 4, 64))
    c[0, :3, 3] = (30, 0, 2)
    c[0, 1, 11] = 10
    c += 1
    c.setflags(write=False)
    opts = dict(background=1, min_counts=5, harmonic=2)
    a = phasor_payload(c, .25, period_ns=16, **opts)
    b = phasor_payload(c, .25, repetition_mhz=62.5, origin_ns=.875, **opts)
    z = phasors(a)
    np.testing.assert_allclose(phasors(b), z * np.exp(-2j*np.pi*2*.875/16), atol=2e-15)
    assert b["config"]["period_source"] == "manual_repetition_mhz"
    assert b["config"]["frequency_mhz"] == 125
    assert b["config"]["origin_source"] == "manual"
    assert b["config"]["irf_corrected"] is False
    assert np.isnan(z[0,2:]).all()
    # g and s represent the count-weighted sum, not the centre of the cloud.
    expected = .75*z[0,0] + .25*z[0,1]
    for out in a,b:
        mix = out["config"]["pooled_uncorrected_t0_zero"]
        assert mix["net_counts"] == 40
        assert abs(complex(mix["g"],mix["s"]) - expected) < 2e-15
    empty = phasor_payload(c, .25, min_counts=1e6)
    assert not empty["valid"] and empty["config"]["pooled_uncorrected_t0_zero"] is None
    json.dumps(empty, allow_nan=False)


@pytest.mark.parametrize("h", [1, 2, 4])
@pytest.mark.parametrize("tau", [0., .7, 2.])
def test_reference_ratio_from_measured_standard_and_shifted_mixture(h, tau):
    # Exact circular convolution: the discrete decay and the IRF share the
    # same delay. The reference target is the continuous approximation.
    n, period = 2048, 24.
    t = np.arange(n) * (period/n)
    irf = np.zeros(n)
    irf[[68,69,71]] = [.18,.55,.27]

    def single(lifetime):
        if lifetime == 0:
            return np.eye(1,n)[0]
        decay = np.exp(-t/lifetime)
        return decay/decay.sum()

    def blurred(f):
        return sum(weight*np.roll(f,k) for k,weight in enumerate(irf) if weight)

    ref = blurred(single(tau))
    sample = blurred(.3*single(1.)+.7*single(4.))
    c = np.stack([ref,sample], axis=0)[None] * 2e6
    c.setflags(write=False)
    opts = dict(harmonic=h, period_ns=period)
    uncorrected = phasor_payload(c, period/n, **opts)
    z = phasors(uncorrected)[0]
    out = phasor_payload(c, period/n, **opts, reference=standard(z[0], tau))
    assert out["config"]["method"] == "reference_ratio" and out["config"]["irf_corrected"]
    np.testing.assert_array_equal(phasors(out, "_uncorrected")[0], z)
    corrected = phasors(out)[0]
    ideal = 1/(1-2j*np.pi*h*tau/period)
    assert abs(corrected[0] - ideal) < 1e-14
    assert abs(corrected[1] - z[1]/z[0]*ideal) < 1e-14
    # Not an unconditional collapse onto the arc, even after calibration.
    assert abs(corrected[1]-.5) < .49
    eq = lifetime_phasor_payload([[.3*1+.7*4]], harmonic=h, period_ns=period)
    assert abs(phasors(eq)[0,0]-corrected[1]) > .05
    np.testing.assert_array_equal(plane(out,"count"),plane(uncorrected,"count"))
    json.dumps(out, allow_nan=False)


@pytest.mark.parametrize("change", [
    {"reference":{}}, {"reference":standard(0j)}, {"reference":standard(.02+0j)},
    {"reference":standard(.0002j)}, {"reference":standard(.8+.8j)},
    {"reference":standard(1, 8)}, {"reference":standard(.6+0j, -1)},
    {"reference":standard() | {"confirmed":False}}, {"reference":standard() | {"confirmed":1}},
    {"reference":standard() | {"g":True}}, {"reference":standard() | {"path":"forbidden"}},
    {"reference":standard() | {"tau_ns":float("nan")}}, {"origin_ns":1}, {"stop":51},
    {"period_ns":None}, {"period_ns":8.001}, {"period_ns":7},
    {"repetition_mhz":125}, {"harmonic":6}, {"active_bins":[2,63]},
    {"occupied_span":[2,63]}, {"active_bins":[2,65]},
])
def test_reference_guards_and_no_false_claim(change):
    settings = dict(period_ns=8, reference=standard()) | change
    with pytest.raises(ValueError):
        phasor_payload(np.ones((1,1,64)), .125, **settings)


def test_partial_record_observed_support_is_not_a_mask():
    c = np.ones((1,2,64))
    c[..., :8] = c[...,56:] = 0
    opt = dict(period_ns=8, background=.1)
    a = phasor_payload(c,.125,**opt)
    b = phasor_payload(c,.125,occupied_span=[8,56],**opt)
    np.testing.assert_array_equal(phasors(a),phasors(b))
    assert b["config"]["start"]==0 and b["config"]["stop"]==64
    assert b["config"]["coverage_status"]=="integer"
    assert b["config"]["calibration_block"] and not a["config"]["calibration_block"]
    assert b["config"]["background_warning"] and not a["config"]["background_warning"]
    assert not phasor_payload(c,.125,period_ns=8,occupied_span=[8,56])["config"]["background_warning"]
    assert not phasor_payload(c,.125,occupied_span=[8,56],start=8,stop=56,**opt)["config"]["background_warning"]
    with pytest.raises(ValueError,match="填充"):
        phasor_payload(c,.125,active_bins=[8,56],**opt)
    for period, status in [(8.001,"near_integer"),(12,"partial"),(5,"non_integer"),(4,"integer")]:
        cfg = phasor_payload(c,.125,period_ns=period)["config"]
        assert cfg["coverage_status"]==status
        assert cfg["coverage_cycles"]==pytest.approx(8/period)


@pytest.fixture
def desktop(tmp_path,monkeypatch):
    target = tmp_path / "isolated-user" / "phasor-periods.json"
    monkeypatch.setattr(workspace,"_period_path",lambda:target)
    raw = tmp_path / "test.iss-tdflim"
    cube = np.ones((1,3,4,128),dtype="<u2")
    cube[...,17] = 50
    raw.write_bytes(_archive(cube,16.))
    ws = Workspace(tmp_path, raw)
    try:
        yield ws,target,raw
    finally:
        ws.close()


def request(w, **kw):
    desc = w.description()
    return {"epoch":desc["epoch"], "rev":desc["rev"], **kw}


def test_defaults_never_infer_timing_and_do_not_follow_unsaved_edits(desktop,tmp_path):
    w,target,raw = desktop
    d = w.description()
    assert d["meta"]["tac_ns"]==16.
    assert d["phasor_defaults"]==dict(active=1,periods=[None]*4,fallback_ns=100.,warning="")
    assert not target.parent.exists()
    t0 = (d["raw_peak"]+.5)*d["dt"]
    args = request(w,params={"period_ns":100,"origin_ns":t0},period_slot=1,align_peak=True)
    cfg = w.phasor(args)["config"]
    assert cfg["period_source"]=="provisional" and cfg["frequency_mhz"]==10
    assert cfg["origin_source"]=="peak_center" and not cfg["irf_corrected"]
    with pytest.raises(ValueError,match="峰道中心"):
        w.phasor(args | {"params":{"period_ns":100,"origin_ns":0}})
    with pytest.raises(ValueError,match="核实"):
        w.phasor(args | {"params":{"period_ns":100,"reference":standard()}})
    with pytest.raises(ValueError):
        w.phasor(args | {"params":{"period_ns":100,"active_bins":[0,64]}})
    assert not target.parent.exists()
    w.phasor_defaults(request(w,action="save",slot=1,period_ns=16))
    w.phasor_defaults(request(w,action="save",slot=3,period_ns=12.5))
    assert w.description()["rev"]==d["rev"]
    with pytest.raises(Outdated):
        w.phasor(args)
    assert json.loads(target.read_bytes())=={"active":3,"periods":[16,None,12.5,None]}

    # A new workspace (and another data type) sees only opted-in numbers.
    lifetime = tmp_path / "static.tif"
    Image.fromarray(np.ones((3,4),"f4")).save(lifetime)
    other = Workspace(tmp_path,lifetime,kind="lifetime")
    try:
        prefs = other.description()["phasor_defaults"]
        assert prefs["active"]==3 and prefs["periods"]==[16,None,12.5,None]
        cfg = other.phasor(request(other,params={"period_ns":12.5},period_slot=3))["config"]
        assert cfg["period_source"]=="device_default" and not cfg["measured"]
        cfg = other.phasor(request(other,params={"repetition_mhz":25}))["config"]
        assert cfg["period_source"]=="manual_repetition_mhz"
        assert other.description()["phasor_defaults"]==prefs
        reset = request(other,action="clear",slot=3)
        other.open(raw)
        with pytest.raises(Outdated):
            other.phasor_defaults(reset)
        result = other.phasor_defaults(request(other,action="clear",slot=3))
        assert result["active"]==1 and result["periods"]==[16,None,None,None]
    finally:
        other.close()


@pytest.mark.parametrize("bad", [
    {"slot":0}, {"slot":True}, {"slot":5}, {"slot":1.2}, {"period_ns":True},
    {"period_ns":0}, {"period_ns":float("nan")}, {"period_ns":"25"},
    {"period_ns":float("inf")}, {"period_ns":10**800}, {"action":"clear"},
    {"period_ns":-1}, {"action":"other"}, {"label":"unwanted"}, {"filename":"private"},
])
def test_settings_allow_numeric_slots_only(desktop,bad):
    w,target,_ = desktop
    with pytest.raises(ValueError):
        w.phasor_defaults(request(w,action="save",slot=1,period_ns=25) | bad)
    assert not target.parent.exists()


def test_malformed_or_failed_save_preserves_prior_settings(desktop,monkeypatch):
    w,target,_ = desktop
    target.parent.mkdir()
    target.write_text("not-json")
    assert w.description()["phasor_defaults"]["warning"]
    cmd = request(w,action="save",slot=1,period_ns=25)
    with pytest.raises(ValueError):
        w.phasor_defaults(cmd)
    assert target.read_text()=="not-json"
    target.write_text('{"active":1,"periods":[16,null,null,null]}')

    def fail(*args):
        raise OSError("simulated failure")
    monkeypatch.setattr(workspace.os,"replace",fail)
    with pytest.raises(OSError):
        w.phasor_defaults(cmd)
    assert json.loads(target.read_text())["periods"][0]==16
    assert list(target.parent.iterdir())==[target]


def test_settings_api_requires_explicit_session_post(desktop):
    w,target,_ = desktop
    with Bridge(w) as server:
        thread=Thread(target=server.serve_forever,kwargs={"poll_interval":.05},daemon=True)
        thread.start()
        try:
            for method,action,status in [("GET",None,404),("POST",None,400),("POST","save",200)]:
                body = request(w,action=action,slot=4,period_ns=32.)
                conn=HTTPConnection("127.0.0.1",server.server_port,timeout=10)
                try:
                    conn.request(method,"/api/phasor-defaults",None if method=="GET" else json.dumps(body),
                                 {"X-PL-Session":server.secret})
                    reply=conn.getresponse()
                    payload=json.loads(reply.read())
                    assert reply.status==status
                    if status==200:
                        assert payload["active"]==4 and payload["periods"][-1]==32.
                    else:
                        assert not target.parent.exists()
                finally:
                    conn.close()
        finally:
            server.shutdown()
            thread.join(timeout=3)
