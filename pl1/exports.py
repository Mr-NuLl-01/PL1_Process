"""Quantitative Y,X map products and separate, calibrated display figures.

No color clipping or resampling in CSV or TIFF. See docs/exports.md for
mask semantics, calibration, normalization, and the experimental moments.
"""
from __future__ import annotations

import contextlib
import csv
import json
import math
import os
import re
from pathlib import Path
import tempfile

import numpy as np
from PIL import Image, ImageDraw, ImageFont, PngImagePlugin


PALETTES = {
    "viridis": "Viridis · 紫绿",
    "inferno": "Inferno · 火山",
    "magma": "Magma · 暖霞",
    "cividis": "Cividis · 蓝金",
    "grayscale": "灰阶",
    "balance": "冷暖 · 蓝白红",
    "ember": "绿黑黄红",
    "turbo": "Turbo · 彩虹",
    "spectral": "光谱 · 紫至红",
}

# Short, approximate sRGB ramps rather than a runtime plotting dependency.
# Store control points, not a pre-rendered image. Identical LUT in UI and PNG.
_RAMPS = {
    "viridis": "440154 48186a 472d7b 424086 3b528b 33638d 2c728e 26828e "
               "21918c 1fa088 28ae81 3fbc73 5ec962 84d44b addc30 d5e21a fde725",
    "inferno": "000004 0b0725 210c4a 3d0965 57106e 71196e 8a226a a32c61 "
               "bc3754 d24644 e55c30 f37819 f98e09 fba60b f9c932 f2e65a fcffa4",
    "magma": "000004 0a0822 1c1044 351063 51127c 6a1c81 832681 9c2e7f "
             "b63779 cf4070 e75263 f66b5c fc8961 fea873 fec98e fde4aa fcfdbf",
    "cividis": "00224e 002f6c 1c3d6e 35496c 434f6c 535d6d 606970 6d7473 "
               "7d7c78 8c8675 9b9072 aa9b6e bca769 cab360 ddc054 eace43 fee838",
    "grayscale": "000000 ffffff",
    "balance": "163769 215b97 4386bd 87b5d7 bfd9ea f6f6f2 f4c9b3 ea9679 cf604b a83137 720e28",
    "ember": "003932 007c51 000000 955300 f2bd00 fff568 ff8700 f44000 ba0019",
    "turbo": "30123b 4145ab 466be3 4190ff 28bceb 1ae4b6 43f884 86ff50 "
             "a4fc3c d3e835 f0c333 fe992c f86b1d e3460b d12b03 a91501 7a0403",
    "spectral": "572897 3333ad 205dde 1390ff 00c5cc 11ba76 55cc32 b3df2e "
                "f4dc29 fc9d16 f86700 ec321a b31730",
}


def _raw(array, ndim):
    a = np.asarray(array)
    if a.ndim != ndim or not a.size or a.dtype.kind not in "buif":
        raise ValueError(f"请提供非空的 {ndim} 维实数数组。")
    return a


def _masked(array, valid=None):
    a = _raw(array, 2).astype(np.float64, copy=True)
    good = np.isfinite(a)
    if valid is not None:
        mask = np.asarray(valid)
        if mask.shape != a.shape or mask.dtype.kind not in "buif":
            raise ValueError("有效掩码须与图像同尺寸。")
        if mask.dtype.kind != "b" and not ((mask == 0) | (mask == 1)).all():
            raise ValueError("有效掩码只接受布尔值或 0/1；请先将状态码转换为有效掩码。")
        good &= mask.astype(bool, copy=False)
    a[~good] = np.nan
    return a


def _range(a):
    values = a[np.isfinite(a)]
    return (float(values.min()), float(values.max())) if values.size else (None, None)


def _normalize(a, bounds):
    lo, hi = bounds
    if lo is not None:
        if hi == lo:
            a[np.isfinite(a)] = 0.0
        elif math.isfinite(hi - lo):
            a -= lo
            a /= hi - lo
        else:
            a *= 0.5
            a -= 0.5 * lo
            a /= 0.5 * hi - 0.5 * lo
    return a


def normalize_map(array, valid=None):
    """Global valid-pixel min–max. Constant → 0; absent/failed → NaN."""
    a = _masked(array, valid)
    return _normalize(a, _range(a))


def histogram(array, bins=64, valid=None):
    """JSON-ready full-value histogram, independent of display clipping."""
    if isinstance(bins, bool) or not isinstance(bins, (int, np.integer)) or not 1 <= bins <= 4096:
        raise ValueError("直方图区间数应为 1 到 4096 之间的整数。")
    a = _masked(array, valid)
    v = a[np.isfinite(a)]
    result = {"n": int(v.size), "n_invalid": int(a.size - v.size), "n_total": int(a.size)}
    if v.size:
        lo, hi = float(v.min()), float(v.max())
        # Avoid repeated edges on maps with large, nearly equal offsets.
        pad = max(abs(lo), abs(hi)) * np.finfo(float).eps * (int(bins) + 1)
        if hi - lo <= pad:
            pad = max(pad, 0.5) if lo == hi else pad
            span = (lo - pad, hi + pad)
        else:
            span = (lo, hi)
        if not math.isfinite(span[1] - span[0]):
            raise ValueError("数值跨度超出直方图范围。")
        p01, median, p99 = np.percentile(v, [1, 50, 99])
        # Remove a large DC offset before taking the variance. Only scale
        # the deviations when squaring them risks a float64 range error.
        spread = hi - lo
        scale = spread if spread > 1e140 or 0 < spread < 1e-140 else 1.0
        deviation = v - lo
        if scale != 1.0:
            deviation /= scale
        if lo == hi:
            mean = lo
        elif scale == 1.0:
            mean = float(v.mean())
        else:
            mean = float(lo + deviation.mean() * scale)
        result.update(min=lo, max=hi, mean=mean,
                      std=float(deviation.std() * scale), median=float(median),
                      p01=float(p01), p99=float(p99))
    else:
        span = (0.0, 1.0)
        result.update(dict.fromkeys(("min", "max", "mean", "std", "median", "p01", "p99")))
    counts, edges = np.histogram(v, bins=int(bins), range=span)
    result.update(counts=counts.tolist(), edges=edges.tolist())
    return result


def _limits(a, vmin, vmax):
    if vmin is None or vmax is None:
        v = a[np.isfinite(a)]
        low, high = np.percentile(v, [1, 99]).tolist() if v.size else (0.0, 1.0)
        if low == high:
            # A rare bright pixel should not disappear in an otherwise blank map.
            low, high = float(v.min()), float(v.max())
        if low == high:
            pad = max(abs(low) * 0.01, 0.5)
            low, high = low - pad, high + pad
        vmin = low if vmin is None else vmin
        vmax = high if vmax is None else vmax
    lo, hi = float(vmin), float(vmax)
    if not (math.isfinite(hi - lo) and hi > lo):
        raise ValueError("色条范围须为有限数，且上限大于下限。")
    return lo, hi


def color_limits(array, valid=None, vmin=None, vmax=None):
    """Return p01–p99 unless one or both finite manual bounds are given."""
    return _limits(_masked(array, valid), vmin, vmax)


def color_lut(cmap="viridis"):
    """Return a new RGB uint8 lookup table, with index 0 at the low bound."""
    if not isinstance(cmap, str):
        raise ValueError("色板名称无效")
    reverse = cmap.startswith("reverse:")
    name = cmap.removeprefix("reverse:")
    if name.startswith("custom:"):
        colors = name[7:].split(",")
        if not 2 <= len(colors) <= 12 or not all(re.fullmatch(r"[0-9a-fA-F]{6}", c) for c in colors):
            raise ValueError("自定义色板需要 2–12 个六位 RGB 色值")
    elif name in _RAMPS:
        colors = _RAMPS[name].split()
    else:
        raise ValueError("未知色板")
    points = np.array([list(bytes.fromhex(c)) for c in colors], dtype=float)
    x = np.linspace(0, 255, len(points))
    lut = np.stack([np.interp(np.arange(256), x, channel) for channel in points.T], axis=1)
    return np.floor((lut[::-1] if reverse else lut) + 0.5).astype(np.uint8)


DEFAULT_BAD_COLOR = "#ff2d87"


def markable(key):
    """Only a continuous result layer is eligible for the map annotation."""
    from .fit import categories
    name = key.removeprefix("delta__")
    return not (name.startswith("reference__") or name in ("warning_flags", "intensity")
                or categories(name))


def marker_mask(mask, shape, color):
    """Reject misregistered or non-binary annotations, independently of data validity."""
    if mask is None:
        return None
    if not isinstance(color, str) or not re.fullmatch(r"#[0-9a-fA-F]{6}", color):
        raise ValueError("异常候选颜色应为 #RRGGBB。")
    a = np.asarray(mask)
    if (a.shape != shape or a.dtype.kind not in "buif" or
            (a.dtype.kind != "b" and not ((a == 0) | (a == 1)).all())):
        raise ValueError("异常候选标记应为同尺寸的二值图。")
    return a.astype(bool, copy=False)


def mark_info(meta, mask, color):
    if mask is not None:
        meta.update(mark_bad=True, bad_color=color, marked_pixels=int(np.count_nonzero(mask)),
                    marker_source="candidate_mask", marker_scope="display only; underlying values unchanged")


def _rgba(a, lut, lo, hi):
    good = np.isfinite(a)
    f = (np.clip(np.where(good, a, lo), lo, hi) - lo) / (hi - lo)
    out = np.empty(a.shape + (4,), dtype=np.uint8)
    out[..., :3] = lut[np.floor(f * 255.0 + 0.5).astype(np.uint8)]
    out[..., 3] = 255
    out[~good] = 0
    return out


def colorize(array, cmap="viridis", *, valid=None, vmin=None, vmax=None):
    """Display-only Y,X,RGBA bytes; invalid pixels fully transparent."""
    a = _masked(array, valid)
    return _rgba(a, color_lut(cmap), *_limits(a, vmin, vmax))


def derived_maps(time_ns, counts, *, period_ns=None):
    """Raw, uncorrected arrival moments and first harmonic on a Y,X,T cube.

    Times are absolute BIN CENTERS. With no period supplied, the period is
    the full uniformly sampled record, not an inferred laser repetition rate.
    No pixel from these maps should be interpreted as a fitted lifetime.
    """
    t = np.asarray(_raw(time_ns, 1), dtype=float)
    cube = _raw(counts, 3)
    h, w, n = cube.shape
    dt = np.diff(t)
    if n < 2 or len(t) != n or not np.isfinite(t).all() or not (dt > 0).all():
        raise ValueError("时间轴应为与直方图匹配的递增 bin 中心，至少两个点。")
    if period_ns is None:
        step = float(np.mean(dt))
        if not np.allclose(dt, step, rtol=1e-3, atol=0.0):
            raise ValueError("非均匀采样需明确给定傅里叶周期。")
        period_ns = step * n
    period = float(period_ns)
    if not math.isfinite(period) or period <= 0:
        raise ValueError("傅里叶周期须为正的有限数（ns）。")
    phase = 2 * np.pi * (np.remainder(t, period) / period)
    cos, sin = np.cos(phase), np.sin(phase)
    result = {key: np.empty((h, w)) for key in ("mean_arrival", "arrival_std", "phasor_g", "phasor_s")}
    # Bound the temporal working set to ~1M bins, even for non-contiguous input.
    nx = max(1, min(w, (1 << 20) // n))
    ny = max(1, (1 << 20) // (nx * n))
    for y in range(0, h, ny):
        for x in range(0, w, nx):
            tile = np.s_[y:y + ny, x:x + nx]
            weights = cube[tile].astype(np.float64, copy=True)
            valid = (weights >= 0).all(axis=2) & np.isfinite(weights).all(axis=2)
            weights[~valid] = 0
            totals = weights.sum(axis=2)
            totals[totals <= 0] = np.nan
            weights /= totals[..., None]
            mean = np.einsum("ijt,t->ij", weights, t)
            diff = t - mean[..., None]
            var = np.einsum("ijt,ijt,ijt->ij", weights, diff, diff)
            result["mean_arrival"][tile] = mean
            result["arrival_std"][tile] = np.sqrt(var)
            result["phasor_g"][tile] = np.einsum("ijt,t->ij", weights, cos)
            result["phasor_s"][tile] = np.einsum("ijt,t->ij", weights, sin)
    return result


@contextlib.contextmanager
def _staged(path):
    """Replace the target only after the encoder has closed a complete file."""
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".pl1-", suffix=".tmp", delete=False) as f:
        temp = Path(f.name)
    try:
        yield temp
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def export_histogram(path, histogram_dict):
    """Export numerical interval boundaries and counts, including empty bins."""
    path = Path(path)
    if path.suffix.lower() != ".csv":
        raise ValueError("直方图请导出为 .csv。")
    edges = np.asarray(histogram_dict["edges"], float)
    counts = np.asarray(histogram_dict["counts"])
    if (edges.ndim != 1 or counts.ndim != 1 or not counts.size or len(edges) != len(counts) + 1
            or not np.isfinite(edges).all() or not (np.diff(edges) > 0).all()
            or counts.dtype.kind not in "iu" or (counts < 0).any()):
        raise ValueError("直方图区间或计数错误。")
    with _staged(path) as temp, temp.open("w", encoding="utf-8", newline="") as f:
        out = csv.writer(f)
        out.writerow(("left", "right", "count"))
        for lo, hi, count in zip(edges[:-1], edges[1:], counts):
            out.writerow((format(lo, ".17g"), format(hi, ".17g"), int(count)))
    return path


def _pitch(pixel_size_um):
    if pixel_size_um is None:
        return None
    pitch = np.asarray(pixel_size_um, float)
    if pitch.ndim == 0:
        pitch = np.repeat(pitch, 2)
    if pitch.shape != (2,) or not np.isfinite(pitch).all() or not (pitch > 0).all():
        raise ValueError("像素尺寸请使用正的 [dx, dy]（µm），未知请留空。")
    return pitch.tolist()


def export_array(path, array, *, valid=None, normalize=False, units="", cmap="viridis",
                 vmin=None, vmax=None, label="", pixel_size_um=None, categories=None,
                 frame_index_0based=None, frame_count=None, candidate_policy=None,
                 bad_mask=None, bad_color=DEFAULT_BAD_COLOR):
    """Export raw/normalized values (TIFF or CSV) or a labeled presentation PNG."""
    path = Path(path)
    ext = path.suffix.lower()
    if ext not in {".tif", ".tiff", ".csv", ".png"}:
        raise ValueError("请选择 .tif/.tiff、.csv 或 .png。")
    a = _masked(array, valid)
    bounds = _range(a)
    if normalize:
        a = _normalize(a, bounds)
    pitch = _pitch(pixel_size_um)
    meta = {
        "schema": "PL1-map/1", "label": str(label), "units": "1" if normalize else str(units),
        "rows": a.shape[0], "columns": a.shape[1], "order": "YX", "origin": "top-left",
        "pixel_size_um": pitch, "valid_count": int(np.isfinite(a).sum()), "invalid": "NaN",
        "normalized": bool(normalize), "source_min": bounds[0], "source_max": bounds[1],
        "source_units": str(units),
    }
    if candidate_policy is not None:
        meta["candidate_policy"] = candidate_policy
        # valid_count in PL1-map/1 refers to finite matrix values, including
        # categorical maps. Keep it compatible and name fit validity separately.
        meta["finite_count"] = meta["valid_count"]
        meta["accepted_fit_count"] = candidate_policy["valid"]
    if frame_index_0based is not None or frame_count is not None:
        if (type(frame_index_0based) is not int or type(frame_count) is not int
                or not 0 <= frame_index_0based < frame_count):
            raise ValueError("导出帧号或总帧数无效。")
        meta.update(frame_index_0based=frame_index_0based, frame_count=frame_count)
    with _staged(path) as temp:
        if ext == ".csv":
            raw = np.asarray(array)
            if not normalize and raw.dtype.kind in "bui":
                # Keep even large unsigned totals exact, independently of the
                # float32 TIFF and float64 display/analysis representations.
                good = np.isfinite(a)
                with temp.open("w", encoding="utf-8", newline="") as f:
                    out = csv.writer(f, lineterminator="\n")
                    for row, mask in zip(raw, good):
                        out.writerow(int(v) if g else "nan" for v, g in zip(row, mask))
            else:
                np.savetxt(temp, a, delimiter=",", fmt="%.17g", encoding="utf-8")
        elif ext == ".png":
            if normalize:
                vmin = 0 if vmin is None else vmin
                vmax = 1 if vmax is None else vmax
            if categories is not None:
                if normalize:
                    raise ValueError("类别图请保留原始整数编码。")
                code_labels = {int(k): str(v) for k, v in categories.items()}
                codes = sorted(code_labels)
                if not 2 <= len(codes) <= 16 or len(code_labels) != len(categories):
                    raise ValueError("类别色标须提供 2 至 16 个不同整数编码。")
                observed, counts = np.unique(a[np.isfinite(a)], return_counts=True)
                if not np.isin(observed, codes).all():
                    raise ValueError("数据中存在类别色标未定义的值。")
                vmin, vmax = codes[0], codes[-1]
                tally = dict(zip(observed, counts))
                meta["categories"] = [
                    {"code": k, "label": code_labels[k], "pixels": int(tally.get(k, 0))}
                    for k in codes
                ]
            marked = marker_mask(bad_mask, a.shape, bad_color)
            mark_info(meta, marked, bad_color)
            _save_png(temp, a, meta, cmap, *_limits(a, vmin, vmax), bad_mask=marked)
        else:
            with np.errstate(over="ignore", under="ignore"):
                f32 = a.astype(np.float32)
            if np.isinf(f32).any() or ((a != 0) & (f32 == 0)).any():
                raise ValueError("数据超出 float32 TIFF 范围，请改用 CSV。")
            tags = {270: json.dumps(meta, ensure_ascii=True, allow_nan=False), 274: 1, 305: "PL1 Process"}
            options = {}
            if pitch:
                options.update(x_resolution=10000 / pitch[0], y_resolution=10000 / pitch[1],
                               resolution_unit=3)  # pixels/cm
            Image.fromarray(f32).save(temp, format="TIFF", compression="raw", tiffinfo=tags, **options)
    return path


def _font(size, bold=False, cjk=False, family=None):
    # Windows YaHei handles labels in Chinese. Files are read locally only.
    fonts = Path(os.environ.get("WINDIR", "C:/Windows")) / "Fonts"
    asian = [
        fonts / ("msyhbd.ttc" if bold else "msyh.ttc"),
        Path("/usr/share/fonts/opentype/noto") / ("NotoSansCJK-Bold.ttc" if bold else "NotoSansCJK-Regular.ttc"),
        Path("/System/Library/Fonts/PingFang.ttc"),
        fonts / "simsun.ttc",
    ]
    latin = [fonts / ("segoeuib.ttf" if bold else "segoeui.ttf"),
             fonts / ("arialbd.ttf" if bold else "arial.ttf"),
             "DejaVuSans-Bold.ttf" if bold else "DejaVuSans.ttf"]
    names = {"Arial": ("arial.ttf", "arialbd.ttf"),
             "Times New Roman": ("times.ttf", "timesbd.ttf"),
             "Segoe UI": ("segoeui.ttf", "segoeuib.ttf"),
             "Microsoft YaHei": ("msyh.ttc", "msyhbd.ttc")}
    if family in names:
        latin.insert(0, fonts / names[family][int(bool(bold))])
    for candidate in (asian + latin if cjk else latin + asian):
        try:
            return ImageFont.truetype(str(candidate), size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)


def _tick_text(values):
    for precision in range(4, 18):
        labels = [f"{float(value):.{precision}g}" for value in values]
        if len(set(labels)) == len(values):
            return labels
    return labels


def _fit_text(draw, value, font, max_width):
    text = " ".join(str(value).split())[:256]
    if draw.textlength(text, font=font) <= max_width:
        return text
    while text and draw.textlength(text + "...", font=font) > max_width:
        text = text[:-1]
    return text + "..."


def _save_png(path, a, meta, cmap, lo, hi, *, bad_mask=None):
    """Nearest-neighbor map and axes. Pixel centers start at zero, y down."""
    h, w = a.shape
    calibrated = meta["pixel_size_um"] is not None
    dx, dy = meta["pixel_size_um"] or (1, 1)
    aspect = w * dx / (h * dy)
    if not math.isfinite(aspect) or aspect <= 0:
        raise ValueError("显示宽高比不可用，请检查像素尺寸。")
    long_side = max(1360, min(3000, max(h, w)))
    pw = max(1, round(long_side * min(1, aspect)))
    ph = max(1, round(long_side * min(1, 1 / aspect)))
    classes = meta.get("categories")
    cb_h = max(440, ph, 70 * len(classes) if classes else 0)
    ink, gray, guide = "#17283B", "#486176", "#CAD5DE"
    axis_font, title_font, caption_font = _font(29), _font(48, True, True), _font(26)
    bar_font = _font(27, False, True)

    def ticks(count, size, step):
        n = min(count, max(1, min(5, size // 210 + 1)))
        indices = np.rint(np.linspace(0, count - 1, n)).astype(int)
        positions = np.minimum(size - 1, ((indices + 0.5) * size / count).astype(int))
        return positions, _tick_text(indices * step)

    x_pos, x_text = ticks(w, pw, dx)
    y_pos, y_text = ticks(h, ph, dy)
    bar_ticks = _tick_text(np.linspace(hi, lo, 5))
    left = max(140, math.ceil(max(map(axis_font.getlength, y_text))) + 84)
    right = max(290, math.ceil(max(map(axis_font.getlength, bar_ticks))) + 178)
    if classes:
        widest = max(bar_font.getlength(item["label"][:256]) for item in classes)
        class_width = min(440, max(100, math.ceil(widest)))
        right = 410 + class_width
    width = max(1320, left + pw + right)
    height = 172 + cb_h + 200 + (48 if meta.get("marked_pixels") else 0)
    x0, y0 = left + (width - left - pw - right) // 2, 172 + (cb_h - ph) // 2
    x1, y1 = x0 + pw, y0 + ph
    cb_x, cb_y, cb_w = x1 + 70, 172, 45

    image = Image.new("RGB", (width, height), "#FFFFFF")
    draw = ImageDraw.Draw(image)

    def text(x, y, value, anchor="lm", font=axis_font, color=ink):
        draw.text((x, y), value, font=font, fill=color, anchor=anchor)

    title = meta["label"] or "Photon map"
    if (meta.get("candidate_policy") or {}).get("engine") == "iss":
        title = "ISS Tail Fitting  /  " + title
    if meta["normalized"]:
        title += "  /  min–max"
    size_label = f"{w} × {h} px"
    text(50, 57, _fit_text(draw, title, title_font, width - 140 - caption_font.getlength(size_label)),
         font=title_font)
    text(width - 50, 60, size_label, "rm", caption_font, gray)
    draw.line((50, 109, width - 50, 109), guide, width=2)

    lut = color_lut(cmap)
    colors = _rgba(a, lut, lo, hi)
    if bad_mask is not None:
        colors[bad_mask] = [*bytes.fromhex(meta["bad_color"][1:]), 255]
    rgba = Image.fromarray(colors).resize((pw, ph), Image.Resampling.NEAREST)
    checker = Image.new("RGB", (24, 24), "#F2F5F7")
    block = ImageDraw.Draw(checker)
    block.rectangle((0, 0, 11, 11), "#D4DDE5")
    block.rectangle((12, 12, 23, 23), "#D4DDE5")
    if meta["valid_count"] < a.size:
        # Show mask independent of the palette, without interpolating across it.
        tiles = np.tile(np.asarray(checker), ((ph + 23) // 24, (pw + 23) // 24, 1))
        image.paste(Image.fromarray(tiles[:ph, :pw]), (x0, y0))
    image.paste(rgba, (x0, y0), rgba)
    draw.rectangle((x0 - 1, y0 - 1, x1, y1), outline=guide)
    coord = "µm" if calibrated else "px"
    text(x0 - 24, y0 - 34, "y / " + coord, "rm", caption_font, gray)
    for offset, value in zip(y_pos, y_text):
        y = y0 + int(offset)
        draw.line((x0 - 14, y, x0 - 1, y), ink, width=2)
        text(x0 - 24, y, value, "rm")
    for offset, value in zip(x_pos, x_text):
        x = x0 + int(offset)
        draw.line((x, y1, x, y1 + 14), ink, width=2)
        text(x, y1 + 39, value, "mm")
    text(x0 + pw // 2, y1 + 82, "x / " + coord, "mm", caption_font, gray)

    if classes:
        # Categorical statuses have no meaningful intermediate numeric values.
        text(cb_x, cb_y - 34, "Code", font=caption_font, color=gray)
        text(cb_x + 110, cb_y - 34, "Label", font=caption_font, color=gray)
        text(cb_x + class_width + 280, cb_y - 34, "Pixels", "rm", caption_font, gray)
        for i, item in enumerate(classes):
            y = cb_y + i * min(88, cb_h // len(classes))
            k = item["code"]
            color = lut[math.floor(255 * ((k - lo) / (hi - lo)) + 0.5)]
            draw.rectangle((cb_x, y, cb_x + 40, y + 40), fill=tuple(color.tolist()), outline=guide)
            text(cb_x + 57, y + 19, str(k))
            text(cb_x + 110, y + 19, _fit_text(draw, item["label"], bar_font, class_width),
                 font=bar_font)
            text(cb_x + class_width + 280, y + 19, format(item["pixels"], ","), "rm")
    else:
        bar = Image.fromarray(lut[::-1, None, :]).resize((cb_w, cb_h), Image.Resampling.NEAREST)
        image.paste(bar, (cb_x, cb_y))
        draw.rectangle((cb_x - 1, cb_y - 1, cb_x + cb_w, cb_y + cb_h), outline=guide)
        bar_unit = "0–1" if meta["normalized"] else meta["units"]
        text(cb_x, cb_y - 34, _fit_text(draw, bar_unit, bar_font, width - cb_x - 20),
             font=bar_font, color=gray)
        for i, value in enumerate(bar_ticks):
            y = cb_y + round((cb_h - 1) * i / 4)
            draw.line((cb_x + cb_w, y, cb_x + cb_w + 13, y), ink, width=2)
            text(cb_x + cb_w + 23, y, value)

    low, high = int((a < lo).sum()), int((a > hi).sum())
    invalid = int(a.size - meta["valid_count"])
    draw.line((50, height - 75, width - 50, height - 75), guide, width=2)
    image.paste(checker, (50, height - 50))
    draw.rectangle((49, height - 51, 74, height - 26), outline=guide)
    footer = (f"{invalid:,} unclassified   /   Discrete categories" if classes else
              f"{invalid:,} invalid   /   {low:,} below scale   /   {high:,} above scale")
    text(88, height - 38, footer, font=caption_font, color=gray)
    text(width - 50, height - 38, cmap, "rm", caption_font, gray)
    if meta.get("marked_pixels"):
        draw.rectangle((50, height-108, 74, height-84), fill=meta["bad_color"], outline=guide)
        text(88, height-96, f"Rejected candidates marked: {meta['marked_pixels']:,}",
             font=caption_font, color=gray)

    info = PngImagePlugin.PngInfo()
    meta.update(cmap=cmap, vmin=lo, vmax=hi, below=low, above=high, invalid="checkerboard",
                method="nearest", map_box_xywh=[x0, y0, pw, ph])
    info.add_text("PL1", json.dumps(meta, ensure_ascii=True, allow_nan=False))
    image.save(path, format="PNG", pnginfo=info, dpi=(300, 300))
