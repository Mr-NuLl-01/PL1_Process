"""Whitelisted acquisition settings and logical axes, not a TTTR decoder.

See docs/acquisition.md for the evidence and limitations of field names.
The reader validates the binary record layout before calling this module.
No value extracted here alters the array, TCSPC time axis or fit.
"""
from __future__ import annotations

import math
import operator
from collections.abc import Mapping
from xml.etree import ElementTree as ET

EXTRA_SET_PARAMS = frozenset({
    "SP_MODE", "SP_PIX_T", "SP_PIX_CLK", "SP_EPX_DIV",
    "SP_FLB_X", "SP_FLB_Y", "SP_BORD_U", "SP_BORD_L",
    "SP_FIF_TYP", "SP_MTCLK",
})

# Names describe acquisition axes; these are NOT byte/stride specifications.
_LAYOUTS = frozenset({"XY", "XYF", "XYZ", "XZY", "t", "Xt", "XYt", "XZt"})
_TIMES = {
    "PixelDwellTime": "像素驻留时间",
    "PixelIntervalTime": "像素间隔",
    "LineIntervalTime": "行间隔",
    "FrameIntervalTime": "帧间隔",
    "TimeSeries/TimeSeriesIntervalTime": "序列间隔",
}
_UNITS = {"s": 1., "ms": 1e-3, "µs": 1e-6, "us": 1e-6, "μs": 1e-6, "ns": 1e-9, "ps": 1e-12}


def axis_contract(layout: str, sizes: Mapping[str, int]) -> dict:
    """Validate explicit *logical* axes without guessing any storage order.

    'F' is a storage ordinal, not a calibrated depth or timestamp.
    't' indexes acquisitions, never TCSPC bins. Channels and histogram bins
    are orthogonal to this descriptor. Reserved layouts are metadata only.
    """
    if layout not in _LAYOUTS or set(sizes) != set(layout):
        raise ValueError("轴名称与布局不符。")
    lengths = {}
    for name in layout:
        value = sizes[name]
        try:
            length = operator.index(value)
        except TypeError as exc:
            raise ValueError("轴长度必须为正整数。") from exc
        if isinstance(value, bool) or length < 1:
            raise ValueError("轴长度必须为正整数。")
        lengths[name] = length
    return {"layout": layout, "sizes": lengths, "reader_supported": layout in {"XY", "XYt", "XYF"}}


def _optional_number(root: ET.Element, key: str, warnings: list[str], *, count=False):
    nodes = root.findall(key)
    if not nodes:
        return None
    try:
        if len(nodes) != 1 or len(nodes[0]):
            raise ValueError
        text = (nodes[0].text or "").strip()
        value = int(text) if count else float(text)
        if not math.isfinite(value) or value < (1 if count else 0):
            raise ValueError
    except (ValueError, OverflowError):
        warnings.append(f"Core.xml 的 {key} 无效或重复，未采用。")
        return None
    if count:
        return value
    units = {v.strip() for k, v in nodes[0].attrib.items() if k in ("unit", "Unit")}
    unit = next(iter(units)) if len(units) == 1 else None
    if unit not in _UNITS:
        if units:
            warnings.append(f"{key} 单位不明或冲突，仅展示原值。")
        unit = None
    seconds = value * _UNITS[unit] if unit else None
    return {"value": value, "unit": unit, "seconds": seconds}


def acquisition_info(root: ET.Element, setup: Mapping[str, int | float], *,
                     shape: tuple[int, int, int, int, int], series: int,
                     frame: int = 0, frame_count: int = 1) -> dict:
    """Summarize a parsed XY/XYt/XYF record and optional B&H SET for UI and JSON.

    Pass the namespace-stripped Core.xml, output of reader.read_set (or {}),
    validated (T,C,Y,X,H), separate frame count and zero-based indices.
    """
    nt, nc, ny, nx, nh = map(operator.index, shape)
    series = operator.index(series)
    frame, nf = operator.index(frame), operator.index(frame_count)
    if min(nt, nc, ny, nx, nh, nf) < 1 or not 0 <= series < nt or not 0 <= frame < nf:
        raise ValueError("记录维度、帧或时间序号无效。")
    plane = root.findtext("IssImageSettings/FrameScanPlane")
    if plane is not None and plane.strip().upper() != "XY":
        raise ValueError("当前读取器只接收已验证的 XY 平面。")
    if nf > 1:
        if nt != 1 or nc != 1 or plane is None:
            raise ValueError("多帧数据要求已声明 XY、单时刻和单通道。")
        axes = axis_contract("XYF", {"X": nx, "Y": ny, "F": nf})
        axes.update(record_order="FYXH", record_shape=[nf, ny, nx, nh])
    else:
        axes = (axis_contract("XYt", {"X": nx, "Y": ny, "t": nt})
                if nt > 1 else axis_contract("XY", {"X": nx, "Y": ny}))
        axes.update(record_order="TCYXH", record_shape=[nt, nc, ny, nx, nh])
    axes.update(plane_declared=plane is not None, loaded_order="CYXH", series=series,
                frame=frame, frame_count=nf)
    rows = []
    warnings: list[str] = []

    def row(label, value, source):
        rows.append({"label": label, "value": str(value), "source": source})

    note = "" if axes["plane_declared"] else "（未声明平面，按 XY 读取）"
    row("解码布局", f"{axes['layout']} · {nx} × {ny} · 时刻 {series+1}/{nt}{note}",
        "Core.xml · Dimensions")
    if nf > 1:
        row("所选帧 / 存储帧数", f"{frame+1} / {nf}（不累加）", "Core.xml · Dimensions/FrameCount")
    integrated = _optional_number(root, "IntegratedFrameCount", warnings, count=True)
    if integrated is not None:
        row("积分帧数", integrated, "Core.xml · IntegratedFrameCount")
    timing = {}
    for path, label in _TIMES.items():
        info = _optional_number(root, path, warnings)
        if info is not None:
            tag = path.split("/")[-1]
            timing[tag] = info
            unit = info["unit"] or "（单位未确认）"
            row(label, f"{info['value']:.10g} {unit}", "Core.xml · " + tag)

    # Only settings. The equipment may not have used these registers in the
    # active acquisition mode. Never subtract borders/flybacks from the raster.
    groups = (
        ("图像尺寸 X / Y", "SP_IMG_X", "SP_IMG_Y"),
        ("扫描设置 X / Y", "SP_SCAN_X", "SP_SCAN_Y"),
        ("回扫设置 X / Y", "SP_FLB_X", "SP_FLB_Y"),
        ("边界设置 上 / 左", "SP_BORD_U", "SP_BORD_L"),
        ("模式 / FIFO 类型码", "SP_MODE", "SP_FIF_TYP"),
        ("像素时钟码 / 外部分频", "SP_PIX_CLK", "SP_EPX_DIV"),
        ("宏时钟设置码", "SP_MTCLK"),
        ("像素时间设置原值（非实测驻留）", "SP_PIX_T"),
    )
    settings = {}
    for label, *keys in groups:
        for key in keys:
            if key not in setup:
                continue
            value = setup[key]
            if type(value) not in (int, float) or not math.isfinite(value) or value < 0:
                warnings.append(f"SET 的 {key} 无效，未展示。")
                continue
            if key != "SP_PIX_T" and int(value) != value:
                warnings.append(f"SET 的 {key} 不是整数，未展示。")
                continue
            settings[key] = value if key == "SP_PIX_T" else int(value)
        if any(key in settings for key in keys):
            row(label, " / ".join(str(settings.get(k, "—")) for k in keys),
                "SET · " + " / ".join(keys))
    if any(k in settings for k in ("SP_FLB_X", "SP_FLB_Y", "SP_BORD_L", "SP_BORD_U")):
        row("实际填充", "未确认；不按回扫或边界设置裁切", "SET · 模式相关")
    return {"axes": axes, "timing": timing, "integrated_frames": integrated,
            "set_settings": settings, "padding": None, "rows": rows, "warnings": warnings}
