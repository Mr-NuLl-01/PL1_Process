"""Independent reference comparison. No fitting, registration or parameter search."""
from __future__ import annotations

from pathlib import Path

import numpy as np
from .tiff import read_plane


def compare_reference(path: Path, key: str, source: np.ndarray):
    """Compare numerical planes on the intersection of their finite pixels."""
    ref = read_plane(path).values
    if ref.shape != source.shape:
        raise ValueError(f"参考图尺寸须为 {source.shape[1]} × {source.shape[0]}，不会自动缩放。")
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
