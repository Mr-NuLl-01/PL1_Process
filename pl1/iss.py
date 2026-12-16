"""Explicit, local Windows ISS Tail engine. Importing this module runs nothing."""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
from dataclasses import replace
import hashlib
import os
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import time

import numpy as np

from . import fit, fixed, gating, iss_result
from .analysis import Analysis, MapRun, Settings, _box_sum


REQUIRED_DLLS = ("ISS.Micro.Foundation.dll", "ISS.Micro.MathStats.dll",
                 "ISS.Vista.Data.Main.dll", "ISS.Vista.Data.Analysis.LifetimeFit.dll")
_MAGIC = 0x31535349
_INT = struct.Struct("<i")
_HEADER = struct.Struct("<5i3d?")


def validate(work: Analysis, settings: Settings):
    """Reject unsupported semantics before opening a child process."""
    cfg = settings.fit
    if settings.engine != "iss" or not work.has_trace:
        raise ValueError("ISS 引擎仅适用于明确选择 ISS 的时域实测计数。")
    if settings.gate_mode != "manual" or settings.peak_offset:
        raise ValueError("ISS Tail 仅接受统一手动 T1、T2，不支持逐点寻峰门控。")
    if cfg.backend != "cpu" or cfg.loss != "measured_wls" or cfg.model_choice != "strict":
        raise ValueError("ISS Tail 需要 CPU、实测加权 WLS 和固定指数阶数。")
    if cfg.background_start is not None or cfg.background_stop is not None or cfg.export_axis:
        raise ValueError("ISS Tail 不支持参考暗窗或导出轴外推。")
    if any(cfg.tau_fix) or any(cfg.amp_fix) or cfg.amp_min is not None or cfg.amp_max is not None:
        raise ValueError("ISS Tail 未提供等价的分量 Fix 和原生振幅界限，请清除这些设置。")
    if cfg.max_iter != fit.FitConfig.max_iter:
        raise ValueError("ISS 迭代由原厂控制，无法应用自定义最大迭代数。")
    if cfg.stop is None or not work.active[0] <= cfg.start < cfg.stop <= work.active[1]:
        raise ValueError("ISS Tail 需要有效采集区内明确的半开区间 [T1,T2)。")
    if cfg.dt_ns != work.dataset.bin_ns:
        raise ValueError("ISS Tail 仅接受数据集的原生 ADC 时间步长。")
    grid = fit._grid(cfg, work.n)
    if any(v % cfg.rebin for v in (work.n, cfg.start, cfg.stop)):
        raise ValueError("ISS Tail 要求整帧、T1 及 T2 均对齐从 ADC 0 开始的完整组，不裁剪末组。")
    if len(grid.left) <= grid.p + 1:
        raise ValueError("ISS Tail 的窗口须至少包含自由参数数加 2 个完整时间组。")
    if any(x is not None and not grid.lo < x < grid.hi for x in cfg.tau_init):
        raise ValueError("ISS 寿命初值须严格位于当前分组和窗口的有效界限内。")
    return grid


def _installation(directory):
    if sys.platform != "win32":
        raise RuntimeError("ISS Tail 仅支持本机 Windows x64 与 .NET Framework 4.x。")
    if not directory:
        raise ValueError("请先明确选择 ISS 安装目录。")
    folder = Path(directory)
    if not folder.is_absolute() or folder.drive.startswith("\\\\") or folder.is_symlink():
        raise ValueError("ISS 需要本地安装目录的绝对路径。")
    folder = folder.resolve(strict=True)
    if folder.drive.startswith("\\\\") or folder == folder.parent or not folder.is_dir():
        raise ValueError("ISS 安装目录无效。")
    for name in REQUIRED_DLLS:
        path = folder / name
        if not path.is_file() or path.is_symlink() or path.resolve(strict=True).parent != folder:
            raise ValueError(f"ISS 安装目录缺少本地程序集 {name}。")
    return folder


def _compile(dest, cancel):
    compiler = Path(os.environ["SystemRoot"]) / "Microsoft.NET" / "Framework64" / "v4.0.30319" / "csc.exe"
    source = Path(__file__).with_name("IssHost.cs").resolve(strict=True)
    if not compiler.is_file():
        raise RuntimeError("缺少 .NET Framework 4.x x64 编译器，无法创建 ISS 宿主。")
    command = [str(compiler), "/noconfig", "/nologo", "/target:exe", "/platform:x64",
               "/optimize+", "/reference:System.dll", "/reference:System.Core.dll",
               "/reference:Microsoft.CSharp.dll", "/out:" + str(dest), str(source)]
    with subprocess.Popen(command, cwd=compiler.parent, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                          creationflags=subprocess.CREATE_NO_WINDOW) as proc:
        try:
            while True:
                fit._check(cancel)
                try:
                    message, _ = proc.communicate(timeout=.2)
                    break
                except subprocess.TimeoutExpired:
                    continue
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.communicate()
        if proc.returncode or not dest.is_file():
            raise RuntimeError("ISS 宿主编译失败：" + message.decode("mbcs", "replace")[-1200:])


def _read(stream, count):
    block = stream.read(count)
    if len(block) != count:
        raise EOFError("ISS 宿主返回不完整。")
    return block


def _text(stream):
    size, = _INT.unpack(_read(stream, 4))
    if not 0 <= size <= 4096:
        raise ValueError("ISS 宿主返回的文本长度无效。")
    return _read(stream, size).decode("utf-8")


def _connect(proc, cfg, grid, groups):
    proc.stdin.write(_HEADER.pack(_MAGIC, groups, cfg.start//cfg.rebin, cfg.stop//cfg.rebin,
                                  cfg.components, cfg.dt_ns*cfg.rebin, grid.lo, grid.hi,
                                  cfg.background is None))
    proc.stdin.flush()
    if _INT.unpack(_read(proc.stdout, 4))[0] != _MAGIC:
        raise ValueError("ISS 宿主通信协议不匹配。")
    return _text(proc.stdout)


def _exchange(proc, data, k, width):
    proc.stdin.write(_INT.pack(len(data)))
    proc.stdin.write(memoryview(np.ascontiguousarray(data, dtype="<f8")).cast("B"))
    proc.stdin.flush()
    values = np.empty((len(data), 2+3*k+2*width))
    iterations = np.empty(len(data), dtype=np.int32)
    reasons = []
    for i, row in enumerate(values):
        reasons.append(_text(proc.stdout))
        iterations[i], = _INT.unpack(_read(proc.stdout, 4))
        row[:] = np.frombuffer(_read(proc.stdout, row.nbytes), dtype="<f8")
    return reasons, iterations, values


@contextmanager
def _host(folder, cfg, grid, groups, cancel):
    """One child per request, with interruptible blocking pipe exchanges."""
    with tempfile.TemporaryDirectory(prefix="pl1-iss-") as tmp:
        if getattr(sys, "frozen", False):
            host = Path(__file__).with_name("IssHost.exe")
            if not host.is_file():
                raise RuntimeError("当前安装包缺少 IssHost.exe。")
        else:
            host = Path(tmp)/"IssHost.exe"
            _compile(host, cancel)
        fit._check(cancel)
        with tempfile.TemporaryFile(dir=tmp) as errors, subprocess.Popen(
            [str(host), str(folder)], cwd=tmp, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=errors, creationflags=subprocess.CREATE_NO_WINDOW
        ) as proc, ThreadPoolExecutor(max_workers=1) as pool:
            def call(fn, *args):
                future = pool.submit(fn, proc, *args)
                while not wait([future], timeout=.1).done:
                    fit._check(cancel)
                return future.result()

            def finish(child):
                child.stdin.write(_INT.pack(0))
                child.stdin.flush()
                child.stdin.close()
                if child.wait() != 0:
                    raise EOFError("ISS 宿主异常结束。")

            try:
                version = call(_connect, cfg, grid, groups)
                yield version, lambda data: call(_exchange, data, cfg.components, len(grid.left))
                call(finish)
            except (EOFError, BrokenPipeError) as exc:
                if proc.poll() is None:
                    try:
                        proc.wait(timeout=1.)
                    except subprocess.TimeoutExpired:
                        proc.kill()
                        proc.wait()
                errors.seek(0)
                detail = errors.read(2048).decode("utf-8", "replace").strip()
                raise RuntimeError("ISS 数值宿主调用失败：" + (detail or str(exc))) from exc
            finally:
                if proc.poll() is None:
                    proc.kill()
                    proc.wait()


def _blocks(work, settings, point):
    if point is not None:
        bounds, raw, _ = work._point_input(point, settings)
        x0, y0, x1, y1 = bounds
        yield raw[None, :], np.array([(x1-x0+1)*(y1-y0+1)])
        return
    h, w, n = work.counts.shape
    r = settings.radius
    height = max(1, (8 << 20)//(w*n*8))
    x = np.arange(w)
    dx = np.minimum(x+r+1, w)-np.maximum(x-r, 0)
    for first in range(0, h, height):
        last = min(h, first+height)
        lo, hi = max(0, first-r), min(h, last+r)
        tile = work.counts[first:last] if not r else _box_sum(work.counts[lo:hi], r)[first-lo:last-lo]
        y = np.arange(first, last)
        dy = np.minimum(y+r+1, h)-np.maximum(y-r, 0)
        yield tile.reshape(-1, n), (dy[:, None]*dx).ravel()


def _request(groups, area, cfg, grid):
    """Convert supplied or automatic native starts into the vendor convention."""
    k, r = cfg.components, cfg.rebin
    first = cfg.start//r
    gate = groups[:, first:cfg.stop//r]
    peak = gate.argmax(axis=1)
    seed = np.empty((len(gate), 1+2*k))
    for count in np.unique(area):
        use = area == count
        control = cfg if cfg.background is None else replace(cfg, background=cfg.background*int(count))
        # Only initialize here. No native optimization and no fallback.
        theta = fit._seed(gate[use], grid, control, *fit._SEEDS[k][0])
        if cfg.manual_parameters:
            theta = fixed.prepare_seed(theta, gate[use], grid, control, None)
        pars = np.exp(theta)
        tau = pars[:, k:2*k]
        q = cfg.dt_ns/tau
        group = np.expm1(-r*q)/np.expm1(-q)
        seed[use, 0] = r*(pars[:, -1] if control.background is None else control.background)
        seed[use, 1:1+k] = tau
        with np.errstate(over="ignore", under="ignore", invalid="ignore"):
            seed[use, 1+k:] = pars[:, :k]*group*np.exp(-peak[use, None]*r*q)
    # Zero amplitude is representable and the vendor accepts it. A
    # vanishing starting weight must not suppress the measured histogram.
    usable = (np.isfinite(seed).all(axis=1) & (seed[:, 1:1+k] > 0).all(axis=1)
              & (seed[:, 1+k:] >= 0).all(axis=1))
    return np.column_stack((seed, groups)), first+peak, usable


def run(work: Analysis, settings: Settings, directory: Path, point=None, progress=None, cancel=None):
    """Launch only on explicit ISS selection; return a live trace or MapRun."""
    grid = validate(work, settings)
    fit._check(cancel)
    folder = _installation(directory)
    cfg = settings.fit
    began = time.perf_counter()
    groups = work.n//cfg.rebin
    shape = () if point is not None else (work.height, work.width)
    size = int(np.prod(shape))
    with (folder / REQUIRED_DLLS[-1]).open("rb") as source:
        digest = hashlib.file_digest(source, "sha256").hexdigest()
    result = iss_result.Snapshot(shape, cfg, grid, groups, digest)
    reference = work.reference_peak(settings)
    batch = min(1024, max(1, (4 << 20)//((groups+1+2*cfg.components)*8)))
    done = 0
    with _host(folder, cfg, grid, groups, cancel) as (version, exchange):
        result.meta["assembly_version"] = version
        for raw, support in _blocks(work, settings, point):
            for offset in range(0, len(raw), batch):
                fit._check(cancel)
                src = raw[offset:offset+batch]
                area = support[offset:offset+batch]
                if (not np.isfinite(src).all() or (src < 0).any() or (src > 2**53).any()
                        or (src.dtype.kind == "f" and (src != np.floor(src)).any())):
                    raise ValueError("ISS Tail 需要非负、有限、可精确表示的原始整数计数。")
                counts = src.reshape(len(src), groups, cfg.rebin).sum(axis=2, dtype=np.float64)
                if (counts > 2**53).any():
                    raise ValueError("合并组计数超过精确整数范围。")
                peaks = gating.peak_maps(src, settings.search(work.active),
                                         settings.peak_rebin or cfg.rebin, reference, cancel)
                selected = result.screen(done, counts, area, peaks)
                if selected.size:
                    request, peak, usable = _request(counts[selected], area[selected], cfg, grid)
                    if not usable.all():
                        result.reject_start(done+selected[~usable], peak[~usable])
                        request, peak, selected = request[usable], peak[usable], selected[usable]
                    if selected.size:
                        response = exchange(request)
                        result.record(done+selected, request, peak, response)
                done += len(src)
                if progress:
                    progress(done, size)
    fit._check(cancel)
    mapped, data = result.freeze()
    run = MapRun(settings, mapped, time.perf_counter()-began, engine_data=data)
    if point is None:
        return run
    return iss_result.trace(work, point, run, ())


def replay(work, point, run):
    """Use the frozen vendor output only, including after workspace reload."""
    if run.settings.engine != "iss" or not run.engine_data:
        raise ValueError("此结果缺少 ISS 原始快照，不能从其他引擎重建。")
    if point.get("roi") is not None:
        raise ValueError("ISS 整图回放仅对应单个像素及其原始空间支持。")
    work.selection(point, run.settings.radius)
    return iss_result.trace(work, point, run, (int(point["y"]), int(point["x"])))
