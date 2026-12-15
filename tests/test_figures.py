"""Round-trip synthetic presentation images; no fixture or installed GUI needed."""
import base64
import io
import json
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

import numpy as np
from PIL import Image

from pl1 import exports
from pl1.figures import render_histogram, render_map

S = "{http://www.w3.org/2000/svg}"


def png(blob):
    with Image.open(io.BytesIO(blob)) as im:
        im.load()
        return np.asarray(im), json.loads(im.info["PL1"])


def svg(blob):
    root = ET.fromstring(blob)
    return root, json.loads(root.find(S+"metadata").text)


def texts(root):
    return [t.text for t in root.iter(S+"text")]


class MapFigures(unittest.TestCase):
    def test_unadorned_png_orientation_clipping_mask(self):
        a = np.array([[-1., .5, np.nan], [np.inf, .25, 2.]])
        old = a.copy()
        a.flags.writeable = False
        data, meta = png(render_map(a, axes=False, colorbar=False, cmap="grayscale",
                                    vmin=0, vmax=1, dpi=120))
        self.assertEqual(data.shape, (360, 540, 4))
        self.assertEqual(meta["map_box_xywh"], [0, 0, 540, 360])
        self.assertEqual((meta["below"], meta["above"], meta["invalid_count"]), (1, 1, 2))
        np.testing.assert_equal(data[90::180, 90::180], exports.colorize(
            a, "grayscale", vmin=0, vmax=1))
        np.testing.assert_equal(a, old)

    def test_crop_coordinates_and_normalization_are_global(self):
        a = np.arange(16).reshape(4, 4)
        opts = dict(crop=[1, 1, 2, 2], normalized=True, pixel_size_um=[.25, .5],
                    cmap="grayscale", key="tau_amp")
        p, m = png(render_map(a, dpi=120, **opts))
        x, y, w, h = m["map_box_xywh"]
        self.assertEqual(m["crop_xyxy"], [1, 1, 2, 2])
        self.assertEqual([m["vmin"], m["vmax"], m["units"]], [0, 1, "1"])
        self.assertEqual(h, 2*w)
        np.testing.assert_equal(p[y+h//4:y+h:h//2, x+w//4:x+w:w//2, 0],
                                [[85, 102], [153, 170]])
        root, _ = svg(render_map(a, fmt="svg", **opts))
        self.assertEqual(texts(root.find(f"{S}g[@id='axes']")),
                         ["0.25", "0.5", "0.5", "1", "x (µm)", "y (µm)"])
        self.assertIn("Normalized lifetime", texts(root))
        self.assertNotIn("Lifetime (ns)", texts(root))

    def test_maps_no_downsampling_odd_grid_and_dpi(self):
        a = np.arange(2713)[None, :] % 2
        for dpi in (96, 300, 600):
            data, meta = png(render_map(a, dpi=dpi, cmap="grayscale", axes=False, colorbar=False))
            self.assertGreaterEqual(data.shape[1], a.shape[1])
            self.assertEqual(np.count_nonzero(np.diff(data[0, :, 0])), a.size-1)
            self.assertEqual(meta["order"], "YX")

    def test_scalebar_equals_physical_length_at_each_resolution(self):
        # A 6-µm crop, 1.6-µm scalebar. Both exports use identical geometry.
        a = np.arange(100).reshape(10, 10)
        opts = dict(pixel_size_um=[1, .5], crop=[2, 1, 7, 8], scale_um=1.6,
                    axes=False, colorbar=False)
        for dpi in (120, 300):
            plain, meta = png(render_map(a, dpi=dpi, **opts))
            scaled, m = png(render_map(a, dpi=dpi, scale_bar=True, **opts))
            self.assertNotIn("scale_box_xywh", meta)
            self.assertEqual(meta["map_box_xywh"], m["map_box_xywh"])
            x, y, w, h = m["scale_box_xywh"]
            self.assertAlmostEqual(w / m["map_box_xywh"][2], 1.6/6, delta=.002)
            np.testing.assert_equal(scaled[y:y+h, x:x+w], 255)
            np.testing.assert_equal(scaled[:y//2], plain[:y//2])
        root, m = svg(render_map(a, fmt="svg", scale_bar=True, **opts))
        bar = root.find(f"{S}g[@id='scale-bar']")
        self.assertEqual(texts(bar), ["1.6 µm"])
        self.assertEqual(float(bar.findall(S+"rect")[1].get("width")), m["scale_box_xywh"][2])
        self.assertAlmostEqual(m["scale_box_xywh"][2]/m["map_box_xywh"][2], 1.6/6)
        _, auto = svg(render_map(a, fmt="svg", pixel_size_um=1, scale_bar=True))
        self.assertEqual(auto["scale_um"], 2.)

    def test_svg_vectors_custom_text_and_defaults(self):
        title = '寿命 < 12 ns & "A"'
        src = np.array([[1., 1., 3.], [np.nan, 2., 1.]])
        root, meta = svg(render_map(src, fmt="svg", title=title, vmin=1, vmax=3,
                                    colorbar_title="τ, ns", cmap="grayscale"))
        self.assertIn(title, texts(root))
        self.assertIn("τ, ns", texts(root))
        self.assertEqual(meta["encoding"], "vector-runs")
        self.assertIsNone(root.find(".//"+S+"image"))
        by_id = {g.get("id"): g for g in root.findall(S+"g")}
        self.assertTrue({"map", "axes", "colorbar", "colorbar-title", "title"} <= set(by_id))
        self.assertEqual(len(by_id["colorbar"].findall(S+"rect")), 256)
        paths = {el.get("fill"): el.get("d") for el in by_id["map"].findall(S+"path")}
        self.assertEqual(paths, {"#000000": "M0,0H2v1H0ZM2,1H3v1H2Z",
                                 "#808080": "M1,1H2v1H1Z", "#ffffff": "M2,0H3v1H2Z"})
        for key, expected in (("intensity", "Intensity (a.u.)"),
                              ("tiff_intensity", "Intensity (a.u.)"),
                              ("tiff_lifetime", "Lifetime (ns)"),
                              ("tau_amp", "Lifetime (ns)"), ("tau_3", "Lifetime 3 (ns)")):
            doc, _ = svg(render_map(src, fmt="svg", key=key))
            self.assertIn(expected, texts(doc))
        doc, _ = svg(render_map(src, fmt="svg", key="tiff_lifetime", units="1"))
        self.assertNotIn("Lifetime (ns)", texts(doc))

    def test_standalone_bar_is_same_lut_without_map(self):
        a = [[1, 2, np.nan], [9, 1, 2]]
        args = dict(fmt="svg", vmin=1, vmax=3, colorbar_title="", cmap="viridis")
        full, _ = svg(render_map(a, **args))
        bar, meta = svg(render_map(a, **args, colorbar_only=True, title="ignored"))
        self.assertEqual([g.get("id") for g in bar.findall(S+"g")], ["colorbar"])
        self.assertNotIn("map_box_xywh", meta)
        self.assertNotIn("invalid_count", meta)
        self.assertEqual(texts(bar), ["1", "1.5", "2", "2.5", "3"])
        def gradient(doc):
            return [(r.get("fill"), r.get("height")) for r in
                    doc.find(f"{S}g[@id='colorbar']").findall(S+"rect")]
        self.assertEqual(gradient(full), gradient(bar))
        p, _ = png(render_map(a, colorbar_only=True, vmin=1, vmax=3))
        lut = exports.color_lut("viridis")
        np.testing.assert_equal(p[36, 50, :3], lut[-1])
        np.testing.assert_equal(p[-37, 50, :3], lut[0])

    def test_large_svg_preserves_native_grid_and_text(self):
        a = np.array([[1., 2., 3.], [3., np.nan, 1.]])
        with patch("pl1.figures._VECTOR_RUN_LIMIT", 2):
            root, meta = svg(render_map(a, fmt="svg", vmin=1, vmax=3))
        self.assertEqual(meta["encoding"], "lossless-png")
        self.assertIn("Intensity (a.u.)", texts(root))
        href = root.find(".//"+S+"image").get("{http://www.w3.org/1999/xlink}href")
        self.assertTrue(href.startswith("data:image/png;base64,"))
        with Image.open(io.BytesIO(base64.b64decode(href.split(",")[1]))) as im:
            np.testing.assert_equal(np.asarray(im), exports.colorize(a, vmin=1, vmax=3))

    def test_discrete_codes_use_matching_lut_and_reject_bad_values(self):
        cats = {0: "valid", 1: "low", 6: "timeout"}
        src = [[0, 1, 6, np.nan]]
        root, _ = svg(render_map(src, fmt="svg", categories=cats, key="status"))
        legend = root.find(f"{S}g[@id='colorbar']")
        self.assertEqual(len(legend.findall(S+"rect")), 3)
        self.assertIn("6  timeout", texts(legend))
        # 1/6 of 255 = 42.5, rounds up to 43 for both map and legend.
        self.assertEqual(legend.findall(S+"rect")[1].get("fill"),
                         root.find(f".//{S}path[@id='lut-43']").get("fill"))
        for invalid in ({0: "valid", 1: "bad"}, {0: "ok", 1.1: "bad", 6: "??"}):
            with self.assertRaises(ValueError):
                render_map(src, fmt="svg", categories=invalid)

    def test_invalid_inputs(self):
        for kw in (dict(dpi=95), dict(dpi=900), dict(fmt="jpeg"), dict(title="A\nB"),
                   dict(cmap="absent"), dict(vmin=5, vmax=5), dict(crop=[0, 0, 2, 0]),
                   dict(crop=[False, 0, 0, 0, 0]), dict(pixel_size_um=[-1, 2]),
                   dict(scale_bar=True), dict(scale_bar=True, pixel_size_um=1, scale_um=3)):
            with self.subTest(kw=kw), self.assertRaises(ValueError):
                render_map([[0., 1.]], **kw)
        root, meta = svg(render_map([[np.nan]], fmt="svg"))
        self.assertEqual(meta["invalid_count"], 1)
        self.assertEqual(len(root.find(f"{S}g[@id='map']")), 0)


class HistogramFigures(unittest.TestCase):
    def test_user_heights_range_palette_and_clipping(self):
        hist = dict(edges=[1, 2, 4], counts=[20, 80], values=[.2, .8])
        opts = dict(xlabel="Lifetime (ns)", ylabel="Probability", cmap="grayscale",
                    vmin=1.75, vmax=2.5, ymax=.4, title="A & B")
        root, meta = svg(render_histogram(hist, fmt="svg", **opts))
        self.assertEqual(meta["xlim"], [1., 4.])
        self.assertEqual(meta["ylim"], [0., .4])
        self.assertEqual(meta["clipped"], 1)
        self.assertTrue({"Lifetime (ns)", "Probability", "A & B"} <= set(texts(root)))
        b1, b2, mark = root.find(f"{S}g[@id='bins']").findall(S+"rect")
        self.assertEqual([b1.get("fill"), b2.get("fill")], ["#000000", "#ffffff"])
        self.assertAlmostEqual(float(b2.get("height")) / float(b1.get("height")), 2)
        self.assertLess(float(mark.get("y")), float(b2.get("y")))
        _, p = png(render_histogram(hist, dpi=120, **opts))
        self.assertEqual(meta, p)

    def test_legacy_counts_and_invalid_histograms(self):
        root, meta = svg(render_histogram(dict(edges=[0, 1], counts=[0]), fmt="svg", units="ns"))
        self.assertEqual(meta["ylim"], [0, 1])
        self.assertIn("ns", texts(root))
        for edges, values in (([0, 1], [-1]), ([0, 0], [1]), ([3, 2], [1]),
                              ([1, 2, 3], [1]), ([1, 2], [np.nan])):
            with self.assertRaises(ValueError):
                render_histogram(dict(edges=edges, values=values))


if __name__ == "__main__":
    unittest.main()
