"""Independent PL1 2.9 Bin2 train/apply CLI. Apply never needs an old scan or TIFF."""
from __future__ import annotations
from pathlib import Path
import argparse,hashlib,time, json
import numpy as np
from .cal_profile import masks,save,load,validate
from .independent_cal import apply_analysis,train_curve,train_paired,prepare,obs_features
from .acquisition_guard import read_verified,write_json,write_rows,tiff,sha,configure,P
from pl1 import analysis

def work(path,role):
    return analysis.Analysis(read_verified(path,role,{}),channel=0)
def labels_only(raw,out,kind):
    tr,te,_,c=masks()
    if kind=='historical_3m_TIFF_label':
        from PIL import Image
        with Image.open(raw) as im:
            if im.size!=(40,40):raise ValueError('Expected native 40x40 TIFF as scalar lifetime')
            V=np.full((40,40),np.nan)
            # Only release training pixel values to the trainer; it receives
            # no materialized values in the reserved or guard bands.
            for j,i in zip(*np.where(tr)):V[j,i]=float(im.getpixel((int(i),int(j))))
    elif kind=='independent_3m_BIC_same_config':
        with np.load(raw,allow_pickle=False) as z:y=z['old_adc0_ns']
        if y.shape!=(40,40):raise ValueError('Unaligned independent 3m run')
        V=np.where(tr,y,np.nan)
    else:raise ValueError(kind)
    if (V[np.isfinite(V)]<=0).any():raise ValueError('Positive lifetimes required')
    with out.open('xb') as f:np.savez_compressed(f,training_ns=V,target_kind=np.array(kind),ledger=np.array(c['code_ledger_sha256']))
def read_train_labels(f):
    c=masks()[-1]
    with np.load(f,allow_pickle=False) as z:
        if set(z.files)!=set(('target_kind','ledger','training_ns')) or z['ledger'].item()!=c['code_ledger_sha256']:raise ValueError('Wrong split or label categories')
        return z['training_ns'],str(z['target_kind'].item())
def bind_acquisition(profile):
    from .cal_profile import seal
    return seal({**{k:v for k,v in profile.items() if k!="sha256_self"}, "acquisition_profile_sha256":P["_file_sha256"]})

def profile_curve(a):
    old,new=work(a.old,'3m'),work(a.new,'1m')
    p=train_curve(old,new)
    if a.component_response:
        from .component_transfer import train_gamma
        from .cal_profile import seal
        from .bin2_recovery import clipped_bin
        m,obs=prepare(new,'1m',p['shift'],workers=a.workers,progress=progress)
        G=clipped_bin(old.counts,2)[0]
        d=train_gamma(m['bic'],G,p)
        p=seal({**{k:v for k,v in p.items() if k!='sha256_self'},'component_sensitivity':d})
    p=bind_acquisition(p)
    save(a.profile,p)
    print('Curve profile',p['shift'],p['curve']['pre']['beta_per_ns'],p['curve']['late']['beta_per_ns'],p['sha256_self'])
def profile_paired(a):
    fit,cube=prepare(work(a.new,'1m'),'1m',a.shift,workers=a.workers,progress=progress)
    Y,k=read_train_labels(a.train_labels);features=obs_features(cube,fit['bic'],a.shift)
    p=train_paired(features,Y,target=k,shift=a.shift)
    p=bind_acquisition(p)
    save(a.profile,p)
    print('Paired profile',p['matched_target'],p['training_n'],p['sha256_self'])
def progress(n,total):
    if n%320==0 or n==total:print('Fitted',n,'of',total,flush=True)
def output(m,dest,profile,data_sha):
    dest.mkdir(parents=True,exist_ok=False)
    Z=m['base'];x=dict(uncalibrated=Z['old_adc0_ns'],fit_order=Z['order'],fit_valid=Z['valid'], fit_qc=Z['quality_flags'],
        photons=Z['photons'],support_pixels=Z['support_pixels'],background_native_per_bin=Z['b_per_bin'])
    h={}
    for k,v in m['branches'].items():
        x.update({k:v['value'],k+'_outcome':v['outcome'],k+'_delta':v['correction']})
        tiff(dest/(k+'_oldZ_ns.tif'),v['value'])
        tiff(dest/(k+'_outcome.tif'),v['outcome'],True)
        h[k]={str(j):int(c)for j,c in zip(*np.unique(v['outcome'],return_counts=True))}
    tiff(dest/'uncalibrated_oldZ_ns.tif',Z['old_adc0_ns'])
    write_rows(dest/'predictions.csv',x)
    with (dest/'predictions.npz').open('xb') as f:np.savez_compressed(f,**x)
    write_json(dest/'receipt.json',dict(profile_sha256=profile['sha256_self'],source_sha256=data_sha,acquisition_profile_sha256=P.get("_file_sha256"),mode=profile['mode'],
         role='1m',validation_use_of_old_reference='none',native_default_unchanged=True,bins=profile['axis'],shift=profile['shift'],states=h,
         outcome_codes={'0':'estimate','1':'uncalibrated fit invalid','2':'outside calibration training range',
            '3':'unphysical transfer or result','4':'estimate, correction limit activated'}))
def apply(a):
    p=load(a.profile);m=apply_analysis(work(a.raw,'1m'),p,workers=a.workers,progress=progress)
    output(m,a.out,p,sha(a.raw))
def main(argv=None):
    p=argparse.ArgumentParser(description=__doc__)
    c=p.add_subparsers(required=True,dest='action')
    f=c.add_parser('mask-labels');f.add_argument('reference',type=Path);f.add_argument('training_file',type=Path)
    f.add_argument('--kind',choices=['historical_3m_TIFF_label','independent_3m_BIC_same_config'],required=True)
    f.set_defaults(do=lambda a:labels_only(a.reference,a.training_file,a.kind))
    f=c.add_parser('train-curve');f.add_argument('old',type=Path);f.add_argument('new',type=Path);f.add_argument('profile',type=Path);f.add_argument('--component-response',action='store_true');f.add_argument('--workers',type=int,default=1);f.set_defaults(do=profile_curve)
    f=c.add_parser('train-paired');f.add_argument('new',type=Path);f.add_argument('train_labels',type=Path);f.add_argument('profile',type=Path)
    f.add_argument('--shift',type=int,default=103);f.add_argument('--workers',type=int,default=1);f.set_defaults(do=profile_paired)
    f=c.add_parser('apply');f.add_argument('raw',type=Path);f.add_argument('profile',type=Path);f.add_argument('out',type=Path)
    f.add_argument('--workers',type=int,default=1);f.set_defaults(do=apply)
    p.add_argument("--acquisition",type=Path,help="Private local fiber_pair.json; never shipped")
    a=p.parse_args(argv)
    if a.action != "mask-labels":
        if a.acquisition is None:
            p.error("--acquisition is required (put it before the subcommand)")
        configure(a.acquisition)
    a.do(a)
if __name__=='__main__':main()
