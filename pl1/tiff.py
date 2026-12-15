"""Read externally exported numerical TIFF planes, without inventing time data."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError

from .exports import _pitch

KINDS = {"intensity": ("tiff_intensity", "Intensity", "a.u."),
         "lifetime": ("tiff_lifetime", "Lifetime", "ns"),
         "generic": ("tiff_values", "Numeric TIFF", "")}
_SUFFIXES = {".tif", ".tiff"}
_MODES = {"1", "L", "I", "I;16", "I;16B", "I;16L", "I;16N", "F"}
MAX_PLANE_PIXELS = 4096 * 4096


@dataclass(frozen=True)
class TiffPlane:
    values: np.ndarray
    metadata: dict
    kind: str

    @property
    def pixel_size_um(self):
        return self.metadata["pixel_size_um"]


def _single(tag, default):
    if tag is None:
        return default
    if isinstance(tag, (list, tuple)):
        if len(tag) != 1:
            return None
        return tag[0]
    return tag


def _pl1_metadata(image):
    # TIFF resolution tags are often image-printing DPI, not microscope
    # calibration. Only accept declared, shape-matched PL1 acquisition units.
    desc = image.tag_v2.get(270)
    if not isinstance(desc, str) or len(desc) > 4096:
        return {}
    try:
        data = json.loads(desc.strip("\0"))
        if data.get("schema") != "PL1-map/1" or data.get("order") != "YX" \
                or data.get("origin") != "top-left":
            return {}
        if [data.get("columns"), data.get("rows")] != list(image.size):
            return {}
        unit = data.get("units", "")
        if not isinstance(unit, str) or len(unit) > 24 or any(ord(c) < 32 for c in unit):
            unit = ""
        try:
            pitch = _pitch(data.get("pixel_size_um"))
        except (TypeError, ValueError, OverflowError):
            pitch = None
        return dict(unit=unit, pixel_size_um=pitch, normalized=data.get("normalized") is True)
    except (TypeError, ValueError, AttributeError, RecursionError):
        return {}


def read_plane(path: Path | str, kind: str = "generic") -> TiffPlane:
    """Read one native scalar YX plane; never rotate, scale, RGB-convert, or fit."""
    if kind not in KINDS:
        raise ValueError("TIFF 类型应为光强、寿命或通用数值。")
    try:
        with Image.open(path, formats=["TIFF"]) as image:
            tags = image.tag_v2
            if image.size[0] * image.size[1] > MAX_PLANE_PIXELS:
                raise ValueError("数值 TIFF 超出 1,677 万像素，请在本地分块后导入。")
            if image.mode not in _MODES or image.n_frames != 1 or _single(tags.get(277), 1) != 1:
                raise ValueError("请选择单页、单通道数值 TIFF。RGB 或时间序列不能作为一幅结果图导入。")
            if _single(tags.get(274), 1) != 1:
                raise ValueError("该 TIFF 不是左上原点。请先确认在采集软件中按左上方向导出。")
            bits = _single(tags.get(258), 1)
            sample = _single(tags.get(339), 1)
            if bits not in (1, 8, 16, 32) or sample not in (1, 2, 3):
                raise ValueError("当前支持 1/8/16/32 位的单通道 TIFF；请将其他位深转为 float32。")
            # WhiteIsZero encodes a visual inversion in TIFF readers such
            # as Pillow. Restore original stored samples for integer planes.
            white_zero = _single(tags.get(262), 1) == 0
            if white_zero and bits > 8:
                raise ValueError("WhiteIsZero 高位深 TIFF 的数值需先在原软件确认方向并另存为 BlackIsZero。")
            calibration = _pl1_metadata(image)
            vals = np.asarray(image)
            if bits == 32 and sample == 1 and vals.dtype == np.dtype("int32"):
                vals = vals.view("uint32")  # Pillow native I reuses signed int32.
            if white_zero:
                vals = ((1 << bits) - 1) - vals.astype(np.uint8)
            arr = np.array(vals, dtype=np.float64, copy=True)
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取此 TIFF，请检查位深、格式与完整性。") from exc
    if not np.isfinite(arr).any():
        raise ValueError("TIFF 中没有有限数值。")
    arr[~np.isfinite(arr)] = np.nan
    arr.flags.writeable = False
    default_unit = KINDS[kind][2]
    unit = calibration.get("unit", default_unit) if kind == "generic" or calibration.get("normalized") else default_unit
    meta = dict(
        series=0, series_count=1, synthetic=False, file_version=None,
        set_parameters={}, active_bins=None, bounds_um=None,
        pixel_size_um=calibration.get("pixel_size_um"), bit_depth=int(bits),
        sample_format={1: "unsigned", 2: "signed", 3: "float"}[sample],
        unit=unit, source_unit=calibration.get("unit", ""), normalized_from_source=calibration.get("normalized", False),
        warnings=[],
    )
    return TiffPlane(arr, meta, kind)


class TiffAnalysis:
    has_trace = False
    channel = 0
    channels = ["TIFF"]
    n = 0
    counts = None

    def __init__(self, plane: TiffPlane):
        self.plane = plane
        self.dataset = plane  # workspace duck type: metadata only
        self.height, self.width = plane.values.shape
        self.native = {KINDS[plane.kind][0]: plane.values}

    @property
    def phasor_block(self):
        """Only an explicitly identified, unscaled lifetime has meaning here."""
        if self.plane.kind != "lifetime":
            return "此图不是已确认的寿命图。请用「寿命 · Lifetime (ns)」打开寿命数值 TIFF。"
        if self.plane.metadata["normalized_from_source"]:
            return "这幅 TIFF 已归一化。请改用未归一化、单位为 ns 的寿命图。"
        source_unit = self.plane.metadata.get("source_unit", "")
        if source_unit and source_unit.strip().lower() != "ns":
            return "TIFF 内的原始单位不是 ns，请先确认并换算寿命后再打开。"
        return ""

    def describe(self):
        from .analysis import metric

        key = next(iter(self.native))
        return dict(
            source_kind="tiff", has_trace=False, tiff_kind=self.plane.kind,
            phasor_block=self.phasor_block,
            channel=0, channels=self.channels, height=self.height, width=self.width,
            n=0, dt=None, peak=None, total=None, meta=self.plane.metadata,
            defaults={}, resolutions=[], native=[{**metric(key), "units": self.plane.metadata["unit"]}],
        )

    def metric(self, key):
        from .analysis import metric

        value = metric(key)
        origin = key.split("__")[-1]
        if origin in self.native:
            value["units"] = self.plane.metadata["unit"]
        return value


def open_source(path, sidecar=None, *, series=0, frame=0, kind="generic"):
    """Source dispatch is explicit and shared by GUI/CLI."""
    if Path(path).suffix.lower() in _SUFFIXES:
        if sidecar is not None or series or frame:
            raise ValueError("静态数值 TIFF 不含配套 SET、时间序列或可选帧。")
        return TiffAnalysis(read_plane(path, kind))
    from .analysis import Analysis
    from .reader import load_dataset
    return Analysis(load_dataset(path, sidecar, series=series, frame=frame))
