"""Publication figures for PL1: a single layout, PNG or standalone editable SVG.

These are presentation exports; CSV and numeric TIFF retain the actual numbers.
Pitch is (dx, dy) in µm per pixel. Crops are inclusive native pixel indices.
"""
from __future__ import annotations

import base64
import io
import json
import math
import operator
import xml.etree.ElementTree as ET
from functools import lru_cache

import numpy as np
from PIL import Image, ImageDraw, PngImagePlugin

from . import exports
from .analysis import metric

_INK, _LIGHT = "#152334", "#d9e0e6"
_FONT_FAMILY = "DejaVu Sans, Segoe UI, Arial, Microsoft YaHei, Noto Sans CJK SC, sans-serif"
_VECTOR_RUN_LIMIT = 262144  # cap path complexity, never merge unlike data pixels
_SVG_NS = "http://www.w3.org/2000/svg"
_XLINK = "http://www.w3.org/1999/xlink"


def _text(value):
    if not isinstance(value, str) or len(value) > 160:
        raise ValueError("标签应为不超过 160 个字符的文本。")
    if any(ord(c) < 32 or 0xd800 <= ord(c) <= 0xdfff or ord(c) in (0xfffe, 0xffff)
           for c in value):
        raise ValueError("标签不可包含控制字符或换行。")
    return value.strip()


def _positive(value, label):
    if (isinstance(value, (bool, np.bool_)) or
            not isinstance(value, (int, float, np.integer, np.floating)) or
            not math.isfinite(value) or value <= 0):
        raise ValueError(f"{label}应为正的有限数。")
    return float(value)


def _format(fmt, dpi):
    if fmt not in ("png", "svg"):
        raise ValueError("图片格式应为 png 或 svg。")
    if not isinstance(dpi, (int, np.integer)) or not 96 <= dpi <= 600:
        raise ValueError("DPI 应为 96 至 600 的整数。")
    return int(dpi)


@lru_cache(maxsize=36)
def _font(size, bold, cjk, family=None):
    return exports._font(size, bold, cjk, family)


def _face(text, size, bold=False):
    return _font(size, bold, any(ord(c) > 0x2fff for c in text))


def _length(text, size=34, bold=False):
    return math.ceil(_face(text, size, bold).getlength(text))


def _number(x):
    return format(x, ".12g")


def _hex(rgb):
    return "#" + bytes(rgb).hex()


def _svg_data(parent, indices, rgba, x, y, w, h):
    """Group horizontal runs exactly. 256 is missing, 257 is an annotation."""
    ny, nx = indices.shape
    runs = ny + np.count_nonzero(indices[:, 1:] != indices[:, :-1])
    if runs > _VECTOR_RUN_LIMIT:
        # Single lossless native-grid bitmap, not a rasterization of the figure.
        stream = io.BytesIO()
        Image.fromarray(rgba[indices]).save(stream, format="PNG")
        link = "data:image/png;base64," + base64.b64encode(stream.getvalue()).decode("ascii")
        ET.SubElement(parent, "image", {
            "id": "pixels", "x": str(x), "y": str(y), "width": str(w), "height": str(h),
            "preserveAspectRatio": "none", "image-rendering": "optimizeSpeed",
            "style": "image-rendering:pixelated", "xlink:href": link,
        })
        return "lossless-png"
    paths = [[] for _ in range(len(rgba))]
    for row, colors in enumerate(indices):
        start = 0
        for stop in [*(np.flatnonzero(colors[1:] != colors[:-1]) + 1).tolist(), nx]:
            k = colors[start]
            if k != 256:
                paths[k].append(f"M{start},{row}H{stop}v1H{start}Z")
            start = stop
    parent.set("transform", f"translate({x} {y}) scale({_number(w/nx)} {_number(h/ny)})")
    parent.set("shape-rendering", "crispEdges")
    for k, subpaths in enumerate(paths):
        if subpaths:
            ET.SubElement(parent, "path", id="bad-candidates" if k==257 else f"lut-{k}",
                          fill=_hex(rgba[k,:3]), d="".join(subpaths))
    return "vector-runs"


class _Picture:
    """Geometry in layout points (1/300 inch). Text stays editable in SVG."""

    def __init__(self, width, height, fmt, dpi, meta, *, family=None, line_scale=1.):
        self.family = family
        self.line_scale = line_scale
        self.meta = meta
        self.svg = fmt == "svg"
        self.dpi = dpi
        self.factor = 1 if self.svg else dpi / 300
        self.width, self.height = width, height
        if self.svg:
            self.root = ET.Element("svg", {
                "xmlns": _SVG_NS, "xmlns:xlink": _XLINK,
                "viewBox": f"0 0 {width} {height}",
                "width": _number(width / 300 * 25.4) + "mm",
                "height": _number(height / 300 * 25.4) + "mm",
                "font-family": (family+", " if family else "")+_FONT_FAMILY, "fill": _INK,
            })
            self.node = self.root
            self.metadata = ET.SubElement(self.root, "metadata")
        else:
            size = (self.p(width), self.p(height))
            if min(size) < 1 or max(size) > 24000 or size[0] * size[1] > 42_000_000:
                raise ValueError("图片过大，请缩小选区或降低 DPI；可另存为 SVG。")
            self.image = Image.new("RGBA", size, "#ffffff")
            self.draw = ImageDraw.Draw(self.image)

    def p(self, value):
        return math.floor(value * self.factor + .5 + 1e-9)

    def group(self, name):
        if self.svg:
            self.node = ET.SubElement(self.root, "g", id=name)

    def rect(self, x, y, w, h, color):
        if self.svg:
            ET.SubElement(self.node, "rect", x=_number(x), y=_number(y),
                          width=_number(w), height=_number(h), fill=color,
                          **{"shape-rendering": "crispEdges"})
        else:
            left, top = self.p(x), self.p(y)
            self.draw.rectangle((left, top, max(left, self.p(x+w)-1), max(top, self.p(y+h)-1)),
                                fill=color)

    def line(self, x1, y1, x2, y2, color=_INK, width=3):
        width = width*self.line_scale
        if self.svg:
            ET.SubElement(self.node, "line", x1=_number(x1), y1=_number(y1),
                          x2=_number(x2), y2=_number(y2), stroke=color,
                          **{"stroke-width": str(width)})
        else:
            self.draw.line(tuple(self.p(a) for a in (x1, y1, x2, y2)), fill=color,
                           width=max(1, self.p(width)))

    def text(self, x, y, text, size=34, anchor="middle", bold=False, vertical=False,
             halo=False):
        if not text:
            return
        color = "#ffffff" if halo else _INK
        if self.svg:
            attrs = {"font-size": str(size), "text-anchor": anchor, "fill": color,
                     "font-weight": "700" if bold else "400",
                     "transform": f"translate({_number(x)} {_number(y)})" +
                                  (" rotate(-90)" if vertical else ""),
                     "y": _number(.34 * size)}
            if halo:
                attrs.update(stroke="#081220", **{"stroke-width": "6",
                             "stroke-linejoin": "round", "paint-order": "stroke fill"})
            ET.SubElement(self.node, "text", attrs).text = text
            return
        font = _font(max(1, self.p(size)), bold, any(ord(c) > 0x2fff for c in text), self.family)
        if vertical:
            l, t, r, b = font.getbbox(text)
            glyphs = Image.new("RGBA", (r-l+4, b-t+4))
            ImageDraw.Draw(glyphs).text((2-l, 2-t), text, font=font, fill=color)
            glyphs = glyphs.transpose(Image.Transpose.ROTATE_90)
            self.image.alpha_composite(glyphs, (self.p(x)-glyphs.width//2, self.p(y)-glyphs.height//2))
        else:
            anchor = {"start": "l", "middle": "m", "end": "r"}[anchor] + "m"
            self.draw.text((self.p(x), self.p(y)), text, fill=color, font=font, anchor=anchor,
                           stroke_width=max(1, self.p(3)) if halo else 0, stroke_fill="#081220")

    def dot(self, x, y, radius, color):
        if self.svg:
            ET.SubElement(self.node, "circle", cx=_number(x), cy=_number(y),
                          r=_number(radius), fill=color)
        else:
            self.draw.ellipse(tuple(self.p(v) for v in (x-radius, y-radius, x+radius, y+radius)),
                              fill=color)

    def curve(self, points, color, width):
        if len(points) < 2:
            if points:
                self.dot(*points[0], width, color)
            return
        if self.svg:
            coords = " ".join(f"{_number(x)},{_number(y)}" for x, y in points)
            ET.SubElement(self.node, "polyline", points=coords, stroke=color, fill="none",
                          **{"stroke-width": _number(width), "stroke-linejoin": "round"})
        else:
            self.draw.line([(self.p(x), self.p(y)) for x,y in points],
                           fill=color, width=max(1, self.p(width)), joint="curve")

    def map(self, a, lut, box, lo, hi, *, bad_mask=None, bad_color=exports.DEFAULT_BAD_COLOR):
        self.group("map")
        x, y, w, h = box
        good = np.isfinite(a)
        # This is the private float64 copy made by render_map, not the caller's
        # data. Reuse its storage to avoid multiple full TIFF-size temporaries.
        a[~good] = lo
        np.clip(a, lo, hi, out=a)
        a -= lo
        a /= hi - lo
        a *= 255
        a += .5
        indices = a.astype(np.uint16)
        indices[~good] = 256
        colors = np.zeros((258, 4), dtype=np.uint8)
        colors[:256, :3], colors[:256, 3] = lut, 255
        if bad_mask is not None:
            # Mark only after calculating the native palette indices. An
            # excluded estimate can still have a replayable candidate at XY.
            colors[257] = [*bytes.fromhex(bad_color[1:]), 255]
            indices[bad_mask] = 257
            exports.mark_info(self.meta, bad_mask, bad_color)
        if self.svg:
            self.meta["encoding"] = _svg_data(self.node, indices, colors, x, y, w, h)
            self.meta["map_box_xywh"] = list(box)
        else:
            left, top = self.p(x), self.p(y)
            width, height = self.p(x+w)-left, self.p(y+h)-top
            if width < a.shape[1] or height < a.shape[0]:
                raise ValueError("输出网格过小，无法保留所有像素。")
            pixels = Image.fromarray(colors[indices])
            self.image.paste(pixels.resize((width, height), Image.Resampling.NEAREST), (left, top))
            self.meta["encoding"] = "nearest"
            self.meta["map_box_xywh"] = [left, top, width, height]

    def encode(self):
        info = json.dumps(self.meta, ensure_ascii=True, allow_nan=False, separators=(",", ":"))
        if self.svg:
            self.metadata.text = info
            # White margins like PNG; NaN/Inf cells inside the map stay transparent.
            box = self.meta.get("map_box_xywh")
            if box != [0, 0, self.width, self.height]:
                border = f"M0,0H{self.width}V{self.height}H0Z"
                if box:
                    x, y, w, h = box
                    border += f"M{x},{y}h{w}v{h}H{x}Z"
                self.root.insert(1, ET.Element("path", id="paper", fill="#ffffff", d=border,
                                               **{"fill-rule": "evenodd"}))
            return ET.tostring(self.root, encoding="utf-8", xml_declaration=True)
        data = PngImagePlugin.PngInfo()
        data.add_text("PL1", info)
        stream = io.BytesIO()
        self.image.save(stream, format="PNG", pnginfo=data, dpi=(self.dpi, self.dpi))
        return stream.getvalue()


def _auto_title(key, units, normalized):
    m = metric(key)
    name, units = m["title"], units or m["units"]
    if key.startswith("tiff_") and units == "1":
        normalized = True   # e.g. a PL1-exported, already normalized TIFF
    if key in ("intensity", "tiff_intensity"):
        name, units = "Intensity", "a.u."
    elif key in ("tau_amp", "tau_int", "lifetime", "tiff_lifetime"):
        name, units = "Lifetime", "ns"
    if normalized:
        return "Normalized " + name.lower()
    return f"{name} ({units})" if units else name


def _crop(crop, shape):
    ny, nx = shape
    if crop is None:
        return 0, 0, nx-1, ny-1
    try:
        coords = list(crop)
        if any(isinstance(n, (bool, np.bool_)) for n in coords):
            raise ValueError
        x0, y0, x1, y1 = map(operator.index, coords)
    except (TypeError, ValueError) as exc:
        raise ValueError("裁剪范围须为四个整数。") from exc
    if not (0 <= x0 <= x1 < nx and 0 <= y0 <= y1 < ny):
        raise ValueError("裁剪范围超出原图。")
    return x0, y0, x1, y1


def _ticks(start, count, length, pitch, horizontal):
    """Axis labels identify true source pixel centers including crop offset."""
    for n in range(min(6, count), 0, -1):
        indices = np.rint(np.linspace(0, count-1, n)).astype(int) if n > 1 else [count//2]
        pos = [(i+.5) * length / count for i in indices]
        labels = exports._tick_text([(start + int(i)) * pitch for i in indices])
        space = 35 + max(map(_length, labels)) if horizontal else 64
        if n == 1 or all(b-a >= space for a, b in zip(pos, pos[1:])):
            return list(zip(pos, labels))


def _span(a, b, n=5):
    """Drop coincident float ticks rather than printing duplicate labels."""
    values = np.unique(np.linspace(a, b, n))
    return list(zip(values, exports._tick_text(values)))


def _scale(pic, box, fov, scale_um):
    x, y, w, h = box
    if scale_um is None:
        target = .2 * fov
        unit = 10.0 ** math.floor(math.log10(target))
        length = min((unit*k for k in (1, 2, 5, 10)), key=lambda a: abs(a-target))
    else:
        length = _positive(scale_um, "标尺长度")
    width = length / fov * w
    if width < max(4, 4/pic.factor) or width > .9 * w:
        raise ValueError("标尺过短或超出画面。请使用自动标尺或调整标尺长度。")
    label = f"{length:.8g} µm"
    label_w = _length(label, 38, True)
    if h < 110 or w < label_w + 48:
        raise ValueError("选区过窄，标尺文字无法放置。请扩大选区。")
    # Keep a common center when a short bar has a wider label than the bar itself.
    center = x + w - min(46, w*.045) - max(width, label_w)/2
    left, top = center - width/2, y + h - min(56, h*.16) - 13
    pic.group("scale-bar")
    pic.rect(left-3, top-3, width+6, 19, "#081220")
    pic.rect(left, top, width, 13, "#ffffff")
    pic.text(center, top-33, label, 38, bold=True, halo=True)
    scale_box = ([left, top, width, 13] if pic.svg else
                 [pic.p(left), pic.p(top), pic.p(left+width)-pic.p(left),
                  pic.p(top+13)-pic.p(top)])
    pic.meta.update(scale_um=length, scale_box_xywh=scale_box)


def _colorbar(pic, x, y, h, lut, ticks, title, label_width, categories):
    pic.group("colorbar")
    width = 56
    if categories:
        step = h / len(ticks)
        for j, (k, label) in enumerate(ticks):
            i = math.floor((k - ticks[0][0]) / (ticks[-1][0] - ticks[0][0]) * 255 + .5)
            top = y + h - (j+1)*step
            pic.rect(x, top, width, step, _hex(lut[i]))
            pic.text(x+width+28, top+step/2, label, anchor="start")
    else:
        lo, hi = ticks[0][0], ticks[-1][0]
        # The same nearest-LUT quantizer as the map, including half-width ends.
        if pic.svg:
            for i in range(256):
                t0, t1 = max(0, (i-.5)/255), min(1, (i+.5)/255)
                pic.rect(x, y+h*(1-t1), width, h*(t1-t0), _hex(lut[i]))
        else:
            left, top = pic.p(x), pic.p(y)
            nx, ny = pic.p(x+width)-left, pic.p(y+h)-top
            indices = np.floor(np.linspace(255, 0, ny) + .5).astype(np.uint8)
            strip = Image.fromarray(lut[indices, None])
            pic.image.paste(strip.resize((nx, ny), Image.Resampling.NEAREST), (left, top))
        for value, text in ticks:
            pos = y + h*(1 - (value-lo)/(hi-lo))
            pic.line(x+width, pos, x+width+15, pos)
            pic.text(x+width+25, pos, text, anchor="start")
    if title:
        pic.group("colorbar-title")
        pic.text(x+width+label_width+76, y+h/2, title, 39, vertical=True)


def render_map(array, *, fmt="png", key="intensity", cmap="viridis", vmin=None, vmax=None,
               normalized=False, title="", colorbar_title=None, axes=True, colorbar=True,
               colorbar_only=False, pixel_size_um=None, scale_bar=False, scale_um=None,
               crop=None, dpi=300, units="", categories=None, candidate_policy=None,
               bad_mask=None, bad_color=exports.DEFAULT_BAD_COLOR):
    """Render a presentation map to bytes; pass an unnormalized native Y,X matrix.

    Full-map normalization and automatic limits precede cropping. A standalone
    colorbar uses the same direction and LUT and contains no map pixels.
    Set colorbar_title="" to hide it and None for a metric-specific default.
    """
    dpi = _format(fmt, dpi)
    key, units, title = _text(key), _text(units), _text(title)
    label = (_auto_title(key, units, normalized) if colorbar_title is None
             else _text(colorbar_title))
    if candidate_policy and candidate_policy.get("engine") == "iss" and label and not colorbar_only:
        label = "ISS  /  " + label
    lut = exports.color_lut(cmap)
    a = exports.normalize_map(array) if normalized else exports._masked(array)
    bounds = _crop(crop, a.shape)
    x0, y0, x1, y1 = bounds
    marked = None if colorbar_only else exports.marker_mask(bad_mask, a.shape, bad_color)
    if marked is not None:
        marked = marked[y0:y1+1, x0:x1+1]
    if categories is not None:
        if normalized or not isinstance(categories, dict) or not 2 <= len(categories) <= 16:
            raise ValueError("类别色标须为 2 至 16 种离散值，不可归一化。")
        if any(isinstance(k, (bool, np.bool_)) or not isinstance(k, (int, np.integer))
               or abs(int(k)) > 2**52 for k in categories):
            raise ValueError("类别编码应为整数。")
        ticks = sorted((int(k), str(int(k)) + "  " + _text(v)) for k, v in categories.items())
        codes = [k for k, _ in ticks]
        if len(set(codes)) != len(codes) or not np.isin(a[np.isfinite(a)], codes).all():
            raise ValueError("类别色标与数据编码不一致。")
        lo, hi = codes[0], codes[-1]
    else:
        if normalized:
            vmin = 0 if vmin is None else vmin
            vmax = 1 if vmax is None else vmax
        lo, hi = exports._limits(a, vmin, vmax)
        ticks = _span(lo, hi)
    a = a[y0:y1+1, x0:x1+1]
    ny, nx = a.shape
    pitch = exports._pitch(pixel_size_um)
    dx, dy = pitch or (1., 1.)
    if not (1e-15 <= dx <= 1e15 and 1e-15 <= dy <= 1e15):
        raise ValueError("像素尺寸超出绘图范围，请检查 µm 单位。")
    fov = nx * dx, ny * dy
    meta = dict(schema="PL1-figure/2", key=key, cmap=cmap, vmin=lo, vmax=hi,
                normalized=bool(normalized), units="1" if normalized else units,
                colorbar_title=label if colorbar or colorbar_only else None)
    if candidate_policy is not None:
        meta["candidate_policy"] = candidate_policy
    tick_width = max(_length(value) for _, value in ticks)
    cb_width = 86 + tick_width + (108 if label else 0)
    cb_min = max(360, _length(label, 39) + 64, 72 * len(ticks))
    # Grow a PNG rather than downsampling large grids. SVG uses native cell geometry.
    magnification = 1350 / max(fov)
    if fmt == "png":
        magnification = max(magnification, (300/dpi) / min(dx, dy))
        pw = max(math.ceil(nx*300/dpi), round(fov[0] * magnification))
        ph = max(math.ceil(ny*300/dpi), round(fov[1] * magnification))
    else:
        if max(fov) > 100000 * min(fov):
            raise ValueError("显示比例极端，请检查步长或缩小选区。")
        magnification = max(magnification, 1 / min(fov))
        pw, ph = (round(d*magnification) for d in fov)
    cb_h = max(cb_min, ph) if colorbar or colorbar_only else ph
    if colorbar_only:
        pic = _Picture(cb_width + 76, cb_h + 72, fmt, dpi, meta)
        _colorbar(pic, 32, 36, cb_h, lut, ticks, label, tick_width, categories)
        return pic.encode()
    if scale_bar and pitch is None:
        raise ValueError("请先输入扫描尺寸或像素步长，不能用未知比例生成 µm 标尺。")
    xticks = _ticks(x0, nx, pw, dx, True)
    yticks = _ticks(y0, ny, ph, dy, False)
    left = right = base = top = 0
    if axes:
        left = max(108 + max(_length(s) for _, s in yticks), _length(xticks[0][1])//2+24)
        right = max(40, _length(xticks[-1][1])//2 + 24, 86-pw//2)
        base, top = 139, 36
    body_h = max(cb_h, ph+base, 220 if axes else 0)
    if colorbar:
        right = max(right, 64) + cb_width + 40
        top = max(top, 36)
    marker_caption = ""
    if marked is not None and marked.any() and (axes or colorbar):
        marker_caption = f"Rejected candidates marked: {int(marked.sum()):,}"
    fig_w = max(left+pw+right, _length(title, 48, True)+64 if title else 0, 250 if axes else 0,
                _length(marker_caption, 30)+96 if marker_caption else 0)
    x = left + (fig_w-left-pw-right)//2
    band = (112 if title else 0) + (58 if marker_caption else 0)
    y = top + band + (body_h-ph-base)//2
    pic = _Picture(fig_w, top + band + body_h + (36 if colorbar else 0), fmt, dpi, meta)
    meta.update(crop_xyxy=list(bounds), title=title, axes=bool(axes), colorbar=bool(colorbar),
                invalid="transparent", invalid_count=int((~np.isfinite(a)).sum()),
                below=int((a < lo).sum()), above=int((a > hi).sum()), order="YX",
                pixel_size_um=pitch, origin="top-left")
    if title:
        pic.group("title")
        pic.text(fig_w/2, 58, title, 48, bold=True)
    if marker_caption:
        pic.group("candidate-key")
        pic.rect(24, band-40, 25, 25, bad_color)
        pic.text(64, band-28, marker_caption, 30, anchor="start")
    box = (x, y, pw, ph)
    pic.map(a, lut, box, lo, hi, bad_mask=marked, bad_color=bad_color)
    if axes:
        pic.group("axes")
        coord = "µm" if pitch else "px"
        pic.line(x-3, y, x-3, y+ph+3)
        pic.line(x-3, y+ph+3, x+pw, y+ph+3)
        for pos, s in xticks:
            pic.line(x+pos, y+ph+3, x+pos, y+ph+19)
            pic.text(x+pos, y+ph+49, s)
        for pos, s in yticks:
            pic.line(x-19, y+pos, x-3, y+pos)
            pic.text(x-30, y+pos, s, anchor="end")
        pic.text(x+pw/2, y+ph+103, f"x ({coord})", 39)
        pic.text(x-left+39, y+ph/2, f"y ({coord})", 39, vertical=True)
    if colorbar:
        cb_y = y if cb_h == ph else top+band+(body_h-cb_h)//2
        _colorbar(pic, x+pw+right-cb_width-40, cb_y, cb_h, lut, ticks,
                  label, tick_width, categories)
    if scale_bar:
        _scale(pic, box, fov[0], scale_um)
    return pic.encode()


def render_histogram(histogram, *, fmt="png", title="", units="", dpi=300, cmap="viridis",
                     vmin=None, vmax=None, ylabel="Pixels", ymax=None, xlabel="", candidate_policy=None):
    """Render supplied bin edges and heights, without recomputing or normalizing.

    'values' takes precedence over 'counts'. Set ylabel for the supplied values.
    Colors refer only to the bin centers; change the domain by re-binning first.
    """
    dpi = _format(fmt, dpi)
    title, ylabel = _text(title), _text(ylabel)
    xlabel = _text(xlabel) or _text(units)
    lut = exports.color_lut(cmap)
    edges = np.asarray(histogram.get("edges"), float)
    heights = np.asarray(histogram.get("values", histogram.get("counts")), float)
    if (edges.ndim != 1 or heights.ndim != 1 or len(edges) != len(heights)+1 or
            not 1 <= heights.size <= 4096 or not np.isfinite(edges).all() or
            not np.isfinite(heights).all() or (heights < 0).any() or
            not (edges[1:] > edges[:-1]).all()):
        raise ValueError("直方图须提供 1 至 4096 个非负柱高与严格递增的区间边界。")
    start, stop = float(edges[0]), float(edges[-1])
    if not math.isfinite(stop - start):
        raise ValueError("直方图横坐标跨度过大。")
    lo, hi = exports._limits(edges, start if vmin is None else vmin, stop if vmax is None else vmax)
    peak = float(heights.max())
    if ymax is None:
        ymax = 1 if not peak else peak * 1.08
    ymax = _positive(ymax, "直方图纵轴上限")
    meta = dict(schema="PL1-histogram/2", cmap=cmap, vmin=lo, vmax=hi,
                xlabel=xlabel, ylabel=ylabel, title=title, bins=len(heights),
                xlim=[start, stop], ylim=[0., ymax], clipped=int((heights > ymax).sum()))
    if candidate_policy is not None:
        meta["candidate_policy"] = candidate_policy
    pw = max(1512, math.ceil(heights.size * 300/dpi) if fmt == "png" else 0,
             _length(xlabel, 39) + 80, _length(title, 48, True)+80)
    ph = max(934, _length(ylabel, 39) + 80)
    xticks = _span(start, stop, 6)
    if max(_length(t) for _, t in xticks) > pw/5 - 48:
        xticks = _span(start, stop, 3)
    yticks = _span(0, ymax)
    left = max(113 + max(_length(t) for _, t in yticks), _length(xticks[0][1])//2+24)
    top = 132 if title else 54
    right = max(42, _length(xticks[-1][1])//2+24)
    bottom = top + ph
    pic = _Picture(left + pw + right, bottom + (152 if xlabel else 91), fmt, dpi, meta)
    if title:
        pic.group("title")
        pic.text(left+pw/2, 53, title, 48, bold=True)
    pic.group("grid")
    for value, label in yticks:
        y = bottom - value/ymax*ph
        pic.line(left, y, left+pw, y, _LIGHT, 2)
        pic.text(left-25, y, label, anchor="end")
    pic.group("bins")
    xs = left + (edges-start)/(stop-start)*pw
    for i, value in enumerate(heights):
        if value == 0:
            continue
        width = xs[i+1]-xs[i]
        if width <= 0:
            raise ValueError("直方图区间过窄，请减少区间数。")
        gap = min(3., width*.12) if width >= 6 else 0.
        center = float(edges[i]) + (float(edges[i+1])-float(edges[i]))/2
        k = math.floor((min(hi, max(lo, center)) - lo)/(hi-lo)*255 + .5)
        height = min(float(value), ymax) / ymax * ph
        pic.rect(xs[i]+gap/2, bottom-height, width-gap, height, _hex(lut[k]))
        if value > ymax:
            pic.rect(xs[i]+gap/2, top-12, width-gap, 6, _INK)
    pic.group("axes")
    pic.line(left, top, left, bottom)
    pic.line(left, bottom, left+pw, bottom)
    for value, label in xticks:
        x = left + (value-start)/(stop-start)*pw
        pic.line(x, bottom, x, bottom+15)
        pic.text(x, bottom+46, label)
    pic.text(left+pw/2, bottom+103, xlabel, 39)
    pic.text(39, top+ph/2, ylabel, 39, vertical=True)
    return pic.encode()
