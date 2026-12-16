"""Native observations, editable TRPL curves and calibrated map figures."""
from __future__ import annotations

import csv
from itertools import repeat
from pathlib import Path
import tempfile
import zipfile

import numpy as np

from . import exports, figures, fit, results
from .analysis import _int, _real, source_indices

FONTS = ("Arial", "Times New Roman", "Segoe UI", "Microsoft YaHei")
COLORS = ("#194c83", "#b13e23", "#007e6c", "#7843a0", "#a67108", "#4e6376")
FORMATS = {"paper_png", "paper_svg", "paper_zip", "paper_origin", "paper_summary", "paper_roi",
           "paper_map_png", "paper_map_svg", "paper_bar_png", "paper_bar_svg"}


def style(options):
    if not isinstance(options, dict):
        raise ValueError("绘图设置无效")
    def bounded(key, default, low, high):
        value = _real(options.get(key, default), key, low=low)
        if value > high:
            raise ValueError(f"{key} 超出范围")
        return value
    font = options.get("font", FONTS[0])
    units = options.get("time_unit", "ns")
    ordinate = options.get("ordinate", "bin")
    if font not in FONTS or units not in ("ps", "ns", "µs") or ordinate not in ("bin", "ns"):
        raise ValueError("未知字体或计量单位")
    flags = {k: options.get(k, True) for k in ("legend", "residual", "components", "background",
                                                "points", "model", "log")}
    if any(type(v) is not bool for v in flags.values()):
        raise ValueError("绘图选项应为开关")
    ymode = options.get("y_mode", "auto")
    if ymode not in ("auto","full","manual"):
        raise ValueError("纵轴范围模式无效")
    lower, upper = None, None
    if ymode == "manual":
        lower = _real(options.get("y_min"), "Y 下限")
        upper = _real(options.get("y_max"), "Y 上限")
        if lower >= upper or (flags["log"] and (lower <= 0 or np.log10(lower) >= np.log10(upper))):
            raise ValueError("纵轴上限须大于下限，对数坐标要求正数")
    return dict(y_mode=ymode, y_min=lower, y_max=upper, font=font, time_unit=units, ordinate=ordinate, width_mm=bounded("width_mm", 145, 85, 220),
                font_pt=bounded("font_pt", 9, 6, 14), line_pt=bounded("line_pt", 1.1, .25, 4),
                dpi=_int(options.get("dpi", 300), 96, 600, "DPI"),
                title=figures._text(options.get("title", "")), **flags)


def _geometry(s):
    return round(s["width_mm"]*300/25.4), s["font_pt"]*300/72, s["line_pt"]*300/72


def _measure(text, size, family):
    return figures._font(round(size), False, any(ord(x)>0x2fff for x in text), family).getlength(text)


def _draw_title(pic, title, width, size):
    if title:
        fs = min(size*1.1, size*(width-40)/max(1, _measure(title, size, pic.family)))
        if fs < 18:
            raise ValueError("标题过长，请缩短或加宽图件")
        pic.text(width/2, size*.95, title, fs, bold=True)


def _series(trace, active, s):
    """All observations on the native grid; no smoothing or model continuation."""
    dt = trace["settings"]["dt_ns"]
    scale = {"ns": 1., "ps": 1000., "µs": .001}[s["time_unit"]]
    lo, hi = active
    xs = np.arange(lo, hi)*dt*scale
    unit = dt if s["ordinate"] == "ns" else 1.
    raw = np.asarray(trace["raw"], float)[lo:hi]/unit
    model = np.asarray(trace["native_model"], float)[lo:hi]/unit
    components = [np.asarray(c, float)[lo:hi]/unit for c in trace["native_components"]]
    bg = np.full_like(model, np.nan)
    if results.trace_state(trace)["solution_kind"] != "unavailable":
        bg[np.isfinite(model)] = trace["values"]["background"]/unit
    return xs, raw, model, components, bg


def _visible_segments(xs, ys, top, bottom):
    """Intersect line segments with the plot; never clamp a hidden tail to a rail."""
    if len(xs)==1:
        if top <= ys[0] <= bottom:
            yield [(xs[0],ys[0])]
        return
    line = []
    for x0,x1,y0,y1 in zip(xs,xs[1:],ys,ys[1:]):
        if max(y0,y1)<top or min(y0,y1)>bottom:
            continue
        def endpoint(x, y):
            if top<=y<=bottom:
                return x,y
            boundary = top if y<top else bottom
            return x0+(x1-x0)*(boundary-y0)/(y1-y0), boundary
        if not line:
            line.append(endpoint(x0,y0))
        line.append(endpoint(x1,y1))
        if y1<top or y1>bottom:
            yield line
            line = []
    if line:
        yield line


def trace_figure(traces, active, s, fmt):
    w, fs, lw = _geometry(s)
    if not any(s[k] for k in ("points", "model", "components", "background")):
        raise ValueError("请至少开启一类曲线")
    series = [_series(t, active, s) for t in traces]
    states = [results.trace_state(t) for t in traces]
    lo, hi = series[0][0][[0,-1]]
    if hi <= lo:
        raise ValueError("可见时间区间不足")
    log = s["log"]
    visible, legend = [], []
    for i,(x,y,mu,parts,bg) in enumerate(series):
        if s["points"]:
            visible.append(y)
        if s["model"]:
            visible.append(mu)
        if s["components"]:
            visible.extend(parts)
        if s["background"]:
            visible.append(bg)
        t = traces[i]
        x0,y0,x1,y1 = t["bounds"]
        label = (f"({x0},{y0})" if x0==x1 and y0==y1 else f"({x0},{y0})–({x1},{y1})")
        if not states[i]["valid"]:
            label = f"P{i+1} {label} · " + ("candidate" if states[i]["candidate_available"] else "no fit")
        legend.append((label, COLORS[i]))
    vals = np.concatenate(visible)
    vals = vals[np.isfinite(vals)]
    if not len(vals):
        raise ValueError("当前选项下无可绘制的观测或拟合")
    if log:
        pos = vals[vals>0]
        if not len(pos):
            raise ValueError("没有可用于对数坐标的正值")
        measured = np.concatenate([row[1] for row in series])
        positive = measured[measured>0]
        floor = positive.min() if s["y_mode"]=="auto" and len(positive) else pos.min()
        ymin = np.floor(np.log10(min(floor,pos.max())))
        ymax = max(ymin+1, np.ceil(np.log10(pos.max())+.03))
    else:
        ymin, ymax = 0., max(1., vals.max()*1.06)
    if s["y_mode"] == "manual":
        ymin, ymax = s["y_min"],s["y_max"]
        if log:
            ymin, ymax = np.log10([ymin,ymax])
    if log and ymax-ymin >= 1:
        ticks = np.arange(np.ceil(ymin),np.floor(ymax)+1,max(1,int(np.ceil((ymax-ymin)/5))))
        if len(ticks)<2:
            ticks = np.linspace(ymin,ymax,4)
    else:
        ticks = np.linspace(ymin,ymax,5)
    limits = [float(10.**v if log else v) for v in (ymin,ymax)]
    if s["y_mode"]=="manual":
        limits = [s["y_min"],s["y_max"]]
    below = int(((vals<limits[0]) & ((vals>0) if log else True)).sum())
    above = int((vals>limits[1]).sum())
    clipped = below+above>0
    residual = s["residual"] and any(t["solution_kind"] != "unavailable" for t in states)
    l, r = 4.7*fs, w-1.35*fs
    if r-l < fs*12:
        raise ValueError("图宽不足，请缩小字号或增大图宽")
    top = fs*(2.3 if s["title"] else .9)
    # A diagnostic warning is part of the figure, even with the legend off.
    notices = []
    for i, state in enumerate(states):
        t = traces[i]
        rows = []
        if state["engine"] == "iss":
            raw = t.get("iss") or {}
            reason = raw.get("stop_reason") or "no reported stop"
            rows.append(f"P{i+1} ISS Tail Fitting · {reason} · " +
                        ("converted to native bins" if raw.get("comparable") else "no verified conversion"))
            if raw.get("reason") and not raw.get("comparable"):
                rows.append(str(raw["reason"]))
        if state["candidate_available"] or (state["valid"] and state["engine"] == "native"
                                               and (state["status"] or state["last_iteration"])):
            c = t.get("candidate") or {"components": 0}
            termination = ("not converged · last iteration" if state["last_iteration"] else
                           "evaluation only" if state["evaluation_only"] else
                           "converged" if state["converged"] else "not converged")
            label = "Returned fit" if state["valid"] else "Rejected candidate"
            rows.append(f"P{i+1} {tuple(t['center'])}  {label} · status {state['status']} · {termination}")
            causes = []
            for k in range(1, c["components"]+1):
                flags = int(c.get(f"component_flags_{k}", 0))
                tags = [name for bit, name in ((1,"tau min"),(2,"tau max"),(4,"A min"),(8,"A max"),
                        (16,"weak area"),(32,"close")) if flags & bit]
                if tags:
                    causes.append(f"C{k} " + ", ".join(tags))
            causes.extend(f"C{a}/C{b} close" for a,b in c.get("pairs", []))
            if c.get("ill_conditioned"):
                causes.append("ill-conditioned")
            if causes:
                rows.append("  ·  ".join(causes))
        elif not state["valid"]:
            rows.append(f"P{i+1} {tuple(t['center'])}  No model · status {state['status']}")
        for row in rows:
            line = ""
            for word in row.split():
                if line and _measure(line+" "+word, fs*.77, s["font"]) > w-fs*2:
                    notices.append((line, top))
                    top += fs
                    line = ""
                line = (line+" "+word).strip()
            notices.append((line, top))
            top += fs
    if notices:
        top += fs*.25
    labels = []
    if s["legend"]:
        if s["points"]:
            labels.append(("Data", "#34445b"))
        if s["model"]:
            labels.append(("Fit", "#c34128" if len(traces)==1 else "#34445b"))
        if s["components"]:
            labels.extend((f"C{i+1}", color) for i,color in enumerate(("#b5671a","#208a76","#8c55b2"))
                          if any(len(p)>i and np.isfinite(p[i]).any() for _,_,_,p,_ in series))
        if s["background"]:
            labels.append(("B", "#818891"))
        labels += legend
    tags, u = [], l
    for name,color in labels:
        space = _measure(name,fs*.87,s["font"])+fs*2.1
        if u+space>r and u>l:
            top += fs*1.25
            u = l
        tags.append((name,color,u,top))
        u += space
    if tags:
        top += fs*1.4
    bottom = top+max(w*.48,fs*9)
    mid = bottom+fs*3.1
    base = mid+fs*2.1 if residual else bottom
    h = round(base+fs*3.3)
    meta = dict(schema="PL1-TRPL/1", style=s, source=traces[0]["source"], bounds=[t["bounds"] for t in traces],
                engine=states[0]["engine"], trace_states=[results.trace_provenance(t) for t in traces],
                y_limits=limits, clipped_below=below, clipped_above=above,
                axes_xyxy=[l,top,r,bottom], axis="native ADC bin times", active=list(active), log_zero_policy="omit, preserved in CSV")
    pic = figures._Picture(w,h,fmt,s["dpi"],meta,family=s["font"])
    _draw_title(pic,s["title"],w,fs)
    if notices:
        pic.group("fit-screening")
        for line,y in notices:
            pic.text(fs,y,line,fs*.77,anchor="start")
    pic.group("legend")
    for name,color,u,v in tags:
        if name=="Data":
            pic.dot(u+fs*.55,v,fs*.12,color)
        else:
            pic.line(u,v,u+fs*1.1,v,color,lw)
        pic.text(u+fs*1.35,v,name,fs*.87,anchor="start")
    pic.group("axes")
    xcoord = lambda x: l+(r-l)*(x-lo)/(hi-lo)
    ycoord = lambda y: bottom-(bottom-top)*(y-ymin)/(ymax-ymin)
    for v in ticks:
        y = ycoord(v)
        pic.line(l-fs*.18,y,l,y,width=2)
        label = (f"1e{int(v)}" if float(v).is_integer() else f"{10.**v:.3g}") if log else f"{v:.3g}"
        pic.text(l-fs*.3,y,label,fs*.85,anchor="end")
    pic.line(l,top,l,bottom)
    pic.line(l,bottom,r,bottom)
    pic.text(fs*.58,(top+bottom)/2,"Counts / "+s["ordinate"],fs,vertical=True)
    if clipped:
        pic.group("display-limits")
        pic.text(r,base+2.3*fs,"Y clipped",fs*.76,anchor="end")
    for x in np.linspace(lo,hi,4 if w/fs<35 else 6):
        z = xcoord(x)
        pic.line(z,base,z,base+.18*fs,width=2)
        pic.text(z,base+.85*fs,f"{x:.4g}",fs*.85)
    pic.text((l+r)/2,base+2.3*fs,"Time ("+s["time_unit"]+")",fs)
    if residual:
        amp = max(1., max((abs(v) for _,y,m,_,_ in series for v in (y-m) if np.isfinite(v)),default=0.))
        pic.line(l,mid,r,mid,"#9daabb",2)
        pic.line(l,mid-2.1*fs,l,base)
        pic.line(l,base,r,base)
        pic.text(fs*.65,mid,"Δ",fs)
        for v in (-amp,0,amp):
            pic.text(l-.35*fs,mid-v/amp*1.85*fs,f"{v:.3g}",fs*.78,anchor="end")
    for j,(x,y,m,parts,bg) in enumerate(series):
        xs = xcoord(x)
        color = COLORS[j]
        def paint(values, key, ink, width, dots=False):
            pic.group(f"p{j+1}-{key}")
            mask = np.isfinite(values)
            if log:
                mask &= values>0
            ids = np.flatnonzero(mask)
            if not ids.size:
                return
            for chunk in np.split(ids, np.flatnonzero(np.diff(ids)>1)+1):
                yy = values[chunk]
                yy = ycoord(np.log10(yy) if log else yy)
                if dots:
                    for a,b in zip(xs[chunk], yy):
                        if top <= b <= bottom:
                            pic.dot(a,b,max(2.,fs*.073),ink)
                else:
                    for segment in _visible_segments(xs[chunk], yy, top, bottom):
                        pic.curve(segment,ink,width)
        if s["points"]:
            paint(y,"observed",color,lw,True)
        if s["components"]:
            for i,part in enumerate(parts):
                paint(part,f"component-{i+1}",("#b5671a","#208a76","#8c55b2")[i],lw*.65)
        if s["background"]:
            paint(bg,"background","#818891",lw*.72)
        if s["model"]:
            paint(m,"fit","#c34128" if len(traces)==1 else color,lw)
        if residual:
            pic.group(f"p{j+1}-residual")
            for a,v in zip(xs,y-m):
                if np.isfinite(v):
                    pic.line(a,mid,a,mid-v/amp*1.85*fs,color,max(.9,lw*.35))
    return pic.encode()


def map_figure(arr, metric, view, opts, s, fmt, pitch, bar_only, *, policy=None, bad_mask=None):
    """Publication size, natural spatial aspect, same LUT and range as the screen."""
    w, fs, lw = _geometry(s)
    key = metric["key"]
    if fit.categories(key):
        raise ValueError("分类图请使用地图自带的离散图件导出")
    normalized = bool(view.get("normalized"))
    a = exports.normalize_map(arr) if normalized else exports._masked(arr)
    lo, hi = exports._limits(a, view.get("vmin"), view.get("vmax"))
    cmap = view.get("cmap",metric["palette"])
    lut = exports.color_lut(cmap)
    x0,y0,x1,y1 = figures._crop(opts.get("crop"), a.shape)
    color = view.get("bad_color", exports.DEFAULT_BAD_COLOR)
    marked = None
    if not bar_only and view.get("mark_bad") is True and exports.markable(key):
        marked = exports.marker_mask(bad_mask, a.shape, color)
        if marked is not None:
            marked = marked[y0:y1+1,x0:x1+1]
    a = a[y0:y1+1,x0:x1+1]
    ny,nx = a.shape
    dx,dy = exports._pitch(pitch) or (1.,1.)
    label = figures._text(opts.get("label","")) or ("Normalized" if normalized else metric["title"]+
                                (f" ({metric['units']})" if metric["units"] else ""))
    ticks = figures._span(lo,hi)
    tick_w = max(_measure(t,fs,s["font"]) for _,t in ticks)
    cb_width = int(3.6*fs+tick_w)
    legend = s["legend"] or bar_only
    left = int(4.85*fs)
    top = int((2.7 if s["title"] and not bar_only else 1.05)*fs)
    notice = ""
    if policy and not bar_only and (policy["candidate_count"] or policy["last_iteration_count"]
                                    or policy.get("engine")=="iss"):
        name = "ISS Tail Fitting" if policy.get("engine")=="iss" else "PL1 native"
        notice = f"{name} · Full map · {policy['valid']} returned, {policy['unavailable_count']} unavailable"
        if policy["candidate_count"]:
            notice += f", {policy['candidate_count']} legacy candidates"
        if policy["last_iteration_count"]:
            notice += f", {policy['last_iteration_count']} unconverged final iterates"
        notice_y = top
        top += round(fs*1.2)
    show_key = marked is not None and marked.any()
    if show_key:
        marker_y = top
        top += round(fs*1.2)
    right = int(1.1*fs)+(cb_width if legend else 0)
    pw = w-left-right
    if not bar_only and pw < 4*fs:
        raise ValueError("图件过窄，请增大图宽或缩小字号")
    ph = 0 if bar_only else max(1,round(pw*ny*dy/(nx*dx)))
    bh = max(round(9*fs), int(_measure(label,fs,s["font"])+fs)) if legend else 0
    if ph>5*w:
        raise ValueError("纵横比过大，请调整裁切")
    height = max(ph,bh)
    h = int(top+height+(fs if bar_only else fs*3.5))
    meta = dict(schema="PL1-Map/1",style=s,cmap=cmap,key=key,vmin=lo,vmax=hi,normalized=normalized,
                candidate_policy=policy,
                crop_xyxy=[x0,y0,x1,y1],pixel_size_um=pitch,label=label)
    pic = figures._Picture(cb_width if bar_only else w,h,fmt,s["dpi"],meta,family=s["font"])
    if not bar_only:
        _draw_title(pic,s["title"],w,fs)
        if notice:
            size = min(.78*fs, fs*(w-2*fs)/_measure(notice,fs,s["font"]))
            pic.group("fit-screening")
            pic.text(w/2,notice_y,notice,size)
        if show_key:
            caption = f"Rejected candidates marked: {int(marked.sum()):,}"
            size = min(.78*fs, fs*(w-3*fs)/_measure(caption,fs,s["font"]))
            pic.group("candidate-key")
            pic.rect(fs,marker_y-size*.42,size*.84,size*.84,color)
            pic.text(fs+size*1.3,marker_y,caption,size,anchor="start")
        y = top+(height-ph)//2
        box = (left,y,pw,ph)
        pic.map(a,lut,box,lo,hi,bad_mask=marked,bad_color=color)
        pic.group("axes")
        pic.line(left-2,y,left-2,y+ph+2,width=lw)
        pic.line(left-2,y+ph+2,left+pw,y+ph+2,width=lw)
        for first,count,span,step,horizontal in ((x0,nx,pw,dx,True),(y0,ny,ph,dy,False)):
            for z in np.unique(np.rint(np.linspace(0,count-1,max(1,min(5,int(span/(fs*5)))))).astype(int)):
                pos = (z+.5)*span/count
                value = f"{(first+z)*step:.4g}"
                if horizontal:
                    pic.text(left+pos,y+ph+fs*.87,value,fs*.82)
                else:
                    pic.text(left-fs*.35,y+pos,value,fs*.82,anchor="end")
        unit = "µm" if pitch else "px"
        pic.text(left+pw/2,y+ph+fs*2.25,"x ("+unit+")",fs)
        pic.text(fs*.72,y+ph/2,"y ("+unit+")",fs,vertical=True)
        if opts.get("scale"):
            if not pitch:
                raise ValueError("无物理标定，请先指定像素步长")
            figures._scale(pic,box,nx*dx,opts.get("scale_um"))
    if legend:
        pic.group("colorbar")
        x = round(fs*.25) if bar_only else w-cb_width
        bw = round(fs*.8)
        for i,c in enumerate(lut):
            y1b = top+height*(255-i)/256
            pic.rect(x,y1b,bw,height/256,figures._hex(c))
        for v,t in ticks:
            pic.text(x+bw+.28*fs,top+height*(hi-v)/(hi-lo),t,.88*fs,anchor="start")
        pic.text(x+cb_width-fs*.85,top+height/2,label,fs,vertical=True)
    return pic.encode()


def write_origin(path, traces, work):
    """One X column, aligned Y columns per source; blanks outside each gate."""
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.writer(f)
        header = ["time_ns"]
        columns = [work.dataset.time_ns]
        for j, t in enumerate(traces, 1):
            x,y = t["center"]
            prefix = f"P{j}_X{x}_Y{y}_"
            raw, mu = t["raw"], t["native_model"]
            cols = dict(observed=raw, model=mu,
                        background=[None if m is None else t["values"]["background"] for m in mu],
                        residual=[None if m is None else v-m for v,m in zip(raw,mu)])
            cols.update({f"C{i}": p for i,p in enumerate(t["native_components"],1)})
            header += [prefix+k+"_counts" for k in cols]
            columns.extend(cols.values())
            original = results.iss_columns(t)
            header += [prefix+k for k in original]
            columns.extend(original.values())
        for j, t in enumerate(traces, 1):
            for key,value in {"source": t["source"], **results.trace_fields(t)}.items():
                header.append(f"P{j}_{key}")
                columns.append(repeat(value,len(t["raw"])))
        writer.writerow(header)
        writer.writerows(zip(*columns))


def write_summary(path, traces, work):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        out = csv.writer(f)
        records = [{**t["values"], **results.trace_fields(t)} for t in traces]
        fields = list(dict.fromkeys(k for row in records for k in row))
        indices = source_indices(work)
        cfg = traces[0]["settings"]
        inputs = [(k,i) for i in range(cfg["components"]) for k in ("tau_init","tau_fix","amp_init","amp_fix")]
        out.writerow(["point","x","y","x0","y0","x1","y1",*indices,"source","backend","loss","components",
                      "T1_ns","T2_ns_exclusive","Res","rebin","total_counts",
                      *(f"{k}_{i+1}" for k,i in inputs), *fields])
        for i,t in enumerate(traces,1):
            cfg = t["settings"]
            start = t["gate_check"]["start"]
            out.writerow([i,*t["center"],*t["bounds"],*indices.values(),t["source"],t["backend"],
                          cfg["loss"],cfg["components"],None if start is None else start*work.dataset.bin_ns,
                          cfg["stop"]*work.dataset.bin_ns,work.n/cfg["rebin"],cfg["rebin"],t["total"],
                          *(cfg[k][j] if cfg[k] else (False if k.endswith("_fix") else None) for k,j in inputs),
                          *(records[i-1].get(k) for k in fields)])


def export(work, run, data, key, arr, folder, prefix, settings, *, engine_dir=None):
    fmt = data["format"]
    opts = data.get("paper", {})
    s = style(opts.get("style", {}))
    mapped = run is not None and key.removeprefix("delta__") in run.result.maps
    if fmt == "paper_roi":
        x0,y0,x1,y1 = figures._crop(opts.get("crop"), arr.shape)
        path = folder/f"{prefix}{key}_ROI.csv"
        with path.open("w",encoding="utf-8-sig",newline="") as stream:
            out = csv.writer(stream)
            maps = run.result.maps if mapped else None
            extra = ["engine","solution_kind","fit_valid","fit_status","candidate_available","candidate_included","last_iteration",
                     "include_candidates"] if mapped else []
            out.writerow(["x","y",key, "finite",*(name if name!=key else "fit_"+name for name in extra)])
            for y in range(y0,y1+1):
                for x in range(x0,x1+1):
                    v = arr[y,x]
                    finite = bool(np.isfinite(v))
                    fields = []
                    if maps is not None:
                        ok = bool(maps["valid"][y,x])
                        candidate = "candidate_mask" in maps and bool(maps["candidate_mask"][y,x])
                        included = "candidate_included" in maps and bool(maps["candidate_included"][y,x])
                        fields = [run.settings.engine,"valid" if ok else "candidate" if candidate else "unavailable", int(ok),
                                  int(maps["status"][y,x]),int(candidate),int(included),
                                  int(maps["last_iteration_mask"][y,x]),int(run.include_candidates)]
                    out.writerow([x,y,v if finite else None,int(finite),*fields])
        return path
    if fmt.startswith(("paper_map_", "paper_bar_")):
        ext = fmt.split("_")[-1]
        path = folder/f"{prefix}{key}_{fmt[6:-4]}.{ext}"
        pitch = work.dataset.metadata.get("pixel_size_um")
        if opts.get("pitch") is not None:
            pitch = exports._pitch(opts["pitch"])
        path.write_bytes(map_figure(arr, work.metric(key), data.get("view",{}), opts, s, ext, pitch,
                                    fmt.startswith("paper_bar_"), policy=run.policy() if mapped else None,
                                    bad_mask=run.result.maps["candidate_mask"] if mapped else None))
        return path
    if not work.has_trace:
        raise ValueError("TRPL 出图需要原始时间数据")
    points = opts.get("points", [data["point"]])
    if not isinstance(points,list) or not 1 <= len(points) <= len(COLORS):
        raise ValueError("请选 1–6 个点或区域")
    source = data.get("trace_source", "live")
    if source not in ("live","map") or (source=="map" and run is None):
        raise ValueError("曲线来源不可用")
    traces = [work.map_point(p, run) if source=="map" else work.point(p, settings, engine_dir=engine_dir)
              for p in points]
    path = folder/f"{prefix}TRPL_{source}"
    if fmt in ("paper_origin", "paper_summary"):
        output = folder/(path.name+"_"+fmt[6:]+".csv")
        (write_origin if fmt=="paper_origin" else write_summary)(output,traces,work)
        return output
    if fmt in ("paper_png","paper_svg"):
        ext = fmt[-3:]
        output = path.with_suffix("."+ext)
        output.write_bytes(trace_figure(traces, work.active, s, ext))
        return output
    output = path.with_suffix(".zip")
    with tempfile.TemporaryDirectory(dir=folder) as tmp:
        base = Path(tmp)
        write_origin(base/"Origin.csv",traces,work)
        write_summary(base/"parameters.csv",traces,work)
        for i,t in enumerate(traces,1):
            results.write_trace(base/f"point_{i}.csv", t, work.dataset.bin_ns, work=work)
        results._json(base/"settings.json",dict(style=s,source=source,indices=source_indices(work),
                      trace_states=[results.trace_provenance(t) for t in traces],
                      points=points,settings=(run.settings if source=="map" else settings).dump(),
                      units="counts/native ADC bin, Origin X in ns, blank prediction outside fit. "
                            "ISS raw model, amplitude and background in counts/group, amplitude at first "
                            "in-window peak group, original IntensityRes unchanged."))
        with zipfile.ZipFile(output,"x",compression=zipfile.ZIP_DEFLATED) as z:
            for item in base.iterdir():
                z.write(item,item.name)
            for ext in ("png","svg"):
                z.writestr("TRPL."+ext,trace_figure(traces,work.active,s,ext))
    return output
