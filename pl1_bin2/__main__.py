"""Independent, opt-in calibration entry."""
from __future__ import annotations
import multiprocessing
import sys

HELP = """PL1 Process 2.9.1 | Bin 2 calibration (experimental, separate from fitting)
  bin2-calibration --wizard
  bin2-calibration --acquisition fiber_pair.json apply NEW.iss-tdflim PROFILE.json OUT
  bin2-calibration --acquisition fiber_pair.json train-curve OLD.iss-tdflim NEW.iss-tdflim PROFILE.json
  bin2-calibration mask-labels OLD.tif LABELS.npz --kind historical_3m_TIFF_label
  bin2-calibration --acquisition fiber_pair.json train-paired NEW.iss-tdflim LABELS.npz PROFILE.json
See docs/bin2-calibration.md. No profile or real data is shipped in the public version.
"""

def path(label):
    value=input(label+" : ").strip().strip('"')
    if not value: raise ValueError("A path is required")
    return value

def wizard():
    print(HELP)
    kind=input("1 Apply | 2 Train curve | 3 Mask reference labels | 4 Train paired | 0 Exit: ").strip()
    if kind=="0":return []
    if kind=="3":return ["mask-labels",path("Old TIFF"),path("New labels NPZ"),"--kind","historical_3m_TIFF_label"]
    config=["--acquisition",path("Private acquisition JSON")]
    if kind=="1":return config+["apply",path("New RAW (with SET next to it)"),path("Calibration JSON"),path("New output directory")]
    if kind=="2":return config+["train-curve",path("Old RAW"),path("New RAW"),path("New calibration JSON")]
    if kind=="4":return config+["train-paired",path("New RAW"),path("Training labels NPZ"),path("New calibration JSON")]
    raise ValueError("Unknown choice")

def dispatch(args):
    if not args or args==["--help"] or args==["-h"]:
        print(HELP);return 0
    try:
        if args==["--check-runtime"]:
            import scipy
            from . import calibrate
            print("Bin 2 runtime ready: SciPy "+scipy.__version__);return 0
        if args==["--self-test"]:
            import numpy as np
            from .bin2_recovery import clipped_bin
            from .cal_profile import masks,FNS,validate
            from .independent_cal import train_paired,paired_apply
            tr,te,_,d=masks()
            rng=np.random.default_rng(291)
            x={"old_adc0_ns":2+rng.random(tr.shape)*4,**{k:rng.normal(size=tr.shape) for k in FNS}}
            truth=0.25+0.88*x["old_adc0_ns"]+0.08*x["short_ratio"]
            profile=train_paired(x,np.where(tr,truth,np.nan),target="historical_3m_TIFF_label")
            validate(profile,mode="paired")
            result=paired_apply(x,{"valid":np.ones(tr.shape,bool)},profile,"residual_shape")
            keep=te&np.isfinite(result["value"])
            sums,n=clipped_bin(np.ones((6,6,16),dtype=np.uint16),2)
            if n[0,0]!=9 or sums[2,2,0]!=25 or int(keep.sum())<360 or np.median(abs(truth[keep]-result["value"][keep]))>.05:
                raise ValueError("Synthetic Bin 2 acceptance failed")
            print("Synthetic Bin 2 train/apply and 5x5 clipping: PASS")
            return 0
        if args==["--wizard"]:
            args=wizard()
            if not args:return 0
        from .calibrate import main as invoke
        return invoke(args)
    except ModuleNotFoundError as exc:
        if exc.name!="scipy":raise
        print("Bin 2 calibration needs SciPy. See docs/bin2-calibration.md.",file=sys.stderr);return 2
    except (ValueError,OSError,EOFError) as exc:
        print("Bin 2: "+str(exc),file=sys.stderr);return 2

if __name__=="__main__":
    multiprocessing.freeze_support()
    raise SystemExit(dispatch(sys.argv[1:]))
