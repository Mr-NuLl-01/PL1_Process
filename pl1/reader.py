"""Read one plane of an ISS time-domain FLIM acquisition, never a screenshot.

Only numeric fields needed for interpretation are retained. The XML, ZIP
members, paths in the SET, operator and free-form comments are not exported.
See docs/format.md for layout, sources, conventions and scope.
"""
from __future__ import annotations

import math
import operator
import re
import struct
import zipfile
import zlib
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree as ET

import numpy as np

from .acquisition import EXTRA_SET_PARAMS, acquisition_info

_RAW = (".iss-tdflim", ".tdflim")
_MAX_XML = 2 << 20
_MAX_SETUP = 8 << 20
_MAX_PLANE = 2 << 30
_MAX_PIXELS = 4096 * 4096  # derived maps can dwarf a short histogram
_MAX_PAYLOAD = 32 << 30
_CHUNK = 4 << 20
_PARAMS = {
    "SP_ADC_RE", "SP_TAC_R", "SP_TAC_G", "SP_TAC_OF", "SP_TAC_LL",
    "SP_TAC_LH", "SP_IMG_X", "SP_IMG_Y", "SP_SCAN_X", "SP_SCAN_Y",
    "SP_IMG_RX", "SP_IMG_RY", "SP_SCAN_RX", "SP_SCAN_RY", "SP_SYN_FD",
}
_PARAMS.update(EXTRA_SET_PARAMS)
_LINE = re.compile(rb"\s*#SP\s*\[\s*(SP_\w+)\s*,\s*([IUF])\s*,\s*([^,\]]+)\s*\]\s*")


class FormatError(ValueError):
    """Unsupported or inconsistent acquisition data."""


@dataclass
class Dataset:
    """One XY plane. Series, frame, channel and spatial indices are zero based."""

    counts: np.ndarray  # C,Y,X,H; original integer counts
    time_ns: np.ndarray  # H; left edges, not bin centers
    bin_ns: float
    channel_names: list[str]
    metadata: dict
    preview_ns: np.ndarray | None = None  # optional v2 display field, never a fit

    def intensity(self, channel: int) -> np.ndarray:
        """Full microtime photon sum (Y,X), not a display-normalized image."""
        c = operator.index(channel)
        if not 0 <= c < self.counts.shape[0]:
            raise IndexError("通道索引越界")
        return self.counts[c].sum(axis=-1, dtype=np.uint64)


def _companion(path: Path, suffixes: tuple[str, ...]) -> Path | None:
    names = {(path.stem + ext).casefold() for ext in suffixes}
    matches = [p for p in path.parent.iterdir() if p.name.casefold() in names and p.is_file()]
    if len(matches) > 1:
        raise FormatError("存在多个同名候选文件，请分开存放或明确选择文件。")
    return matches[0] if matches else None


def read_set(path: str | Path) -> dict[str, float | int]:
    """Read allow-listed SPC setup parameters from a B&H envelope or text."""
    with Path(path).open("rb") as handle:
        raw = handle.read(_MAX_SETUP + 1)
    if len(raw) > _MAX_SETUP:
        raise FormatError("SET 超过 8 MiB。")
    if len(raw) >= 42 and raw[32:34] == b"\x55\x55":
        if sum(struct.unpack_from("<21H", raw)) & 0xFFFF != 0x55AA:
            raise FormatError("SET 文件头校验失败。")
        offset, length = struct.unpack_from("<iH", raw, 8)
        if offset < 42 or length == 0 or offset + length > len(raw):
            raise FormatError("SET 设置区间错误或文件被截断。")
        raw = raw[offset:offset + length]
        if not raw.startswith(b"*SETUP") or b"*END" not in raw:
            raise FormatError("SET 设置块不完整。")
    elif b"\x00" in raw:
        raise FormatError("无法识别的二进制 SET 文件头。")
    params = {}
    for line in raw.splitlines():
        match = _LINE.fullmatch(line)
        if match is None:
            continue
        tag, kind, value = match.groups()
        key = tag.decode("ascii")
        if key not in _PARAMS:
            continue
        try:
            number = float(value) if kind == b"F" else int(value)
            if not math.isfinite(number):
                raise ValueError
        except (ValueError, OverflowError) as exc:
            raise FormatError(f"SET 参数 {key} 无效。") from exc
        if key in params and params[key] != number:
            raise FormatError(f"SET 参数 {key} 出现冲突。")
        params[key] = number
    if not params:
        raise FormatError("未找到可识别的 SET 光子计数参数。")
    return params


def _member(archive: zipfile.ZipFile, name: str) -> zipfile.ZipInfo:
    matches = [m for m in archive.infolist() if m.filename.casefold() == name.casefold()]
    if len(matches) != 1:
        raise FormatError(f"数据包必须且只能包含一个 {name}。")
    info = matches[0]
    if info.flag_bits & 1 or info.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
        raise FormatError("不支持加密或非 Store/Deflate 压缩方式。")
    return info


def _core(archive: zipfile.ZipFile) -> ET.Element:
    info = _member(archive, "dataProps/Core.xml")
    if info.file_size > _MAX_XML:
        raise FormatError("Core.xml 过大。")
    xml = archive.read(info).decode("utf-8-sig")
    if "<!DOCTYPE" in xml or "<!ENTITY" in xml or "\0" in xml:
        raise FormatError("不支持 XML DTD、实体声明或非 UTF-8 内容。")
    root = ET.fromstring(xml)
    for el in root.iter():
        el.tag = el.tag.rsplit("}", 1)[-1]
    if _text(root, "DataType") != "TDFlimData":
        raise FormatError("数据不是 ISS TDFlimData。")
    return root


def _text(root: ET.Element, key: str, default: str | None = None) -> str:
    elements = root.findall(key)
    if not elements and default is not None:
        return default
    if len(elements) != 1 or not (elements[0].text or "").strip():
        raise FormatError(f"缺少或重复的 XML 字段：{key}")
    return elements[0].text.strip()


def _integer(root: ET.Element, key: str, default: str | None = None) -> int:
    try:
        result = int(_text(root, key, default))
    except ValueError as exc:
        raise FormatError(f"XML 字段 {key} 必须是正整数。") from exc
    if result < 1:
        raise FormatError(f"XML 字段 {key} 必须是正整数。")
    return result


def _number(root: ET.Element, key: str) -> float:
    try:
        result = float(_text(root, key))
    except ValueError as exc:
        raise FormatError(f"XML 字段 {key} 必须是有限实数。") from exc
    if not math.isfinite(result):
        raise FormatError(f"XML 字段 {key} 必须是有限实数。")
    return result


def _spatial(root: ET.Element, width: int, height: int, warnings: list[str]):
    unit = _text(root, "CoordUnitType", "").lower()
    factor = {"micrometer": 1.0, "nanometer": 1e-3, "millimeter": 1e3}.get(unit)
    if not factor:
        return None, None
    try:
        bounds = [
            _number(root, f"Boundary/Frame{side}") * factor
            for side in ("Left", "Top", "Right", "Bottom")
        ]
        x0, y0, x1, y1 = bounds
        step = [abs(x1 - x0) / width, abs(y1 - y0) / height]
        if all(math.isfinite(s) and s > 0 for s in step):
            return step, bounds
    except FormatError:
        pass
    warnings.append("空间边界不完整或无效，使用像素坐标。")
    return None, None


def _read_plane(archive, info, dimensions, version, block):
    """Check the full CRC, retaining one XY block (one frame OR one series)."""
    blocks, nc, ny, nx, nh = dimensions
    dtype = np.dtype("<u2" if version == 1 else "<u4")
    record = nh if version == 1 else nh + 2
    length = nc * ny * nx * record * dtype.itemsize
    if length > _MAX_PLANE or max(blocks * length, info.file_size) > _MAX_PAYLOAD:
        raise FormatError("单平面数据超过 2 GiB 或解压总量超过 32 GiB，请拆分采集文件。")
    if ny * nx > _MAX_PIXELS:
        raise FormatError("单平面超过 1,677 万像素，请分块后再导入。")
    if blocks * length != info.file_size:
        raise FormatError(f"计数区长度不符：需要 {blocks * length} 字节，实际 {info.file_size}。")
    pixels = np.empty((nc, ny, nx, record), dtype=dtype)
    view = memoryview(pixels).cast("B")
    first = block * length
    end = first + length
    done = 0
    with archive.open(info) as handle:
        while done < info.file_size:
            block = handle.read(min(_CHUNK, info.file_size - done))
            if not block:
                raise FormatError("计数区被截断。")
            lo, hi = max(done, first), min(done + len(block), end)
            if lo < hi:
                view[lo-first:hi-first] = block[lo-done:hi-done]
            done += len(block)
    pixels.flags.writeable = False
    if version == 1:
        return pixels, None
    if pixels[..., nh].any():
        raise FormatError("无法识别的 v2 像素记录：保留字非零。")
    return pixels[..., :nh], pixels[..., -1].view("<f4")


def _active_bins(counts, setup):
    """Suggest a reversed TAC acceptance gate only with direct count evidence.

    Zeros alone are not evidence of electronic gating. Require a matching SET
    resolution, both TAC limits, zero exterior counts and occupied edge bins
    in every channel. No photon bins are removed from the dataset.
    """
    n = counts.shape[-1]
    if setup.get("SP_ADC_RE") != n:
        return None
    low, high = setup.get("SP_TAC_LL", -1), setup.get("SP_TAC_LH", -1)
    if not 0 <= low < high <= 100:
        return None
    left = round(n * (1 - high / 100))
    right = round(n * (1 - low / 100))
    if right - left < 16 or (left == 0 and right == n):
        return None
    if counts[..., :left].any() or counts[..., right:].any():
        return None
    if not all(counts[..., i].any(axis=(1, 2)).all() for i in (left, right - 1)):
        return None
    return [left, right]


def _occupied_span(counts):
    """Strong, synchronous edge discontinuities are a hint, not a mask.

    Without an independently confirmed SET never change the acquisition
    window or silently remove a zero. Only suggest a fit cutoff when every
    detector has an abrupt end: eight or more all-zero bins adjacent to
    eight independently populated bins (>=10 photons each across the plane).
    A late event in any channel prevents shortening past it. A dark detector
    or a sparse, gradually fading edge gives no suggestion.
    """
    n = counts.shape[-1]
    if n < 32:
        return None
    # Only sum full images missing a confirmed SET and having at least one
    # all-zero edge. Use the union, never the intersection, of occupied bins.
    if counts[..., :8].any() and counts[..., -8:].any():
        return None
    hist = counts.sum(axis=(1, 2), dtype=np.float64)
    indices = np.flatnonzero(hist.any(axis=0))
    if indices.size < 16:
        return None
    lo, hi = int(indices[0]), int(indices[-1]) + 1
    if lo < 8 or not (hist[:, lo:lo+8] >= 10).all():
        lo = 0
    if n - hi < 8 or not (hist[:, hi-8:hi] >= 10).all():
        hi = n
    return None if (lo == 0 and hi == n) else [lo, hi]


def _index(value, name):
    if not isinstance(value, (bool, np.bool_)):
        try:
            return operator.index(value)
        except TypeError:
            pass
    raise FormatError(f"{name}索引必须是从 0 开始的整数。")


def _open(archive, series, frame, setup, warnings):
    root = _core(archive)
    version = 1 if root.find("FileVersion") is None else _integer(root, "FileVersion/iVersionNumber")
    if version not in (1, 2):
        raise FormatError(f"不支持的 TDFlim 版本：{version}")
    nf = _integer(root, "Dimensions/FrameCount", "1")
    plane_key = "IssImageSettings/FrameScanPlane"
    if _text(root, plane_key, "XY").upper() != "XY":
        raise FormatError("当前仅支持 XY 平面。")
    if any(len(node) or (node.text or "").strip() or node.attrib
           for node in root.findall("ExtraDimensions")):
        raise FormatError("含有未解析的额外维度，请导出单平面数据。")
    nt, nc, ny, nx = (
        _integer(root, f"Dimensions/{key}")
        for key in ("TimeSeriesCount", "ChannelCount", "FrameHeight", "FrameWidth")
    )
    nh = _integer(root, "PhotonCountingSettings/AdcResolution")
    if not 2 <= nh <= 1_048_576 or nc > 256:
        raise FormatError("不支持该 ADC 分辨率或通道数。")
    if not 0 <= series < nt:
        raise FormatError(f"时间序列索引应为 0 到 {nt - 1}。")
    if not 0 <= frame < nf:
        raise FormatError(f"帧索引应为 0 到 {nf - 1}。")
    if nf > 1:
        # Only this frame-major layout has independent pixel-for-pixel
        # confirmation. Length alone cannot tell F,C,T permutations apart.
        fields = {"TimeSeriesCount", "ChannelCount", "FrameCount", "FrameHeight", "FrameWidth"}
        if (version != 1 or nt != 1 or nc != 1 or root.find(plane_key) is None
                or len(root.findall("Dimensions")) != 1
                or any(e.tag not in fields or len(e) for e in root.findall("Dimensions/*"))):
            raise FormatError("多帧仅支持明确标注 XY 的 v1 单时刻、单通道数据；不猜测额外轴的顺序。")
        warnings.append(f"当前为第 {frame+1}/{nf} 帧，只分析这一帧。帧号是存储次序，不代表 Z 坐标或时间。")
    if nt > 1:
        warnings.append(f"仅读取时间序列 {series+1}/{nt}，不累加其他时刻。")
    tac = _number(root, "PhotonCountingSettings/TacTimeRange")
    dt = tac / nh
    if dt <= 0:
        raise FormatError("TAC 时间范围必须大于零。")
    macro_key = "PhotonCountingSettings/MacroTimeClockFrequency"
    macro = _number(root, macro_key) if root.find(macro_key) is not None else None
    ids = list(range(nc))
    if root.find("ChannelIds") is not None:
        try:
            ids = [int(el.text or "") for el in root.findall("ChannelIds/ChannelId")]
        except ValueError as exc:
            raise FormatError("无法读出通道编号。") from exc
        if len(ids) != nc or len(set(ids)) != nc or min(ids) < 0:
            raise FormatError("通道编号与通道数量不一致，或有重复编号。")
    names = [f"Ch {i + 1}" for i in ids]
    pixels, bounds = _spatial(root, nx, ny, warnings)
    warnings_before_set = len(warnings)
    for key, expected in (("SP_IMG_X", nx), ("SP_IMG_Y", ny), ("SP_ADC_RE", nh)):
        if key in setup and setup[key] != expected:
            warnings.append(f"SET 中 {key} 与主文件不同，按 Core.xml 读取。")
    if "SP_TAC_R" in setup:
        candidates = [setup["SP_TAC_R"]]
        if setup.get("SP_TAC_G", 0) > 0:
            candidates.append(setup["SP_TAC_R"] / setup["SP_TAC_G"])
        if not any(math.isclose(tac, value, rel_tol=1e-4) for value in candidates):
            warnings.append("SET 的 TAC 范围与主文件不同，按 Core.xml 读取。")
    info = _member(archive, "data/PrimaryDecayData.bin")
    # One of nt and nf is guaranteed to be one, never infer cross-axis strides.
    blocks, selected = (nf, frame) if nf > 1 else (nt, series)
    counts, preview = _read_plane(archive, info, (blocks, nc, ny, nx, nh), version, selected)
    active = _active_bins(counts, setup) if len(warnings) == warnings_before_set else None
    occupied = _occupied_span(counts) if active is None else None
    if occupied:
        warnings.append(f"各通道边缘出现连续全零道，建议核对 [{occupied[0]}, {occupied[1]})。"
                        "这不是已确认的有效采集区，未自动裁剪或扣除。")
    time_ns = np.arange(nh, dtype=np.float64) * dt
    time_ns.flags.writeable = False
    metadata = {
        "file_version": version, "series": series, "series_count": nt,
        "frame": frame, "frame_count": nf,
        "channel_ids": ids, "bin_ns": dt, "tac_ns": tac, "macro_clock_hz": macro,
        "pixel_size_um": pixels, "bounds_um": bounds, "set_parameters": setup,
        "active_bins": active, "occupied_span": occupied,
        "acquisition": acquisition_info(root, setup, shape=(nt,nc,ny,nx,nh), series=series,
                                        frame=frame, frame_count=nf),
        "warnings": warnings, "synthetic": root.findtext("PL1Synthetic") == "true",
    }
    return Dataset(counts, time_ns, dt, names, metadata, preview)


def load_dataset(
    path: str | Path, set_path: str | Path | None = None, *, series: int = 0, frame: int = 0
) -> Dataset:
    """Read an ISS archive, optionally cross-checking an adjacent/explicit SET.

    Select a zero-based series or frame (not a depth or an integrated count).
    A SET alone is not an acquisition: passing one resolves a same-stem raw
    file. Missing sidecars are OK. Malformed or mismatched metadata never
    change the shape, channel order or timing taken from the raw file.
    """
    path = Path(path)
    if path.suffix.lower() == ".set":
        if set_path is not None:
            raise FormatError("不要同时指定两个 SET 文件。")
        set_path = path
        path = _companion(path, _RAW)
        if path is None:
            raise FormatError("SET 只含采集设置，未找到同名 .iss-tdflim 或 .tdflim。")
    if path.suffix.lower() not in _RAW:
        raise FormatError("请选择 .iss-tdflim、.tdflim 或配对的 .set 原始数据文件。")
    warnings = []
    setup = {}
    sidecar = Path(set_path) if set_path is not None else _companion(path, (".set",))
    if sidecar is not None:
        try:
            setup = read_set(sidecar)
        except (FormatError, OSError) as exc:
            if set_path is not None:
                raise FormatError(f"无法读取指定 SET：{exc}") from exc
            warnings.append("同名 SET 无法解析，仅按 Core.xml 读取。")
    else:
        warnings.append("未找到同名 SET，仅按 Core.xml 读取。")
    try:
        with zipfile.ZipFile(path) as archive:
            return _open(archive, _index(series, "时间序列"), _index(frame, "帧"), setup, warnings)
    except (zipfile.BadZipFile, ET.ParseError, zlib.error, UnicodeError, EOFError) as exc:
        raise FormatError("无法读取 ISS 容器：请检查 ZIP、CRC、XML 编码或文件完整性。") from exc
