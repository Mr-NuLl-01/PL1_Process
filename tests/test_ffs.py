"""Synthetic-only checks of FFS definitions and acquisition guardrails."""
import io
import json
import unittest

import numpy as np
from PIL import Image

from pl1 import ffs


def layer(result, key):
    return next(p for p in result["plots"] if p["key"] == key)


def direct(a, b, lag):
    """Direct sum for G_ab(+lag). No wrap, no padded pair in denominator."""
    ca = a - a.mean()
    cb = b - b.mean()
    return np.mean(ca[:-lag]*cb[lag:]) / (a.mean()*b.mean())


def tiff(arr, tags=None):
    pages = [Image.fromarray(v) for v in arr]
    f = io.BytesIO()
    pages[0].save(f, format="TIFF", save_all=True, append_images=pages[1:],
                  tiffinfo=tags or {})
    return f.getvalue()


def csv_bytes(n=68, header="time_s,ch1,ch2", dt=2e-4):
    body = "".join(f"{i*dt:.12g},{i % 3},{i % 5}\r\n" for i in range(n))
    return (header+"\r\n"+body).encode("utf-8-sig")


class TraceTests(unittest.TestCase):
    def test_exact_overlap_and_causal_direction(self):
        rng = np.random.default_rng(22)
        a = rng.poisson(5, 173)
        # A peak at +4 in G12, not G21 (no periodic extension).
        b = np.r_[np.full(4, 5), a[:-4]]
        table = layer(ffs.count_trace(np.column_stack([a, b]), 1e-3), "g")["rows"]
        self.assertEqual(len(table), 173//4)
        for k, (lag, aa, bb, ab, ba, bins, pairs) in enumerate(table, 1):
            self.assertEqual(bins, k)
            self.assertEqual(pairs, len(a)-k)
            self.assertAlmostEqual(lag, k*1e-3)
            np.testing.assert_allclose(
                [aa, bb, ab, ba],
                [direct(a, a, k), direct(b, b, k), direct(a, b, k), direct(b, a, k)],
                atol=1e-13,
            )
        self.assertEqual(np.argmax(np.array(table)[:, 3])+1, 4)
        self.assertGreater(table[3][3], table[3][4])

    def test_nonoverlap_binning_sparse_pch_and_drop_tail(self):
        a = np.r_[np.tile([0, 0, 0, 3, 9, 1], 20), 999]
        out = ffs.count_trace(a, 0.02, bin_factor=3)
        self.assertAlmostEqual(out["dt_s"], .06)
        self.assertEqual(layer(out, "pch1")["rows"], [[0, .5, 20], [13, .5, 20]])
        self.assertAlmostEqual(layer(out, "g")["rows"][0][1], -1)
        self.assertTrue(any("尾部" in s for s in out["warnings"]))
        diag = layer(out, "trace")["rows"]
        self.assertEqual(len(diag), 40)
        self.assertAlmostEqual(diag[0][0], .03)
        self.assertEqual(sum(row[1]*row[2] for row in diag), a[:-1].sum())

    def test_long_trace_sparse_lags_and_constant_counts(self):
        out = ffs.count_trace(np.full(6001, 12), 1e-5)
        table = np.asarray(layer(out, "g")["rows"])
        self.assertLessEqual(len(table), 512)
        self.assertEqual(table[-1, -2], 6001//4)
        self.assertTrue(np.all(np.diff(table[:, 0]) > 0))
        self.assertTrue(np.all(table[:, 1] == 0))
        self.assertEqual(layer(out, "pch1")["rows"], [[12, 1, 6001]])
        self.assertEqual(sum(row[2] for row in layer(out, "trace")["rows"]), 6001)

    def test_line_scans_are_not_concatenated(self):
        a = np.column_stack([np.arange(49)%4, np.zeros(49), 10+np.arange(49)%5])
        result = ffs.line_scan(a, 0.01)
        carpet, summary = layer(result, "carpet"), layer(result, "scan")
        for k, (vals, row) in enumerate(zip(carpet["values"], summary["rows"]), 1):
            self.assertIsNone(vals[1])
            expect = [direct(a[:, i], a[:, i], k) for i in (0, 2)]
            np.testing.assert_allclose([vals[0], vals[2]], expect, atol=1e-13)
            np.testing.assert_allclose(row, [k*.01, np.mean(expect), k, len(a)-k], atol=1e-13)
            self.assertAlmostEqual(carpet["axis_y"][k-1], k*.01)

    def test_invalid_samples_window_and_time(self):
        for bad in (-1, .5, np.nan, np.inf, 2**32):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                ffs.count_trace(np.r_[np.ones(40), bad], .001)
        for bad in (np.ones(31), np.ones((32, 3)), np.zeros(33),
                    np.column_stack((np.ones(64), np.zeros(64)))):
            with self.assertRaises(ValueError):
                ffs.count_trace(bad, .001)
        for k in (0, 2, 4097, True, 1.5):
            with self.assertRaises(ValueError):
                ffs.count_trace(np.ones(37), .001, k)
        for dt in (0, -1, None, np.nan, np.inf, True, 1e-15):
            with self.assertRaises(ValueError):
                ffs.count_trace(np.ones(40), dt)


class StackTests(unittest.TestCase):
    def test_apparent_number_and_brightness(self):
        a = np.random.default_rng(83).poisson(7, (25, 5, 9))
        a[:, 0, 0] = 0
        a[:, 0, 1] = 6
        result = ffs.image_series(a, .015)
        b = layer(result, "brightness")["values"]
        n = layer(result, "number")["values"]
        self.assertIsNone(n[0][0])
        self.assertIsNone(n[0][1])
        self.assertIsNone(b[0][0])
        self.assertEqual(b[0][1], 0)
        for j in range(1, a.shape[1]):
            for i in range(a.shape[2]):
                v = a[:, j, i].astype(float)
                self.assertAlmostEqual(b[j][i], v.var(ddof=1)/v.mean())
                self.assertAlmostEqual(n[j][i], v.mean()**2/v.var(ddof=1))
        json.dumps(result, allow_nan=False)

    def test_raster_vs_nonwrapping_spatial_sums(self):
        t, h, w = 11, 13, 19
        a = np.random.default_rng(76).poisson(7, (t, h, w))
        # Add a static non-uniform pattern: the residual should not retain it.
        a[:, 3, 2] += 400
        result = ffs.image_series(a, .1, pixel_s=1e-5, line_s=.002)
        p = layer(result, "rics")
        self.assertEqual((p["width"], p["height"], p["frames"]), (w, h, t))
        self.assertEqual((p["pixel_s"], p["line_s"]), (1e-5, .002))
        d = a-a.mean(axis=0)
        for y, row in enumerate(p["values"]):
            for x, obs in enumerate(row):
                if not x and not y:
                    self.assertIsNone(obs)
                    continue
                expected = (d[:, :h-y, :w-x]*d[:, y:, x:]).mean()/a.mean()**2
                self.assertAlmostEqual(obs, expected, places=13)

    def test_raster_timing(self):
        a = np.ones((8, 6, 7))
        for frame, pixel, line in ((.05, .001, .006), (.03, .001, .007),
                                   (.05, None, .007), (.05, .001, None)):
            with self.assertRaises(ValueError):
                ffs.image_series(a, frame, pixel_s=pixel, line_s=line)
        # Frame exactly spans six complete rows.
        out = ffs.image_series(a, .042, pixel_s=.001, line_s=.007)
        self.assertEqual(out["mode"], "raster")
        json.dumps(out, allow_nan=False)


class FileTests(unittest.TestCase):
    def test_csv_bom_and_acquisition_type(self):
        out = ffs.analyze_bytes(csv_bytes(), {"mode": "trace", "confirmed": True, "bin_factor": 2})
        self.assertFalse(out["demo"])
        self.assertAlmostEqual(out["dt_s"], .0004)
        self.assertEqual(sum(v[2] for v in layer(out, "pch2")["rows"]), 34)
        lines = ffs.analyze_bytes(csv_bytes(header="time_s,x0,x1"), {"mode": "line","confirmed": True})
        self.assertEqual(len(layer(lines, "carpet")["values"][0]), 2)

    def test_refuse_ambiguous_input_and_timestamps(self):
        base = csv_bytes()
        for invalid in (b"", b"\xff", b"time_s,ch1\n", csv_bytes(31),
                        csv_bytes(header="time_ns,ch1,ch2"), csv_bytes(header="time_s,x0,x1"),
                        base.replace(b"0.0002,", b"0.00021,"), base.replace(b"0.0002,", b"nan,"),
                        base.replace(b"0.0002,", b"0,"), base.replace(b"0.0002,1,", b"0.0002,,"),
                        base.replace(b"0.0002,1,", b"0.0002,-1,")):
            with self.assertRaises(ValueError):
                ffs.analyze_bytes(invalid, {"mode": "trace", "confirmed": True})
        for spec in (None, {}, {"mode": "trace"}, {"mode": "trace", "demo": True},
                     {"mode": "trace", "confirmed": 1}, {"mode": "line", "confirmed": True}):
            with self.assertRaises(ValueError):
                ffs.analyze_bytes(base, spec)

    def test_raw_tiff_only(self):
        a = np.random.default_rng(10).poisson(5, (10, 7, 8)).astype(np.uint16)
        spec = {"mode": "stack", "frame_s": .05, "confirmed": True}
        out = ffs.analyze_bytes(tiff(a), spec)
        np.testing.assert_allclose(layer(out, "mean")["values"], a.mean(axis=0))
        for invalid in (tiff(a[:1]), tiff(a[:7]), tiff(a, {270: "ImageJ=1.54\nchannels=2\n"}),
                        tiff(a, {270: '<OME><Pixels SizeZ="10" SizeC="1" /></OME>'}),
                        tiff(a, {274: 3}), tiff(a.astype("f")+.125),
                        tiff(np.repeat(a[..., None], 3, axis=-1).astype("u1")), b"not a TIFF"):
            with self.assertRaises(ValueError):
                ffs.analyze_bytes(invalid, spec)
        with self.assertRaises(ValueError):
            ffs.analyze_bytes(tiff(a), {**spec, "mode": "raster"})

    def test_marked_synthetic_examples(self):
        for mode in ("trace", "line", "stack", "raster"):
            result = ffs.analyze_bytes(b"", {"mode": mode, "demo": True})
            self.assertTrue(result["demo"])
            self.assertEqual(result["mode"], mode)
            json.dumps(result, allow_nan=False)


if __name__ == "__main__":
    unittest.main()
