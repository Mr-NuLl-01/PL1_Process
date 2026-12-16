"""Analytical or seeded synthetic fixtures only. Run with unittest or pytest."""

from __future__ import annotations

import unittest
from unittest.mock import patch

import numpy as np

from pl1 import fit
from pl1.fit import FitCancelled, FitConfig, fit_map, fit_trace


class FitTests(unittest.TestCase):
    def test_gated_poisson_mono_matches_independent_geometric_mle(self):
        # Fixed, zero B: the profile likelihood score reduces to matching
        # the mean arrival index of a truncated geometric distribution.
        rng = np.random.default_rng(821)
        j = np.arange(61)
        y = rng.poisson(640 * np.exp(-j * .25 / 7.2))
        observed = y @ j / y.sum()
        lo, hi = .01, 100.
        for _ in range(70):
            mid = .5 * (lo + hi)
            w = np.exp(-j * .25 / mid)
            if w @ j / w.sum() < observed:
                lo = mid
            else:
                hi = mid
        result = fit_trace(np.r_[99999, y, 123456], FitConfig(.25, 1, 62, background=0.))
        self.assertTrue(result.values["valid"])
        self.assertEqual(result.values["counts"], y.sum())
        self.assertAlmostEqual(result.values["tau_1"], mid, places=5)
        self.assertAlmostEqual(result.fitted.sum(), y.sum(), places=3)
        np.testing.assert_allclose(result.time_ns, .25 * (j + 1))
        np.testing.assert_allclose(result.observed, y)

    def test_three_components_uneven_last_group_and_amplitude_anchor(self):
        amps = np.array([220., 60., 10.])
        true_tau = np.array([.8, 3.1, 12.])
        index = np.arange(800)
        y = .7 + amps @ np.exp(-index[None, :] * .1 / true_tau[:, None])
        cfg = FitConfig(.1, start=3, stop=797, components=3, rebin=7)
        # Amplitudes refer to the first native bin of the gated tail.
        a = amps * np.exp(-.3 / true_tau)
        point = fit_trace(y, cfg)
        self.assertTrue(point.values["valid"])
        self.assertAlmostEqual(point.values["background"], .7, places=5)
        for k, (ai, ti) in enumerate(zip(a, true_tau), 1):
            self.assertAlmostEqual(point.values[f"tau_{k}"], ti, places=4)
            self.assertAlmostEqual(point.values[f"amp_{k}"] / ai, 1., places=5)
            self.assertGreater(point.values[f"tau_se_{k}"], 0)
        self.assertAlmostEqual(point.values["tau_amp"], a @ true_tau / a.sum(), places=5)
        self.assertAlmostEqual(point.values["tau_int"], a @ true_tau**2 / (a @ true_tau), places=5)
        self.assertAlmostEqual(point.observed.sum(), y[3:797].sum(), places=8)
        self.assertAlmostEqual(point.time_ns[-1], np.mean(index[794:797]) * .1)
        np.testing.assert_allclose(point.fitted, point.observed, rtol=1.e-5)
        np.testing.assert_allclose(point.residual, point.observed - point.fitted)
        self.assertLess(point.values["quality"], 1.e-8)
        self.assertAlmostEqual(point.values["bic"], 7 * np.log(len(point.observed)), places=5)

    def test_analytic_rebin_jacobian(self):
        cfg = FitConfig(.03, components=2, rebin=11)
        g = fit._grid(cfg, 229)
        theta = np.log([[14., 2.5, .15, 17., .04]])
        args = (g.left, g.widths, cfg)
        _, jac = fit._model(np, theta, *args, derivative=True)
        for i in range(g.p):
            step = np.zeros_like(theta)
            step[0, i] = 1.e-5
            approx = (fit._model(np, theta + step, *args) -
                      fit._model(np, theta - step, *args)) / 2.e-5
            np.testing.assert_allclose(approx, jac[:, i], rtol=1.e-5, atol=1.e-8)

    def test_two_components_noncontiguous_map_monte_carlo_and_point_match(self):
        t = np.arange(512) * .1
        expected = 200 * np.exp(-t / 1.) + 100 * np.exp(-t / 5.) + .5
        y = np.random.default_rng(9173).poisson(expected, size=(18, 12, len(t)))
        y = y[:, ::2, :]
        self.assertFalse(y.flags.c_contiguous)
        before = y.copy()
        cfg = FitConfig(.1, components=2, rebin=3)
        res = fit_map(y, cfg)
        self.assertEqual(res.backend, "cpu")
        self.assertEqual(res.maps["tau_1"].shape, (18, 6))
        self.assertGreater(res.maps["valid"].mean(), .98)
        self.assertLess(abs(np.nanmedian(res.maps["tau_1"]) - 1), .03)
        self.assertLess(abs(np.nanmedian(res.maps["tau_2"]) - 5), .10)
        self.assertTrue(np.nanmin(res.maps["tau_int"] - res.maps["tau_amp"]) > 0)
        point = fit_trace(y[4, 3], cfg)
        for key, value in point.values.items():
            np.testing.assert_allclose(value, res.maps[key][4, 3], rtol=1.e-5, atol=1.e-6)
        np.testing.assert_array_equal(y, before)

    def test_strided_trace_and_mono_averages(self):
        y = 32 * np.exp(-np.arange(200) * .1 / 3.) + .1
        point = fit_trace(y[::2], FitConfig(.2))
        self.assertTrue(point.values["valid"])
        self.assertAlmostEqual(point.values["tau_1"], 3., places=5)
        self.assertEqual(point.values["tau_amp"], point.values["tau_int"])
        self.assertEqual(point.values["tau_amp"], point.values["tau_1"])

    def test_sparse_deviance_includes_zero_counts(self):
        y = np.random.default_rng(397).poisson(.02 + 15 * np.exp(-np.arange(700) / 22))
        self.assertGreater((y == 0).sum(), 450)
        r = fit_trace(y, FitConfig(.06))
        self.assertTrue(r.values["valid"])
        nz = y > 0
        dev = 2 * ((r.fitted - y).sum() + (y[nz] * np.log(y[nz] / r.fitted[nz])).sum())
        self.assertAlmostEqual(r.values["quality"], dev / (len(y) - 3), places=9)
        self.assertAlmostEqual(r.values["bic"], dev + 3 * np.log(len(y)), places=7)

    def test_bad_bins_dark_flat_and_low_counts_are_not_zero_lifetimes(self):
        t = np.arange(120)
        y = np.stack([60 * np.exp(-t / 20), t * 0, t*0 + .01, t*0 + 3, t + .5, t, t])
        y[-2, 99] = -1
        y[-1, 45] = np.nan
        res = fit_map(y, FitConfig(.1, rebin=4))
        np.testing.assert_array_equal(res.maps["status"][[0, 1, 5, 6]], [0, 1, 2, 2])
        present = np.array([True, False, True, True, True, False, False])
        np.testing.assert_array_equal(res.maps["valid"], present)
        np.testing.assert_array_equal(np.isfinite(res.maps["tau_amp"]), present)
        np.testing.assert_allclose(res.maps["counts"][:5], y[:5].sum(-1))
        # Only a user-requested threshold suppresses low-count fits.
        threshold = fit_map(y, FitConfig(.1, rebin=4, min_counts=2)).maps
        self.assertEqual(threshold["status"][2], 1)
        self.assertAlmostEqual(threshold["counts"][2], 1.2)
        self.assertTrue(np.isnan(res.maps["counts"][-2:]).all())
        self.assertEqual(res.maps["counts"][1], 0)

    def test_parameters_pinned_unresolved_or_nonconvergent(self):
        y = 80 * np.exp(-np.arange(400) * .1 / 4.) + .12
        for kwargs, expected in ((dict(tau_max_ns=1.5), 4), (dict(max_iter=1), 6),
                                 (dict(components=2), 5)):
            with self.subTest(kwargs=kwargs):
                r = fit_trace(y, FitConfig(.1, **kwargs))
                self.assertEqual(r.values["status"], expected)
                self.assertTrue(r.values["valid"])
                self.assertTrue(np.isfinite(r.fitted).all())
                self.assertTrue(np.isfinite(r.values["tau_int"]))
                np.testing.assert_array_equal(r.observed, y)
                np.testing.assert_allclose(r.residual, y-r.fitted)

    def test_validation(self):
        for opts in ({"dt_ns": 0}, {"dt_ns": np.nan}, {"start": 7, "stop": 7},
                     {"stop": 201}, {"start": -1}, {"rebin": 0}, {"rebin": 80},
                     {"components": 4}, {"tau_min_ns": 2., "tau_max_ns": 1.},
                     {"background": -1}, {"backend": "gpu"}, {"max_iter": 0},
                     {"min_counts": -1}, {"rebin": 2.2}):
            with self.subTest(opts=opts), self.assertRaises(ValueError):
                fit_trace(np.ones(200), FitConfig(**({"dt_ns": .1} | opts)))
        for inp in (np.zeros((4, 4)), np.zeros(0), np.array(["bad"])):
            with self.assertRaises(ValueError):
                fit_trace(inp, FitConfig(.1))

    def test_progress_and_cancellation(self):
        y = np.zeros((20, 20, 200))
        calls = []
        progress = lambda done, total: calls.append((done, total))
        fit_map(y, FitConfig(.1), progress=progress)
        self.assertEqual(calls[-1], (400, 400))
        self.assertEqual(calls, sorted(calls))
        calls.clear()
        with self.assertRaises(FitCancelled):
            fit_map(y, FitConfig(.1), progress=progress, cancel=lambda: bool(calls))
        self.assertLess(calls[-1][0], 400)
        with self.assertRaises(FitCancelled):
            fit_map(y, FitConfig(.1), cancel=lambda: True)

    @patch("pl1.fit.cuda_status", return_value=(False, "synthetic GPU unavailable"))
    def test_cuda_auto_fallback_and_explicit_failure(self, _):
        y = 80 * np.exp(-np.arange(90) / 20) + 2.
        self.assertEqual(fit.available_backends(), ("cpu",))
        res = fit_trace(y, FitConfig(.1, backend="auto"))
        self.assertEqual(res.backend, "cpu")
        self.assertIn("CPU", res.note)
        self.assertTrue(res.values["valid"])
        with self.assertRaisesRegex(RuntimeError, "GPU unavailable"):
            fit_trace(y, FitConfig(.1, backend="cuda"))

    def test_cuda_parity_when_physical_device_present(self):
        try:
            import cupy as cp
            count = cp.cuda.runtime.getDeviceCount()
        except Exception as exc:
            self.skipTest(f"No installed CuPy/CUDA runtime: {type(exc).__name__}")
        if count < 1:
            self.skipTest("No CUDA device")
        self.assertTrue(fit.cuda_status()[0], fit.cuda_status()[1])
        t = np.arange(256) * .125
        for k in (1, 2, 3):
            y = .8 + sum(a*np.exp(-t/tau) for a, tau in
                         [(180., .5), (70., 2.3), (17., 9.)][:k])
            data = np.stack([y, y*2, y*1.1, y*3.7])
            cfg = dict(dt_ns=.125, components=k, rebin=3)
            cpu = fit_map(data, FitConfig(**cfg))
            gpu = fit_map(data, FitConfig(backend="cuda", **cfg))
            self.assertEqual(gpu.backend, "cuda")
            self.assertTrue(cpu.maps["valid"].all() and gpu.maps["valid"].all())
            for key in cpu.maps:
                np.testing.assert_allclose(gpu.maps[key], cpu.maps[key], rtol=1.e-3, atol=1.e-5)


if __name__ == "__main__":
    unittest.main()
