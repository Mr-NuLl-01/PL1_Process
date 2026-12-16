# coding: utf-8
"""Read-only acquisition guards and export helpers from the validated 1×1 timing kit."""
from __future__ import annotations
import os
for key in ("OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "OMP_NUM_THREADS"):
    os.environ.setdefault(key,"1")
import argparse, csv, hashlib, json, re, sys, zipfile
from pathlib import Path
from datetime import datetime
import numpy as np
from PIL import Image
import pl1
from pl1 import fit,reader

ROOT=Path(__file__).resolve().parent
P={}
RAW_SUFFIX=(".iss-tdflim",".tdflim")
class Stop(ValueError):
    """A file requires a new calibration or manual review."""
def need(ok,msg):
    if not ok:raise Stop(msg)
def sha(path):
    with open(path,"rb") as f:return hashlib.file_digest(f,"sha256").hexdigest()

def configure(path):
    """Require an explicit local optics recipe; no real setup is shipped."""
    if pl1.__version__ not in ("2.9.0", "2.9.1"):
        raise Stop("PL1 version must be 2.9.0 or 2.9.1")
    p=Path(path)
    if p.stat().st_size>65536:
        raise Stop("Acquisition profile too large")
    d=json.loads(p.read_text(encoding="utf-8-sig"))
    for name in ("primary_channel_id","adc_bins","tac_ns","macroclock_hz","active","roles",
                 "max_first_ratio","contrast_guard","edge_allowed_bins","set_required",
                 "laser_nm","nominal_percent","objective","pinhole_um","detector",
                 "excitation_dichroic","emission_dichroic","source_dwell_value_unit_unknown"):
        need(name in d,f"Missing acquisition profile field: {name}")
    need(d["adc_bins"]==1024 and d["active"]==[20,992] and abs(d["tac_ns"]-100.067146)<1.e-5 and d["primary_channel_id"]==0,
         "Unsupported processing axis for this experimental engine")
    need(set(d["roles"])=={"1m","3m"} and d["set_required"],"Incomplete paired acquisition profile")
    for r in d["roles"].values():
        need(0 <= r["check_halfbin"] < r["max_smoothed_peak_bin"] < 1024,"Invalid acquisition timing")
    d["_file_sha256"]=sha(p)
    P.clear()
    P.update(d)
    return d["_file_sha256"]

def check_profile():
    need(bool(P),"Explicit local acquisition configuration required; see Bin2 documentation")
def plain(x):
    if isinstance(x,np.ndarray):return plain(x.tolist())
    if isinstance(x,np.generic):return plain(x.item())
    if isinstance(x,float) and not np.isfinite(x):return None
    if isinstance(x,dict):return {str(k):plain(v) for k,v in x.items()}
    if isinstance(x,(list,tuple)):return [plain(v) for v in x]
    return x
def write_json(path,obj):
    path.write_text(json.dumps(plain(obj),ensure_ascii=False,indent=2,allow_nan=False)+"\n",encoding="utf-8")
def q(x):
    return np.quantile(x,[.025,.25,.5,.75,.975]).tolist() if np.size(x) else [None]*5
def tiff(outfile,data,integer=False):
    d=np.asarray(data,dtype=np.uint8 if integer else np.float32)
    Image.fromarray(d).save(outfile,format="TIFF")
    with Image.open(outfile) as f:
        if not np.array_equal(np.asarray(f),d,equal_nan=True):raise RuntimeError(f"TIFF 复读不一致：{outfile.name}")
def safe_cell(x):
    v=str(x)
    return "'"+v if v.lstrip().startswith(("=","+","-","@")) else v

def prompt(hist):
    """Only used to CHECK, not to choose a gate, shift a pixel, or fit a lifetime."""
    lo,hi=P["active"]; y=np.asarray(hist,float)
    need(y.shape==(P["adc_bins"],) and y.min()>=0 and y.sum()>0,"主通道曲线为空或格式不匹配。")
    x=np.arange(-6,7);w=np.exp(-.5*(x/1.5)**2); w/=w.sum()
    smooth=np.convolve(y,w,mode="same")
    peak=lo+int(np.argmax(smooth[lo:hi])); base=float(np.median(y[hi-120:hi]))
    high=float(smooth[peak]);h=.5*(base+high)
    loc=np.flatnonzero(smooth[lo:peak+1]>=h)
    need(len(loc)>0 and high>base,"无法识别显著上升沿。")
    k=int(loc[0]+lo)
    need(k>lo and smooth[k]>smooth[k-1],"左端疑截断或无明确上升沿。")
    edge=k-1+(h-smooth[k-1])/(smooth[k]-smooth[k-1])
    return dict(leading_half_bin=float(edge),smooth_peak=peak,global_raw_peak=lo+int(np.argmax(y[lo:hi])),
                first_over_smooth_peak=float(y[lo]/high),tail_median=base,contrast=(high-base)/np.sqrt(base+high))
def check_clock(info,role):
    e=info["leading_half_bin"]; ref=P["roles"][role]
    need(info["first_over_smooth_peak"]<=P["max_first_ratio"],"最早有效道偏高，可能存在截断或高背景。")
    need(info["contrast"]>=P["contrast_guard"],"全图上升沿对比不足，请先确认 IRF/参考样。")
    need(abs(e-ref["check_halfbin"])<=P["edge_allowed_bins"],
         f"上升半高在 {e:.2f} 道，超出 {role} 参考 ±{P['edge_allowed_bins']} 道；停止，未按样品自动调窗。")
    need(info["smooth_peak"]<=ref["max_smoothed_peak_bin"],"主峰太迟，已超出参考光路的时序检查范围。")
def read_optics(path):
    # Only parse the optics fields, not user identity, file locations or comments.
    with zipfile.ZipFile(path) as z:
        core=reader._core(z)
    def unique(key):
        nodes=core.findall(key)
        need(len(nodes)==1 and nodes[0].text,"缺少或重复的光路/通道设置，请核对。")
        return nodes[0].text
    channel_ids=core.findall("ChannelIds/ChannelId")
    need(len(channel_ids)>=1 and int(channel_ids[0].text)==P["primary_channel_id"],"未明确首通道为 ID=0。")
    text=unique("AlbaSystemSettings/withComments").replace("μ","µ")
    need(len(re.findall(r"Laser-\d+\s+Wavelength",text,re.I))==1,"激发光源不唯一或信息缺失。")
    def capture(pattern,source=text):
        found=re.findall(pattern,source,flags=re.I|re.M)
        need(len(found)==1,"采集光学信息缺失或重复；请核对光路。")
        return found[0]
    l,p=capture(r"Laser-1\s+Wavelength,\s*Intensity\s*:\s*([0-9.]+)\s*nm,\s*([0-9.]+)\s*%")
    ch1=capture(r"\[Ch1\]([^\[]+)")
    ph=capture(r"Pinhole Size\s*-\s*:\s*([0-9.]+)\s*(?:µ|u)m",ch1)
    det=capture(r"Detector Module\s*-\s*:[ \t]*([^\n\r]+)",ch1).strip()
    obj=capture(r"Microscope Objective Magnification\s*-\s*:\s*([0-9.]+)")
    exc=capture(r"Excitation Dichroic[ \t]*:[ \t]*#\d+[-\s]+([^\r\n]+)").strip()
    ed=capture(r"Emission Dichroic[^\r\n:]*:[ \t]*#\d+[-\s]+([^\r\n]+)").strip()
    filt=capture(r"Emission Filter[ \t-]*:([^\r\n]*)",ch1).strip()
    need(not filt,"Ch1 发射滤片记录和参考不一致。")
    return dict(laser_nm=float(l),nominal_percent=float(p),objective=float(obj),pinhole_um=float(ph),
                detector=det,excitation_dichroic=exc,emission_dichroic=ed)
def check_settings(ds,setup,optic):
    m=ds.metadata;lo,hi=P["active"]
    need(not m.get("synthetic",False),"合成数据不可作为实测转移。")
    need(m["file_version"]==1 and m["series_count"]==m["frame_count"]==1 and
         m["acquisition"]["axes"]["plane_declared"] and m["acquisition"]["axes"]["layout"]=="XY",
         "仅接受已明确标注的 v1 XY 单帧单时刻；未猜测帧、Z 或时间轴。")
    need(m["channel_ids"] in ([0],[0,1]),"通道编号或次序超出已核对范围。")
    need(ds.counts.shape[-1]==P["adc_bins"] and abs(m["tac_ns"]-P["tac_ns"])<=.00001,
         "TAC/ADC 与基准不一致，不能套用 103 道差。")
    need(m["macro_clock_hz"] is not None and abs(m["macro_clock_hz"]-P["macroclock_hz"])<=1,
         "宏时钟不匹配；不将宏时钟当成激发重复频率。")
    need(not any("与主文件不同" in note for note in m["warnings"]),"原始数据与 SET 关键字段矛盾。")
    need(all(m["set_parameters"].get(k)==v for k,v in zip(("SP_IMG_X","SP_IMG_Y"),ds.counts.shape[1:3][::-1])),
         "SET 与图像尺寸不匹配。")
    fields={}
    # PL1 verifies each SET before this supplemental CFD/sync comparison.
    for k,b in re.findall(rb"\[\s*(SP_\w+)\s*,\s*[IUF]\s*,\s*([^\],]+)\s*\]",setup.read_bytes()):
        k=k.decode("ascii")
        if k in P["set_required"]:
            x=float(b)
            need(k not in fields or fields[k]==x,f"SET 参数冲突：{k}")
            fields[k]=x
    for k,v in P["set_required"].items():
        need(k in fields and np.isclose(v,fields[k],rtol=1e-7,atol=1e-7),f"采集参数 {k} 缺失或改变。")
    for k,v in optic.items():need(P[k]==v,f"光路记录 {k} 改变或未知；需独立评估。")
    x=ds.counts[0]
    need(not x[...,:lo].any() and not x[...,hi:].any() and x[...,lo].any() and x[...,hi-1].any(),
         "Ch1 有效门边界和 SET 的数据证据不足或矛盾。")
    need(int(x.max())<np.iinfo(x.dtype).max,"Ch1 存在满量程时间道。")
    dwell=m["acquisition"]["timing"].get("PixelDwellTime",{}).get("value")
    return dict(optics=optic,dwell_raw=dwell,dwell_differs=(dwell is None or not np.isclose(dwell,P["source_dwell_value_unit_unknown"])),
                channel_ids=m["channel_ids"],adc_bins=ds.counts.shape[-1],tac_ns=m["tac_ns"],dt_ns=ds.bin_ns,
                macroclock_hz=m["macro_clock_hz"],active_checked_ch1=[lo,hi],set_checked=fields,
                integrated_frames=m["acquisition"]["integrated_frames"],reader_warnings=m["warnings"],
                pixel_size_um=m["pixel_size_um"],bounds_um=m["bounds_um"],size_yx=list(x.shape[:2]))
def read_verified(path,role,audit):
    check_profile()
    sides=[f for f in path.parent.iterdir() if f.is_file() and f.name.casefold()==(path.stem+".set").casefold()]
    need(len(sides)==1,"请在同一目录保留唯一同名 .set。")
    setup=sides[0]
    ds=reader.load_dataset(path,setup)
    audit.update(input_sha256=sha(path),set_sha256=sha(setup))
    optic=read_optics(path)
    audit["acquisition"]=check_settings(ds,setup,optic)
    hist=ds.counts[0].sum((0,1),dtype=np.uint64)
    audit["timing"]=prompt(hist)
    check_clock(audit["timing"],role)
    return ds
def compare_stats(a,b,mask=None):
    v=np.isfinite(a)&np.isfinite(b)
    if mask is not None:v&=mask
    x,y=a[v],b[v];e=y-x
    if not len(x):return dict(n=0)
    return dict(n=len(x),old_median_ns=np.median(x),new_median_ns=np.median(y),paired_median_ns=np.median(e),
                median_abs_ns=np.median(abs(e)),mean_ns=e.mean(),mae_ns=np.mean(abs(e)),rmse_ns=np.sqrt(np.mean(e**2)),
                delta_q025_q25_q50_q75_q975_ns=q(e),abs_delta_q90_ns=np.quantile(abs(e),.90),
                within1_count=int(np.sum(abs(e)<=1)),within2_count=int(np.sum(abs(e)<=2)),
                within1_fraction=np.mean(abs(e)<=1),within2_fraction=np.mean(abs(e)<=2),
                pearson=np.corrcoef(x,y)[0,1] if len(x)>1 and min(x.std(),y.std())>0 else None)
def preview(path,arr,low=0.,high=20.,diff=False):
    """Shared fixed display scale. No interpolation; never write display values to data TIFF."""
    pal=np.array([[22,75,126],[119,178,215],[247,247,243],[233,152,102],[159,54,42]] if diff else
                 [[60,23,73],[57,76,124],[29,146,142],[122,195,97],[248,230,96]],float)
    a=np.asarray(arr,float);v=np.isfinite(a); s=np.clip((np.where(v,a,0)-low)/(high-low),0,1)
    rgb=np.stack([np.interp(s,np.linspace(0,1,len(pal)),channel) for channel in pal.T],axis=2)
    rgb[~v]=[179,177,178]
    img=Image.fromarray(np.rint(rgb).astype(np.uint8))
    multi=min(20,max(1,900//max(img.size)))
    img.resize((img.width*multi,img.height*multi),Image.Resampling.NEAREST).save(path)
def write_rows(path,items,offset=(0,0)):
    """All coordinates in this file are native, even for a cropped ROI."""
    shape=next(iter(items.values())).shape
    if not all(x.shape==shape for x in items.values()):raise ValueError("map shape mismatch")
    x0,y0=offset
    with path.open("w",encoding="utf-8-sig",newline="") as f:
        w=csv.writer(f);w.writerow(["x0","y0",*items])
        for y in range(shape[0]):
            for x in range(shape[1]):
                row=[x+x0,y+y0]
                for arr in items.values():
                    v=arr[y,x]
                    row.append(int(v) if arr.dtype.kind in "iub" else (format(v,".12g") if np.isfinite(v) else ""))
                w.writerow(row)
