"""An explicitly model-based coordinate transform must not invent measurement data."""
import base64
import json

import numpy as np
from PIL import Image
import pytest

from pl1.exports import export_array
from pl1.phasor import lifetime_phasor_payload
from pl1.workspace import Workspace, Outdated


def layer(result, key):
    return np.frombuffer(base64.b64decode(result[key]), dtype="<f8").reshape(result["shape"])


def test_ideal_arc_and_distinction_from_mixtures():
    lifetime = np.array([[1, 4, 2.5], [0, -1, np.nan]])
    lifetime.setflags(write=False)
    result = lifetime_phasor_payload(lifetime, period_ns=12.5)
    cfg = result["config"]
    assert cfg["measured"] is False and cfg["method"] == "monoexponential_equivalent"
    assert cfg["repetition_mhz"] == 80 and cfg["period_source"] == "manual_period_ns"
    assert "count" not in result and "min_counts" not in cfg
    assert result["valid"] == 3
    np.testing.assert_array_equal(layer(result, "lifetime_ns"), lifetime)
    z = layer(result, "g") + 1j * layer(result, "s")
    assert np.isnan(z[1]).all()
    np.testing.assert_allclose(z[0], 1 / (1 - 2j * np.pi * lifetime[0] / 12.5), atol=1e-14)
    np.testing.assert_allclose(abs(z[0]-.5), .5)
    # Same intensity-weighted mean tau = 2.5, different physical phasor.
    mixture = (z[0, 0] + z[0, 1]) / 2
    assert abs(mixture-.5) < .41 and abs(mixture-z[0, 2]) > .1
    assert json.loads(json.dumps(result, allow_nan=False)) == result


def test_period_and_frequency_with_second_harmonic():
    lifetime = np.array([[1., 4], [np.inf, -np.inf]])
    a = lifetime_phasor_payload(lifetime, period_ns=25, harmonic=2)
    b = lifetime_phasor_payload(lifetime, repetition_mhz=40, harmonic=2)
    assert b["valid"] == 2 and b["config"]["frequency_mhz"] == 80
    assert b["config"]["period_source"] == "manual_repetition_mhz"
    for key in ["g", "s"]:
        assert a[key] == b[key] == lifetime_phasor_payload(lifetime, period_ns=12.5)[key]
    assert (layer(a, "g")[0] > 0).all()


@pytest.mark.parametrize("params", [
    {}, {"period_ns":0}, {"period_ns":True}, {"period_ns":np.nan},
    {"period_ns":-1}, {"period_ns":10, "repetition_mhz":100},
    {"repetition_mhz":np.inf}, {"repetition_mhz":0}, {"repetition_mhz":"80"},
    {"period_ns":10, "harmonic":1.5}, {"period_ns":10, "harmonic":257},
    {"period_ns":10, "harmonic":False}, {"period_ns":10, "harmonic":0},
])
def test_invalid_lifetime_projection_request(params):
    with pytest.raises(ValueError):
        lifetime_phasor_payload([[1]], **params)


def test_only_unscaled_lifetime_source_and_explicit_user_units(tmp_path):
    work = Workspace(tmp_path)
    scalar = tmp_path / "scalar.tif"
    plane = np.array([[0,1], [4,2.5]], dtype=np.float32)
    Image.fromarray(plane).save(scalar)

    def request(path, kind):
        desc = work.open(path, kind=kind)
        return dict(epoch=desc["epoch"], rev=desc["rev"], params={"period_ns":12.5})

    for kind in ("generic", "intensity"):
        state = request(scalar, kind)
        with pytest.raises(ValueError, match="不是已确认"):
            work.phasor(state)
    valid = request(scalar, "lifetime")
    assert work.description()["phasor_block"] == ""
    assert work.phasor(valid)["valid"] == 3
    assert work.description()["rev"] == valid["rev"]
    with pytest.raises(ValueError, match="实测时间道"):
        work.phasor(dict(valid, params={"period_ns":12.5, "start":0}))
    # A known normalized map should not be usable even when reopened as lifetime.
    normalized = export_array(tmp_path/"normalized.tif", plane/4., units="1", normalize=True)
    with pytest.raises(ValueError, match="归一化"):
        work.phasor(request(normalized, "lifetime"))
    with pytest.raises(Outdated):
        work.phasor(valid)
    wrong_unit = export_array(tmp_path/"mislabelled.tif", plane, units="ps")
    with pytest.raises(ValueError, match="不是 ns"):
        work.phasor(request(wrong_unit, "lifetime"))
    assert work.phasor(request(export_array(tmp_path/"ns.tif", plane, units="ns"),
                                "lifetime"))["valid"] == 3
    work.close()
