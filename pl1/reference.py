"""Independent reference comparison. No fitting, registration or parameter search."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from PIL import Image, UnidentifiedImageError


def compare_reference(path: Path, key: str, source: np.ndarray):
    """Compare numerical planes on the intersection of their finite pixels."""
    try:
        with Image.open(path, formats=["TIFF"]) as image:
            if image.mode not in ("L", "I", "I;16", "I;16B", "I;16L", "F") or image.n_frames != 1:
                raise ValueError("请提供单页单通道的数值 TIFF；不使用彩色预览图。")
            if image.size != source.shape[::-1]:
                raise ValueError(f"参考图尺寸须为 {source.shape[1]} × {source.shape[0]}，不会自动缩放。")
            if image.tag_v2.get(274, 1) != 1:
                raise ValueError("参考 TIFF 需为左上原点，请先在原软件中确认方向。")
            ref = np.asarray(image, dtype=float).copy()
    except (UnidentifiedImageError, OSError, SyntaxError, Image.DecompressionBombError) as exc:
        raise ValueError("无法读取此 TIFF，请检查格式与完整性。") from exc
    valid = np.isfinite(ref) & np.isfinite(source)
    if not valid.any():
        raise ValueError("参考图和分析图没有共同有效像素。")
    delta = np.full(ref.shape, np.nan)
    x, y = np.asarray(source[valid], dtype=float), ref[valid]
    d = x - y
    delta[valid] = d
    r = None
    if len(d) >= 2 and np.ptp(x) and np.ptp(y):
        r = float(np.corrcoef(x, y)[0, 1])
    stats = dict(
        key=key, n=int(valid.sum()), excluded=int(valid.size - valid.sum()),
        exact=int((d == 0).sum()), mae=float(np.mean(abs(d))), bias=float(np.mean(d)),
        rmse=float(np.sqrt(np.mean(d * d))), pearson=r, alignment="native YX; no flip or scale",
    )
    return {f"reference__{key}": ref, f"delta__{key}": delta}, stats
