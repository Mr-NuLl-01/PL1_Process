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
    parser.add_argument("--channel", type=int, default=1, help="通道顺序，1 开始")


def arguments():
    p = argparse.ArgumentParser(prog="pl1", description="PL1 Process | 单光子成像与 TRPL 寿命分析")
    p.add_argument("--version", action="version", version=__version__)
    modes = p.add_subparsers(dest="command")
    gui = modes.add_parser("gui", help="打开本机工作台（默认）")
    gui.add_argument("path", type=Path, nargs="?", help="打开数据文件或在工作台内选择数据")
    gui.add_argument("--set", type=Path, dest="sidecar", help="配套 .set 文件")
    gui.add_argument("--no-browser", action="store_true", help="只显示本机地址，不自动启动浏览器")
    gui.add_argument("--port", type=int, default=0, help="仅监听 127.0.0.1，默认随机端口")
    demo = modes.add_parser("examples", help="生成两组原生格式合成数据及真值")
    demo.add_argument("-o", "--output", type=Path, required=True, help="示例输出目录")
    info = modes.add_parser("inspect", help="检查结构、时间轴与光子统计，不拟合")
    _source(info)
    run = modes.add_parser("run", help="拟合一幅图，保存数值、图像与诊断")
    _source(run)
    run.add_argument("-o", "--output", type=Path, required=True, help="输出到空目录或新目录")
    run.add_argument("--backend", choices=("auto", "cpu", "cuda"), default="auto")
    run.add_argument("--components", type=int, choices=(1, 2, 3), default=1)
    run.add_argument("--start", type=int, help="原生起始道，从 0 开始；默认选全局峰后一个合并宽度")
    run.add_argument("--stop", type=int, help="原生结束道，不含该道")
    resolution = run.add_mutually_exclusive_group()
    resolution.add_argument("--rebin", type=int, help="时间合并宽度，默认近 256 道")
    resolution.add_argument("--res", type=int, help="时间分辨率，须为原生总道数的因数")
    run.add_argument("--min-counts", type=float, default=50, help="窗口最低光子数")
    run.add_argument("--radius", type=int, default=0, help="求和半径 0–4 像素，0 为独立像素")
    run.add_argument("--background", type=float, help="固定背景，counts/原生道（默认拟合）")
    run.add_argument("--tau-min-ns", type=float, help="最短寿命 ns")
    run.add_argument("--tau-max-ns", type=float, help="最长寿命 ns")
    run.add_argument("--max-iter", type=int, default=80)
    run.add_argument("--experimental", action="store_true", help="加算到达时间与窗口相量")
    run.add_argument("--point", nargs=2, type=int, metavar=("X", "Y"),
                     help="附选中点 TRPL 与残差，坐标从 0 开始")
    run.add_argument("--reference", type=Path, help="可选：按原生方向对照同尺寸数值 TIFF")
    run.add_argument("--reference-key", default="tau_int", help="对照字段，例如 intensity、tau_amp 或 tau_int")
    modes.add_parser("doctor", help="检查后端可用性和内置界面资源")
    return p


def _print(payload):
    print(json.dumps(payload, ensure_ascii=False, indent=2, allow_nan=False))


def _run(args):
    if args.command == "gui":
        if args.sidecar is not None and args.path is None:
            raise ValueError("请同时提供主数据文件路径")
        if not 0 <= args.port <= 65535:
            raise ValueError("端口范围 0–65535")
        from .server import start
        start(args.path, args.sidecar, launch=not args.no_browser, port=args.port)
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
        ready = all((base / n).is_file() for n in ("index.html", "style.css", "app.js", "plots.js", "mark.svg"))
        _print({"version": __version__, "python": sys.version.split()[0],
                "numpy": numpy.__version__, "pillow": PIL.__version__,
                "ui_ready": ready, "cuda": ok, "cuda_check": msg})
        return 0 if ready else 2

    from .reader import load_dataset
    from .analysis import Analysis, make_settings
    dataset = load_dataset(args.path, args.sidecar, series=args.series-1)
    work = Analysis(dataset, args.channel-1)
    if args.command == "inspect":
        _print(work.describe())
        return 0

    from .results import write_results
    if args.output.exists() and (not args.output.is_dir() or any(args.output.iterdir())):
        raise ValueError("输出需要空目录或新目录；不会覆盖已有结果。")
    params = dict(work.defaults)
    for key in params:
        if getattr(args, key, None) is not None:
            params[key] = getattr(args, key)
    if args.res is not None:
        if args.res < 1 or work.n % args.res:
            raise ValueError("Res 应为原始 ADC 道数的正因数")
        params["rebin"] = work.n // args.res
    if args.start is None:
        start = work.peak + params["rebin"]
        params["start"] = start if start < params["stop"] - 8 * params["rebin"] else (dataset.metadata.get('active_bins') or [0])[0]
    settings = make_settings(dataset, params)
    trace = None
    if args.point is not None:
        trace = work.point(dict(x=args.point[0], y=args.point[1]), settings)

    def progress(i, n):
        print(f"\r{100*i/n:5.1f}%  {i}/{n}", file=sys.stderr, end="", flush=True)

    result = work.run(settings, progress)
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
            "total_pixels": work.height * work.width, "time_s": result.seconds,
            "reference": comparison})
    return 0 if valid else 3


def main(argv=None):
    for stream in (sys.stdout, sys.stderr):
        if stream is not None and hasattr(stream, "reconfigure"):
            # Keep console Chinese, including redirected output on Windows.
            stream.reconfigure(encoding="utf-8", errors="replace")
    argv = list(sys.argv[1:] if argv is None else argv)
    if not argv or (not argv[0].startswith("-") and Path(argv[0]).suffix.lower()
                    in (".set", ".iss-tdflim", ".tdflim")):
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
