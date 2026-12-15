"""Experimental fluctuation statistics. No assumptions about FLIM macrotime.

The bridge uses analyze_bytes(bytes, options). For array input use count_trace,
line_scan or image_series. All windows and spacings are in seconds. The public
return values are JSON-safe plot tables; invalid map values are None, not zero.
"""
from __future__ import annotations

import io
import math
import re
import warnings
from typing import Any

import numpy as np
from PIL import Image

_MAX_TRACE = 1 << 20
_MAX_CELLS = 8 << 20
_MAX_PIXELS = 512 ** 2
_MAX_COUNTS = 2**32 - 1


def _seconds(value):
    if isinstance(value, bool):
        raise ValueError("请输入实际采集间隔（秒）。")
    try:
        n = float(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError("请输入实际采集间隔（秒）。") from None
    if not 1e-12 <= n <= 86400.0:
        raise ValueError("采集间隔须在 1 ps 到 1 天之间。")
    return n


def _counts(a):
    a = np.asarray(a)
    if a.dtype.kind not in "uif" or a.size == 0 or a.size > _MAX_CELLS:
        raise ValueError("需要非空、实数计数表，最多 8,388,608 个计数。")
    a = a.astype(np.float64, copy=False)
    if (not np.isfinite(a).all() or a.min() < 0 or a.max() > _MAX_COUNTS
            or not np.equal(a, np.floor(a)).all()):
        raise ValueError("只接受未归一化、未扣背景的非负整数光子计数，单次不超过 2³²−1。")
    if a.max() == 0:
        raise ValueError("数据全为零，无法归一化相关函数。")
    return a


def _factor(k):
    if type(k) is not int or not 1 <= k <= 4096:
        raise ValueError("时间合并数必须是 1 到 4096 的整数。")
    return k


def _lags(n):
    # Keep 1..32 and log-spaced integer lags. These are samples, NOT
    # logarithmically binned data or a multi-tau estimator.
    if n < 32 or n > _MAX_TRACE:
        raise ValueError("需 32 至 1,048,576 个等间隔时间样本（合并后也需至少 32 个）。")
    end = n // 4
    if end <= 512:
        return np.arange(1, end + 1)
    return np.unique(np.r_[np.arange(1, 33), np.rint(np.geomspace(33, end, 480)).astype(int)])


def _g(data, lags, cross=False):
    """Mean-centered correlations ordered as ACFs, then 1→2 and 2→1."""
    n, m = data.shape
    mu = data.mean(axis=0)
    if (mu <= 0).any():
        raise ValueError("每个计数通道都须有光子；空通道请先移除。")
    centered = (data - mu) / mu
    size = 1 << (2*n - 2).bit_length()
    spectrum = np.fft.rfft(centered, n=size, axis=0)
    auto = np.fft.irfft(spectrum.conj() * spectrum, n=size, axis=0)[lags] / (n-lags[:, None])
    if cross and m == 2:
        cc = np.fft.irfft(spectrum[:, 0].conj()*spectrum[:, 1], n=size)
        auto = np.column_stack((auto, cc[lags]/(n-lags), cc[-lags]/(n-lags)))
    return auto


def _curve(key, name, xs, ys, columns, x_title, y_title, *, log_x=False,
           bar=False, extra=()):
    table = np.column_stack([xs, *ys, *[a for _, a in extra]])
    return dict(key=key, name=name, kind="bars" if bar else "curve",
                columns=[*columns, *[label for label, _ in extra]],
                xTitle=x_title, yTitle=y_title, logX=log_x,
                curves=len(ys), rows=table.tolist())


def _grid(key, name, values, label, x="x_px", y="y_px", **metadata):
    matrix = values.astype(object)
    matrix[~np.isfinite(values)] = None
    return dict(key=key, name=name, kind="grid", columns=[x, y, label],
                values=matrix.tolist(), **metadata)


def _drift(trace, notes):
    n = len(trace)//4
    ratio = (trace[-n:].mean()-trace[:n].mean())/trace.mean()
    if abs(ratio) >= 0.15:
        notes.append(f"末四分之一与首四分之一均值之差占总均值 {ratio:+.1%}，注意漂白或漂移。")
    if len(trace) < 128:
        notes.append("时序较短，长延迟与方差尤其不稳定。")


def count_trace(counts, dt_s: float, bin_factor: int = 1) -> dict[str, Any]:
    """Continuous uniform photon bins (T,) or (T, 1..2), channels synchronized."""
    a, dt, k = _counts(counts), _seconds(dt_s), _factor(bin_factor)
    if a.ndim == 1:
        a = a[:, None]
    if a.ndim != 2 or not 1 <= a.shape[1] <= 2 or len(a) > _MAX_TRACE:
        raise ValueError("需要单通道或同步双通道计数，至多 1,048,576 行。")
    n, remainder = divmod(len(a), k)
    lag = _lags(n)
    series = a[:n*k].reshape(n, k, -1).sum(axis=1)
    corrs = _g(series, lag, cross=True)
    m = a.shape[1]
    labels = ["G11"] if m == 1 else ["G11", "G22", "G12", "G21"]
    stats = [f"{n:,} 个时间窗 × {m} 通道", f"窗宽 {dt*k:.8g} s"]
    notes = ["G12 表示通道 1 在先、2 在后。仅算正延迟，未做串色、后脉冲、背景或漂白校正。"
             if m == 2 else "仅算正延迟，未做后脉冲、背景或漂白校正。"]
    if remainder:
        notes.append(f"尾部不足一个合并窗的 {remainder} 个时间样本未计入。")
    plots = [_curve("g", "FCS / FCCS" if m == 2 else "FCS", lag*dt*k,
                    corrs.T, ["lag_s", *labels], "Lag (s)", "G(τ)", log_x=True,
                    extra=[("lag_bins", lag), ("pairs", n-lag)])]
    for j, tr in enumerate(series.T, start=1):
        photons, freq = np.unique(tr, return_counts=True)
        if len(freq) > 65536:
            raise ValueError("PCH 非零频数的计数类别超过 65,536，请缩短采集或降低时间合并数。")
        plots.append(_curve(f"pch{j}", f"PCH · CH {j}", photons, [freq/n],
                            ["photons", "probability"], "Photons / bin", "P(k)",
                            bar=True, extra=[("frequency", freq)]))
        stats.append(f"CH {j} 均值 {tr.mean():.5g} 光子/窗")
        flags = []
        _drift(tr, flags)
        notes.extend(f"CH {j} · {note}" for note in flags)
    # Nonoverlapping blocks with exact sample counts for a drift diagnostic.
    block = math.ceil(n/1024)
    first = np.arange(0, n, block)
    sizes = np.minimum(n-first, block)
    means = np.add.reduceat(series, first, axis=0)/sizes[:, None]
    plots.append(_curve("trace", "计数轨迹 · 分段均值", (first+sizes/2)*dt*k, means.T,
                        ["center_s", *[f"CH{i+1}" for i in range(m)]],
                        "Time since start (s)", "Photons / bin", extra=[("bins", sizes)]))
    return dict(mode="trace", info=stats, warnings=notes, plots=plots, dt_s=dt*k, bin_factor=k)


def line_scan(counts, line_s: float) -> dict[str, Any]:
    """Repeated same-direction visits to the SAME line. Rows = successive scans."""
    a, dt = _counts(counts), _seconds(line_s)
    if a.ndim != 2 or not 2 <= a.shape[1] <= 512:
        raise ValueError("重复线扫需要 2 至 512 个固定采样位置。")
    n, width = a.shape
    lag = _lags(n)
    active = np.flatnonzero(a.sum(axis=0) > 0)
    g = np.full((len(lag), width), np.nan)
    # Limit the transformed complex matrix, including for long scans.
    step = max(1, (1 << 19)//n)
    for pos in range(0, len(active), step):
        sub = active[pos:pos+step]
        g[:, sub] = _g(a[:, sub], lag)
    info = [f"{n:,} 次同线重复", f"重访间隔 {dt:.8g} s", f"{len(active)}/{width} 个有效位置"]
    notes = ["每列独立按重访时间求自相关，再等权平均；空位置排除。未校正运动、漂白或低计数偏差。"]
    _drift(a.mean(axis=1), notes)
    p = [_curve("scan", "扫描 FCS · 位置均值", lag*dt, [np.nanmean(g, axis=1)],
                ["lag_s", "mean_G"], "Revisit lag (s)", "G(τ)", log_x=True,
                extra=[("lag_lines", lag), ("pairs_per_position", n-lag)]),
         _grid("carpet", "扫描 FCS · 位置 × 延迟", g, "G", "position_px",
               "lag_s", axis_y=(lag*dt).tolist(), lag_lines=lag.tolist(), scans=n)]
    return dict(mode="line", info=info, warnings=notes, plots=p, dt_s=dt)


def _rics(stack, mu, frame_s, pixel_s, line_s):
    """Overlap-corrected, mean-image-subtracted, non-wrapping raster covariance."""
    t, h, w = stack.shape
    px, line = _seconds(pixel_s), _seconds(line_s)
    if w < 4 or h < 4 or line < w*px*(1-1e-10) or frame_s < ((h-1)*line+w*px)*(1-1e-10):
        raise ValueError("请核查单向扫描：至少 4×4，行周期 ≥ 宽×像素周期，帧周期须容纳完整扫描。")
    # We only retain lags up to a quarter of the field in each dimension.
    # Padding past that margin suffices to avoid any circular contribution.
    hy, wx = min(h//4, 64), min(w//4, 64)
    shape = (1 << (h+hy-1).bit_length(), 1 << (w+wx-1).bit_length())
    power = np.zeros((shape[0], shape[1]//2+1))
    for frame in stack:
        f = np.fft.rfft2(frame-mu, s=shape, axes=(0, 1))
        power += np.abs(f)**2
    prod = np.fft.irfft2(power, s=shape, axes=(0, 1))[:hy+1, :wx+1]
    valid_pairs = (h-np.arange(hy+1))[:, None] * (w-np.arange(wx+1))
    result = prod / (t*valid_pairs*mu.mean()**2)
    result[0, 0] = np.nan
    return _grid("rics", "RICS · 栅格相关", result, "G", "dx_px", "dy_px",
                 pixel_s=px, line_s=line, frames=t, height=h, width=w)


def image_series(counts, frame_s: float, *, pixel_s=None, line_s=None) -> dict[str, Any]:
    """Apparent, photon-counting N&B; optional one-direction raw raster statistics."""
    a, dt = _counts(counts), _seconds(frame_s)
    if (a.ndim != 3 or not 8 <= len(a) <= 4096 or
            a.shape[1]*a.shape[2] > _MAX_PIXELS):
        raise ValueError("需要 8 至 4096 帧同一区域的时间序列，每帧不超过 262,144 像素。")
    t, h, w = a.shape
    mu, var = a.mean(axis=0), a.var(axis=0, ddof=1)
    B = np.divide(var, mu, out=np.full_like(mu, np.nan), where=mu > 0)
    N = np.divide(mu**2, var, out=np.full_like(mu, np.nan), where=var > 0)
    stats = [f"{t} 帧 · {w} × {h}", f"帧周期 {dt:.8g} s", f"表观 B 中位 {np.nanmedian(B):.5g}"]
    notes = ["限线性光子计数。B = 方差 / 均值（含散粒噪声），N = 均值² / 方差；均为表观量，不是绝对分子数。"]
    per_frame = a.mean(axis=(1, 2))
    _drift(per_frame, notes)
    plots = [_grid("brightness", "N&B · 表观亮度 B", B, "B"),
             _grid("number", "N&B · 表观数目 N", N, "N"),
             _grid("mean", "时均计数", mu, "mean_photons"),
             _curve("frames", "帧均值 · 检查漂移", np.arange(t)*dt, [per_frame],
                    ["time_s", "frame_mean"], "Time since start (s)", "Photons / pixel")]
    raster = pixel_s is not None or line_s is not None
    if raster:
        rics = _rics(a, mu, dt, pixel_s, line_s)
        plots.insert(0, rics)
        stats.append(f"像素 {rics['pixel_s']:.6g} s · 行 {rics['line_s']:.6g} s")
        notes.append("RICS 逐帧减去时间均值图，取非负位移并屏蔽原点。未校正帧间相关、扫描畸变或运动。")
    return dict(mode="raster" if raster else "stack", info=stats,
                warnings=notes, plots=plots, dt_s=dt)


def _read_csv(payload, line):
    # A mandatory time column and schema keep ordinary FLIM decays, exported
    # lifetime matrices and unlabeled spatial profiles out of this workflow.
    try:
        stream = io.StringIO(payload.decode("utf-8-sig"), newline=None)
    except UnicodeDecodeError:
        raise ValueError("请导入使用 UTF-8 编码的计数 CSV。") from None
    cols = [s.strip().lower() for s in stream.readline(8192).split(",")]
    if line:
        if not 3 <= len(cols) <= 513 or cols != ["time_s"] + [f"x{i}" for i in range(len(cols)-1)]:
            raise ValueError("线扫表头应为 time_s,x0,x1,…，每行对应同一条线的一次扫描。")
    elif cols not in (["time_s", "ch1"], ["time_s", "ch1", "ch2"]):
        raise ValueError("点计数表头应为 time_s,ch1 或 time_s,ch1,ch2，时间单位为秒。")
    max_rows = min(_MAX_TRACE, _MAX_CELLS // (len(cols)-1))

    def rows():
        for i, row in enumerate(stream, 1):
            if i > max_rows or len(row) > 65536 or row.count(",") != len(cols)-1 or not row.strip():
                raise ValueError(f"第 {i+1} 行格式不符或数据过长。")
            yield row

    try:
        with warnings.catch_warnings():
            warnings.filterwarnings("ignore", message=r"loadtxt: input contained no data")
            table = np.loadtxt(rows(), dtype=np.float64, delimiter=",", comments=None, ndmin=2)
    except ValueError:
        raise ValueError("CSV 含空行、缺失值、列数不符或文件过大；请检查时间与计数。") from None
    if len(table) < 32:
        raise ValueError("至少需要 32 行连续计数。")
    t = table[:, 0]
    if not np.isfinite(t).all() or np.abs(t).max() > 1e12:
        raise ValueError("时间列应使用有限的相对秒数。")
    delta = np.diff(t)
    dt = _seconds((t[-1]-t[0])/(len(t)-1))
    if np.any(np.abs(delta - dt) > 1e-6 * dt):
        raise ValueError("采样不等间隔或时间戳精度不足，请以相对秒数保留精度，不插补缺失计数。")
    return table[:, 1:], dt


def _read_stack(payload):
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(payload), formats=["TIFF"]) as im:
                width, height = im.size
                area = width*height
                if area > _MAX_PIXELS:
                    raise ValueError("每帧不超过 262,144 像素。")
                frames = []
                while True:
                    if len(frames) >= 4096 or (len(frames)+1)*area > _MAX_CELLS:
                        raise ValueError("最多 4096 帧，总计不超过 8,388,608 个像素。")
                    tags = im.tag_v2
                    # Reject known OME/ImageJ Z or channel series. Unlabelled
                    # TIFFs still require affirmative acquisition confirmation.
                    description = str(tags.get(270, ""))
                    sizes = re.findall(
                        r"""(?im)(?:\bSize[ZC]\s*=\s*["']|^\s*(?:slices|channels)\s*=\s*)(\d+)""",
                        description,
                    )
                    if any(int(size) != 1 for size in sizes):
                        raise ValueError("TIFF 元数据含多通道或 Z 轴，请先拆出单一通道、焦平面的时间序列。")
                    if (im.mode not in {"L", "I;16", "I;16L", "I;16B", "I", "F"}
                            or im.size != (width, height) or tags.get(262, 1) != 1
                            or tags.get(274, 1) != 1 or tags.get(259, 1) not in {1, 5, 8, 32773, 32946}):
                        raise ValueError("只接受同尺寸、黑底、正向、无损的单通道计数 TIFF 序列。")
                    page = np.asarray(im)
                    if np.issubdtype(page.dtype, np.floating) and not np.equal(page, np.floor(page)).all():
                        raise ValueError("TIFF 包含非整数，需提供原始光子计数而非寿命、平均或强度标度。")
                    frames.append(page.astype(np.float64))
                    try:
                        im.seek(len(frames))
                    except EOFError:
                        break
                if len(frames) < 8:
                    raise ValueError("需要至少 8 帧连续计数。单张强度或寿命图不能用于 N&B 或本面板的 RICS。")
                return np.stack(frames)
    except (OSError, TypeError, SyntaxError, Image.DecompressionBombError,
            Image.DecompressionBombWarning) as exc:
        raise ValueError("请检查多页 TIFF 文件是否完整、可读。") from exc


def _demo(mode):
    rng = np.random.default_rng(839)
    if mode == "trace":
        a = np.repeat(rng.gamma(3, 2, 1024), 16)
        return count_trace(rng.poisson(np.stack((a+1, a*.65+2), axis=1)), 1e-4)
    if mode == "line":
        rates = rng.gamma(4, 2, (1024, 72))
        rates[:, 18:48] = np.repeat(rng.gamma(4, 2, (64, 30)), 16, axis=0)
        return line_scan(rng.poisson(rates), 0.001)
    x, y = np.meshgrid(np.arange(72), np.arange(48))
    field = np.exp(-((x-34)**2+(y-24)**2)/320)
    noise = rng.gamma(2, 1, (96, 12, 18)).repeat(4, axis=1).repeat(4, axis=2)
    data = rng.poisson(5+field*noise*4)
    return image_series(data, 0.02, **({"pixel_s": 4e-6, "line_s": 3.2e-4} if mode == "raster" else {}))


def analyze_bytes(payload: bytes, spec: dict[str, Any]) -> dict[str, Any]:
    """One stateless, local call. Synthetic examples never derive from user input."""
    mode = spec.get("mode") if isinstance(spec, dict) else None
    if mode not in ("trace", "line", "stack", "raster"):
        raise ValueError("请选择计数时间序列、重复线扫、N&B 或单向 RICS。")
    if spec.get("demo") is True:
        if payload:
            raise ValueError("示例不能同时导入文件。")
        result = _demo(mode)
        result["demo"] = True
        return result
    if spec.get("confirmed") is not True:
        raise ValueError("需先确认数据为按时间顺序采集、未处理的等间隔光子计数。")
    if not 0 < len(payload) <= 64 << 20:
        raise ValueError("请选择 64 MiB 以内的非空文件。")
    if mode in ("line", "trace"):
        a, dt = _read_csv(payload, mode == "line")
        out = line_scan(a, dt) if mode == "line" else count_trace(a, dt, spec.get("bin_factor", 1))
    else:
        timing = {}
        if mode == "raster":
            timing = {"line_s": _seconds(spec.get("line_s")), "pixel_s": _seconds(spec.get("pixel_s"))}
        out = image_series(_read_stack(payload), _seconds(spec.get("frame_s")), **timing)
    out["demo"] = False
    return out
