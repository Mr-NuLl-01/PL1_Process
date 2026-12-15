"""Generate two deterministic, entirely synthetic ISS-layout test datasets.

There is no source acquisition, image template, or vendor software dependency.
The companion SET is a simulation fixture, never an instrument configuration.
"""
from __future__ import annotations

import argparse
import io
import math
import struct
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np


def _simulation(dual: bool):
    """Ideal pulsed exponentials with a constant dark rate and Poisson noise."""
    rng = np.random.default_rng(72144 if dual else 1729)
    ny, nx = (64, 80) if dual else (72, 96)
    y, x = np.mgrid[:ny, :nx].astype(np.float64)
    x = (x + 0.5 - nx / 2) / (ny / 2)
    y = (y + 0.5 - ny / 2) / (ny / 2)
    bins = 256
    bin_ns = 0.125
    if dual:
        # A polycrystalline mosaic. Its boundaries and grain interiors have
        # complementary brightness in the two independent detector channels.
        d2 = np.stack([
            (x - cx)**2 + (y - cy)**2 for cx, cy in
            rng.uniform((-1.29, -1.05), (1.29, 1.05), (48, 2))
        ])
        owner = d2.argmin(axis=0)
        near, second = np.sqrt(np.partition(d2, 1, axis=0)[:2])
        edge = np.exp(-((second - near) / 0.045)**2)
        material = rng.uniform(0.0, 1.0, len(d2))[owner]
        brightness = np.stack([
            1600 + 6400 * material * (1 - 0.8 * edge),
            1200 + 7600 * (0.22 * (1 - material) + 0.78 * edge),
        ])
        fast = np.stack([0.95 + 0.38 * edge, 0.68 + 0.48 * material])
        slow = np.stack([4.2 + 2.0 * material, 5.8 + 1.1 * edge])
        tau = np.stack((fast, slow), axis=-1)
        fraction = np.stack([0.31 + 0.43 * edge, 0.33 + 0.43 * material])
        weights = np.stack((fraction, 1.0 - fraction), axis=-1)
        arrival = np.array([18, 31])
    else:
        # A two-arm spiral, knots and an oblique annulus. Rectangular dimensions
        # and an asymmetric fiducial make axis/transpose errors visible.
        r = np.hypot(x + 0.23 * y, 1.18 * y)
        phi = np.arctan2(1.18 * y, x + 0.23 * y)
        arm = np.exp(-8 * np.sin(phi + 5.9 * r - 0.43)**2) * np.exp(-(r / 0.91)**4)
        ring = np.exp(-((r - 0.89) / 0.028)**2)
        knots = np.zeros_like(x)
        for angle, rad, width in zip([0.15, 1.4, 3.93, 5.15], [0.89, 0.45, 0.73, 1.12],
                                     [0.051, 0.11, 0.088, 0.045]):
            e2 = ((x + 0.23 * y - rad * math.cos(angle))**2 +
                  (1.18 * y - rad * math.sin(angle))**2)
            knots += np.exp(-e2 / width**2)
        glow = np.exp(-(r / 0.85)**2)
        core = np.exp(-(r / 0.17)**2)
        brightness = (110 + 1000 * glow + 5200 * arm + 1800 * ring +
                      3800 * knots + 2700 * core)[None, ...]
        tau = (1.2 + 3.25 * glow + 0.72 * ring + 0.92 * arm)[None, ..., None]
        weights = np.ones_like(tau)
        arrival = np.array([24])
    background = np.full(len(arrival), 0.065)
    time = np.arange(bins) * bin_ns
    counts = np.empty((*brightness.shape, bins), dtype="<u2")
    amplitudes = np.empty_like(tau)
    for c, start in enumerate(arrival):
        t = time[start:] - time[start]
        signal = np.zeros((ny, nx, t.size))
        for k in range(tau.shape[-1]):
            profile = np.exp(-t / tau[c, ..., k, None])
            amp = brightness[c] * weights[c, ..., k] / profile.sum(axis=-1)
            amplitudes[c, ..., k] = amp
            signal += amp[..., None] * profile
        expected = np.full((ny, nx, bins), background[c])
        expected[..., start:] += signal
        draw = rng.poisson(expected)
        if draw.max() > np.iinfo(counts.dtype).max:
            raise OverflowError("Synthetic photon count exceeds v1 capacity.")
        counts[c] = draw
    truth = {
        "bin_ns": bin_ns, "start_bin": arrival, "background": background,
        "tau_ns": tau.astype("f4"), "amplitude": amplitudes.astype("f4"),
        "tau_alpha_ns": (np.sum(amplitudes * tau, axis=-1) /
                         amplitudes.sum(axis=-1)).astype("f4"),
        "tau_f_ns": (np.sum(amplitudes * tau**2, axis=-1) /
                     np.sum(amplitudes * tau, axis=-1)).astype("f4"),
        "intensity": counts.sum(axis=-1, dtype=np.uint64),
    }
    return counts, truth


def _xml(shape, tac_ns: float) -> bytes:
    channels, height, width, bins = shape
    root = ET.Element("Image")

    def put(parent, key, value):
        ET.SubElement(parent, key).text = str(value)

    put(root, "DataType", "TDFlimData")
    put(root, "PL1Synthetic", "true")
    dims = ET.SubElement(root, "Dimensions")
    for key, value in (
        ("TimeSeriesCount", 1), ("ChannelCount", channels), ("FrameCount", 1),
        ("FrameHeight", height), ("FrameWidth", width)
    ):
        put(dims, key, value)
    bounds = ET.SubElement(root, "Boundary")
    for key, val in (
        ("Top", -height / 4), ("Bottom", height / 4),
        ("Left", -width / 4), ("Right", width / 4),
        ("Width", width / 2), ("Height", height / 2)
    ):
        put(bounds, "Frame" + key, val)
    ids = ET.SubElement(root, "ChannelIds")
    for n in range(channels):
        put(ids, "ChannelId", n)
    put(root, "CoordUnitType", "Micrometer")
    put(root, "PixelDwellTime", 2)
    settings = ET.SubElement(root, "PhotonCountingSettings")
    put(settings, "AdcResolution", bins)
    put(settings, "MacroTimeClockFrequency", round(1e9 / tac_ns))
    put(settings, "TacTimeRange", tac_ns)
    put(ET.SubElement(root, "IssImageSettings"), "FrameScanPlane", "XY")
    return ET.tostring(root, encoding="utf-8", xml_declaration=True)


def _setup(shape, tac_ns: float) -> bytes:
    """Minimal B&H-style setup envelope with no operational device commands."""
    channels, height, width, bins = shape
    info = (b"*IDENTIFICATION\r\n  ID        : \x04SPC Setup Script File\x04\r\n"
            b"  Title     : Synthetic fixture only - do not load on hardware\r\n*END\r\n\r\n")
    settings = {
        "SP_ADC_RE": bins, "SP_TAC_R": tac_ns, "SP_TAC_G": 1,
        "SP_IMG_X": width, "SP_IMG_Y": height, "SP_IMG_RX": channels, "SP_IMG_RY": 1,
    }
    lines = ["*SETUP", "  SYS_PARA_BEGIN:"]
    for key, value in settings.items():
        typ = "F" if key == "SP_TAC_R" else "I"
        lines.append(f"  #SP [{key},{typ},{value}]")
    lines.extend(["  SYS_PARA_END:", "*END", "", ""])
    setup = "\r\n".join(lines).encode("ascii")
    header = bytearray(42)
    struct.pack_into("<hihih", header, 0, 15, 42, len(info), 42 + len(info), len(setup))
    struct.pack_into("<H", header, 32, 0x5555)
    checksum = 0x55AA - sum(struct.unpack_from("<20H", header))
    struct.pack_into("<H", header, 40, checksum & 0xFFFF)
    return bytes(header) + info + setup


def _archive(counts: np.ndarray, tac_ns: float) -> bytes:
    opc = "http://schemas.openxmlformats.org/package/2006"
    types = ET.Element("Types", xmlns=opc + "/content-types")
    for ext, typ in (("xml", "text/xml"), ("bin", "binary/bin"),
                     ("rels", "application/vnd.openxmlformats-package.relationships+xml")):
        ET.SubElement(types, "Default", Extension=ext, ContentType=typ)
    rels = ET.Element("Relationships", xmlns=opc + "/relationships")
    ET.SubElement(rels, "Relationship", Id="Metadata", Target="/dataProps/Core.xml",
                  Type=opc + "/relationships/metadata/core-properties")
    ET.SubElement(rels, "Relationship", Id="Counts", Target="/data/PrimaryDecayData.bin",
                  Type="http://schemas.iss.com/microscopy/2012/relationships/imagedata/td-flim")
    out = io.BytesIO()
    with zipfile.ZipFile(out, "w") as archive:
        members = {
            "dataProps/Core.xml": _xml(counts.shape, tac_ns),
            "data/PrimaryDecayData.bin": counts.tobytes(order="C"),
            "_rels/.rels": ET.tostring(rels, encoding="utf-8", xml_declaration=True),
            "[Content_Types].xml": ET.tostring(types, encoding="utf-8", xml_declaration=True),
        }
        for name, contents in members.items():
            archive.writestr(zipfile.ZipInfo(name), contents, compress_type=zipfile.ZIP_DEFLATED)
    return out.getvalue()


def make_examples(directory: str | Path) -> list[Path]:
    """Write synthetic acquisitions, companion SETs and ground truth, without overwriting."""
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for stem, dual in (("Helix_mono", False), ("Mosaic_dual", True)):
        data, truth = _simulation(dual)
        tac_ns = truth["bin_ns"] * data.shape[-1]
        expected = io.BytesIO()
        np.savez_compressed(expected, **truth)
        raw = folder / (stem + ".iss-tdflim")
        files = {
            raw: _archive(data, tac_ns),
            raw.with_suffix(".set"): _setup(data.shape, tac_ns),
            raw.with_suffix(".truth.npz"): expected.getvalue(),
        }
        for path, content in files.items():
            if path.exists():
                if path.stat().st_size != len(content) or path.read_bytes() != content:
                    raise FileExistsError(f"保留现有文件，请改选空目录：{path.name}")
            else:
                with path.open("xb") as stream:
                    stream.write(content)
        paths.append(raw)
    return paths


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("directory", type=Path, nargs="?", default=Path("examples"))
    for example in make_examples(cli.parse_args().directory):
        print(example)
