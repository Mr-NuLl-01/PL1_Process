"""Command line and localhost integration, no real data or network service required."""
from __future__ import annotations

import hashlib
from http.client import HTTPConnection
import io
import json
from pathlib import Path
import subprocess
import sys
from threading import Event, Thread
from urllib.parse import quote
import zipfile

import numpy as np
import pytest

from pl1.examples import make_examples
from pl1.fit import FitCancelled
from pl1.reader import load_dataset
from pl1.server import Bridge
from pl1.workspace import Workspace, Outdated


def cli(*args, code=0):
    result = subprocess.run([sys.executable, "-m", "pl1", *map(str, args)],
                            cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, encoding="utf-8", timeout=90)
    assert result.returncode == code, (result.stderr[-800:], result.stdout[-400:])
    return json.loads(result.stdout) if result.stdout.strip() else None


def verify(path):
    lines = (path / "SHA256SUMS.txt").read_text().splitlines()
    assert len(lines) == len(list(path.iterdir())) - 1
    for entry in lines:
        digest, name = entry.split("  ")
        assert hashlib.sha256((path / name).read_bytes()).hexdigest() == digest


def test_command_line_from_clean_folder(tmp_path):
    samples = tmp_path / "两组 样例"
    helix, dual = map(Path, cli("examples", "-o", samples))
    assert cli("doctor")["ui_ready"]
    assert cli("inspect", dual, "--channel", 2)["channel"] == 1
    assert cli("inspect", helix.with_suffix(".set"))["meta"]["synthetic"]
    cli("inspect", helix, "--channel", 0, code=2)
    cli("run", helix, "-o", tmp_path / "bad", "--res", 89, code=2)
    dest = tmp_path / "results"
    # The synthetic truth bound below is the original Poisson/local-after
    # regression. Pin that recipe now that the desktop and CLI default to WLS.
    report = cli("run", helix, "--loss", "poisson", "--gate", "local-after",
                 "--res", 128, "--experimental", "--backend", "cpu",
                 "--point", "27", "19", "-o", dest)
    assert report["valid_pixels"] > .98 * 6912 and report["total_pixels"] == 6912
    assert report["backend"] == "cpu"
    verify(dest)
    meta = json.loads((dest / "analysis.json").read_text(encoding="utf-8"))
    assert meta["fit"]["parameters"]["rebin"] == 2
    assert meta["trace"]["bounds"] == [27, 19, 27, 19]
    assert "phasor_g" in meta["arrays"] and "channel_label" in meta
    assert str(tmp_path) not in json.dumps(meta, ensure_ascii=False)
    with np.load(helix.with_suffix(".truth.npz")) as truth:
        a = np.loadtxt(dest / "tau_amp.csv", delimiter=",")
        target = truth["tau_alpha_ns"][0]
        assert np.nanmedian(abs(a - target) / target) < .07
    # Re-running cannot overwrite an existing analysis.
    cli("run", helix, "-o", dest, code=2)
    verify(dest)
    # Even with all fits rejected, intensity, status and NaN fields are preserved.
    empty = tmp_path / "empty"
    out = cli("run", helix, "--min-counts", 1e14, "-o", empty, "--reference",
              dest / "intensity.tif", "--reference-key", "intensity", code=3)
    assert out["valid_pixels"] == 0 and out["reference"]["exact"] == 6912
    assert np.isnan(np.loadtxt(empty / "tau_amp.csv", delimiter=",")).all()
    verify(empty)


def test_atomic_job_and_stale_results(tmp_path, monkeypatch):
    w = Workspace(tmp_path)
    try:
        state = w.description()
        settings = {**state["defaults"], "backend": "cpu"}
        req = dict(epoch=state["epoch"], rev=state["rev"], settings=settings)
        first = w.launch(req)
        w._thread.join(timeout=20)
        result = w.progress(first | req)
        assert result["stage"] == "done"
        previous = w.run
        with pytest.raises(Outdated):
            w.image({**req, "key": "tau_int"})
        req["rev"] = result["rev"]
        with pytest.raises(Outdated):
            w.export({**req, "key": "tau_int", "format": "csv",
                      "settings": {**settings, "min_counts": 76}}, tmp_path)
        barrier = Event()

        def paused(cfg, advance, cancel):
            barrier.wait(timeout=5)
            if cancel():
                raise FitCancelled("aborted")
            raise RuntimeError("no complete result")

        monkeypatch.setattr(w.work, "run", paused)
        next_job = w.launch(req)
        assert w.description()["running"]["settings"]["backend"] == "cpu"
        with pytest.raises(Outdated):
            w.select(req)
        w.progress(req | next_job, cancel=True)
        barrier.set()
        w._thread.join(timeout=5)
        assert w.progress(req | next_job)["stage"] == "cancelled"
        assert w.run is previous and w.description()["rev"] == req["rev"]
        broken = w.launch(req)
        w._thread.join(timeout=5)
        assert w.progress(req | broken)["stage"] == "failed"
        assert w.run is previous
        w.select(req)
        with pytest.raises(Outdated):
            w.image(req | {"key": "intensity"})
    finally:
        w.close()


def test_browser_bridge_file_and_export(tmp_path):
    src = make_examples(tmp_path / "images")[1]
    raw, setup = src.read_bytes(), src.with_suffix(".set").read_bytes()
    folder = tmp_path / "session"
    folder.mkdir()
    w = Workspace(folder)
    server = Bridge(w)
    thread = Thread(target=server.serve_forever, kwargs={"poll_interval": .05}, daemon=True)
    thread.start()

    def call(path, obj=None, binary=None, extra=None, expected=200, public=False):
        conn = HTTPConnection("127.0.0.1", server.server_port, timeout=30)
        body = json.dumps(obj or {}).encode() if binary is None else binary
        headers = {"X-PL-Session": server.secret, "Origin": "http://" + server.host}
        headers.update(extra or {})
        try:
            conn.request("GET" if public else "POST", path, None if public else body, headers)
            response = conn.getresponse()
            value = response.read()
            assert response.status == expected, (response.status, value[:200])
            assert "no-store" in response.headers["Cache-Control"]
            return json.loads(value) if "application/json" in response.headers["Content-Type"] else value
        finally:
            conn.close()

    try:
        assert b"PL1 Process" in call("/", public=True)
        for asset in ("style.css", "app.js", "plots.js", "mark.svg"):
            assert len(call("/" + asset, public=True)) > 128
        call("/api/startup", extra={"X-PL-Session": ""}, expected=403)
        start = call("/api/startup")["workspace"]
        assert start["meta"]["synthetic"]
        call("/api/upload", binary=b"not an archive",
             extra={"X-PL-Name": "not-a-scan.tdflim"}, expected=400)
        assert call("/api/info")["epoch"] == start["epoch"]
        name = "测试 (双通道).iss-tdflim"
        loaded = call("/api/upload", binary=raw + setup, extra={
            "X-PL-Name": quote(name), "X-PL-Set-Length": str(len(setup)),
        })
        assert loaded["name"] == name and len(loaded["channels"]) == 2
        assert loaded["meta"]["set_parameters"]
        state = call("/api/select", {"epoch": loaded["epoch"], "channel": 1})
        params = {"epoch": state["epoch"], "rev": state["rev"], "key": "intensity"}
        p = {"x": 32, "y": 26}
        settings = {**state["defaults"], "components": 2, "backend": "cpu"}
        analysis = call("/api/point", params | {"point": p, "settings": settings})
        assert len(analysis["raw"]) == 256
        assert analysis["total"] == load_dataset(src).intensity(1)[26, 32]
        exported = call("/api/export", params | {"format": "tif"})
        match = call("/api/reference", binary=exported, extra={"X-PL-Spec": quote(json.dumps(params))})
        assert match["comparison"]["exact"] == 5120
        call("/api/image", params, expected=409)
        params["rev"] = match["rev"]
        package = call("/api/export", params | {"point": p, "settings": settings, "format": "bundle"})
        with zipfile.ZipFile(io.BytesIO(package)) as output:
            assert output.testzip() is None
            assert all("/" not in k for k in output.namelist())
            assert all(not k.endswith((".set", ".iss-tdflim")) for k in output.namelist())
            assert json.loads(output.read("analysis.json"))["reference_comparison"]["mae"] == 0
        assert call("/api/quit")["closed"]
        thread.join(timeout=5)
        assert not thread.is_alive()
    finally:
        server.shutdown()
        server.server_close()
        w.close()
    assert not list(folder.glob("open-*"))
