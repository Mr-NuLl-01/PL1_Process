"""Side-by-side CPU fits without replacing the user's primary map."""
from __future__ import annotations

from dataclasses import replace
import json
import zipfile

import numpy as np

from . import __version__, engines, exports, fit
from .analysis import _safe, map_payload, source_indices


def requests(work, settings, directory):
    # This comparison is explicitly CPU on both sides. All choices affecting
    # the data, model and fit support are identical to the user's request.
    common = replace(settings.fit, backend="cpu")
    native = replace(settings, engine="native", fit=common)
    external = replace(settings, engine="iss", fit=common)
    engines.require(external,directory)
    engines.ENGINES["iss"].adapter().validate(work,external)
    return native, external


def compare_point(native, iss):
    if (native["bounds"] != iss["bounds"] or native["obs"] != iss["obs"]
            or native["settings"]["start"] != iss["settings"]["start"]
            or native["settings"]["stop"] != iss["settings"]["stop"]
            or native["settings"]["rebin"] != iss["settings"]["rebin"]):
        raise ValueError("两引擎使用的区域、计数或时间窗不同，不计算差值。")
    a = np.asarray(native["model"],float)
    b = np.asarray(iss["model"],float)
    valid = native["values"]["valid"] and iss["values"]["valid"]
    aligned = iss["iss"]["comparable"] and a.shape == b.shape
    delta = b-a if aligned else np.array([])
    finite = delta[np.isfinite(delta)]
    summary = dict(n=int(finite.size),rmse=None,max_abs=None,
                   coordinate="ISS − Native · 相同原生道分组的预测总计数",
                   warning="" if valid and aligned else "含异常或不可比结果，仅展示已有曲线。")
    if finite.size and finite.size == a.size:
        summary.update(rmse=float(np.sqrt(np.mean(finite**2))),
                       max_abs=float(np.max(np.abs(finite))))
    return _safe(dict(native=native,iss=iss,summary=summary))


def point(work, settings, directory, point):
    a,b = requests(work,settings,directory)
    return compare_point(work.point(point,a), work.point(point,b,engine_dir=directory))


def maps(work, settings, directory, progress, cancel):
    a,b = requests(work,settings,directory)
    size=work.width*work.height
    native=work.run(a,lambda i,n:progress(i,2*size),cancel)
    fit._check(cancel)
    other=work.run(b,lambda i,n:progress(size+i,2*size),cancel,engine_dir=directory)
    fit._check(cancel)
    return native,other


def comparison(runs):
    left,right=(run.result.maps for run in runs)
    a,b=left["tau_int"],right["tau_int"]
    keep=left["valid"] & right["valid"] & np.isfinite(a) & np.isfinite(b)
    if not np.array_equal(left["counts"][keep],right["counts"][keep]):
        raise ValueError("共同有效点的观测计数不一致，无法建立可比地图。")
    delta=np.where(keep,b-a,np.nan)
    values=delta[keep]
    summary=dict(n=values.size,total=keep.size,mae=None,rmse=None,bias=None,max_abs=None,
                 native_valid=int(left["valid"].sum()),iss_valid=int(right["valid"].sum()),
                 warning="仅比较共同有效、同一窗首的强度加权寿命。差值为 ISS − Native，单位 ns。")
    if values.size:
        summary.update(mae=np.abs(values).mean(),rmse=np.sqrt(np.mean(values**2)),
                       bias=values.mean(),max_abs=np.abs(values).max())
    else:
        summary["warning"]="没有共同有效像素。保留两边的状态和原始结果。"
    return _safe(summary), {"native":np.where(keep,a,np.nan),"iss":np.where(keep,b,np.nan),"delta":delta}


def payload(runs):
    summary,arrays=comparison(runs)
    return dict(summary=summary,maps={key:map_payload("delta__tau_int" if key=="delta" else "tau_int",v)
                                      for key,v in arrays.items()})


def export(folder,work,runs):
    summary,arrays=comparison(runs)
    meta=dict(version=__version__,source=source_indices(work),summary=summary,
              parameters={run.settings.engine:run.settings.dump() for run in runs},
              definition="tau_int at native gate start, ns. ISS minus Native on common accepted pixels only.",
              iss=runs[1].engine_data["metadata"])
    for key,arr in arrays.items():
        exports.export_array(folder/(key+"_common_ns.csv"),arr,units="ns")
        exports.export_array(folder/(key+"_common_ns.tif"),arr,units="ns",
                             pixel_size_um=work.dataset.metadata.get("pixel_size_um"))
    for run in runs:
        for field in ("status","valid","candidate_mask","counts","tau_int","tau_amp","background"):
            exports.export_array(folder/(run.settings.engine+"_"+field+".csv"),run.result.maps[field])
        np.savez_compressed(folder/(run.settings.engine+"_maps.npz"),**run.result.maps)
    np.savez_compressed(folder/"iss_raw.npz",**runs[1].engine_data["arrays"])
    (folder/"comparison.json").write_text(json.dumps(_safe(meta),allow_nan=False,ensure_ascii=False,indent=2),
                                           encoding="utf8")
    output=folder/"PL1_engine_comparison.zip"
    with zipfile.ZipFile(output,"x",zipfile.ZIP_DEFLATED) as z:
        for p in sorted(folder.iterdir()):
            if p!=output:
                z.write(p,p.name)
    return output

