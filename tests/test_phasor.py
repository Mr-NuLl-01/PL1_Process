"""Numerical checks use analytical signals only (no vendor data)."""
import base64
import json
import numpy as np
import pytest

from pl1.phasor import phasor_payload


def decode(result):
    def layer(k):
        return np.frombuffer(base64.b64decode(result[k]), dtype="<f8").reshape(result["shape"])
    return layer("g") + 1j * layer("s"), layer("count")


def test_phasor_bin_centres_phase_and_axis_order():
    data = np.zeros((2, 3, 16), dtype=np.uint16)
    data.flat[::17] = np.arange(1, 7)
    data.setflags(write=False)
    output = phasor_payload(data, 0.25, origin_ns=0.125, harmonic=2)
    assert output["config"]["period_ns"] == 4
    assert output["config"]["period_source"] == "record"
    assert output["config"]["frequency_mhz"] == 500
    assert output["config"]["irf_corrected"] is False
    actual, counts = decode(output)
    index = np.arange(6).reshape(2, 3)
    np.testing.assert_array_equal(counts, index + 1)
    np.testing.assert_allclose(actual, np.exp(1j * index * np.pi / 4), atol=2e-15)


def test_phasor_exact_discrete_exponential_and_near_universal_arc():
    n = 4096
    tau = np.array([0.8, 1.5, 5.0, 20.0])
    period = 25.0
    dt = period / n
    q = np.exp(-dt / tau)
    signal = q[:, None] ** np.arange(n)
    output = phasor_payload(signal[None], dt, period_ns=period)
    assert output["config"]["period_source"] == "manual"
    actual = decode(output)[0][0]
    z = np.exp(2j * np.pi / n)
    discrete = np.exp(1j * np.pi / n) * (1 - q) / (1 - q * z)
    np.testing.assert_allclose(actual, discrete, atol=5e-13, rtol=0)
    # This comparison is approximate by design: finite bin centres are
    # distinct from the continuous single-exponential semicircle.
    ideal = 1 / (1 - 2j * np.pi * tau / period)
    np.testing.assert_allclose(actual, ideal, atol=1.1e-6, rtol=0)


def test_phasor_window_threshold_background_and_superposition():
    rng = np.random.default_rng(387)
    a = rng.integers(0, 12, (10, 15, 61), dtype=np.int32)
    a = a[::2, 1::3, ::2]  # Strided in every dimension
    a[0, 1] = 2
    a[0, 0] = 0
    a[1, 1] += 1
    a[1, 2] += 1
    a[0, 2] = a[1, 1] + a[1, 2] - 2
    out = phasor_payload(a, 0.2, start=2, stop=28, period_ns=4.3,
                         origin_ns=-0.57, harmonic=2, background=2, min_counts=20)
    json.dumps(out, allow_nan=False)
    q, raw = decode(out)
    np.testing.assert_array_equal(raw, a[:, :, 2:28].sum(axis=-1))
    t = (np.arange(2, 28) + .5) * .2 + .57
    num = ((a[:, :, 2:28] - 2) * np.exp(4j * np.pi * t / 4.3)).sum(axis=-1)
    den = raw - 26 * 2
    good = den >= 20
    assert out["valid"] == good.sum()
    assert np.isnan(q[~good]).all()
    np.testing.assert_allclose(q[good], num[good] / den[good], atol=2e-14)
    assert abs(q[0, 2] - np.average(q[1, 1:3], weights=den[1, 1:3])) < 2e-14


def test_phasor_uses_absolute_bin_centres_even_after_windowing():
    d = np.zeros((1, 2, 16))
    d[0, :, 5] = [2, 3]
    result = phasor_payload(d, 1, start=4, stop=8, min_counts=3)
    q, raw = decode(result)
    assert raw[0, 0] == 2 and np.isnan(q[0, 0])
    assert abs(q[0, 1] - np.exp(2j * np.pi * 5.5 / 16)) < 1e-14


@pytest.mark.parametrize("settings", [
    {"harmonic": 4}, {"harmonic": 0}, {"harmonic": 1.1}, {"period_ns": 0},
    {"origin_ns": float("nan")}, {"background": -1}, {"min_counts": True},
    {"start": -1}, {"stop": 9}, {"start": 2, "stop": 4}, {"origin_ns": "1"},
])
def test_phasor_rejects_alias_and_invalid_settings(settings):
    with pytest.raises(ValueError):
        phasor_payload(np.ones((1, 1, 8)), .1, **settings)


def test_phasor_requires_full_decay():
    for invalid in (np.ones((5, 5)), np.ones((2, 3, 4)) * np.nan, -np.ones((1, 1, 4))):
        with pytest.raises(ValueError):
            phasor_payload(invalid, .1)
