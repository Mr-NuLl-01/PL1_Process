"""Secondary compatible physical model: relative spectral throughput vs lifetime.

Every tau and pre-transfer amplitude is still estimated on 1m only. Fit one
dimensionless common gain exponent gamma from the held-in raw waveform shapes
of the 3m calibration partner. This is a surrogate, not a measured spectrum.
"""
import numpy as np
from scipy.optimize import minimize_scalar
from .cal_profile import masks,validate
from .math_helpers import DT,stat

def parameters(m,beta):
    s=m['order'].shape
    r=m['order']
    U=np.arange(1,4)<=r[...,None]
    A=np.stack([m[f'a{j}_per_bin']for j in (1,2,3)],-1)
    T=np.stack([m[f'life{j}_ns']for j in (1,2,3)],-1)
    with np.errstate(invalid='ignore',divide='ignore'):
        k=np.where(U,1./T+beta,1.)
    good=m['valid']&np.all(~U|((A>0)&(k>0)&np.isfinite(k)),axis=-1)
    return U,np.where(U,A,0),k,good
def tiltweights(rate,gamma):
    with np.errstate(invalid='ignore',divide='ignore'):
        return np.clip(-gamma*np.log(rate*5.),-np.log(2),np.log(2))
def mixture(A,U,rate,gamma,M=169):
    x=DT*rate
    with np.errstate(invalid='ignore',over='ignore',divide='ignore'):
        W=np.where(U,A,0)*np.exp(tiltweights(rate,gamma))*np.expm1(-4*x)/np.expm1(-x)
        q=np.sum(W[...,None]*np.exp(-4.*x[...,None]*np.arange(M)),axis=-2)
        den=q.sum(-1,keepdims=True);q=q/den
    if not np.all(np.isfinite(q)) or np.any(q<0):raise ValueError('Undefined corrected signal density')
    return q
def opt_mass(y,q,steps=33):
    """Profile the signal mass vs constant independent offset, not count normalization by hand."""
    y=np.asarray(y);q=np.asarray(q)
    D=q-1/q.shape[-1];u=1/q.shape[-1]
    lo=np.zeros(y.shape[:-1]);hi=np.ones_like(lo)
    for _ in range(steps):
        a=(lo+hi)*.5
        p=u+a[...,None]*D
        inc=np.sum(y*D/np.maximum(p,1.e-280),axis=-1)>0
        lo=np.where(inc,a,lo);hi=np.where(inc,hi,a)
    s=(lo+hi)*.5
    return s,np.maximum(u+s[...,None]*D,1.e-280)
def target_groups(old_raw):
    return old_raw[...,144:820].reshape(*old_raw.shape[:2],169,4).sum(-1)
def train_gamma(m,old_raw,curve):
    p=validate(curve,mode='curve'); beta=p['curve'][p['primary']]['beta_per_ns']
    tr,te,raw,layout=masks();U,A,k,V=parameters(m,beta)
    good=tr&V
    Y=target_groups(old_raw)
    if good.sum()<200:raise ValueError('Too few valid raw training centres')
    u,a,v=U[good],A[good],k[good];ys=Y[good]
    def cost(g):
        q=mixture(a,u,v,float(g));_,r=opt_mass(ys,q)
        return -float(np.sum(ys*np.log(r)))
    opt=minimize_scalar(cost,bounds=(-1.,1.),method='bounded',options={'xatol':0.0001,'maxiter':80})
    if not opt.success:raise ValueError('Component response hypothesis not fit')
    g=float(opt.x)
    return dict(gamma=g, objective='Old raw training profile Poisson NLL; free signal mass and constant dark per center',
      tau_reference_ns=5, normalized_weight_min=.5,normalized_weight_max=2.,
      training_centers=int(good.sum()), train_cost=opt.fun, train_no_transfer_cost=cost(0),
      beta_per_ns=beta, duration='compatibility diagnostic', estimates_old_tiff_read=False,
      source='same raw calibrated field only; no wavelength measurement provided')
def apply_gamma(m,profile):
    p=validate(profile,mode='curve');q=p['component_sensitivity']; U,A,k,good=parameters(m,q['beta_per_ns'])
    with np.errstate(divide='ignore',invalid='ignore',over='ignore',under='ignore'):
       t=1/k; dt=k*DT
       logw=np.log(A)+tiltweights(k,q['gamma'])+np.log(t)+144*dt+np.log(np.expm1(-4*dt)/np.expm1(-dt))
       logw=np.where(U,logw,-np.inf);w=np.exp(logw-logw.max(-1,keepdims=True)); w/=w.sum(-1,keepdims=True)
       y=(w*t).sum(-1)*256/255
    b=m['old_adc0_ns'];g=good&np.isfinite(y)
    return dict(value=np.where(g,y,np.nan),outcome=np.select([~m['valid'],~g],[1,3],0).astype('u1'),correction=np.where(g,y-b,np.nan))
def paired_raw_validation(m,old_raw,profile):
    p=validate(profile,mode='curve');q=p['component_sensitivity']
    tr,te,R,layout=masks();U,A,k,V=parameters(m,q['beta_per_ns']);use=te&V
    s=target_groups(old_raw)[use]; rng=np.random.default_rng(71647);a=rng.binomial(s,.5);b=s-a
    stats={}
    for tag in ('no_transfer','transfer'):
        cal=mixture(A[use],U[use],k[use],0 if tag.startswith('no_') else q['gamma'])
        _,pred=opt_mass(a,cal)
        score=-np.sum(b*np.log(pred),axis=-1)
        stats[tag]=dict(n_coordinates=int(use.sum()),summed_holdout_nll=float(np.sum(score)), median_nll_per_heldout_photon=float(np.median(score/np.maximum(1,b.sum(-1)))))
    stats['split_rule']='Each reserved center has independent photon thinning between nuisance estimation and score; neighboring centers still overlap. This is exploratory secondary reporting, not independent specimen validation.'
    return stats
