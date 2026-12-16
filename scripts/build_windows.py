"""Build PL1 Process with an explicit asset list; never package the working directory.

Run on a clean x64 Windows Python for PyInstaller. Alternatively, pass
--embedded-dir containing the three checksum-pinned official archives to
assemble an offline Windows runtime without executing target binaries.
"""
from __future__ import annotations

import argparse
import base64
import hashlib
import importlib.metadata as md
from pathlib import Path
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
STATIC = ("engines.js", "engines.css", "workbench.js", "paper.js", "paper.css", "studio.js", "studio.css", "index.html", "app.js", "plots.js", "style.css", "mark.svg",
          "phasor.js", "phasor.css", "ffs.js", "protocol.js", "protocol.css", "textdata.js", "textdata.css")
MODULES = ("engines", "dual", "iss", "iss_result", "candidates", "parallel", "fixed", "paper", "kinetics", "studio", "stability", "__init__", "__main__", "analysis", "cli", "examples", "exports", "fit", "gating",
           "reader", "reference", "results", "server", "workspace", "tiff",
           "distribution", "figures", "phasor", "ffs", "acquisition", "projection", "protocol", "textdata")
DOCS = ("bin2-calibration", "engines", "kinetics", "user-guide", "development", "format", "fitting", "exports",
        "figures", "Phasor", "ffs", "acquisition", "quickstart", "frames", "protocol", "TXT")
DOC_IMAGES = ("synthetic-intensity.png", "synthetic-lifetime.png",
              "synthetic-lifetime-histogram.png", "workspace-fit.png", "synthetic-phasor-gates.png",
              "synthetic-tiff-equivalent-phasor.png", "workspace-overview.png",
              "synthetic-model-selection.png", "synthetic-missing-component.png",
              "synthetic-frames.png", "synthetic-txt-histogram.png",
              "synthetic-txt-refit.png", "synthetic-protocol.png")
ARCHIVES = {
    "python-3.12.10-embed-amd64.zip": "4acbed6dd1c744b0376e3b1cf57ce906f9dc9e95e68824584c8099a63025a3c3",
    "numpy-2.3.5-cp312-cp312-win_amd64.whl": "86945f2ee6d10cdfd67bcb4069c1662dd711f7e2a4343db5cecec06b87cf31aa",
    "pillow-12.2.0-cp312-cp312-win_amd64.whl": "7f84204dee22a783350679a0333981df803dac21a0190d706a50475e361c93f5",
}


def digest(path):
    with path.open("rb") as source:
        return hashlib.file_digest(source, "sha256").hexdigest()


def checksum(folder, target):
    files = sorted(p for p in folder.rglob("*") if p.is_file() and p != target)
    value = "".join(f"{digest(p)}  {p.relative_to(folder).as_posix()}\n" for p in files)
    target.write_text(value, encoding="utf-8", newline="\n")


def icon(output):
    """Recreate the application's small vector mark for the executable icon."""
    from PIL import Image, ImageDraw

    mark = Image.new("RGBA", (384, 384))
    c = ImageDraw.Draw(mark)
    c.rounded_rectangle((0, 0, 383, 383), radius=104, fill="#282c60")
    pts = [(x * 8, y * 8) for x, y in ((8, 29), (14, 29), (20, 10), (27, 37),
                                         (32, 22), (35, 29), (40, 29))]
    c.line(pts, fill="#99f3dd", width=30, joint="curve")
    for x, y in pts:
        c.ellipse((x - 15, y - 15, x + 15, y + 15), fill="#99f3dd")
    c.ellipse((240, 72, 304, 136), fill="#fecc83")
    mark.save(output, sizes=[(n, n) for n in (16, 24, 32, 48, 64, 128, 256)])


def _notices(folder):
    target = folder / "notices"
    target.mkdir()
    for name in ("numpy", "pillow", "scipy", "pyinstaller"):
        package = md.distribution(name)
        for item in package.files or ():
            if (".dist-info" in str(item) and "license" in str(item).lower()
                    and item.locate().is_file()):
                shutil.copyfile(item.locate(), target / f"{name}-{item.name}")
    for path in (Path(sys.base_prefix) / "LICENSE.txt",
                 Path(os.__file__).parent / "LICENSE.txt"):
        if path.is_file():
            shutil.copyfile(path, target / "Python-LICENSE.txt")
            break
    (target / "versions.txt").write_text(
        f"CPython {platform.python_version()}\n" +
        "".join(f"{name} {md.version(name)}\n" for name in ("numpy", "pillow", "scipy", "pyinstaller")),
        encoding="utf-8",
    )


def compile_host(temp):
    """Compile only PL1's own public-interface bridge; do not reference any vendor files."""
    compiler = Path(os.environ["SystemRoot"])/"Microsoft.NET"/"Framework64"/"v4.0.30319"/"csc.exe"
    host = temp/"IssHost.exe"
    subprocess.run([str(compiler), "/nologo", "/noconfig", "/platform:x64", "/target:exe",
                    "/optimize+", "/reference:System.dll", "/reference:System.Core.dll",
                    "/reference:Microsoft.CSharp.dll", "/out:"+str(host),
                    str(ROOT/"pl1"/"IssHost.cs")], cwd=compiler.parent, check=True)
    return host


def freeze(temp, folder, *, build_only=False):
    name = folder.name
    ico = temp / "mark.ico"
    icon(ico)
    command = [
        sys.executable, "-m", "PyInstaller", "--noconfirm", "--onedir", "--console",
        "--name", name, "--distpath", str(folder.parent), "--specpath", str(temp),
        "--workpath", str(temp / "build"), "--paths", str(ROOT), "--noupx",
        "--log-level", "WARN",
    ]
    if os.name == "nt":
        command.extend(["--icon", str(ico), "--hide-console", "minimize-early",
                        "--add-data", f"{compile_host(temp)}{os.pathsep}pl1"])
    for package in ("cupy", "cupyx", "matplotlib", "pandas", "tkinter", "IPython",
                    "notebook", "PySide6", "PyQt5", "PyQt6", "torch", "pytest", "playwright"):
        command.extend(["--exclude-module", package])
    command.extend(["--hidden-import", "scipy.optimize", "--collect-submodules", "pl1_bin2"])
    for asset in STATIC:
        command.extend(["--add-data", f"{ROOT / 'pl1' / 'static' / asset}{os.pathsep}pl1/static"])
    command.append(str(ROOT / "pl1" / "__main__.py"))
    subprocess.run(command, cwd=temp, check=True)
    binary = folder / (name + (".exe" if os.name == "nt" else ""))
    if not build_only:
        smoke_bundle(binary, temp)
    _notices(folder)


def smoke_bundle(binary, temp):
    for parts in (["--help"], ["bin2-calibration", "--check-runtime"], ["bin2-calibration", "--self-test"], ["doctor"], ["examples", "-o", str(temp / "generated")],
                  ["inspect", str(temp / "generated" / "Helix_mono.iss-tdflim")],
                  ["run", str(temp / "generated" / "Helix_mono.iss-tdflim"),
                   "--backend", "cpu", "--point", "48", "36", "-o", str(temp / "analysis")],
                  ["convert", str(temp / "analysis" / "tau_int.tif"), "--tiff-kind", "lifetime",
                   "--title", "PL1 release smoke", "-o", str(temp / "export.svg")]):
        subprocess.run([str(binary), *parts], cwd=temp, check=True,
                       stdout=subprocess.DEVNULL, timeout=90)


def embed(archives, folder, *, build_only=False):
    runtime = folder / "runtime"
    modules = runtime / "packages"
    app = folder / "app" / "pl1"
    (app / "static").mkdir(parents=True)
    for stem in MODULES:
        shutil.copyfile(ROOT / "pl1" / f"{stem}.py", app / f"{stem}.py")
    for asset in STATIC:
        shutil.copyfile(ROOT / "pl1" / "static" / asset, app / "static" / asset)

    shutil.copyfile(ROOT/"pl1"/"IssHost.cs", app/"IssHost.cs")

    for name, expected in ARCHIVES.items():
        archive = archives / name
        if not archive.is_file() or digest(archive) != expected:
            raise SystemExit(f"Archive missing or hash mismatch: {name}")
        # Only the byte-for-byte known releases may be extracted.
        target = runtime if name.endswith(".zip") else modules
        with zipfile.ZipFile(archive) as bundle:
            bundle.extractall(target)
    (runtime / "python312._pth").write_text(
        "python312.zip\n.\npackages\n..\\app\n", encoding="ascii", newline="\r\n"
    )
    (folder / "Runtime-SHA256.txt").write_text(
        "".join(f"{value}  {key}\n" for key, value in ARCHIVES.items()),
        encoding="ascii",
    )
    (folder / "PL1_Process.cmd").write_text(
        '@echo off\nsetlocal\nchcp 65001 >nul\n'
        'if not exist "%~dp0runtime\\python.exe" (\n'
        '    echo Please extract the complete archive to a folder, then run this file.\n'
        '    pause\n    exit /b 2\n)\n'
        '"%~dp0runtime\\python.exe" -B -m pl1 %*\n'
        'set "PL1_EXIT=%errorlevel%"\n'
        'if not "%PL1_EXIT%"=="0" pause\n'
        'exit /b %PL1_EXIT%\n', encoding="ascii", newline="\r\n"
    )
    if os.name == "nt" and not build_only:
        subprocess.run([str(runtime / "python.exe"), "-B", "-m", "pl1", "doctor"], check=True)


def standalone_manual():
    """Embed the source guide's allowlisted figures, without changing PNG bytes."""
    docs = ROOT / "docs"
    html = (docs / "manual.html").read_text(encoding="utf-8")
    for filename in DOC_IMAGES:
        url = f'src="assets/{filename}"'
        if url not in html:
            raise ValueError(f"Missing illustration in manual: {filename}")
        png = base64.b64encode((docs / "assets" / filename).read_bytes()).decode("ascii")
        html = html.replace(url, f'src="data:image/png;base64,{png}"')
    if 'src="assets/' in html:
        raise ValueError("Unlisted manual illustration")
    return html.replace("img-src 'self' file: data:", "img-src data:").replace(
        "离线阅读 · 请保留 assets 目录", "离线单文件")


def add_instructions(folder, executable):
    from pl1 import __version__
    from pl1.examples import make_examples

    (folder / "docs").mkdir()
    for name in DOCS:
        shutil.copyfile(ROOT / "docs" / f"{name}.md", folder / "docs" / f"{name}.md")
    shutil.copyfile(ROOT / "README.md", folder / "README.md")
    shutil.copyfile(ROOT / "LICENSE", folder / "LICENSE")
    shutil.copyfile(ROOT / "DATA_RETENTION_zh.md", folder / "DATA_RETENTION_zh.md")
    if executable.endswith(".exe"):
        (folder / "PL1_Bin2_Calibration.cmd").write_text(
            '@echo off\nchcp 65001 >nul\n"%~dp0PL1_Process.exe" bin2-calibration --wizard\npause\n',
            encoding="ascii", newline="\r\n")

    (folder / "docs" / "manual.html").write_text(standalone_manual(), encoding="utf-8", newline="\n")
    (folder / "docs" / "assets").mkdir()
    for filename in ("README.md", *DOC_IMAGES):
        shutil.copyfile(ROOT / "docs" / "assets" / filename, folder / "docs" / "assets" / filename)
    make_examples(folder / "examples")
    drop = folder/"engines"/"ISS"
    drop.mkdir(parents=True)
    (drop/"README.txt").write_text(
        "ISS 组件可选。推荐从设置选择本人已获授权的 VistaVision 完整安装目录。\n"
        "也可以在许可允许的范围内，将所需组件及同版依赖放在本目录。\n"
        "此包不含任何原厂文件。只对可信文件启用，切勿再分发本地添加的组件。详见 docs/engines.md。\n",
        encoding="utf-8-sig")
    (folder / "START_HERE.txt").write_text(
        f"PL1 Process {__version__}  |  Windows x64  |  CPU\n\n"
        f"1. 将整个 ZIP 解压到本地普通目录，双击 {executable}。不要只拖出单个程序。\n"
        "2. 等待本机工作台打开。没有自动打开时，将终端中的 127.0.0.1 地址完整复制到 Edge。\n"
        "3. 初始画面为合成示例。可打开原始 TDFlim（另选 SET）、单页数值 TIFF 或设备 TXT。\n"
        "4. 拟合后点击右图可恢复同一像素的原曲线与参数。图件按钮可预览、校准和导出。\n"
        "5. 使用科研绘图输出多点 TRPL 或地图。工作区可保存参数与来源。退出请点文件 → 退出。\n\n"
        "默认以 ns 设置共用窗，实测加权 WLS。手选阶数固定。Native 高级设置可分别固定 Tau 和振幅。\n"
        "有限拟合返回值保留，异常诊断不删值。独立 Bin 2 校准另外启动，不修改默认结果。\n"
        "默认 Native。使用可选 ISS 时，先从设置选择可信且获授权的完整安装目录并启用。\n"
        "可选组件也可放在同级 engines/ISS，详见 docs/engines.md。双引擎对照在实验性功能。\n"
        "显示背景线只控制主图和放大图中的虚线与拖柄。科研绘图的背景单独设置。\n"
        "快速上手见 docs/quickstart.md，离线手册见 docs/manual.html。相量图须核实激发周期。\n"
        "帮助中可直接下载 GitHub 主分支源码；复现旧版请用相应版本的源码。\n\n"
        "程序无需安装 Python 或联网。使用 CUDA 请按说明启动源码版，不要修改便携运行时。\n"
        "CUDA 加速的是当前单张图、所选通道的逐像素拟合，不是多文件处理。\n"
        "需要 NVIDIA CUDA 12 兼容驱动与 64 位 Python 3.12；解压同版本源码包。\n"
        "先运行 start_windows.cmd 并退出工作台；再运行 install_cuda12.cmd，按 Y 安装。\n"
        "自检通过后再次点 start_windows.cmd，计算后端 → CUDA · GPU → 拟合全图。\n"
        "底栏应显示‘全图 CUDA’；自动模式可能回退 CPU，请看实际后端。\n"
        "整图使用尾拟合。独立校准再卷积和共享参数请看 docs/kinetics.md。\n"
        "示例全由程序合成，不是测量结果。核对校验可使用 SHA256SUMS.txt。\n"
        "If no app view opens, paste the full temporary address into Microsoft Edge.\n",
        encoding="utf-8-sig", newline="\r\n",
    )
    checksum(folder, folder / "SHA256SUMS.txt")


def build(args):
    output = args.output.resolve()
    output.mkdir(exist_ok=True, parents=True)
    if not args.embedded_dir and (os.name != "nt" or platform.machine().lower() not in ("amd64", "x86_64")):
        if not args.smoke_native:
            raise SystemExit("Run on Windows x64, or give --embedded-dir with official Windows archives.")
    label = "PL1_Process"
    if args.embedded_dir:
        title, executable = "PL1_Process_Windows_x64_Offline", label + ".cmd"
    elif os.name == "nt":
        title, executable = "PL1_Process_Windows_x64", label + ".exe"
    else:
        title, executable = "PL1_Process_NATIVE_SMOKE", label
    archive = output / f"{title}.zip"
    if archive.exists() or (output / label).exists():
        raise SystemExit(f"Existing build in {output}; use another --output directory or preserve the previous build.")
    with tempfile.TemporaryDirectory(prefix="build-pl1-", dir=output) as tmp:
        temp = Path(tmp)
        folder = temp / "release" / label
        if args.embedded_dir:
            embed(args.embedded_dir.resolve(), folder, build_only=args.build_only)
        else:
            freeze(temp, folder, build_only=args.build_only)
        add_instructions(folder, executable)
        partial = temp / "pending.zip"
        with zipfile.ZipFile(partial, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as bundle:
            for file in sorted(folder.rglob("*")):
                if file.is_file():
                    bundle.write(file, file.relative_to(folder.parent))
        with zipfile.ZipFile(partial) as z:
            if broken := z.testzip():
                raise SystemExit(f"CRC failed for {broken}")
        folder.rename(output / label)
        partial.rename(archive)
    signature = f"{digest(archive)}  {archive.name}\n"
    archive.with_suffix(".zip.sha256").write_text(signature, encoding="ascii")
    print(signature, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("-o", "--output", type=Path, default=ROOT / "dist")
    parser.add_argument("--build-only", action="store_true",
                        help="Assemble the package without launching any bundled program.")
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--embedded-dir", type=Path, help="Directory with three official x64 archives")
    group.add_argument("--smoke-native", action="store_true", help="On non-Windows, smoke-test the local build only")
    build(parser.parse_args())
