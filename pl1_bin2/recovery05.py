"""Pocket PL1 / Ch1 independent lifetime diagnostics. No TIF reader, scene map, or coordinates.
Each native-pixel time histogram is reduced to nonempty arrival times and the
complete acquisition exposure. Condition on N; the Poisson MLE for the total
expected gated count is exactly N. The k exponential masses and background
mass are fitted on the simplex. The k rates are optimized separately.
"""
from __future__ import annotations
from dataclasses import dataclass,asdict
import os
for n in ('OPENBLAS_NUM_THREADS','MKL_NUM_THREADS','OMP_NUM_THREADS'):
    os.environ.setdefault(n,'1')
import numpy as np
from scipy.optimize import fmin_l_bfgs_b
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

@dataclass(frozen=True)
class Gate:
    start:int
    stop:int
    shift:int
    dt_ns:float=100.067146/1024
    rebin:int=1
    def check(self,n):
        if not all(isinstance(z,(int,np.integer)) and not isinstance(z,(bool,np.bool_)) for z in (n,self.start,self.stop,self.rebin,self.shift)):
            raise ValueError('Integer timing only; no implicit interpolation')
        if not (n==1024 and 20<=self.start<self.stop<=992 and 20<=self.start+self.shift<self.stop+self.shift<=992 and self.rebin>0 and (self.stop-self.start)%self.rebin==0 and (self.stop-self.start)//self.rebin>=12):
            raise ValueError('Gate requires full acquired bins and complete time groups')
        if not np.isfinite(self.dt_ns) or self.dt_ns<=0: raise ValueError('Positive finite time step needed')
        return self
    @property
    def m(self):return (self.stop-self.start)//self.rebin
    @property
    def d(self):return self.dt_ns*self.rebin
    @property
    def W(self):return (self.stop-self.start)*self.dt_ns
    @property
    def old_start(self):return self.start+self.shift

def _norm(q,m):
    # Every bin is integrated. Uniform time bins → truncated geometric density.
    z=-np.expm1(-q);zm=-np.expm1(-m*q)
    length=z/zm
    # E[j], conditioned on staying in the gate
    mean=np.exp(-q)/z-m*np.exp(-m*q)/zm
    return length,mean

def _split(z):
    k=len(z)//2; lt=z[:k]; v=np.empty(k+1);v[:k]=z[k:]; v[k]=0.
    p=np.exp(v-v.max());p/=p.sum()
    return np.exp(lt),p

def objective(z,j,n,N,m,d):
    """Conditional negative log-likelihood and analytic gradient.
    z=[log(tau),log(p_component/p_bg)]; j is nonempty group index, n its count.
    """
    tau,p=_split(z);q=d/tau; a,mean=_norm(q,m)
    mu=(p[:-1]*a)[:,None]*np.exp(-q[:,None]*j)
    v=mu.sum(0)+p[-1]/m
    photons=mu*(n/v)
    g1=q*(photons@j-photons.sum(1)*mean)
    g2=photons.sum(1)-N*p[:-1]
    return -float(n@np.log(v)),-np.concatenate((g1,g2))

def _seeds(y,g,k,starts):
    # Robust quantiles are *starting points only*. No fixed tau, amplitude or dark count.
    v=np.cumsum(y); n=v[-1]
    def quant(r):return max(.25,(np.searchsorted(v,r*n)+.5))*g.d
    early=quant(.20); med=quant(.5); late=quant(.80)
    # Data-derived start plus independent dimensional starts tied to exposure W.
    sets={1:[[med/np.log(2)],[early],[g.W/3]],
          2:[[early*.65,late],[early*1.3,med*1.25],[g.d*2,g.W*.25],[med*.35,g.W*2]],
          3:[[early*.55,med*.7,late],[g.d*2,early*1.3,late],[early,med,g.W*2],[early*.2,early*1.6,med*2],[g.d,med*.3,g.W*.35]]}
    for idx,life in enumerate(sets[k][:starts]):
        pb=(.20,.04,.4,.01,.35)[idx]
        t=np.maximum(.11*g.d,np.minimum(19*g.W,life))
        yield np.r_[np.log(t),np.full(k,np.log((1-pb)/(pb*k)))]

def _physical(tau,p,g,N):
    # A is the predicted signal of the first *native* bin, not the grouped bin.
    q=g.dt_ns/tau; ng=g.stop-g.start
    a=N*p[:-1]*(-np.expm1(-q))/(-np.expm1(-ng*q))
    return a,N*p[-1]/ng

def _view(tau,p,g,N):
    a,B=_physical(tau,p,g,N)
    q=g.dt_ns/tau
    r=a*tau; gate=(r@tau)/r.sum()
    def export(s):
        logw=np.log(r)+s*q+np.log(np.expm1(-4*q)/np.expm1(-q))
        w=np.exp(logw-logw.max());w/=w.sum()
        return float(w@tau*(256/255)),float(w.max()),int(w.argmax()),float(np.ptp(logw)/np.log(10))
    old,w,i,span=export(g.old_start); native=export(g.start)[0]
    return np.array([old,gate,native]),a,B,w,i,span

def _inf(tau,p,g,N):
    q=g.d/tau;m=g.m;z,mean=_norm(q,m)
    j=np.arange(m);b=z[:,None]*np.exp(-q[:,None]*j)
    mu=p[:-1]@b+p[-1]/m
    # Independent coordinates log(tau), p_signal; p_bg=1-sum(p_signal).
    # The full information (not only occupied bins) is used.
    jac=np.vstack(((b*p[:-1,None])*(q[:,None]*(j-mean[:,None])),b-1/m))
    phi=jac*np.sqrt(N/np.maximum(mu,1.e-300))
    fin=phi@phi.T
    lam,U=np.linalg.eigh(fin)
    k=len(tau); errs=np.full(3,np.inf); cond=np.inf; worst=np.inf
    if lam[0]>1.e-12*lam[-1]:
        cov=(U/lam)@U.T
        cond=lam[-1]/lam[0]
        worst=float(np.sqrt(np.diag(cov)[:k].max()))
        # Delta method for the derived observables. A background on its
        # boundary is flagged; no narrow uncertainty is claimed there.
        der=[]
        for i in range(2*k):
            ta=tau.copy();tb=ta.copy();pa=p.copy();pb=p.copy();h=1.e-5
            if i<k:ta[i]*=np.exp(h);tb[i]*=np.exp(-h)
            else:
                v=i-k;h=min(h,p[v]*.1)
                pa[v]+=h;pa[-1]-=h;pb[v]-=h;pb[-1]+=h
            der.append((_view(ta,pa,g,N)[0]-_view(tb,pb,g,N)[0])/(2*h))
        der=np.array(der)
        errs=np.sqrt(np.maximum(0.,np.diag(der.T@cov@der)))
    return errs,cond,worst

def _state(g,k,n):
    r=dict(photons=n,order=k,status=7,iterations=0,converged=False,valid=False,reliable=False,quality_flags=0)
    for f in ('nll','deviance','aicc','bic','b_per_bin','native_adc0_ns','old_adc0_ns','gate_ns',
                'old_se_ns','gate_se_ns','max_tau_relse','condition','near_solution_span_ns','logw_span_decades',
                'dominant_group_photons','old_diagnostic_ns','gate_diagnostic_ns','kkt_inf','alt_min_deltaD'):
        r[f]=np.nan
    for i in range(1,4):
        r[f'life{i}_ns']=np.nan;r[f'a{i}_per_bin']=np.nan;r[f'p{i}']=np.nan
    return r

def fit_curve(y,g,k,starts=None):
    """Fit a SINGLE native Y,X histogram; independent of maps, references and coordinates.

    Status 0=numerical solution; 1=not enough observations; 4=rate limit;
    5=collapsed component; 6=optimizer incomplete; 7=nonfinite. Flags (advisory)
    1=large uncertainty; 2=extrapolation dominated by <=3 photons; 4=small B;
    8=alternative start within one deviance unit changes export by >.5 ns;
    16=slowest lifetime beyond gate duration; 32=poorly conditioned.
    """
    if starts is not None and (not isinstance(starts,int) or starts<1):raise ValueError('At least one free initialization required')
    if isinstance(k,(bool,np.bool_)) or k not in (1,2,3): raise ValueError('Require one, two, or three free exponentials')
    y=np.asarray(y)
    if y.ndim!=1 or y.dtype.kind not in 'iuf' or not np.all(np.isfinite(y)) or np.any(y<0):raise ValueError('Nonnegative finite time histogram needed')
    g.check(y.size)
    obs=y[g.start:g.stop].astype(float).reshape(g.m,g.rebin).sum(1)
    j=np.flatnonzero(obs>0).astype(float); counts=obs[obs>0]; N=float(counts.sum())
    out=_state(g,k,N); pcount=2*k+1
    if N<=pcount+1 or len(j)<=k:out['status']=1;return out
    lb=np.log(g.d*.1);ub=np.log(g.W*20)
    bounds=[(lb,ub)]*k+[(-30.,30.)]*k # numerical odds guard only; <=1e-13 relative mass is unresolved
    trials=[]
    for seed in _seeds(obs,g,k,starts):
        ans,cost,info=fmin_l_bfgs_b(objective,seed,args=(j,counts,N,g.m,g.d),bounds=bounds,
               pgtol=1.e-7,factr=40.,maxiter=420,maxls=32)
        if not np.isfinite(cost) or not np.all(np.isfinite(ans)):continue
        tau,p=_split(ans);idx=np.argsort(tau);tau=tau[idx]; p=np.r_[p[:-1][idx],p[-1]]
        obsvalues,a,B,w,i,span=_view(tau,p,g,N)
        trials.append((cost,tau,p,obsvalues,a,B,w,i,span,info,ans))
    if not trials:return out
    trials.sort(key=lambda z:z[0])
    best,t,p,v,a,B,w,i,span,info,par=trials[0]
    candidates=np.array([z[3][0] for z in trials if (z[0]-best)*2<=1.])
    alt=[(z[0]-best)*2 for z in trials if abs(z[3][0]-v[0])>.5]
    grad=info['grad'].copy()
    for m,(lo,hi) in enumerate(bounds):
        if (par[m]<=lo+1.e-10 and grad[m]>0) or (par[m]>=hi-1.e-10 and grad[m]<0):grad[m]=0.
    kkt=float(np.max(np.abs(grad)))
    converged=info['warnflag']==0 and kkt/max(1.,N)<=1.e-5
    dev=2*(best+counts@np.log(counts/N))
    bound=bool((np.log(t)<=lb+1.e-5).any() or (np.log(t)>=ub-1.e-5).any())
    collapsed=bool((p[:-1]<1.e-6).any() or np.any(np.diff(np.log(t))<1.e-4))
    status=6 if not converged else (4 if bound else (5 if collapsed else 0))
    se,cond,rel=_inf(t,p,g,N)
    spread=float(np.ptp(candidates))
    flags=int(rel>=.5)+2*int(w>=.5 and p[i]*N<=3)+4*int(p[-1]*N<1.)+8*int(spread>.5)+16*int(t[-1]>g.W)+32*int(cond>1.e10)
    out.update(nll=best,deviance=dev,kkt_inf=kkt,iterations=info['nit'],converged=converged,
        valid=status==0,status=status,reliable=(status==0 and flags==0),quality_flags=flags,
        aicc=2*best+2*pcount+2*pcount*(pcount+1)/(N-pcount-1),bic=2*best+pcount*np.log(N),
        old_se_ns=se[0],gate_se_ns=se[1],max_tau_relse=rel,condition=cond,logw_span_decades=span,
        old_diagnostic_ns=v[0],gate_diagnostic_ns=v[1],near_solution_span_ns=spread,dominant_group_photons=p[i]*N,
        alt_min_deltaD=min(alt) if alt else np.nan,b_per_bin=B)
    if status==0:out.update(old_adc0_ns=v[0],gate_ns=v[1],native_adc0_ns=v[2])
    for i in range(k):
        out[f'life{i+1}_ns']=t[i];out[f'a{i+1}_per_bin']=a[i];out[f'p{i+1}']=p[i]
    return out

def _chunk(args):
    raw,g,orders,starts=args
    return [[fit_curve(y,g,k,starts) for k in orders] for y in raw]

def fit_cube(raw,g,orders=(1,2,3),workers=1,starts=None,progress=None):
    """Numpy input Y,X,ADC; output dict of named maps per independent order and AICc/BIC choices."""
    raw=np.asarray(raw)
    if raw.ndim!=3 or not raw.size: raise ValueError('Need a nonempty Y,X,ADC cube')
    if not isinstance(workers,int) or workers<1 or workers>16:raise ValueError('workers: 1 through 16')
    if not orders or len(set(orders))!=len(orders) or not all(k in (1,2,3) for k in orders):raise ValueError('Invalid orders')
    g.check(raw.shape[-1]); shape=raw.shape[:2]; flat=raw.reshape(-1,raw.shape[-1])
    args=[(flat[i:i+16],g,orders,starts) for i in range(0,len(flat),16)]
    rows=[]
    def collect(it):
        for arr in it:
            rows.extend(arr)
            if progress:progress(len(rows),len(flat))
    if workers==1:collect(map(_chunk,args))
    else:
        with ProcessPoolExecutor(max_workers=workers) as pool:collect(pool.map(_chunk,args))
    parts={f'k{k}':{v:np.array([r[i][v] for r in rows]).reshape(shape) for v in rows[0][i]} for i,k in enumerate(orders)}
    if len(orders)>1:
        for name in ('aicc','bic'):
            fitsets=list(parts.values())[:len(orders)]
            scores=np.stack([np.where(z['valid'],z[name],np.inf) for z in fitsets],0)
            which=np.argmin(scores,axis=0)
            d={v:np.take_along_axis(np.stack([z[v] for z in fitsets]),which[None],axis=0)[0] for v in rows[0][0]}
            d['delta_score']=np.full(shape,np.nan); comparables=(np.isfinite(scores).sum(0)>=2)
            sorted_scores=np.sort(scores,axis=0)
            d['delta_score'][comparables]=(sorted_scores[1,comparables]-sorted_scores[0,comparables])
            d['order'][~d['valid']]=0;d['model_compared']=comparables
            parts[name]=d
    return parts

def adapter(work,role,*,gate_old=(144,820),rebin=1,orders=(1,2,3),workers=1,starts=None,progress=None):
    """Drop-in sidecar for a PL1 2.9.0 analysis.Analysis already loaded, Ch1 only.
    Does not modify its settings, dataset, accepted masks or core solver.
    """
    import pl1
    if pl1.__version__ not in ('2.9.0','2.9.1'):raise ValueError('This module requires PL1 2.9.0 or 2.9.1')
    if role not in ('3m','1m') or work.channel!=0 or not work.has_trace:raise ValueError('Expected 3m or 1m Ch1 TD')
    if work.n!=1024 or not np.isclose(work.dataset.bin_ns,100.067146/1024,rtol=1.e-7) or list(work.active)!=[20,992]:
        raise ValueError('This profile only supports the verified TAC, ADC, and active interval')
    if list(work.dataset.metadata.get('channel_ids',[])) not in ([0],[0,1]):raise ValueError('Channel identity mismatch')
    from .acquisition_guard import prompt,check_clock,check_profile
    check_profile()
    meta=work.dataset.metadata
    if meta.get('synthetic',False) or meta.get('file_version')!=1 or meta.get('series_count')!=1 or meta.get('frame_count')!=1:
        raise ValueError('Require original single-frame single-series V1 data')
    if work.counts.dtype.kind not in 'ui' or np.any(work.counts<0) or work.counts[...,:20].any() or work.counts[...,992:].any():
        raise ValueError('Expected unshifted native counts')
    # No fit or parameter estimated from the global trace; reject wrong optical role only.
    check_clock(prompt(work.counts.sum((0,1),dtype=np.uint64)),role)
    s,e=gate_old; shift={'3m':0,'1m':103}[role]
    g=Gate(s-shift,e-shift,shift,work.dataset.bin_ns,rebin)
    return fit_cube(work.counts,g,orders,workers,starts,progress)
