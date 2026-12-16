"""Immutable data split and canonical NumPy-free profile validation."""
from __future__ import annotations
import hashlib,json
from pathlib import Path
import numpy as np
SCHEMA="pl1-ch1-vv-bin2-calibration/1"
AXIS=dict(gate_old=[144,820],raw_adc_bins=1024,rebin=4,tac_ns=100.067146, bin_factor=2,channel=0)
SHAPE=(40,40)
# Freeze before labels are read. Each test block is contiguous and includes
# representative edge or interior centers. Rectangles are x0,x1,y0,y1, half-open.
HOLD=[(0,10,0,10),(25,35,0,10),(7,17,26,36),(30,40,30,40)]
FNS=['short_ratio','mid_ratio','slow_ratio','tail_ratio','photon_log','background_group','tau_fast_log']
MAX_CORRECTION=2.0
def enc(o):return json.dumps(o,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()
def checksum(o):return hashlib.sha256(enc(o)).hexdigest()
def seal(o):
    d={**o}
    if 'sha256_self' in d:raise ValueError('Sealed already')
    d['sha256_self']=checksum(d);return d
def masks(shape=SHAPE):
    if tuple(shape)!=SHAPE:raise ValueError('Registered split requires the 40x40 calibration pair.')
    y,x=np.indices(shape)
    def ext(n):
        m=np.zeros(shape,bool)
        for a,b,c,d in HOLD:m|=(x>=a-n)&(x<b+n)&(y>=c-n)&(y<d+n)
        return m
    test=ext(0);train=~ext(4); rawtrain=~ext(2)
    training_support=np.zeros(shape,bool)
    for j,i in zip(*np.where(train)):
        training_support[max(0,j-2):min(shape[0],j+3),max(0,i-2):min(shape[1],i+3)]=True
    assert not np.any(training_support&~rawtrain)
    m=np.zeros(shape,dtype='u1');m[test]=2;m[train]=1
    name=['guard','train','test']
    desc=dict(shape=list(shape),rectangles=[list(a)for a in HOLD],support_radius=2,center_guard_radius=4,
        code_ledger_sha256=hashlib.sha256(m.tobytes()).hexdigest(),centers={name[j]:int((m==j).sum())for j in range(3)},
        raw_training_pixels=int(rawtrain.sum()),raw_pixel_overlap=0,
        rule='Train centers have zero overlap with any reserved 5x5 raw support. Diagnostics fit aggregate raw photons only within union of allowed training supports.', prospective='Before this calibration train. Previous project-level aggregate plots existed; validation is within-field, not an unseen specimen.')
    return train,test,training_support,desc
def validate(profile,*,mode=None):
    d=dict(profile);got=d.pop('sha256_self',None)
    if checksum(d)!=got or d.get('schema')!=SCHEMA or d.get('axis')!=AXIS:raise ValueError('Profile fingerprint, schema, or processing axis differs.')
    if d['mode'] not in ('curve','paired') or (mode and d['mode']!=mode):
        raise ValueError('Unrecognized calibration transfer mode')
    if type(d['shift']) is not int or abs(d['shift']-103)>2:raise ValueError('Profile time origin outside registered fiber family')
    if d['split']['code_ledger_sha256']!=masks()[-1]['code_ledger_sha256']:
        raise ValueError('Unexpected training/test splits')
    if d['mode']=='curve':
        t=d.get('curve',{})
        expected={'late','pre'}
        if set(t)!=expected or not all(np.isfinite(v['beta_per_ns']) and abs(v['beta_per_ns'])<.02 and np.isfinite(v['intercept']) and abs(v['intercept'])<3 for v in t.values()):
            raise ValueError('Invalid curve response')
        if d.get('primary')!='pre':raise ValueError('The chosen physical dark anchor was preregistered as pre.')
        if 'component_sensitivity' in d:
            z=d['component_sensitivity']
            if not (-1.<=z['gamma']<=1. and z['tau_reference_ns']==5 and z['normalized_weight_min']==.5 and z['normalized_weight_max']==2. and z['beta_per_ns']==t['pre']['beta_per_ns']):
                raise ValueError('The secondary transfer lies outside declared bounds.')
    else:
        algo=d['predictor']
        if set(algo)!=set(('center','offset','affine','residual_shape')):raise ValueError('Undisclosed algorithm variant')
        if set(d['domains'])!=set(['old_adc0_ns']+FNS):
            raise ValueError('Domain/feature mismatch')
        for v in d['domains'].values():
            if len(v)!=2 or not (np.isfinite(v[0]) and np.isfinite(v[1]) and v[0]<=v[1]):raise ValueError('Invalid training-domain range')
        z=algo['residual_shape']
        if z['features']!=FNS or any(len(z[k])!=len(FNS) for k in ('mu','scale','coef')) or any(s<=0 for s in z['scale']):
            raise ValueError('Unexpected shape features')
        if d.get('matched_target') not in ('historical_3m_TIFF_label','independent_3m_BIC_same_config'):
            raise ValueError('Missing target type')
    return d
def save(f,o):
    f=Path(f);f.parent.mkdir(parents=True,exist_ok=True)
    with f.open('x',encoding='utf-8') as q:json.dump(o,q,allow_nan=False,ensure_ascii=False,indent=2,sort_keys=True);q.write('\n')
def load(f,mode=None):
    q=json.loads(Path(f).read_text(encoding='utf-8'))
    validate(q,mode=mode);return q
