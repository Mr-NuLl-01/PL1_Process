"""Local-only desktop bridge.

There is no remote API, telemetry, arbitrary path reader or directory server.
Browser file selection streams directly to a private, short-lived directory.
All commands require the session nonce and an exact local Host header.
"""
from __future__ import annotations

import base64
import errno
import json
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
import secrets
import shutil
import subprocess
import tempfile
from threading import Thread
import time
from urllib.parse import unquote
import webbrowser

from .workspace import Workspace, Outdated

_STATIC = Path(__file__).resolve().parent / "static"
_PUBLIC = {"/engines.js": "engines.js", "/engines.css": "engines.css",
           "/workbench.js": "workbench.js", "/paper.js": "paper.js", "/paper.css": "paper.css",
           "/studio.js": "studio.js", "/studio.css": "studio.css", "/": "index.html", "/app.js": "app.js", "/style.css": "style.css",
           "/protocol.js": "protocol.js", "/protocol.css": "protocol.css",
           "/plots.js": "plots.js", "/mark.svg": "mark.svg", "/ffs.js": "ffs.js",
           "/phasor.js": "phasor.js", "/phasor.css": "phasor.css",
           "/textdata.js": "textdata.js", "/textdata.css": "textdata.css"}
_MIME = {".zip": "application/zip", ".csv": "text/csv; charset=utf-8", ".tif": "image/tiff",
         ".png": "image/png", ".js": "text/javascript; charset=utf-8",
         ".html": "text/html; charset=utf-8", ".css": "text/css; charset=utf-8",
         ".svg": "image/svg+xml"}
_MAX_RAW = 2 << 30
_MAX_SET = 8 << 20
_MAX_REFERENCE = 128 << 20
_MAX_FFS = 64 << 20
_MAX_JSON = 128 << 10


def _stream(handle, path, count):
    with path.open("xb") as output:
        while count:
            piece = handle.read(min(2 << 20, count))
            if not piece:
                raise ValueError("文件传输不完整，原数据未改变。")
            output.write(piece)
            count -= len(piece)


class Bridge(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False
    request_queue_size = 32

    def __init__(self, work, port=0, idle=None):
        # Some Windows installations allocate low ephemeral ports that
        # browsers reject before making a request (observed on port 6566).
        # Bind directly, without a separate check-then-bind race.
        if port:
            super().__init__(("127.0.0.1", port), Handler)
        else:
            for attempt in range(16):
                try:
                    super().__init__(("127.0.0.1", 49152+secrets.randbelow(16384)), Handler)
                    break
                except OSError as exc:
                    if (exc.errno not in (errno.EADDRINUSE, errno.EACCES) and
                            getattr(exc, "winerror", None) not in (10048, 10013)) or attempt == 15:
                        raise
        self.host = "127.0.0.1:" + str(self.server_port)
        self.secret = secrets.token_urlsafe(32)
        self.url = f"http://{self.host}/#{self.secret}"
        self.work = work
        self.touch = time.monotonic()
        self.idle = idle
        self.stopping = False
        self.initial_text = None

    def startup(self):
        result = self.work.startup()
        # A CLI drag-open TXT appears once, only in the separate local viewer.
        if self.initial_text:
            result["open_txt"], self.initial_text = self.initial_text, None
        return result

    def exit_soon(self):
        if not self.stopping:
            self.stopping = True
            Thread(target=self.shutdown, daemon=True).start()

    def service_actions(self):
        if self.idle and time.monotonic() - self.touch > self.idle:
            job = self.work.job
            if job and job.stage == "running":
                self.touch = time.monotonic()
            else:
                self.exit_soon()


class Handler(BaseHTTPRequestHandler):
    server: Bridge
    # One request per connection also prevents a partially read POST from
    # leaving an unread payload to be interpreted as the next request.
    protocol_version = "HTTP/1.0"

    def log_message(self, *args):
        pass  # neither raw names nor session data belong in logs

    def setup(self):
        super().setup()
        self.connection.settimeout(120)

    def _headers(self, code, length, mime, download=None):
        self.send_response(code)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(length))
        self.send_header("Cache-Control", "no-store, max-age=0")
        self.send_header("Content-Security-Policy", "default-src 'self'; script-src 'self'; "
                         "style-src 'self' 'unsafe-inline'; connect-src 'self'; "
                         "img-src 'self' blob: data:; object-src 'none'; "
                         "base-uri 'none'; frame-ancestors 'none'; form-action 'none'")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Cross-Origin-Resource-Policy", "same-origin")
        if download:
            self.send_header("Content-Disposition", f'attachment; filename="{download}"')
        self.end_headers()

    def _json(self, payload, status=200):
        value = json.dumps(payload, ensure_ascii=False, allow_nan=False,
                           separators=(",", ":")).encode("utf-8")
        self._headers(status, len(value), "application/json; charset=utf-8")
        self.wfile.write(value)

    def _file(self, path, download=True):
        mime = _MIME.get(path.suffix, "application/octet-stream")
        with path.open("rb") as source:
            self._headers(200, path.stat().st_size, mime, path.name if download else None)
            shutil.copyfileobj(source, self.wfile, 1 << 20)

    def _origin_ok(self):
        if self.headers.get("Host") != self.server.host:
            return False
        origin = self.headers.get("Origin")
        return not origin or origin == "http://" + self.server.host

    def do_GET(self):
        if not self._origin_ok():
            return self._json({"error": "仅限本机工作台。"}, 403)
        target = _PUBLIC.get(self.path)
        if not target or not (_STATIC / target).is_file():
            return self._json({"error": "找不到资源。"}, 404)
        try:
            return self._file(_STATIC / target, download=False)
        except (ConnectionError, TimeoutError):
            return

    def _import_raw(self, n):
        setup_length = int(self.headers.get("X-PL-Set-Length", 0))
        raw_length = n - setup_length
        if not 0 < raw_length <= _MAX_RAW or not 0 <= setup_length <= _MAX_SET:
            raise ValueError("工作台单文件上限 2 GiB，SET 上限 8 MiB。更大文件请从命令行打开。")
        label = unquote(self.headers.get("X-PL-Name", "scan.iss-tdflim"))
        if (not label.lower().endswith((".iss-tdflim", ".tdflim"))
                or any(ord(c) < 32 or c in "/\\" for c in label) or len(label) > 255):
            raise ValueError("请选择 .iss-tdflim 或 .tdflim 原始数据。")
        # No browser-provided string is ever used as a local filesystem path.
        temp = tempfile.TemporaryDirectory(prefix="open-", dir=self.server.work.temp)
        try:
            raw = Path(temp.name) / "scan.iss-tdflim"
            _stream(self.rfile, raw, raw_length)
            setup = None
            if setup_length:
                setup = raw.with_suffix(".set")
                _stream(self.rfile, setup, setup_length)
            return self.server.work.open(raw, setup, label=label, imported=temp)
        except Exception:
            temp.cleanup()
            raise

    def _post(self):
        work = self.server.work
        n = int(self.headers["Content-Length"])
        if n < 0 or self.headers.get("Transfer-Encoding"):
            raise ValueError("需要明确的消息长度。")
        if self.path == "/api/upload":
            return self._json(self._import_raw(n))
        if self.path == "/api/tiff":
            if not 0 < n <= _MAX_REFERENCE:
                raise ValueError("数值 TIFF 上限为 128 MiB。")
            label = unquote(self.headers.get("X-PL-Name", "map.tif"))
            if (not label.lower().endswith((".tif", ".tiff"))
                    or any(ord(c) < 32 or c in "/\\" for c in label) or len(label) > 255):
                raise ValueError("请选择 .tif 或 .tiff 数值文件。")
            kind = self.headers.get("X-PL-Kind", "generic")
            with tempfile.TemporaryDirectory(prefix="tiff-", dir=work.temp) as dest:
                path = Path(dest) / "result.tif"
                _stream(self.rfile, path, n)
                return self._json(work.open(path, label=label, kind=kind))
        if self.path == "/api/text":
            from .textdata import analyze_bytes, MAX_BYTES
            if not 0 < n <= MAX_BYTES:
                raise ValueError("TXT 不能为空，且不得超过 8 MiB。")
            spec = None
            if "X-PL-Spec" in self.headers:
                spec = json.loads(unquote(self.headers["X-PL-Spec"]))
                if not isinstance(spec, dict):
                    raise ValueError("TXT 拟合参数应为对象。")
            payload = self.rfile.read(n)
            if len(payload) != n:
                raise ValueError("TXT 传输不完整。")
            if spec is not None and spec.get("action") == "compare":
                return self._json(work.text_histogram(spec, payload))
            return self._json(analyze_bytes(payload, spec))
        if self.path == "/api/ffs":
            from . import ffs
            if not 0 <= n <= _MAX_FFS:
                raise ValueError("FFS 输入上限为 64 MiB。")
            spec = json.loads(unquote(self.headers["X-PL-Spec"]))
            payload = self.rfile.read(n)
            if len(payload) != n:
                raise ValueError("FFS 文件传输不完整。")
            return self._json(ffs.analyze_bytes(payload, spec))
        if self.path == "/api/reference":
            if not 0 < n <= _MAX_REFERENCE:
                raise ValueError("参考 TIFF 上限为 128 MiB。")
            spec = json.loads(unquote(self.headers["X-PL-Spec"]))
            with tempfile.TemporaryDirectory(prefix="ref-", dir=work.temp) as dest:
                path = Path(dest) / "reference.tif"
                _stream(self.rfile, path, n)
                return self._json(work.compare(spec, path))
        if n > _MAX_JSON:
            raise ValueError("请求信息过大。")
        body = json.loads(self.rfile.read(n)) if n else {}
        if not isinstance(body, dict):
            raise ValueError("请求参数应为对象。")
        actions = {
            "/api/startup": self.server.startup,
            "/api/demo": lambda: work.demo(body["index"]),
            "/api/select": lambda: work.select(body),
            "/api/info": lambda: work.description(),
            "/api/image": lambda: work.image(body),
            "/api/histogram": lambda: work.histogram(body),
            "/api/phasor": lambda: work.phasor(body),
            "/api/phasor-defaults": lambda: work.phasor_defaults(body),
            "/api/studio": lambda: work.studio(body),
            "/api/protocol": lambda: work.protocol(body),
            "/api/engines": lambda: work.engines(body),
            "/api/dual": lambda: work.dual(body),
            "/api/point": lambda: work.point(body),
            "/api/run": lambda: work.launch(body),
            "/api/candidates": lambda: work.candidates(body),
            "/api/progress": lambda: work.progress(body),
            "/api/cancel": lambda: work.progress(body, cancel=True),
            "/api/experimental": lambda: work.experimental(body),
            "/api/clear-reference": lambda: work.compare(body),
            "/api/ping": lambda: {"alive": True},
        }
        if self.path == "/api/dual-export":
            with tempfile.TemporaryDirectory(prefix="dual-", dir=work.temp) as temp:
                return self._file(work.dual_export(body,Path(temp)))
        if self.path == "/api/export":
            with tempfile.TemporaryDirectory(prefix="export-", dir=work.temp) as temp:
                return self._file(work.export(body, Path(temp)))
        if self.path == "/api/quit":
            self._json({"closed": True})
            self.server.exit_soon()
            return
        if self.path not in actions:
            return self._json({"error": "未知操作。"}, 404)
        return self._json(actions[self.path]())

    def do_POST(self):
        try:
            supplied = self.headers.get("X-PL-Session", "").encode("utf-8")
            if not self._origin_ok() or not secrets.compare_digest(supplied, self.server.secret.encode()):
                return self._json({"error": "会话无效，请从启动窗口重新打开工作台。"}, 403)
            self.server.touch = time.monotonic()
            try:
                self._post()
            except Outdated as exc:
                self._json({"error": str(exc)}, 409)
            except (ConnectionError, TimeoutError):
                return
            except (ValueError, RuntimeError) as exc:
                self._json({"error": str(exc)}, 400)
            except (TypeError, KeyError, IndexError, AttributeError, OverflowError):
                self._json({"error": "输入参数无效，请检查数值与选区。"}, 400)
            except MemoryError:
                self._json({"error": "内存不足。请分批分析，或减小空间合并范围。"}, 507)
            except OSError:
                self._json({"error": "本机读写失败，请检查可用磁盘空间与临时目录权限。"}, 500)
            except Exception as exc:
                self._json({"error": f"处理失败（{type(exc).__name__}），请检查文件和参数。"}, 500)
        except (ConnectionError, TimeoutError):
            pass


def _launch(url):
    if os.name == "nt":
        # Edge app mode needs no WebView2 runtime, browser add-on or CDN.
        for env in ("PROGRAMFILES(X86)", "PROGRAMFILES", "LOCALAPPDATA"):
            root = os.getenv(env)
            if not root:
                continue
            edge = Path(root) / "Microsoft" / "Edge" / "Application" / "msedge.exe"
            if edge.is_file():
                try:
                    subprocess.Popen([str(edge), f"--app={url}", "--window-size=1480,940"])
                    return
                except OSError:
                    continue
    try:
        webbrowser.open(url, new=1)
    except webbrowser.Error:
        pass


def start(initial=None, sidecar=None, *, launch=True, port=0, kind="generic"):
    opened = None
    if initial is not None and Path(initial).suffix.lower() == ".txt":
        from .textdata import read_bytes, parse_text
        if sidecar is not None or kind != "generic":
            raise ValueError("TXT 不使用 SET 或 TIFF 参数。")
        payload = read_bytes(initial)
        parse_text(payload)
        opened = dict(name=Path(initial).name, data=base64.b64encode(payload).decode("ascii"))
        initial = payload = None
    with tempfile.TemporaryDirectory(prefix="PL1-") as folder:
        work = Workspace(Path(folder), initial, sidecar, kind=kind)
        try:
            with Bridge(work, port, idle=1200 if launch else None) as bridge:
                bridge.initial_text, opened = opened, None
                print("PL1 Process | 仅在本机处理。请勿共享以下临时地址。", flush=True)
                print(bridge.url, flush=True)
                print("在工作台内选择退出，或在此窗口按 Ctrl+C。", flush=True)
                if launch:
                    _launch(bridge.url)
                try:
                    bridge.serve_forever(poll_interval=.25)
                except KeyboardInterrupt:
                    pass
        finally:
            work.close()
