"""Synthetic full-plane timing. One new JSON record per completed fit."""
from __future__ import annotations
import argparse
from pathlib import Path
import json
import os
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def plane(size, order):
    import numpy as np
    from pl1.reader import Dataset
    dt, n, start = .1, 1024, 145
    x = np.arange(size)[None, :, None]/size
    y = np.arange(size)[:, None, None]/size
    data = np.empty((1, size, size, n), dtype="<u2")
    t = (np.arange(n)-start)*dt
    rng = np.random.default_rng(2800+order)
    for a in range(0, size, 8):
        v = y[a:a+8]
        mu = 2.5 + 0*x + .5*v + np.zeros(n)
        for amp, tau in {1: [(220, 6.)], 2: [(390, 1.9), (150, 12.)],
                         3: [(1120, .8), (460, 4.), (190, 18.)]}[order]:
            mu += amp*(1+.2*x+.08*v)*np.exp(-np.maximum(t,0)/(tau*(.95+.1*x)))*(t>=0)
        data[0,a:a+8] = rng.poisson(mu)
    return Dataset(data, np.arange(n)*dt, dt, ["synthetic"], {"synthetic": True})


def main():
    import numpy as np
    from pl1.analysis import Analysis, make_settings
    from pl1 import fit, __version__
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("folder", type=Path)
    ap.add_argument("--backend", choices=["cpu","cuda"], required=True)
    ap.add_argument("--sizes", type=int, nargs="+", default=[100,128,256,512])
    ap.add_argument("--orders", type=int, nargs="+", default=[1,2,3])
    args = ap.parse_args()
    args.folder.mkdir(exist_ok=True, parents=True)
    if args.backend == "cuda" and not fit.cuda_status()[0]:
        raise RuntimeError(fit.cuda_status()[1])
    for size in args.sizes:
        for k in args.orders:
            target = args.folder/f"{args.backend}-{size}-{k}.json"
            if target.exists():
                continue
            work = Analysis(plane(size,k))
            cfg = make_settings(work.dataset, dict(work.desktop_defaults(), components=k,
                                backend=args.backend, start=145, stop=898, rebin=4))
            begin = time.perf_counter()
            mark = -1
            def progress(done, total):
                nonlocal mark
                if 10*done//total > mark:
                    mark = 10*done//total
                    print(size,k,done,total,round(time.perf_counter()-begin,2),flush=True)
            run = work.run(cfg,progress)
            elapsed = time.perf_counter()-begin
            m = run.result.maps
            assert run.result.backend == args.backend and m["status"].shape == (size,size)
            assert m["valid"].any() and np.isfinite(m["tau_int"]).sum()==m["valid"].sum()
            if k>1:
                assert np.all(m["used_components"][m["valid"]]==k)
            np.testing.assert_array_equal(m["counts"],work.counts[:,:,145:898].sum(-1))
            row = dict(size=size,order=k,version=__version__,python=sys.version.split()[0],numpy=np.__version__,
                       backend=run.result.backend,note=run.result.note,seed=2800+k,
                       settings=cfg.dump(),seconds=elapsed,pixels=size*size,valid=int(m["valid"].sum()),
                       status=np.bincount(m["status"].ravel()).tolist(),
                       median_tau_int=float(np.nanmedian(m["tau_int"])))
            with target.open("x",encoding="utf8") as f:
                json.dump(row,f,indent=2,allow_nan=False)
            print(target.name,elapsed,row["valid"],flush=True)
            del run,m,work


if __name__ == "__main__":
    main()
