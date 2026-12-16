"""Built-in engine registry. Selection never imports code from a user path."""
from __future__ import annotations

import ctypes
from dataclasses import dataclass
import os
from pathlib import Path
import sys


@dataclass(frozen=True)
class Engine:
    title: str
    loader: object = None

    def adapter(self):
        if self.loader is None:
            raise ValueError("请选择外部引擎")
        return self.loader()

    def replay(self, work, point, run):
        return self.adapter().replay(work, point, run)


def _iss():
    from . import iss
    return iss


# Registration is part of the application build. No user-provided Python,
# command line or arbitrary assembly name is ever evaluated by this registry.
ENGINES = {"native": Engine("Native"), "iss": Engine("ISS VistaVision Tail", _iss)}


def root():
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    here = Path(__file__).resolve().parents[1]
    if here.name == "app" and (here.parent/"PL1_Process.cmd").is_file():
        return here.parent
    return here


def default_directory():
    return root()/"engines"/"ISS"


def directory(value):
    """Accept a local directory only after the user has opted in."""
    if sys.platform != "win32" or sys.maxsize <= 2**32:
        raise ValueError("ISS Tail 需要 64 位 Windows 和 .NET Framework 4.x。")
    if not isinstance(value, str) or len(value)>4096 or "\x00" in value:
        raise ValueError("请提供本机原厂目录")
    path = Path(value.strip().strip('"') or default_directory())
    def local(p):
        return (p.is_absolute() and len(p.drive)==2 and p.drive[1]==":"
                and ctypes.windll.kernel32.GetDriveTypeW(str(p.anchor)) in (2,3))
    if not local(path):
        raise ValueError("仅支持本机磁盘上的绝对目录，不支持网络共享")
    try:
        resolved = path.resolve(strict=True)
        if not local(resolved) or not resolved.is_dir():
            raise ValueError("安装目录不可用，请选择本机完整安装目录")
        missing=[]
        for name in _iss().REQUIRED_DLLS:
            item=resolved/name
            if not item.is_file() or item.resolve().parent != resolved:
                missing.append(name)
        if missing:
            raise ValueError("目录中缺少必要文件，或文件不在同一目录："+"、".join(missing))
    except (OSError,RuntimeError) as exc:
        raise ValueError("无法读取原厂目录，请检查位置和本机读取权限") from exc
    return resolved


def configuration(current):
    # Session-only. Do not include this object in any recipe or export.
    return dict(enabled=current is not None, directory=str(current) if current else "",
                default_directory=str(default_directory()), required=list(_iss().REQUIRED_DLLS),
                error="", choices={k:v.title for k,v in ENGINES.items()})


def choose():
    """Windows shell folder picker, invoked only by the local Settings button."""
    if sys.platform != "win32":
        raise ValueError("目录选择器只在 Windows 可用")
    from ctypes import wintypes as w
    class BrowseInfo(ctypes.Structure):
        _fields_ = [("owner",w.HWND),("root",ctypes.c_void_p),("display",w.LPWSTR),
                    ("title",w.LPCWSTR),("flags",w.UINT),("callback",ctypes.c_void_p),
                    ("user",w.LPARAM),("image",ctypes.c_int)]
    shell, ole = ctypes.windll.shell32, ctypes.windll.ole32
    shell.SHBrowseForFolderW.argtypes = [ctypes.POINTER(BrowseInfo)]
    shell.SHBrowseForFolderW.restype = ctypes.c_void_p
    shell.SHGetPathFromIDListW.argtypes = [ctypes.c_void_p,w.LPWSTR]
    ole.CoTaskMemFree.argtypes = [ctypes.c_void_p]
    hr = ole.CoInitializeEx(None, 2)
    if hr < 0:
        raise ValueError("无法打开目录选择器，请手动粘贴路径")
    try:
        display = ctypes.create_unicode_buffer(260)
        info=BrowseInfo(None,None,ctypes.cast(display,w.LPWSTR),"请选择已获授权的 ISS 安装目录",
                        0x41,None,0,0)
        selected=shell.SHBrowseForFolderW(ctypes.byref(info))
        if not selected:
            return ""
        try:
            path=ctypes.create_unicode_buffer(260)
            if not shell.SHGetPathFromIDListW(selected,path):
                raise ValueError("未获得本机目录，请粘贴绝对路径")
            return path.value
        finally:
            ole.CoTaskMemFree(selected)
    finally:
        ole.CoUninitialize()


def require(settings, engine_dir):
    if settings.engine == "native":
        return
    if settings.engine not in ENGINES or engine_dir is None:
        raise ValueError("请先在设置中选择并确认启用可信的本机 ISS 目录。未切换到 Native。")


def external(work, settings, engine_dir, **kwargs):
    require(settings,engine_dir)
    adapter=ENGINES[settings.engine].adapter()
    adapter.validate(work,settings)
    return adapter.run(work,settings,engine_dir,**kwargs)

