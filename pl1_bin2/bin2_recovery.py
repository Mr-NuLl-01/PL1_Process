"""Opt-in VV Bin2, closed spatial stencil, all rates / amplitudes / dark per center free.
No reference lifetime TIFF or per-coordinate baseline is an input to any estimate.
"""
from __future__ import annotations
import argparse, time
from pathlib import Path
import numpy as np
from .recovery05 import Gate,fit_cube
from .acquisition_guard import read_verified, prompt, check_clock, check_profile, write_json, write_rows, tiff
DT=100.067146/1024
SHIFT={ '3m':0, '1m':103 }
GATES={'history': (144,820), 'tail': (156,820)}
BEST_RULE="Lowest AICc among numerically valid orders 1,2,3, same incoming photons. Sensitivity BIC stays separate."
def clipped_bin(raw,bin_factor):
    raw=np.asarray(raw)
    if not isinstance(bin_factor,int) or isinstance(bin_factor,bool) or bin_factor not in (0,2):
        raise ValueError('Only exact Bin0 or VV Bin2 is supported')
    if raw.ndim!=3 or raw.dtype.kind not in 'iu' or not raw.size or raw.min()<0 or raw.max()>2**32-1:
        raise ValueError('Require nonnegative acquired ADC counts in [0,2^32)')
    h,w,_=raw.shape
    r=bin_factor
    if not r:return raw,np.ones((h,w),dtype='u1')
    # Rectangle inclusion by integral image, keeping the output center coordinates unchanged.
    a=np.pad(np.cumsum(np.cumsum(raw,axis=0,dtype='i8'),axis=1,dtype='i8'),((1,0),(1,0),(0,0)))
    y,x = np.indices((h,w))
    y0=np.maximum(y-r,0);x0=np.maximum(x-r,0)
    y1=np.minimum(y+r+1,h);x1=np.minimum(x+r+1,w)
    pooled=a[y1,x1]-a[y0,x1]-a[y1,x0]+a[y0,x0]
    return pooled,((y1-y0)*(x1-x0)).astype('u1')
def guarded(work,role):
    import pl1
    if pl1.__version__ not in ('2.9.0','2.9.1'):raise ValueError('This module requires PL1 2.9.0 or 2.9.1')
    if role not in SHIFT or work.channel!=0 or not work.has_trace:raise ValueError('Expected 3m or 1m Ch1 TD')
    if work.n!=1024 or not np.isclose(work.dataset.bin_ns,DT,rtol=1.e-7) or list(work.active)!=[20,992]:
        raise ValueError('Expected original 1024-bin, Ch1 same clock profile')
    if list(work.dataset.metadata.get('channel_ids',[])) not in ([0],[0,1]):raise ValueError('Channel identity mismatch')
    check_profile()
    q=work.dataset.metadata
    if q.get('synthetic',False) or q.get('file_version')!=1 or q.get('series_count')!=1 or q.get('frame_count')!=1:
        raise ValueError('Require original single-frame single-series V1 data')
    raw=work.counts
    if raw.dtype.kind not in 'ui' or raw.min()<0 or raw[...,:20].any() or raw[...,992:].any():
        raise ValueError('Require unshifted native ADC counts')
    return check_clock(prompt(raw.sum((0,1),dtype='u8')),role)
def fit_analysis(work,role,*,bin_factor=0,gate_old=GATES['history'],rebin=4,workers=1,progress=None,starts=None,orders=(1,2,3)):
    """Pure sidecar for a live PL1 Analysis. Default remains Bin0. Pass bin_factor=2 explicitly."""
    guarded(work,role)
    if len(gate_old)!=2:raise ValueError('Expected two half-open old ADC indices')
    off=SHIFT[role];start,stop=gate_old;g=Gate(start-off,stop-off,off,work.dataset.bin_ns,rebin)
    pool,area=clipped_bin(work.counts,bin_factor); g.check(pool.shape[-1])
    m=fit_cube(pool,g,orders,workers,starts,progress)
    for k,z in m.items():
        z['support_pixels']=area
        np.testing.assert_array_equal(z['photons'],pool[...,g.start:g.stop].sum(-1))
    return m
def fit_point(work,role,x,y,*,bin_factor=0,gate_old=GATES['history'],rebin=4,starts=None,orders=(1,2,3)):
    """One native coordinate, same rule as the full map. No caller defaults edited."""
    guarded(work,role)
    h,w,_=work.counts.shape
    if type(x) is not int or type(y) is not int or not (0<=x<w and 0<=y<h):raise ValueError('Need integer zero-based in-image coordinate')
    if type(bin_factor) is not int or bin_factor not in (0,2):raise ValueError('Only Bin0 or Bin2')
    r=bin_factor
    data=work.counts[max(y-r,0):min(y+r+1,h),max(x-r,0):min(x+r+1,w)]
    area=data.shape[0]*data.shape[1]
    obs=data.sum((0,1),dtype='i8')[None,None,:]
    off=SHIFT[role];g=Gate(gate_old[0]-off,gate_old[1]-off,off,work.dataset.bin_ns,rebin)
    m=fit_cube(obs,g,orders,1,starts)
    return dict(x0=x,y0=y,support_pixels=area,result={key:{f:v[0,0].item() for f,v in j.items()} for key,j in m.items()})

def save_maps(m,dest):
    for k,z in m.items():
        dd=dest/k;dd.mkdir(exist_ok=False)
        np.savez_compressed(dd/'maps.npz',**z)
        write_rows(dd/'pixels.csv',z)
        for f in ('old_adc0_ns','gate_ns','support_pixels','status','quality_flags','valid','order'):
            tiff(dd/(f+'.tif'),z[f],z[f].dtype.kind in 'biu')
def main(raw,dest,role,bin_factor=2,gate='history',workers=1,starts=None,orders=(1,2,3)):
    from pl1 import analysis
    info=dict(method='independent profile Poisson MLE',role=role,bin_factor=bin_factor,weights='integer sum, clipped non-wrapped, no division',
        gate_old=GATES[gate],gate_native=[s-SHIFT[role] for s in GATES[gate]],relative_shift_bins=SHIFT[role],rebin=4,free_parameters_per_order='2*k+1; y conditioned on N; no fixed rates / amplitudes / dark',model_select=BEST_RULE,
        reference_TIFF_used=False, orders=list(orders),span='multistart, see recovery05.py', status='running')
    ds=read_verified(raw,role,info); t=time.perf_counter(); dest.mkdir(parents=True,exist_ok=False); write_json(dest/'audit.json',info)
    def progress(i,n):
        if i%320==0 or i==n:print(role,gate,i,n,round(time.perf_counter()-t,1),flush=True)
    m=fit_analysis(analysis.Analysis(ds),role,bin_factor=bin_factor,gate_old=GATES[gate],progress=progress,workers=workers,starts=starts,orders=orders)
    save_maps(m,dest)
    info.update(status='finished',elapsed_s=time.perf_counter()-t,support_counts={str(x):int(np.sum(m['k1']['support_pixels']==x)) for x in np.unique(m['k1']['support_pixels'])},
        results={k:dict(valid=int(v['valid'].sum()),reliable=int(v['reliable'].sum()),order_hist={str(j):int(np.sum(v['order']==j)) for j in (0,1,2,3)}) for k,v in m.items()})
    write_json(dest/'audit.json',info)
def cli():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('raw',type=Path);p.add_argument('dest',type=Path);p.add_argument('--role',required=True,choices=SHIFT)
    p.add_argument('--bin-factor',type=int,default=2,choices=[0,2]);p.add_argument('--gate',default='history',choices=GATES)
    p.add_argument('--workers',type=int,default=1)
    a=p.parse_args();main(a.raw,a.dest,a.role,a.bin_factor,a.gate,a.workers)
if __name__=='__main__':cli()
