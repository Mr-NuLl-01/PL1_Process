"""Windows executable and python -m pl1 share this entry point."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import sys

from . import __version__


def _source(parser):
    parser.add_argument("path", type=Path, help="ISS TDFlim 文件，或有同名数据的 .set")
    parser.add_argument("--set", type=Path, dest="sidecar", help="明确指定配套 .set 文件")
    parser.add_argument("--series", type=int, default=1, help="时刻序号，1 开始")
    parser.add_argument("--frame", type=int, default=1, help="采集帧号，1 开始；仅选一帧，不累加")
    parser.add_argument("--channel", type=int, default=1, help="通道顺序，1 开始")


def arguments():
    p = argparse.ArgumentParser(prog="pl1", description="PL1 Process | 单光子成像与 TRPL 寿命分析")
    p.add_argument("--version", action="version", version=__version__)
    modes = p.add_subparsers(dest="command")
    gui = modes.add_parser("gui", help="打开本机工作台（默认）")
    gui.add_argument("path", type=Path, nargs="?", help="打开数据文件或在工作台内选择数据")
    gui.add_argument("--set", type=Path, dest="sidecar", help="配套 .set 文件")
    gui.add_argument("--tiff-kind", choices=("intensity", "lifetime", "generic"), default="generic")
    gui.add_argument("--no-browser", action="store_true", help="只显示本机地址，不自动启动浏览器")
    gui.add_argument("--port", type=int, default=0, help="仅监听 127.0.0.1，默认随机端口")
    demo = modes.add_parser("examples", help="生成两组原生格式合成数据及真值")
    demo.add_argument("-o", "--output", type=Path, required=True, help="示例输出目录")
    info = modes.add_parser("inspect", help="检查结构、时间轴与光子统计，不拟合")
    _source(info)
    info.add_argument("--tiff-kind", choices=("intensity", "lifetime", "generic"), default="generic")
    convert = modes.add_parser("convert", help="将静态数值 TIFF 转换为 CSV / TIFF / PNG / SVG 或直方图")
    convert.add_argument("path", type=Path)
    convert.add_argument("-o", "--output", type=Path, required=True)
    convert.add_argument("--tiff-kind", choices=("intensity", "lifetime", "generic"), default="generic")
    convert.add_argument("--normalize", action="store_true", help="按完整有效图的极值归一化到 0–1")
    convert.add_argument("--palette", help="显示用色板 ID")
    convert.add_argument("--color", type=float, nargs=2, metavar=("MIN", "MAX"), help="显示色标范围")
    convert.add_argument("--crop", type=int, nargs=4, metavar=("X0", "Y0", "X1", "Y1"),
                         help="显示裁切，闭区间，仅 PNG/SVG")
    convert.add_argument("--pitch-um", type=float, nargs=2, metavar=("DX", "DY"))
    convert.add_argument("--scale-um", type=float, help="导出指定微米长度的标尺，仅 PNG/SVG")
    convert.add_argument("--no-axes", action="store_true")
    convert.add_argument("--no-colorbar", action="store_true")
    convert.add_argument("--colorbar-only", action="store_true")
    convert.add_argument("--title", default="")
    convert.add_argument("--colorbar-title")
    convert.add_argument("--dpi", type=int, default=300)
    convert.add_argument("--histogram", action="store_true", help="导出直方图而非地图")
    convert.add_argument("--hist-bins", type=int, default=64)
    convert.add_argument("--hist-range", type=float, nargs=2, metavar=("MIN", "MAX"))
    convert.add_argument("--hist-height", choices=("count", "probability", "density"), default="count")
    run = modes.add_parser("run", help="拟合一幅图，保存数值、图像与诊断")
    _source(run)
    run.add_argument("-o", "--output", type=Path, required=True, help="输出到空目录或新目录")
    run.add_argument("--backend", choices=("auto", "cpu", "cuda"), default="auto")
    run.add_argument("--recipe", type=Path, help="读取 PL1.TRPL/1 参数文件；不能混入其他拟合参数")
    run.add_argument("--components", type=int, choices=(1, 2, 3))
    run.add_argument("--loss", choices=("poisson", "measured_wls"),
                     help="Poisson 计数似然；或固定阶数的实测加权对照 Σ(y−m)²/max(y,1)")
    run.add_argument("--export-axis", action="store_true", default=None,
                     help="另输出零时刻外推强度寿命，需要 --start 和整组边界；不改物理刻度")
    run.add_argument("--model-choice", choices=("strict", "bic"),
                     help="strict 固定阶数；bic 在同一组观测上比较 1 至指定阶数，不补造缺失分量")
    gate = run.add_mutually_exclusive_group()
    gate.add_argument("--start", type=int, help="手动共享起始道，从 0 开始，覆盖逐点寻峰")
    gate.add_argument("--gate", choices=("local-after", "local-aligned", "local-peak", "shared"),
                      help="逐点峰后一个宽度（默认）、峰后首个完整组、逐点峰道或共用全图峰后一个宽度")
    run.add_argument("--stop", type=int, help="原生结束道，不含该道")
    run.add_argument("--use-occupied-stop", action="store_true",
                     help="仅在人工核对后，试用多通道全零尾边界作 T₂（不改变原始数据）")
    resolution = run.add_mutually_exclusive_group()
    resolution.add_argument("--rebin", type=int, help="时间合并宽度，默认近 256 道")
    resolution.add_argument("--res", type=int, help="时间分辨率，须为原生总道数的因数")
    run.add_argument("--min-counts", type=float, help="窗口最低光子数")
    run.add_argument("--radius", type=int, help="求和半径 0–4 像素，0 为独立像素")
    bg = run.add_mutually_exclusive_group()
    bg.add_argument("--background", type=float, help="已知背景，counts/像素/原生道；默认用实测数据联合拟合")
    bg.add_argument("--background-window", type=int, nargs=2, metavar=("START", "STOP"),
                    help="额外无信号参考暗窗，原生 [START, STOP)，至少 8 道，与拟合窗口不重叠")
    run.add_argument("--tau-min-ns", type=float, help="最短寿命 ns")
    run.add_argument("--tau-max-ns", type=float, help="最长寿命 ns")
    run.add_argument("--max-iter", type=int)
    run.add_argument("--experimental", action="store_true", help="加算到达时间与窗口相量")
    run.add_argument("--point", nargs=2, type=int, metavar=("X", "Y"),
                     help="附选中点 TRPL 与残差，坐标从 0 开始")
    run.add_argument("--reference", type=Path, help="可选：按原生方向对照同尺寸数值 TIFF")
    run.add_argument("--reference-key", default="tau_int", help="对照字段，例如 intensity、tau_amp 或 tau_int")
    txt = modes.add_parser("text", help="查看 TXT 统计分布或单点曲线；可独立拟合 Measured")
    txt.add_argument("path", type=Path)
    txt.add_argument("-o", "--output", type=Path, help="新建 .csv 数据表或 .json 完整记录")
    txt.add_argument("--fit", action="store_true", help="只拟合 Measured 列，不采用设备模型作为输入")
    txt.add_argument("--unit", choices=("ps", "ns", "us"), help="原 X 单位；表头未声明时重拟合必填")
    txt.add_argument("--clock", choices=("spacing", "tac"), help="点距 (跨度/(N-1)) 或整段 TAC (跨度/N)")
    txt.add_argument("--exclude-edges", action="store_true", default=None,
                     help="核对后排除设备五列表 Measured 首尾的 0.1 占位，不改原列")
    txt.add_argument("--components", type=int, choices=(1, 2, 3))
    txt.add_argument("--model-choice", choices=("strict", "bic"))
    txt.add_argument("--loss", choices=("poisson", "measured_wls"))
    txt_gate = txt.add_mutually_exclusive_group()
    txt_gate.add_argument("--start", type=int, help="手动起始道，首行数据为 0")
    txt_gate.add_argument("--gate", choices=("local-after", "local-peak"))
    txt.add_argument("--stop", type=int, help="终点不含该道")
    txt_bg = txt.add_mutually_exclusive_group()
    txt_bg.add_argument("--background", type=float, help="固定背景 / Measured 一行，不填则联合估计")
    txt_bg.add_argument("--background-window", type=int, nargs=2, metavar=("START", "STOP"))
    txt.add_argument("--min-counts", type=float)
    txt.add_argument("--max-iter", type=int)
    modes.add_parser("doctor", help="检查后端可用性和内置界面资源")
    return p


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


def _run(args):
    if args.command == "text" or (args.command == "inspect" and args.path.suffix.lower() == ".txt"):
        from .textdata import read_bytes, analyze_bytes, write_table
        spec = None
        output = None
        if args.command == "inspect":
            if (args.sidecar or args.series != 1 or args.channel != 1 or
                    getattr(args, "frame", 1) != 1 or args.tiff_kind != "generic"):
                raise ValueError("TXT 不使用帧、通道、时刻、SET 或 TIFF 参数。")
        else:
            output = args.output
            fields = {k: v for k, v in vars(args).items() if v is not None and
                      k not in ("command", "path", "fit", "output")}
            if fields and not args.fit:
                raise ValueError("请用 --fit 明确请求重拟合后再指定参数。")
            if args.fit:
                spec = fields
                if "gate" in spec:
                    spec["gate_mode"] = spec.pop("gate").replace("-", "_")
                if "background_window" in spec:
                    spec["background_start"], spec["background_stop"] = spec.pop("background_window")
        data = analyze_bytes(read_bytes(args.path), spec)
        if output is not None:
            write_table(output, data)
        for k in ("columns", "derived"):
            del data[k]
        if "refit" in data:
            del data["refit"]["table"]
        _print(data)
        return 0 if "refit" not in data or data["refit"]["values"]["valid"] else 3

    if args.command == "gui":
        if args.path and args.path.suffix.lower() == ".txt" and getattr(args, "frame", 1) != 1:
            raise ValueError("TXT 不使用帧选择。")
        if args.sidecar is not None and args.path is None:
            raise ValueError("请同时提供主数据文件路径")
        if not 0 <= args.port <= 65535:
            raise ValueError("端口范围 0–65535")
        from .server import start
        start(args.path, args.sidecar, launch=not args.no_browser, port=args.port, kind=args.tiff_kind)
        return 0
    if args.command == "examples":
        from .examples import make_examples
        _print([str(p) for p in make_examples(args.output)])
        return 0

    if args.command == "doctor":
        import numpy, PIL
        from .fit import cuda_status
        ok, msg = cuda_status()
        base = Path(__file__).parent / "static"
        ready = all((base / n).is_file() for n in ("index.html", "style.css", "app.js", "plots.js", "mark.svg",
                                                    "phasor.js", "phasor.css", "ffs.js",
                                                    "textdata.js", "textdata.css", "protocol.js", "protocol.css"))
        _print({"version": __version__, "python": sys.version.split()[0],
                "numpy": numpy.__version__, "pillow": PIL.__version__,
                "ui_ready": ready, "cuda": ok, "cuda_check": msg})
        return 0 if ready else 2

    from .tiff import open_source, read_plane, TiffAnalysis
    if args.command == "convert":
        from .workspace import _figure
        from .distribution import distribution, export_distribution
        from .results import mapped_file
        import tempfile
        if args.output.exists():
            raise ValueError("请选择新的输出文件名，不覆盖现有文件。")
        if args.crop is not None and args.output.suffix.lower() not in (".png", ".svg"):
            raise ValueError("裁切只用于显示，导出的数值表保持原生网格。")
        work = TiffAnalysis(read_plane(args.path, args.tiff_kind))
        key, arr = next(iter(work.native.items()))
        m = work.metric(key)
        lo, hi = args.color or (None, None)
        view = dict(normalized=args.normalize, cmap=args.palette or m["palette"], vmin=lo, vmax=hi)
        fmt = args.output.suffix.lower()
        if args.histogram:
            d = distribution(arr, dict(bins=args.hist_bins, range=args.hist_range, ymode=args.hist_height),
                             display_normalized=args.normalize, units=m["units"])
            if fmt == ".csv":
                export_distribution(args.output, d)
            elif fmt in (".svg", ".png"):
                from .figures import render_histogram
                args.output.write_bytes(render_histogram(
                    d, fmt=fmt[1:], title=args.title or m["title"], units=d["units"], dpi=args.dpi,
                    cmap=view["cmap"], vmin=lo, vmax=hi,
                    ylabel={"count": "Pixels", "probability": "Probability",
                            "density": "Probability density"}[d["ymode"]]))
            else:
                raise ValueError("直方图请选择 CSV、PNG 或 SVG。")
        elif fmt in (".tif", ".tiff", ".csv"):
            mapped_file(work, args.output, key, arr, view)
        elif fmt in (".png", ".svg"):
            calibration = {"mode": "pitch", "values": args.pitch_um} if args.pitch_um else None
            with tempfile.TemporaryDirectory(prefix="pl1-figure-") as tmp:
                result = _figure(work, Path(tmp), "", key, arr, fmt[1:], view, dict(
                    axes=not args.no_axes, colorbar=not args.no_colorbar,
                    colorbar_title=args.colorbar_title, colorbar_only=args.colorbar_only,
                    title=args.title, calibration=calibration, scale_bar=args.scale_um is not None,
                    scale_um=args.scale_um, crop=args.crop, dpi=args.dpi))
                args.output.write_bytes(result.read_bytes())
        else:
            raise ValueError("输出扩展名应为 CSV、TIFF、PNG 或 SVG。")
        _print({"output": str(args.output), "shape_yx": [work.height, work.width], "source": "TIFF"})
        return 0

    from .analysis import Analysis, make_settings
    if args.frame < 1:
        raise ValueError("--frame 从 1 开始。")
    work = open_source(args.path, args.sidecar, series=args.series-1, frame=args.frame-1,
                       kind=getattr(args, "tiff_kind", "generic"))
    if work.has_trace and args.channel != 1:
        work = Analysis(work.dataset, args.channel-1)
    elif not work.has_trace and args.channel != 1:
        raise ValueError("单页数值 TIFF 只有一个通道。")
    if args.command == "inspect":
        _print(work.describe())
        return 0
    if not work.has_trace:
        raise ValueError("拟合需要 TDFlim；静态数值 TIFF 可以用 convert 处理。")
    dataset = work.dataset

    from .results import write_results
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        raise ValueError("输出需要空目录或新目录；不会覆盖已有结果。")
    params = dict(work.defaults)
    for key in params:
        if getattr(args, key, None) is not None:
            params[key] = getattr(args, key)
    if args.background_window is not None:
        params["background_start"], params["background_stop"] = args.background_window
    if args.use_occupied_stop:
        span = dataset.metadata.get("occupied_span")
        if args.stop is not None or not span or span[1] >= work.n:
            raise ValueError("--use-occupied-stop 仅在发现全零尾边界且未指定 --stop 时可用")
        params.update(stop=span[1], occupied_stop=True)
    if args.res is not None:
        if args.res < 1 or work.n % args.res:
            raise ValueError("Res 应为原始 ADC 道数的正因数")
        params["rebin"] = work.n // args.res
    if args.start is None:
        params["gate_mode"] = (args.gate or "local-after").replace("-", "_")
        from .gating import automatic_start
        nominal = automatic_start(work.peak, params["rebin"], params["gate_mode"])
        params["start"] = (min(nominal, work.active[1]-1)
                           if work.peak >= 0 else work.active[1]-1)
    if args.recipe is not None:
        from .protocol import load_recipe
        keys = ("components", "loss", "export_axis", "model_choice", "start", "gate", "stop",
                "rebin", "res", "min_counts", "radius", "background", "background_window",
                "tau_min_ns", "tau_max_ns", "max_iter")
        if args.use_occupied_stop or any(getattr(args, key) is not None for key in keys):
            raise ValueError("--recipe 已指定拟合设置，不要再传入时间窗、阶数、背景等拟合参数。")
        with args.recipe.open("rb") as recipe_file:
            settings = load_recipe(work, recipe_file.read(16385), backend=args.backend)
    else:
        settings = make_settings(dataset, params)
    trace = None

    def progress(i, n):
        print(f"\r{100*i/n:5.1f}%  {i}/{n}", file=sys.stderr, end="", flush=True)

    result = work.run(settings, progress)
    if args.point is not None:
        trace = work.map_point(dict(x=args.point[0], y=args.point[1]), result)
    print(file=sys.stderr)
    extra = work.experimental() if args.experimental else None
    comparison = None
    if args.reference is not None:
        from .reference import compare_reference
        candidates = {**work.native, **result.result.maps, **(extra or {})}
        if args.reference_key not in candidates:
            raise ValueError(f"未知对照字段：{args.reference_key}")
        layers, comparison = compare_reference(args.reference, args.reference_key, candidates[args.reference_key])
        extra = {**(extra or {}), **layers}
    write_results(args.output, work, result, trace=trace, extra=extra, comparison=comparison)
    valid = int(result.result.maps["valid"].sum())
    _print({"output": str(args.output), "backend": result.result.backend,
            "note": result.result.note, "valid_pixels": valid,
            "loss": settings.fit.loss, "export_axis": settings.fit.export_axis,
            "background_mode": settings.fit.background_mode, "gate_mode": settings.gate_mode,
            "total_pixels": work.height * work.width, "time_s": result.seconds,
            "frame_1based": args.frame, "frame_count": dataset.metadata["frame_count"],
            "reference": comparison})
    return 0 if valid else 3


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            # Keep console Chinese, including redirected output on Windows.
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (not argv[0].startswith("-") and Path(argv[0]).suffix.lower()
                    in (".set", ".iss-tdflim", ".tdflim", ".tif", ".tiff", ".txt")):
        argv.insert(0, "gui")
    args = arguments().parse_args(argv)
    try:
        return _run(args)
    except KeyboardInterrupt:
        return 130
    except (ValueError, OSError, RuntimeError, MemoryError, OverflowError) as exc:
        message = str(exc) or "内存不足，请减少数据量后重试。"
        print(f"PL1: {message}", file=sys.stderr)
        if args.command == "gui" and os.name == "nt" and not args.no_browser:
            import ctypes
            ctypes.windll.user32.MessageBoxW(0, message, "PL1 Process", 0x10)
        return 2
