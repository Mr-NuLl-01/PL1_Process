"""Bounded CPU tiles for common-gate, independent-pixel mapping."""
from __future__ import annotations

import os
import sys
from concurrent.futures import FIRST_COMPLETED, ProcessPoolExecutor, wait
from multiprocessing import get_context


def worker_count(shape, settings):
    h, w, n = shape
    cfg = settings.fit
    # Do not start children for notebooks, arbitrary threaded library calls
    # without an importable main, or GPU / pixel-specific gates.
    if (settings.radius or settings.gate_mode != "manual" or cfg.model_choice != "strict"
            or cfg.backend != "cpu" or h*w < 8192 or n > 8192
            or (not getattr(sys, "frozen", False) and
                not os.path.isfile(getattr(sys.modules["__main__"], "__file__", "")))):
        return 1
    cpu = getattr(os, "process_cpu_count", os.cpu_count)() or 1
    return min(8, max(1, cpu//2), max(1, h*w//1024))


def _tile(block, settings, active, reference):
    from . import gating
    return gating.apply(block, settings.fit, "manual", active, reference, settings=settings)


def run_tiles(data, settings, active, reference, workers, progress, cancel):
    import numpy as np
    from . import fit
    h, w, n = data.shape
    # Do not queue an entire image. Only up to two blocks per worker may
    # be outstanding; each is independently solvable without a halo.
    step = max(1, min(1024, (4 << 20)//(n*data.itemsize)) // w)
    result, candidates = {}, {}
    first = done = 0
    pending = {}
    with ProcessPoolExecutor(max_workers=workers, mp_context=get_context("spawn")) as pool:
        try:
            while first < h or pending:
                fit._check(cancel)
                while first < h and len(pending) < workers*2:
                    end = min(h, first+step)
                    future = pool.submit(_tile, data[first:end], settings, active, reference)
                    pending[future] = (first, end)
                    first = end
                finished, _ = wait(pending, timeout=.2, return_when=FIRST_COMPLETED)
                for future in finished:
                    a, b = pending.pop(future)
                    tile = future.result()
                    for target, source in ((result, tile.maps), (candidates, tile.candidates)):
                        for k, chunk in source.items():
                            if k not in target:
                                target[k] = np.empty((h, w), chunk.dtype)
                            target[k][a:b] = chunk
                    done += (b-a)*w
                    if progress:
                        progress(done, h*w)
        finally:
            for future in pending:
                future.cancel()
    fit._check(cancel)
    return fit.MapResult(result, "cpu", f"CPU · {workers} 个进程，统一窗口独立分块", candidates=candidates)
