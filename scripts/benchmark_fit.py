"""Synthetic, end-to-end PL1 fitting check (no user files, no web calls)."""

from __future__ import annotations

import argparse
from dataclasses import replace
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
from time import perf_counter

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from pl1.examples import make_examples
from pl1.fit import FitConfig, cuda_status, fit_map
from pl1.reader import load_dataset


def exercise(data, cfg, truth, ch, repeats):
    timings = []
    for _ in range(repeats):
        start = perf_counter()
        result = fit_map(data, cfg)
        timings.append(perf_counter() - start)
    maps = result.maps
    mask = maps["valid"]
    if result.backend != cfg.backend or not np.any(mask):
        raise RuntimeError("Unexpected backend or no valid pixels")
    print(f"  {result.backend:4s} {np.median(timings):.3f} s "
          f"valid={mask.sum()}/{mask.size}", end="")
    for key, ref in (("tau_amp", "tau_alpha_ns"), ("tau_int", "tau_f_ns")):
        rel = np.abs(maps[key][mask] / truth[ref][ch][mask] - 1)
        med, p95 = np.percentile(rel, (50, 95))
        print(f"  {key} |relative error| median={med:.3%} p95={p95:.3%}", end="")
        if cfg.rebin == 1 and (med > .05 or p95 > .2 or mask.mean() < .99):
            raise RuntimeError("Synthetic accuracy regression")
    print()
    return maps


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--backend", choices=("cpu", "cuda", "both"), default="cpu")
    parser.add_argument("--rebin", type=int, default=1)
    parser.add_argument("--repeat", type=int, default=1)
    args = parser.parse_args()
    if not 1 <= args.repeat <= 25:
        parser.error("--repeat should be 1..25")
    if args.backend != "cpu":
        ready, reason = cuda_status()
        if not ready:
            parser.error(f"CUDA self-check: {reason}")
    with TemporaryDirectory() as tmp:
        for raw in make_examples(tmp):
            ds = load_dataset(raw)
            with np.load(raw.with_suffix(".truth.npz")) as truth:
                for ch, data in enumerate(ds.counts):
                    cfg = FitConfig(ds.bin_ns, start=int(truth["start_bin"][ch]),
                                    components=truth["tau_ns"].shape[-1], rebin=args.rebin)
                    print(f"{raw.stem} CH{ch+1} (K={cfg.components}, rebin={cfg.rebin})")
                    results = {}
                    for backend in (("cpu", "cuda") if args.backend == "both" else (args.backend,)):
                        results[backend] = exercise(data, replace(cfg, backend=backend),
                                                    truth, ch, args.repeat)
                    if args.backend == "both":
                        a, b = results["cpu"], results["cuda"]
                        common = a["valid"] & b["valid"]
                        agreement = np.mean(a["status"] == b["status"])
                        if not common.any() or agreement < .99:
                            raise RuntimeError("CPU/GPU status discrepancy")
                        print(f"  CPU/CUDA status agreement={agreement:.4%}", end="")
                        for key in ("tau_amp", "tau_int"):
                            rel = np.abs(b[key][common]/a[key][common] - 1)
                            print(f"  {key} parity p99={np.percentile(rel,99):.5%}", end="")
                            if np.percentile(rel, 99) > .001:
                                raise RuntimeError(f"CPU/CUDA discrepancy for {key}")
                        print()


if __name__ == "__main__":
    main()
