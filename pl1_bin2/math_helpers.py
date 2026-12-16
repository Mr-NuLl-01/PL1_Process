import numpy as np
DT=100.067146/1024
def stat(ref,est):
    ref=np.asarray(ref,float); est=np.asarray(est,float)
    if ref.shape!=est.shape: raise ValueError("pair mismatch")
    ok=np.isfinite(ref)&np.isfinite(est); n=int(ok.sum())
    s=dict(total=ok.size,compared=n,missing=ok.size-n,hit_0p5=0,hit_0p2=0,hit_0p01=0)
    if n:
        x,y=ref[ok],est[ok]; d=y-x; u=abs(d)
        s.update(hit_0p5=int((u<=.5).sum()),hit_0p2=int((u<=.2).sum()),hit_0p01=int((u<=.01).sum()),
            bias_ns=float(d.mean()),median_signed_ns=float(np.median(d)),
            median_abs_ns=float(np.median(u)),p90_abs_ns=float(np.quantile(u,.9)),
            p95_abs_ns=float(np.quantile(u,.95)),max_abs_ns=float(u.max()),
            mean_abs_ns=float(u.mean()),RMSE_ns=float(np.sqrt(np.mean(d**2))),
            median_ref_ns=float(np.median(x)),median_est_ns=float(np.median(y)),
            pearson=(float(np.corrcoef(x,y)[0,1]) if min(np.std(x),np.std(y))>1e-15 else None))
    s['all_within_0p5']=bool(s['hit_0p5']==ok.size and n)
    return s

