"""PL1 2.9 / VistaVision Bin 2 independent fitting-calibration profiles.

train reading reference is isolated; apply has no parameter for old data.
The ordinary PL1 native/ISS setting is not changed. Scope: supplied 375-nm Ch1
clock/optics profile and same 40x40 training field; beyond-field use is flagged.
"""
from __future__ import annotations
from pathlib import Path
import hashlib
import numpy as np
from scipy.optimize import least_squares
from .cal_profile import AXIS,SCHEMA,FNS,HOLD,MAX_CORRECTION,masks,validate,seal
from .bin2_recovery import clipped_bin,guarded
from .recovery05 import fit_cube,Gate
from .math_helpers import DT
from .acquisition_guard import prompt, P
from .curve_response import estimate as response_estimate

def obs_features(counts,base,shift):
    """Fixed explanatory features from the 1m observation and its own model only."""
    # These are measured shape contrasts, not the mapping centroid or location.
    # Positive raw-count combinations avoid unstable background-subtraction ratios.
    q=np.asarray(counts)
    h0=q[...,144-shift:184-shift].sum(-1)
    h1=q[...,184-shift:252-shift].sum(-1)
    h2=q[...,252-shift:360-shift].sum(-1)
    h3=q[...,360-shift:540-shift].sum(-1)
    h4=q[...,540-shift:820-shift].sum(-1)
    dim=q.shape[:2]
    cnt=h0+h1+h2+h3+h4
    if not np.array_equal(cnt,base['photons']):raise ValueError('Calibration features and selected fit photons disagree')
    A=base['support_pixels'];T=base['life1_ns']
    opt={'old_adc0_ns':base['old_adc0_ns'],'short_ratio':np.log((h0+.5)/(h1+.5)),
         'mid_ratio':np.log((h1+.5)/(h2+.5)), 'slow_ratio':np.log((h2+.5)/(h3+.5)),
         'tail_ratio':np.log((h3+.5)/(h4+.5)), 'photon_log':np.log((cnt+.5)/A),
         'background_group':4*base['b_per_bin']/A,'tau_fast_log':np.log(T)}
    if any(v.shape!=dim for v in opt.values()):raise ValueError('Coordinate alignment broken')
    return opt
def prepare(work,role,shift=103,*,workers=1,progress=None):
    guarded(work,role)
    sh=0 if role=='3m' else shift
    if type(sh)is not int or (sh and abs(sh-103)>2):raise ValueError('Out of validated timing family')
    g=Gate(144-sh,820-sh,sh,work.dataset.bin_ns,4);cols,area=clipped_bin(work.counts,2)
    m=fit_cube(cols,g,workers=workers,progress=progress)
    for x in m.values():
        x['support_pixels']=area
        np.testing.assert_array_equal(x['photons'],cols[...,g.start:g.stop].sum(-1))
    return m,cols
def training_dark_prediction(mean,new,shift,style,n):
    if shift!=103:
        # response_estimate compares 3m bin j and 1m j-103. Align the estimated
        # integer shift to this coordinate only; dark windows stay measured.
        return fit_response_shift(mean,new,shift,style,n)
    return response_estimate(mean,new,n,style)
def fit_response_shift(old,new,s,style,n):
    # Rare ±1–2 bin variant: shift only the model-inference gate. Keep the raw
    # dark anchors unchanged. A signed copy to disjoint time segments guarantees
    # both dark windows still see identical unmodified raw counts.
    import numpy as np
    z=new.copy()
    z[40:730]=new[40+103-s:730+103-s]
    return response_estimate(old,z,n,style)
def train_curve(w3,w1):
    guarded(w3,'3m');guarded(w1,'1m')
    tr,te,R,split=masks(w3.counts.shape[:2])
    if w1.counts.shape!=w3.counts.shape:raise ValueError('Paired Ch1 calibrators need matching field dimensions')
    a,b=w3.counts[R].sum(0,dtype='f8'),w1.counts[R].sum(0,dtype='f8')
    f0,f1=prompt(a),prompt(b)
    sh=int(np.rint(f0['leading_half_bin']-f1['leading_half_bin']))
    if abs(sh-103)>2:raise ValueError('Physical shift inconsistent with registered timing')
    curve={i:training_dark_prediction(a,b,sh,i,int(R.sum())) for i in ('pre','late')}
    for q in curve.values():q.update(raw_train_digest3=hashlib.sha256(a.tobytes()).hexdigest(),raw_train_digest1=hashlib.sha256(b.tobytes()).hexdigest())
    out=seal(dict(mode='curve',schema=SCHEMA,axis=AXIS,shift=sh,split=split,primary='pre',curve=curve,
      method='Free positive exponential components and offset. Originally fitted 1m decays, then inverse channel gain/time tilt changes rates analytically.',
      phi='S1(t)=gain*exp(beta*t_CW)*S3(t) plus measured independent constant background. Gain cancels in projected lifetime; adds beta to each signal rate.',
      timing_3m_half=float(f0['leading_half_bin']),timing_1m_half=float(f1['leading_half_bin']),role='1m',
      note='Empirical effective response on this sample, not a calibrated real IRF. Both Pre dark and Late dark are fixed branches; only Pre is preregistered primary.'))
    validate(out,mode='curve');return out
def train_paired(X,masked_label,*,target,shift=103):
    train,held,raw,split=masks()
    if masked_label.shape!=train.shape or np.isfinite(masked_label[~train]).any():
        raise ValueError('Trainer refuses labels from outside the registered training centers.')
    if set(X)!=set(['old_adc0_ns']+FNS):raise ValueError('Unexpected model features; no XY accepted')
    if any(v.shape!=train.shape for v in X.values()):raise ValueError('Unexpected dimensions')
    good=train&np.isfinite(masked_label)
    for v in X.values():good&=np.isfinite(v)
    if good.sum()<200:raise ValueError('Too few independent-block training centers')
    b=X['old_adc0_ns'][good];u=np.median(b);y=masked_label[good]
    if (y<=0).any():raise ValueError('Reject nonpositive lifetime targets')
    w=np.stack([X[k][good] for k in FNS],-1);mu=np.mean(w,0);std=np.std(w,0)
    if not np.isfinite(std).all():raise ValueError('Invalid feature scales')
    std=np.maximum(std,1.e-8); z=(w-mu)/std
    # Equal-area center weights; all optimization uses training centers only.
    # Soft L1 f_scale=0.5 ns; regularization λ/2 ||γ||² with λ=.04*n_train.
    n=len(b);gamma=.04*n;R=np.eye(len(FNS))*np.sqrt(gamma)
    y0=float(np.median(y))
    a0=least_squares(lambda p:p[0]+p[1]*(b-u)-y,np.r_[y0,1.0],
        bounds=([0.,0.],[500.,2.5]),loss='soft_l1',f_scale=.5,max_nfev=1000)
    # Quadratic coefficient shrinkage via residual transformation; least_squares
    # soft-L1 would otherwise also soften these penalty residuals.
    def robust(e):
        return e*np.sqrt(2/(np.sqrt(1+(e/.5)**2)+1))
    def curves(p):
        return np.r_[robust(p[0]+p[1]*(b-u)+z@p[2:]-y), R@p[2:]]
    c0=least_squares(curves,np.r_[y0,.7,np.zeros(len(FNS))],bounds=([0.,.50]+[-.6]*len(FNS),[500.,2.0]+[.6]*len(FNS)),
       method='trf',jac='3-point',max_nfev=1000,ftol=1.e-11,xtol=1.e-11,gtol=1.e-9)
    if not(a0.success and c0.success):raise ValueError('Calibration model did not converge')
    domains={k:[float(v[good].min()),float(v[good].max())] for k,v in X.items()}
    modes=dict(center={'value':y0},offset={'delta':float(np.median(y-b))},
        affine=dict(intercept=float(a0.x[0]), slope=float(a0.x[1]),anchor=float(u)),
        residual_shape=dict(intercept=float(c0.x[0]),slope=float(c0.x[1]),anchor=float(u),
            features=FNS, mu=mu.tolist(),scale=std.tolist(),coef=c0.x[2:].tolist(),coef_limit=.6,base_slope_floor=.5,ridge_lambda=gamma))
    out=seal(dict(mode='paired',schema=SCHEMA,axis=AXIS,shift=shift,split=split,
       training_n=int(good.sum()),training_label_sha256=hashlib.sha256(np.asarray(y,dtype='<f8').tobytes()).hexdigest(),
       matched_target=target,predictor=modes,domains=domains,role='1m',primary='residual_shape',
       reject_rule='Each input used must be inside its training min/max; no auto fill for invalid/rejected fits.',
       correction_limit_ns=MAX_CORRECTION,
       fit_protocol='Fixed, prespecified bounded robust residual shape; X,Y are not accepted features. Offset, affine and constant diagnostics also retained.',
       forward_status='same_field_holdout_pending'))
    validate(out,mode='paired');return out
def curve_apply(m,profile,dark):
    p=validate(profile,mode='curve')['curve'][dark];beta=p['beta_per_ns']
    r=m['order'];sh=r.shape;b=m['old_adc0_ns'];valid=m['valid'];A=np.stack([m[f'a{k}_per_bin']for k in (1,2,3)],-1)
    T=np.stack([m[f'life{k}_ns']for k in (1,2,3)],-1)
    use=np.arange(1,4)<=r[...,None]
    rate=np.full(T.shape,np.nan); zz=use & np.isfinite(T) & (T>0)
    rate[zz]=1./T[zz]+beta
    a_good=np.isfinite(A)&(A>0) # active only
    okwt=(~use | ((rate>0)&a_good)).all(-1)&valid&np.isfinite(b)&((r>0)&(r<=3))
    gold=144
    with np.errstate(invalid='ignore',over='ignore',under='ignore',divide='ignore'):
        T0=np.where(use,1./rate,1.);d=DT/T0
        wl=np.log(np.where(use,A,1.))+np.log(T0)+gold*d+np.log(np.expm1(-4*d)/np.expm1(-d))
        wl=np.where(use,wl,-np.inf)
        z=np.exp(wl-wl.max(-1,keepdims=True));z/=z.sum(-1,keepdims=True)
        tt=np.sum(z*T0,-1)*256/255
    valid_c=okwt&np.isfinite(tt)
    return dict(value=np.where(valid_c,tt,np.nan), outcome=np.select([~valid,~valid_c],[1,3],0).astype('u1'),
         derived_rate=rate, correction=np.where(valid_c,tt-b,np.nan))
def paired_apply(X,base,profile,method):
    d=validate(profile,mode='paired')
    p=d['predictor'][method]; b=X['old_adc0_ns']
    Xn=base['valid']&np.isfinite(b)&(b>0)
    def ins(k):
        low,high=d['domains'][k]; tolerance=max(1.,abs(low),abs(high))*1.e-12
        return np.isfinite(X[k])&(X[k]>=low-tolerance)&(X[k]<=high+tolerance)
    domain=ins('old_adc0_ns')
    if method=='center':y=np.full(b.shape,p['value']);domain=np.ones_like(domain)
    elif method=='offset':y=b+p['delta']
    elif method=='affine':y=p['intercept']+p['slope']*(b-p['anchor'])
    elif method=='residual_shape':
        for k in FNS:domain&=ins(k)
        w=np.stack([X[k] for k in p['features']],-1)
        z=(w-p['mu'])/p['scale']
        y=p['intercept']+p['slope']*(b-p['anchor'])+z@np.asarray(p['coef'])
    else:raise ValueError(method)
    # The constant and unrestricted affine are reference-only. The operational
    # constrained branch logs saturation explicitly, without hiding output.
    limited=(np.abs(y-b)>d['correction_limit_ns']) & domain & Xn & (method=='residual_shape')
    if method=='residual_shape':y=np.clip(y,b-d['correction_limit_ns'],b+d['correction_limit_ns'])
    ok=np.isfinite(y)&(y>0.)
    status=np.select([~Xn,~domain,~ok,limited],[1,2,3,4],0).astype('u1')
    good=Xn&domain&ok
    return dict(value=np.where(good,y,np.nan),outcome=status,correction=np.where(good,y-b,np.nan))
def check_acquisition_binding(profile):
    declared=profile.get("acquisition_profile_sha256")
    if declared is not None and declared!=P.get("_file_sha256"):
        raise ValueError("Calibration profile and local acquisition profile differ")

def apply_analysis(work,profile,*,workers=1,progress=None):
    """V2.9 Analysis in, separate results out. No source setting edited."""
    validate(profile)
    check_acquisition_binding(profile)
    models,cube=prepare(work,'1m',profile['shift'],workers=workers,progress=progress)
    base=models['bic']
    if profile['mode']=='curve':
        branches={k:curve_apply(base,profile,k) for k in ('pre','late')}
        if 'component_sensitivity' in profile:
            from .component_transfer import apply_gamma
            branches['component_sensitivity']=apply_gamma(base,profile)
    else:
        X=obs_features(cube,base,profile['shift'])
        branches={k:paired_apply(X,base,profile,k) for k in profile['predictor']}
    return dict(base=base,branches=branches)

def apply_point(work,profile,x,y):
    """Apply to exactly one original coordinate using the same clipped 5×5 data."""
    validate(profile);check_acquisition_binding(profile);guarded(work,'1m')
    h,w,n=work.counts.shape
    if type(x) is not int or type(y) is not int or not (0<=x<w and 0<=y<h):
        raise ValueError('In-image zero-based integer coordinate required')
    R=work.counts[max(0,y-2):min(h,y+3),max(0,x-2):min(w,x+3)]
    A=R.shape[0]*R.shape[1]; pooled=R.sum((0,1),dtype=np.int64)[None,None,:]
    off=profile['shift'];g=Gate(144-off,820-off,off,work.dataset.bin_ns,4)
    result=fit_cube(pooled,g);z=result['bic'];z['support_pixels']=np.full((1,1),A,dtype='u1')
    if profile['mode']=='curve':
        modes={key:curve_apply(z,profile,key) for key in ('pre','late')}
        if 'component_sensitivity' in profile:
            from .component_transfer import apply_gamma
            modes['component_sensitivity']=apply_gamma(z,profile)
    else:
        X=obs_features(pooled,z,profile['shift'])
        modes={key:paired_apply(X,z,profile,key)for key in profile['predictor']}
    return dict(x0=x,y0=y,base_ns=float(z['old_adc0_ns'][0,0]),valid=bool(z['valid'][0,0]),
                support=A,branches={k:dict(value_ns=float(v['value'][0,0]),outcome=int(v['outcome'][0,0])) for k,v in modes.items()})
