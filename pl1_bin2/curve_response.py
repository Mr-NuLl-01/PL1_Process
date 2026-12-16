"""Four-fold raw-photon response-transfer probe, no TIFF values enter any fit.

Equivalent channel model on a matched time coordinate:
 S_1(t)=exp(a + beta*t) S_3(t), separate constant backgrounds from dark windows.
Applying the inverse to a fitted exponential mixture adds beta to every decay
rate, without fixing rates. Not claiming a measured IRF or new-field validation.
"""
import numpy as np
DT=100.067146/1024
def estimate(a,b,n,style='late'):
    """Weight by propagated Poisson variances; response has only gain and tilt."""
    if style=='late': za=np.arange(892,992);zb=za
    elif style=='pre':za=np.arange(20,120);zb=np.arange(20,26)
    else:raise ValueError(style)
    bg1,bg2=a[za].mean()/n,b[zb].mean()/n
    bins=np.arange(156,661,24); seg=(bins[:-1]+bins[1:]-1)/2
    Y=np.stack([np.add.reduceat(v,idx)[:-1] for v,idx in [(a,bins),(b,bins-103)]])
    x=(seg-156)*DT
    dp=Y-np.array([bg1,bg2])[:,None]*n*24
    u=(dp>0.).all(0)
    if u.sum()<8: raise ValueError('inadequate positive signal in raw training bins')
    x,dp,Y=x[u],dp[:,u],Y[:,u]
    V=Y+(24*n)**2*(np.array([bg1/(len(za)*n),bg2/(len(zb)*n)])[:,None])
    var=(V/dp**2).sum(0); wt=1./var
    z=np.log(dp[1]/dp[0])
    H=np.stack((np.ones_like(x),x),1)
    mat=(H.T*wt)@H
    beta=np.linalg.solve(mat,(H.T*wt)@z)
    base=(z@wt)/wt.sum()
    return dict(intercept=float(beta[0]), beta_per_ns=float(beta[1]), gain=float(np.exp(beta[0])),
      gainonly_log=float(base),bg_3m_per_adc_per_raw_pixel=float(bg1),bg_1m_per_adc_per_raw_pixel=float(bg2),
      curvefit_train_chi=float(wt@(z-H@beta)**2),curvefit_train_dof=int(u.sum()-2),
      beta_stat_SE_per_ns=float(np.sqrt(np.linalg.inv(mat)[1,1])),
      min_gate=156,max_gate=int(bins[-1]),time_zero_old_adc=156,train_raw_n=int(n))
def window_score(a,b,n,model):
    """Calibration evaluated on raw pixels in the held-out quadrant only."""
    # Equal group anchors; no spatial support may overlap calibration training.
    starts=np.arange(156,820,16);ends=np.r_[starts[1:],820];m=ends-starts
    A=np.add.reduceat(a,starts) - np.r_[np.zeros(len(starts)-1),a[820:].sum()]
    B=np.add.reduceat(b,starts-103) - np.r_[np.zeros(len(starts)-1),b[820-103:].sum()]
    da=n*m*model['bg_3m_per_adc_per_raw_pixel'];db=n*m*model['bg_1m_per_adc_per_raw_pixel']
    x=(.5*(starts+ends-1)-156)*DT
    vals={}
    for name,q in [('gain_only',np.exp(np.full(x.shape,model['gainonly_log']))),('tilt',np.exp(model['intercept']+model['beta_per_ns']*x))]:
        s=np.maximum((A+B-da-db)/(1+q),0)
        ph=(q*s+db)/(s*(1+q)+da+db)
        mu=ph*(A+B); num=np.maximum(mu*(1.-ph),1.e-12)
        vals[name]=dict(assignment_deviance_like=float(-2*(A@np.log1p(-ph)+B@np.log(ph))),
             pearson=float(np.sum((B-mu)**2/num)),
             pearson_in_window=float(np.sum(((B-mu)**2/num)[ends<=model['max_gate']])),
             mean_relative_shape=float(np.linalg.norm(B-mu)/max(float(np.linalg.norm(B)),1)))
    return vals