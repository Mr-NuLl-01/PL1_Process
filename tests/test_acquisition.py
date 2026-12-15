"""In-memory and temporary synthetic acquisitions, no instrument files."""
import json
import struct
import tempfile
import unittest
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

from pl1.acquisition import EXTRA_SET_PARAMS, acquisition_info, axis_contract
from pl1.reader import FormatError, load_dataset, read_set


class AcquisitionTest(unittest.TestCase):
    def info(self, body="", setup=None):
        return acquisition_info(ET.fromstring("<Image>" + body + "</Image>"),
                                setup or {}, shape=(1, 1, 3, 2, 8), series=0)

    def test_axis_contract_not_storage_order(self):
        sizes = {"X": 9, "Y": 7, "Z": 5, "t": 11}
        for mode in ("XY", "XYZ", "XZY", "t", "Xt", "XYt", "XZt"):
            axes = axis_contract(mode, {a: sizes[a] for a in reversed(mode)})
            self.assertEqual(axes["layout"], mode)
            self.assertEqual(axes["reader_supported"], mode in {"XY", "XYt"})
            self.assertEqual(list(axes["sizes"]), list(mode))
            self.assertNotIn("record_order", axes)
        for mode, lengths in [
            ("ZXY", {"X": 1, "Z": 1, "Y": 1}), ("XYt", {"X": 1, "Y": 2}),
            ("t", {"t": False}), ("t", {"t": 0}), ("t", {"t": 1.2}),
        ]:
            with self.assertRaises(ValueError):
                axis_contract(mode, lengths)
        with self.assertRaises(ValueError):
            self.info("<IssImageSettings><FrameScanPlane>XZ</FrameScanPlane></IssImageSettings>")

    def test_absent_is_not_zero(self):
        info = self.info()
        self.assertEqual(info["axes"]["layout"], "XY")
        self.assertFalse(info["axes"]["plane_declared"])
        self.assertEqual(info["timing"], {})
        self.assertIsNone(info["padding"])
        self.assertIsNone(info["integrated_frames"])
        self.assertEqual(info["set_settings"], {})

    def test_distinct_timing_sources_never_infer_units(self):
        info = self.info("""
            <PixelDwellTime>16</PixelDwellTime>
            <PixelIntervalTime Unit="µs">30</PixelIntervalTime>
            <LineIntervalTime unit="ms">3</LineIntervalTime>
            <FrameIntervalTime unit="s">2</FrameIntervalTime>
            <IntegratedFrameCount>4</IntegratedFrameCount>
            <TimeSeries><TimeSeriesIntervalTime>0</TimeSeriesIntervalTime></TimeSeries>
        """, {"SP_PIX_T": 3.1e-6, "SP_BORD_U": 0})
        t = info["timing"]
        self.assertEqual(t["PixelDwellTime"], {"value": 16, "unit": None, "seconds": None})
        self.assertAlmostEqual(t["PixelIntervalTime"]["seconds"], .00003)
        self.assertAlmostEqual(t["LineIntervalTime"]["seconds"], .003)
        self.assertEqual(t["FrameIntervalTime"]["seconds"], 2)
        self.assertEqual(t["TimeSeriesIntervalTime"]["value"], 0)
        self.assertEqual(info["integrated_frames"], 4)
        self.assertEqual(info["set_settings"], {"SP_PIX_T": 3.1e-6, "SP_BORD_U": 0})
        self.assertIsNone(info["padding"])
        self.assertEqual(info["warnings"], [])
        self.assertTrue(all(set(r) == {"label", "source", "value"} and
                            all(isinstance(v, str) for v in r.values()) for r in info["rows"]))

    def test_malformed_supplemental_fields_and_free_text(self):
        info = self.info("""
            <PixelDwellTime unit="s" Unit="ms">1</PixelDwellTime>
            <FrameIntervalTime Unit="DoNotCopy">2</FrameIntervalTime>
            <IntegratedFrameCount>-1</IntegratedFrameCount>
            <PixelIntervalTime>NaN</PixelIntervalTime>
            <LineIntervalTime>5</LineIntervalTime><LineIntervalTime>5</LineIntervalTime>
            <Comment>DoNotCopy</Comment><DateTimeStamp>DoNotCopy</DateTimeStamp>
        """, {"SP_IMG_X": 2.1, "SP_MODE": -1, "SP_UNKNOWN": "DoNotCopy"})
        self.assertEqual(set(info["timing"]), {"PixelDwellTime", "FrameIntervalTime"})
        self.assertTrue(all(t["seconds"] is None for t in info["timing"].values()))
        self.assertIsNone(info["integrated_frames"])
        self.assertEqual(info["set_settings"], {})
        self.assertEqual(len(info["warnings"]), 7)
        self.assertNotIn("DoNotCopy", json.dumps(info, allow_nan=False))

    def test_bh_envelope_extended_allowlist_and_raw_preservation(self):
        xml = b"""<Image><DataType>TDFlimData</DataType>
            <IssImageSettings><FrameScanPlane>XY</FrameScanPlane></IssImageSettings>
            <Dimensions><FrameWidth>2</FrameWidth><FrameHeight>1</FrameHeight>
            <TimeSeriesCount>2</TimeSeriesCount><ChannelCount>1</ChannelCount></Dimensions>
            <PhotonCountingSettings><AdcResolution>3</AdcResolution>
            <TacTimeRange>12</TacTimeRange></PhotonCountingSettings>
            <PixelDwellTime>11</PixelDwellTime></Image>"""
        side = b"""*SETUP
#SP [SP_IMG_X,I,29]
#SP [SP_IMG_Y,I,1]
#SP [SP_MODE,I,3]
#SP [SP_PIX_T,F,8.25E-5]
#SP [SP_PIX_CLK,U,0]
#SP [SP_EPX_DIV,I,3]
#SP [SP_FLB_X,I,5]
#SP [SP_FLB_Y,I,7]
#SP [SP_BORD_U,I,8]
#SP [SP_BORD_L,I,9]
#SP [SP_FIF_TYP,I,6]
#SP [SP_MTCLK,U,4]
#SP [SP_NOISE,I,111]
#PR [SP_IMG_X,I,12]
#SP [SP_OTHER,S,DoNotCopy]
*END
"""
        header = bytearray(42)
        struct.pack_into("<iH", header, 8, 42, len(side))
        struct.pack_into("<H", header, 32, 0x5555)
        checksum = (0x55AA - sum(struct.unpack("<21H", header))) & 0xFFFF
        struct.pack_into("<H", header, 40, checksum)
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "example.tdflim"
            with zipfile.ZipFile(path, "w") as z:
                z.writestr("dataProps/Core.xml", xml)
                z.writestr("data/PrimaryDecayData.bin", struct.pack("<12H", *range(12)))
            ref = load_dataset(path, series=1)
            bh = path.with_suffix(".set")
            bh.write_bytes(header + side)
            self.assertEqual(set(read_set(bh)), EXTRA_SET_PARAMS | {"SP_IMG_X", "SP_IMG_Y"})
            ds = load_dataset(bh, series=1)
            self.assertEqual(ds.counts.tolist(), ref.counts.tolist())
            self.assertEqual(ds.time_ns.tolist(), [0., 4., 8.])
            self.assertTrue(any("SP_IMG_X" in w for w in ds.metadata["warnings"]))
            acq = ds.metadata["acquisition"]
            self.assertEqual(acq["axes"]["layout"], "XYt")
            self.assertTrue(acq["axes"]["plane_declared"])
            self.assertEqual(acq["axes"]["record_shape"], [2, 1, 1, 2, 3])
            self.assertEqual(acq["axes"]["series"], 1)
            self.assertEqual(acq["set_settings"]["SP_IMG_X"], 29)
            self.assertEqual(acq["set_settings"]["SP_FLB_X"], 5)
            self.assertIsNone(acq["timing"]["PixelDwellTime"]["seconds"])
            self.assertIsNone(acq["padding"])
            self.assertNotIn("DoNotCopy", json.dumps(ds.metadata, allow_nan=False))
            bh.write_bytes(b"#SP [SP_FLB_X,I,1]\n#SP [SP_FLB_X,I,2]\n")
            with self.assertRaises(FormatError):
                read_set(bh)


if __name__ == "__main__":
    unittest.main()
