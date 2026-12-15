"""Synthetic numeric ground truth, not snapshots of a measured specimen."""
import csv
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

import numpy as np
from PIL import Image

from pl1.exports import (
    PALETTES, color_limits, color_lut, colorize, derived_maps,
    export_array, export_histogram, histogram, normalize_map,
)


class MapTests(unittest.TestCase):
    def test_global_minmax_and_mask(self):
        a = np.array([[10, 15, 70], [20, np.inf, 0.0]])
        mask = [[1, 1, 0], [1, 1, 0]]
        keep = a.copy()
        np.testing.assert_equal(normalize_map(a, mask), [[0, .5, np.nan], [1, np.nan, np.nan]])
        np.testing.assert_equal(a, keep)
        np.testing.assert_equal(normalize_map([[7, 7, np.nan]]), [[0, 0, np.nan]])
        self.assertTrue(np.isnan(normalize_map([[1]], [[False]])).all())
        for bad in ([1], [], [1j], [["1"]], [[]], [[1+2j]]):
            with self.assertRaises(ValueError):
                normalize_map(bad)
        for bad_mask in ([1, 1], [[1, 1]], [[2]], [[np.nan]]):
            with self.assertRaises(ValueError):
                normalize_map([[1]], bad_mask)

    def test_histogram_ignores_display_and_invalid(self):
        a = [[0.0, 1, np.inf, 1e4], [2, 3, 4, np.nan]]
        h = histogram(a, bins=4, valid=[[1, 1, 1, 0], [1, 1, 1, 1]])
        self.assertEqual(h["counts"], [1, 1, 1, 2])
        self.assertEqual(h["edges"], [0, 1, 2, 3, 4])
        self.assertEqual((h["n"], h["n_total"], h["n_invalid"]), (5, 8, 3))
        self.assertEqual((h["min"], h["mean"], h["median"], h["max"]), (0, 2, 2, 4))
        self.assertAlmostEqual(h["std"], np.sqrt(2))
        self.assertAlmostEqual(h["p01"], .04)
        self.assertAlmostEqual(h["p99"], 3.96)
        json.dumps(h, allow_nan=False)

    def test_empty_constant_and_sparse(self):
        h = histogram([[np.nan, -np.inf]], bins=4)
        self.assertEqual(h["n"], 0)
        self.assertIsNone(h["mean"])
        self.assertEqual(h["counts"], [0] * 4)
        json.dumps(h, allow_nan=False)
        self.assertEqual(color_limits([[np.nan]]), (0, 1))
        self.assertEqual(color_limits([[2.5]]), (2, 3))
        self.assertEqual(color_limits([[0] * 200 + [25]]), (0, 25))
        a = np.arange(101).reshape(1, 101)
        self.assertEqual(color_limits(a), (1, 99))
        self.assertEqual(color_limits(a, vmin=3.125), (3.125, 99))
        for x in (0, -1, 7.1, 1e24):
            h = histogram([[x, x, x]], bins=256)
            self.assertTrue((np.diff(h["edges"]) > 0).all())
            self.assertEqual(sum(h["counts"]), 3)
            self.assertEqual(h["std"], 0)
        # The exact mean is not representable in float64, but the standard deviation is.
        high = 1e18
        next_high = np.nextafter(high, np.inf)
        self.assertEqual(histogram([[high, next_high]])["std"], (next_high - high) / 2)
        for b in (0, -2, 4097, 4.5, True):
            with self.assertRaises(ValueError):
                histogram(a, bins=b)
        for lo, hi in ((2, 2), (2, 1), (np.inf, 1), (1, np.nan)):
            with self.assertRaises(ValueError):
                color_limits(a, vmin=lo, vmax=hi)

    def test_palettes_and_rounding(self):
        for palette in PALETTES:
            lut = color_lut(palette)
            self.assertEqual(lut.shape, (256, 3))
            self.assertEqual(lut.dtype, np.uint8)
            if palette in ("viridis", "inferno", "magma", "cividis", "grayscale"):
                x = lut / 255
                linear = np.where(x <= .04045, x / 12.92, ((x + .055) / 1.055) ** 2.4)
                luminance = linear @ [.2126, .7152, .0722]
                self.assertTrue(np.all(np.diff(luminance) >= 0), palette)
        lut = color_lut("grayscale")
        lut[0] = 127
        a = [[-5, 0, 0.5, 1, 3, np.nan, np.inf]]
        rgba = colorize(a, "grayscale", vmin=0, vmax=1)
        self.assertEqual(rgba[0, :, 0].tolist(), [0, 0, 128, 255, 255, 0, 0])
        self.assertEqual(rgba[0, :, 3].tolist(), [255] * 5 + [0, 0])
        with self.assertRaises(ValueError):
            color_lut("not-a-palette")


class NumericalExportTests(unittest.TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "解析"

    def test_csv_and_tiff_orientation_calibration_nan(self):
        a = np.array([[0, np.pi, 2.718281828459045], [-1234.2063, np.inf, 7.75]])
        valid = np.array([[1, 1, 0], [1, 1, 1]], bool)
        want = np.where(valid & np.isfinite(a), a, np.nan)
        kw = dict(valid=valid, pixel_size_um=[.25, .16], units="ns",
                  label="平均时间", cmap="inferno", vmin=1, vmax=2)
        p = export_array(self.root / "点.csv", a, **kw)
        np.testing.assert_equal(np.loadtxt(p, delimiter=","), want)
        p = export_array(self.root / "点.TIFF", a, **kw)
        with Image.open(p) as im:
            self.assertEqual((im.size, im.mode, im.n_frames), ((3, 2), "F", 1))
            self.assertEqual(im.tag_v2[339], (3,))
            self.assertEqual(im.tag_v2[274], 1)
            self.assertEqual(im.tag_v2[296], 3)
            self.assertAlmostEqual(float(im.tag_v2[282]), 40000)
            self.assertAlmostEqual(float(im.tag_v2[283]), 62500)
            meta = json.loads(im.tag_v2[270])
            self.assertEqual(meta["label"], "平均时间")
            self.assertEqual(meta["units"], "ns")
            self.assertEqual(meta["valid_count"], 4)
            self.assertNotIn("vmin", meta)
            np.testing.assert_equal(np.asarray(im), want.astype(np.float32))

    def test_csv_integer_precision_and_mask(self):
        a = np.array([[2**63 + 3, 2**64 - 1], [0, 5]], dtype=np.uint64)
        p = export_array(self.root / "i.csv", a, valid=[[1, 1], [1, 0]])
        self.assertEqual(p.read_text(), f"{2**63 + 3},{2**64 - 1}\n0,nan\n")

    def test_histogram_csv(self):
        h = histogram([[1, 1.5, 2, 3, np.nan]], bins=4)
        p = export_histogram(self.root / "hist.csv", h)
        with p.open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(len(rows), 4)
        self.assertEqual([int(row["count"]) for row in rows], [1, 1, 1, 1])
        self.assertEqual(float(rows[-1]["right"]), 3)
        with self.assertRaises(ValueError):
            export_histogram(p, dict(edges=[0, 1, 1], counts=[1, 2]))

    def test_normalization_requested_and_tiff_no_false_scale(self):
        a = np.array([[5, 8], [7, np.nan]])
        for ext in ("tif", "csv"):
            p = export_array(self.root / ("scaled." + ext), a, normalize=True, units="ns")
            if ext == "tif":
                with Image.open(p) as im:
                    meta = json.loads(im.tag_v2[270])
                    self.assertTrue(meta["normalized"])
                    self.assertEqual((meta["source_min"], meta["source_max"]), (5, 8))
                    self.assertEqual(meta["units"], "1")
                    self.assertNotIn(296, im.tag_v2)
                    arr = np.array(im)
            else:
                arr = np.loadtxt(p, delimiter=",")
            np.testing.assert_allclose(arr, [[0, 1], [2/3, np.nan]], equal_nan=True)

    def test_png_is_a_figure_not_a_numeric_substitute(self):
        a = np.array([[0, 0.5, 1.2], [np.nan, -1, 0.5]])
        p = export_array(self.root / "map.png", a, label="Map", cmap="grayscale",
                         vmin=0, vmax=1, pixel_size_um=[1, 2], units="ns")
        with Image.open(p) as im:
            meta = json.loads(im.info["PL1"])
            x, y, width, height = meta["map_box_xywh"]
            self.assertAlmostEqual(width / height, 3 / 4, places=3)
            self.assertEqual((meta["below"], meta["above"]), (1, 1))
            for i, expected in enumerate((0, 128, 255)):
                point = int(x + (i + .5) * width / 3), y + height // 4
                self.assertEqual(im.getpixel(point), (expected,) * 3)
            self.assertGreater(im.width, x + width)
            self.assertGreater(im.height, y + height)
            self.assertEqual(meta["valid_count"], 5)
        p = export_array(p, [[4, 4, 7]], normalize=True)
        with Image.open(p) as im:
            meta = json.loads(im.info["PL1"])
            self.assertEqual((meta["vmin"], meta["vmax"]), (0, 1))
            self.assertIsNone(meta["pixel_size_um"])

    def test_categorical_codes_and_tallies(self):
        a = [[0, 0, 1], [0, 0, 7]]
        codes = {k: f"status {k}" for k in range(8)}
        p = export_array(self.root / "status.png", a, categories=codes, cmap="turbo",
                         vmin=2, vmax=3, label="Fit status")
        with Image.open(p) as im:
            meta = json.loads(im.info["PL1"])
            self.assertEqual((meta["vmin"], meta["vmax"]), (0, 7))
            self.assertEqual([k["pixels"] for k in meta["categories"]], [4, 1, 0, 0, 0, 0, 0, 1])
        with self.assertRaises(ValueError):
            export_array(p, [[8]], categories=codes)
        with self.assertRaises(ValueError):
            export_array(p, [[1]], categories=codes, normalize=True)

    def test_atomic_failure_and_bad_values(self):
        p = export_array(self.root / "map.tif", [[1.0]])
        original = p.read_bytes()
        for raw in ([[1e60]], [[-1e-80]]):
            with self.assertRaises(ValueError):
                export_array(p, raw)
        with patch.object(Image.Image, "save", side_effect=OSError("write failed")):
            with self.assertRaises(OSError):
                export_array(p, [[0.0]])
        self.assertEqual(p.read_bytes(), original)
        self.assertEqual(list(self.root.iterdir()), [p])
        with self.assertRaises(ValueError):
            export_array(self.root / "invalid.dat", [[1]])
        for pitch in ([1, 0], [1, 2, 3], np.nan):
            with self.assertRaises(ValueError):
                export_array(p, [[1]], pixel_size_um=pitch)


class RawMomentTests(unittest.TestCase):
    def test_bin_centers_period_and_no_counts(self):
        t = np.arange(4) + 0.5
        cube = np.array([[[1, 0, 0, 0], [0, 3, 0, 0], [1, 1, 1, 1]],
                         [[1, 0, 0, 1], [0, 0, 0, 0], [2, 4, 0, 3]]], np.uint32)
        cube.setflags(write=False)
        result = derived_maps(t, cube)
        self.assertEqual(set(result), {"mean_arrival", "arrival_std", "phasor_g", "phasor_s"})
        for y, x in np.ndindex(cube.shape[:2]):
            weights = cube[y, x]
            if not weights.sum():
                self.assertTrue(all(np.isnan(v[y, x]) for v in result.values()))
                continue
            m = np.average(t, weights=weights)
            std = np.sqrt(np.average((t - m) ** 2, weights=weights))
            z = np.average(np.exp(2j * np.pi * t / 4), weights=weights)
            self.assertAlmostEqual(result["mean_arrival"][y, x], m)
            self.assertAlmostEqual(result["arrival_std"][y, x], std)
            self.assertAlmostEqual(result["phasor_g"][y, x], z.real)
            self.assertAlmostEqual(result["phasor_s"][y, x], z.imag)
        other = derived_maps(t, cube, period_ns=2)
        self.assertAlmostEqual(other["phasor_s"][0, 0], 1)
        self.assertAlmostEqual(other["phasor_g"][0, 0], 0)

    def test_invalid_input_and_nonuniform_grid(self):
        c = np.array([[[1, np.nan, 3], [-1, 2, 3]]])
        for m in derived_maps([1, 2, 3], c).values():
            self.assertTrue(np.isnan(m).all())
        for t in ([0], [0, 1], [1, 2, 2], [1, 2, 0], [1, 2, np.inf], [1, 2, 4]):
            with self.assertRaises(ValueError):
                derived_maps(t, c)
        with self.assertRaises(ValueError):
            derived_maps([1, 2, 3], c, period_ns=-1)
        z = derived_maps([1, 2, 4], np.array([[[0, 1, 0]]]), period_ns=8)
        self.assertAlmostEqual(z["phasor_s"][0, 0], 1)

    def test_tiling_non_contiguous(self):
        t = np.arange(1024) + .5
        cube = np.zeros((33, 64, len(t)), dtype=np.uint16)
        cube[:, ::2, 3] = 5
        cube[-1, -2, 3] = 0
        result = derived_maps(t, cube[:, ::2])["mean_arrival"]
        self.assertEqual(result.shape, (33, 32))
        self.assertTrue(np.isnan(result[-1, -1]))
        self.assertEqual(np.nanmax(result), 3.5)
        self.assertEqual(np.nanmin(result), 3.5)
