"""ISS container, numeric SET sidecar and synthetic ground-truth checks.

Everything in this module is constructed in memory or in a temporary directory.
The small format fixtures are independent of pl1.examples' acquisition writer.
"""
import json
import tempfile
import unittest
import zipfile
from pathlib import Path
from unittest.mock import patch

import numpy as np

from pl1 import reader
from pl1.examples import make_examples
from pl1.reader import FormatError, load_dataset, read_set


_XML = b"""<Image>
<DataType>TDFlimData</DataType>
<Dimensions>
 <ChannelCount>2</ChannelCount><FrameHeight>2</FrameHeight><FrameWidth>3</FrameWidth>
 <TimeSeriesCount>1</TimeSeriesCount><FrameCount>1</FrameCount>
</Dimensions>
<Boundary><FrameLeft>-60</FrameLeft><FrameRight>300</FrameRight>
 <FrameTop>210</FrameTop><FrameBottom>10</FrameBottom></Boundary>
<CoordUnitType>Nanometer</CoordUnitType>
<ChannelIds><ChannelId>3</ChannelId><ChannelId>0</ChannelId></ChannelIds>
<PhotonCountingSettings>
 <AdcResolution>4</AdcResolution><TacTimeRange>1.6</TacTimeRange>
 <MacroTimeClockFrequency>111111</MacroTimeClockFrequency>
</PhotonCountingSettings>
<Comments>NotForExport</Comments>
</Image>"""
_WORDS = np.arange(48, dtype="<u2").reshape(2, 2, 3, 4) * np.uint16(263)
_SETUP = b"""*SETUP
  #SP [SP_ADC_RE,I,4]
  #SP [SP_TAC_R,F,3.2]
  #SP [SP_TAC_G,I,2]
  #SP [SP_IMG_X,I,3]
  #SP [SP_IMG_Y,I,2]
  #SP [SP_OPAQUE,S,NotForExport]
*END
"""


class TestReader(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.path = self.folder / "样例.ISS-TDFLIM"
        self.sidecar = self.folder / "样例.set"

    def write(self, xml=_XML, counts=_WORDS.tobytes(), extra=None):
        with zipfile.ZipFile(self.path, "w", zipfile.ZIP_STORED) as z:
            if xml:
                z.writestr("dataProps/Core.xml", xml)
            if counts:
                z.writestr("data/PrimaryDecayData.bin", counts)
            if extra:
                z.writestr(*extra)

    def test_native_order_units_and_left_edges(self):
        self.write()
        self.sidecar.write_bytes(_SETUP)
        for path in (self.sidecar, self.path):
            ds = load_dataset(path)
            np.testing.assert_array_equal(ds.counts, _WORDS)
            self.assertFalse(ds.counts.flags.writeable)
            np.testing.assert_allclose(ds.time_ns, [0, .4, .8, 1.2])
            self.assertEqual(ds.bin_ns, .4)
            self.assertIsNone(ds.preview_ns)
            self.assertEqual(ds.channel_names, ["Ch 4", "Ch 1"])
            self.assertEqual(ds.metadata["channel_ids"], [3, 0])
            self.assertEqual(ds.metadata["warnings"], [])
            np.testing.assert_allclose(ds.metadata["pixel_size_um"], [.12, .1])
            np.testing.assert_allclose(ds.metadata["bounds_um"], [-.06, .21, .3, .01])
            self.assertNotIn("NotForExport", json.dumps(ds.metadata))
            np.testing.assert_array_equal(ds.intensity(1), _WORDS[1].sum(-1))
            self.assertEqual(ds.intensity(1).dtype, np.uint64)
            with self.assertRaises(IndexError):
                ds.intensity(-1)
            with self.assertRaises(IndexError):
                ds.intensity(2)

    def test_v2_excludes_both_footer_words_and_sums_in_64_bits(self):
        words = np.zeros((2, 2, 3, 6), dtype="<u4")
        words[..., :4] = _WORDS
        words[..., 0] = 2**32 - 1
        tau = np.arange(12, dtype="<f4").reshape((2, 2, 3)) + .75
        words[..., -1] = tau.view("<u4")
        xml = _XML.replace(b"<Image>", b"<Image><FileVersion>"
                           b"<iVersionNumber>2</iVersionNumber></FileVersion>")
        self.write(xml, words.tobytes())
        ds = load_dataset(self.path)
        np.testing.assert_array_equal(ds.counts, words[..., :4])
        np.testing.assert_array_equal(ds.preview_ns, tau)
        self.assertFalse(ds.preview_ns.flags.writeable)
        np.testing.assert_array_equal(ds.intensity(0), words[0, ..., :4].sum(axis=-1))
        self.assertGreater(ds.intensity(0).min(), 2**32)
        words[0, 0, 1, -2] = 1
        self.write(xml, words.tobytes())
        with self.assertRaises(FormatError):
            load_dataset(self.path)

    def test_whole_stream_crc_and_series_selection(self):
        xml = _XML.replace(b"TimeSeriesCount>1", b"TimeSeriesCount>2")
        second = _WORDS + 551
        raw = _WORDS.tobytes() + second.tobytes()
        self.write(xml, raw)
        with patch.object(reader, "_CHUNK", 19):
            ds = load_dataset(self.path, series=1)
            np.testing.assert_array_equal(ds.counts, second)
            self.assertEqual(ds.metadata["series_count"], 2)
            self.assertTrue(ds.metadata["warnings"])
        for idx in (2, -1):
            with self.assertRaises(FormatError):
                load_dataset(self.path, series=idx)
        # A damaged *other* time point must still fail the ZIP member CRC.
        blob = bytearray(self.path.read_bytes())
        blob[blob.index(raw) + len(raw) - 1] ^= 1
        self.path.write_bytes(blob)
        with self.assertRaises(FormatError):
            load_dataset(self.path, series=0)

    def test_missing_duplicate_or_bad_length(self):
        for xml, data, extra in [
            (None, b"123", None), (_XML, None, None), (_XML, b"short", None),
            (_XML, _WORDS.tobytes() + b"\0", None),
            (_XML, _WORDS.tobytes(), ("DataProps/Core.xml", _XML)),
            (_XML, _WORDS.tobytes(), ("DATA/PrimaryDecayData.bin", b"abc"))
        ]:
            self.write(xml, data, extra)
            with self.assertRaises(FormatError):
                load_dataset(self.path)
        self.path.write_bytes(b"not a ZIP")
        with self.assertRaises(FormatError):
            load_dataset(self.path)

    def test_bad_header_and_ambiguous_dimensions(self):
        for xml in [
            _XML.replace(b"TDFlimData", b"Other"),
            _XML.replace(b"FrameCount>1", b"FrameCount>2"),
            _XML.replace(b"FrameWidth>3", b"FrameWidth>0"),
            _XML.replace(b"ChannelId>3", b"ChannelId>0"),
            _XML.replace(b"AdcResolution>4", b"AdcResolution>3"),
            _XML.replace(b"1.6", b"NaN"),
            _XML.replace(b"1.6", b"0"),
            _XML.replace(b"<Image>", b"<Image><FileVersion>"
                         b"<iVersionNumber>5</iVersionNumber></FileVersion>"),
            _XML.replace(b"<Image>", b"<Image><ExtraDimensions><Z/></ExtraDimensions>"),
            _XML.replace(b"<Image>", b"<Image><IssImageSettings>"
                         b"<FrameScanPlane>XZ</FrameScanPlane></IssImageSettings>"),
            b"<!DOCTYPE Image>" + _XML, b"<unfinished>",
        ]:
            self.write(xml)
            with self.assertRaises(FormatError):
                load_dataset(self.path)

    def test_limits_before_allocation(self):
        self.write()
        for limit in ("_MAX_XML", "_MAX_PLANE", "_MAX_PAYLOAD"):
            with patch.object(reader, limit, 10), self.assertRaises(FormatError):
                load_dataset(self.path)

    def test_set_is_not_raw_and_cannot_override_histograms(self):
        self.sidecar.write_bytes(_SETUP)
        with self.assertRaises(FormatError):
            load_dataset(self.sidecar)
        self.write()
        self.sidecar.write_bytes(_SETUP.replace(b"SP_ADC_RE,I,4", b"SP_ADC_RE,I,16"))
        ds = load_dataset(self.path)
        self.assertTrue(any("SP_ADC_RE" in w for w in ds.metadata["warnings"]))
        np.testing.assert_array_equal(ds.counts, _WORDS)
        self.assertEqual(ds.bin_ns, .4)
        self.sidecar.write_bytes(b"not settings")
        self.assertTrue(load_dataset(self.path).metadata["warnings"])
        with self.assertRaises(FormatError):
            load_dataset(self.path, self.sidecar)
        self.sidecar.write_bytes(_SETUP)
        other = self.path.with_suffix(".tdflim")
        other.write_bytes(self.path.read_bytes())
        with self.assertRaises(FormatError):
            load_dataset(self.sidecar)
        self.assertEqual(load_dataset(other).metadata["warnings"], [])

    def test_set_disallows_nonfinite_and_conflicting_numeric_fields(self):
        for bad in [b"#SP [SP_TAC_R,F,NaN]", _SETUP + b"#SP [SP_IMG_X,I,4]"]:
            self.sidecar.write_bytes(bad)
            with self.assertRaises(FormatError):
                read_set(self.sidecar)

    def test_set_tac_suggestion_requires_histogram_agreement(self):
        xml = _XML.replace(b"AdcResolution>4", b"AdcResolution>32")
        counts = np.zeros((2, 2, 3, 32), dtype="<u2")
        counts[..., 4:30] = 17
        self.write(xml, counts.tobytes())
        self.assertIsNone(load_dataset(self.path).metadata["active_bins"])
        setup = (b"#SP [SP_ADC_RE,I,32]\n#SP [SP_TAC_LL,F,6.25]\n"
                 b"#SP [SP_TAC_LH,F,87.5]\n")
        self.sidecar.write_bytes(setup)
        self.assertEqual(load_dataset(self.path).metadata["active_bins"], [4, 30])
        self.sidecar.write_bytes(setup + b"#SP [SP_IMG_X,I,89]\n")
        self.assertIsNone(load_dataset(self.path).metadata["active_bins"])
        self.sidecar.write_bytes(setup)
        counts[1, 0, 0, 31] = 1
        self.write(xml, counts.tobytes())
        ds = load_dataset(self.path)
        self.assertIsNone(ds.metadata["active_bins"])
        np.testing.assert_array_equal(ds.counts, counts)
        counts[..., 31] = 0
        counts[1, ..., 4] = 0
        self.write(xml, counts.tobytes())
        self.assertIsNone(load_dataset(self.path).metadata["active_bins"])

    def test_examples_native_roundtrip_ground_truth_and_no_overwrite(self):
        paths = make_examples(self.folder)
        self.assertEqual(len(paths), 2)
        for nc, path in enumerate(paths, 1):
            ds = load_dataset(path)
            self.assertTrue(ds.metadata["synthetic"])
            self.assertEqual(ds.metadata["warnings"], [])
            self.assertEqual(ds.counts.shape[0], nc)
            self.assertEqual(ds.bin_ns, .125)
            with np.load(path.with_suffix(".truth.npz"), allow_pickle=False) as z:
                np.testing.assert_array_equal(z["intensity"], ds.counts.sum(axis=-1))
                np.testing.assert_array_equal(z["start_bin"], ds.counts.sum(axis=(1, 2)).argmax(-1))
                self.assertEqual(z["tau_ns"].shape, (*ds.counts.shape[:-1], nc))
                self.assertTrue(np.all(z["tau_ns"] > 0))
                tau, a = z["tau_ns"], z["amplitude"]
                np.testing.assert_allclose(z["tau_f_ns"],
                                           (a * tau**2).sum(-1) / (a * tau).sum(-1), rtol=1e-5)
        self.assertEqual(make_examples(self.folder), paths)
        companion = paths[0].with_suffix(".set")
        sample = companion.read_bytes()
        companion.write_bytes(sample[:-1])
        with self.assertRaises(FormatError):
            read_set(companion)
        companion.write_bytes(b"\xFF" + sample[1:])
        with self.assertRaises(FormatError):
            read_set(companion)
        with self.assertRaises(FileExistsError):
            make_examples(self.folder)
        self.assertEqual(companion.read_bytes(), b"\xFF" + sample[1:])
