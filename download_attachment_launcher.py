"""Desktop entry point for the standalone Download Attachment app."""
from __future__ import annotations

import ctypes
import json
import os
import secrets
import socket
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from ctypes import wintypes
from pathlib import Path

import uvicorn
import webview
from fastapi import FastAPI, Request
from fastapi.responses import PlainTextResponse
from fastapi.staticfiles import StaticFiles

from backend import legal_download_api as downloads, updater
from desktop_window_controller import NativeWindowController
from windows_window_frame import enable_per_monitor_dpi


TITLE = "Download Attachment"
LINUX = sys.platform == "linux"
MUTEX_NAME = r"Local\Download Attachment Desktop"
ERROR_ALREADY_EXISTS = 183
SW_RESTORE = 9
DEFAULT_RELEASE_REPOSITORY = "younis93/download-attachment-releases"
PROJECT = Path(__file__).resolve().parent
ROOT = Path(getattr(sys, "_MEIPASS", PROJECT))
DATA = Path(os.getenv("LOCALAPPDATA", str(Path.home()))) / TITLE
VERSION_MARKER = Path(sys.executable).with_name("app-version.txt")
if LINUX:
    DATA = Path(os.environ.get("XDG_DATA_HOME") or Path.home() / ".local/share") / "download-attachment"
    VERSION_MARKER = PROJECT / "app-version.txt"
PACKAGED = getattr(sys, "frozen", False) or (LINUX and VERSION_MARKER.is_file())
VERSION = VERSION_MARKER.read_text(encoding="utf-8").strip() if PACKAGED else "1.0.0"


@asynccontextmanager
async def _app_lifespan(_app: FastAPI):
    try:
        yield
    finally:
        downloads.close_queue()


def make_app(frontend, origin, token, install_pending):
    app = FastAPI(title=TITLE, docs_url=None, redoc_url=None, openapi_url=None, lifespan=_app_lifespan)
    app.include_router(downloads.router)
    cookie = "download_attachment_" + origin.rsplit(":", 1)[1]

    @app.middleware("http")
    async def local_session(request: Request, call_next):
        if request.headers.get("host") != origin.removeprefix("http://"):
            return PlainTextResponse("Local application required.", 403)
        api = request.url.path.startswith("/api/")
        if api:
            if (
                request.headers.get("origin", origin) != origin
                or request.headers.get("sec-fetch-site") == "cross-site"
                or not secrets.compare_digest(request.cookies.get(cookie, ""), token)
            ):
                return PlainTextResponse("Local application session required.", 403)
            if request.method not in {"GET", "HEAD"} and install_pending.is_set():
                return PlainTextResponse("The app is preparing to restart for an update.", 409)
        response = await call_next(request)
        if api or response.headers.get("content-type", "").startswith("text/html"):
            response.headers["Cache-Control"] = "no-store"
        if request.url.path == "/" and request.query_params.get("session") == token:
            response.set_cookie(cookie, token, httponly=True, samesite="strict")
            response.headers["Referrer-Policy"] = "no-referrer"
        return response

    app.mount("/", StaticFiles(directory=frontend, html=True))
    return app


class Desktop:
    def __init__(self):
        self._controller = NativeWindowController(TITLE, VERSION, lambda: DATA)
        self._install_pending = threading.Event()
        self._close_response = None
        self._allow_close = False
        self._close_lock = threading.Lock()

    def get_window_state(self):
        return self._controller.window_state()

    def minimize_window(self):
        self._window.minimize()

    def toggle_maximize_window(self):
        return self._controller.toggle_maximize()

    def close_window(self):
        self._window.destroy()

    def begin_window_drag(self):
        return self._controller.begin_native_move(2)

    def begin_window_resize(self, edge):
        hits = {"left": 10, "right": 11, "top": 12, "top-left": 13, "top-right": 14,
                "bottom": 15, "bottom-left": 16, "bottom-right": 17}
        if edge not in hits or self._controller.is_maximized():
            return False
        return self._controller.begin_native_move(hits[edge])

    def choose_legal_download_folder(self, current):
        directory = Path(current) if current and Path(current).is_dir() else Path.home() / "Downloads"
        if not directory.is_dir():
            directory = Path.home()
        selection = self._window.create_file_dialog(webview.FileDialog.FOLDER, str(directory))
        return str(Path(selection[0]).resolve()) if selection else None

    def open_legal_download(self, download_id, reveal=False, original=False):
        path = downloads.get_queue().completed_path(download_id, original=original, prefer_unlocked=not reveal)
        if LINUX:
            subprocess.Popen(["xdg-open", str(path.parent if reveal else path)])
        elif reveal:
            subprocess.Popen(["explorer.exe", f"/select,{path}"])
        else:
            os.startfile(str(path))

    def resolve_download_close(self, decision):
        if self._close_response and decision in {"keep", "resume", "cancel"}:
            event, choices = self._close_response
            if not event.is_set():
                choices.append(decision)
                event.set()

    def _guard_close(self):
        if self._allow_close:
            return True
        if self._install_pending.is_set():
            return False
        queue = downloads.current_download_queue()
        if not queue or not queue.pending_on_exit():
            return True
        if self._close_lock.acquire(blocking=False):
            threading.Thread(target=self._choose_close, args=(queue,), daemon=True).start()
        return False

    def _choose_close(self, queue):
        event, choices = threading.Event(), []
        self._close_response = event, choices
        try:
            if not self._window.evaluate_js(f"window.intersosRequestDownloadClose?.({queue.pending_on_exit()}) === true"):
                self._notice("Downloads are still in progress. Try closing the app again.")
                return
            event.wait()
            if choices[0] == "keep":
                return
            if choices[0] == "resume":
                queue.pause_for_exit()
            else:
                queue.cancel_for_exit(True)
            self._allow_close = True
            self._window.destroy()
        except Exception as exc:
            try:
                self._window.evaluate_js(f"window.intersosFinishDownloadClose?.({json.dumps(str(exc))})")
            except Exception:
                self._notice(str(exc))
        finally:
            self._close_response = None
            self._close_lock.release()

    def _notice(self, message):
        if LINUX:
            self._window.create_confirmation_dialog(TITLE, message)
        else:
            ctypes.windll.user32.MessageBoxW(None, message, TITLE, 0x30)

    def check_updates(self):
        if LINUX:
            from download_attachment_linux import check_for_update
            return check_for_update(VERSION)
        return updater.check()

    def update_status(self):
        return updater.status()

    def install_update(self):
        if LINUX:
            raise RuntimeError("Install updates using APT from the Linux Terminal.")
        return updater.install()

    def _prepare_restart(self):
        self._install_pending.set()
        try:
            queue = downloads.current_download_queue()
            if queue:
                queue.pause_for_exit()
        except Exception:
            self._install_pending.clear()
            raise

    def _restart_failed(self):
        queue = downloads.current_download_queue()
        if queue:
            with queue.lock:
                queue.exit_pending = False
        self._install_pending.clear()


def _activate_existing_window():
    user32 = ctypes.windll.user32
    user32.FindWindowW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR]
    user32.FindWindowW.restype = wintypes.HWND
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindowAsync.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]

    hwnd = user32.FindWindowW(None, TITLE)
    if hwnd:
        if user32.IsIconic(hwnd):
            user32.ShowWindowAsync(hwnd, SW_RESTORE)
        user32.SetForegroundWindow(hwnd)


def main():
    if LINUX:
        import fcntl
        DATA.mkdir(mode=0o700, parents=True, exist_ok=True)
        with (DATA / "desktop.lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            _run_desktop()
        return
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateMutexW.restype = wintypes.HANDLE
    kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    ctypes.set_last_error(0)
    mutex = kernel32.CreateMutexW(None, False, MUTEX_NAME)
    error = ctypes.get_last_error()
    if not mutex:
        raise ctypes.WinError(error)
    try:
        if error == ERROR_ALREADY_EXISTS:
            _activate_existing_window()
            return
        _run_desktop()
    finally:
        kernel32.CloseHandle(mutex)


def _run_desktop():
    if LINUX:
        from download_attachment_linux import queue_protection
        downloads.set_download_root(DATA / "downloads", protection=queue_protection(DATA))
    else:
        enable_per_monitor_dpi()
        DATA.mkdir(parents=True, exist_ok=True)
        downloads.set_download_root(DATA / "downloads")
    desktop = Desktop()
    if not LINUX:
        updater.configure_download_attachment(VERSION, DEFAULT_RELEASE_REPOSITORY, desktop._prepare_restart, desktop._restart_failed)
    frontend = ROOT / "download-attachment-ui"
    if not frontend.is_dir() and not getattr(sys, "frozen", False):
        frontend = PROJECT / "packaging-temp/download-attachment/frontend"
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen()
        listener.set_inheritable(False)
        origin = f"http://127.0.0.1:{listener.getsockname()[1]}"
        token = secrets.token_urlsafe(32)
        app = make_app(frontend, origin, token, desktop._install_pending)
        server = uvicorn.Server(uvicorn.Config(app, access_log=False, log_config=None, ws="none", loop="asyncio", http="h11", timeout_graceful_shutdown=3))
        worker = threading.Thread(target=server.run, kwargs={"sockets": [listener]}, daemon=True)
        worker.start()
        try:
            platform_query = "&platform=linux" if LINUX else ""
            desktop._window = webview.create_window(TITLE, f"{origin}/?session={token}{platform_query}", js_api=desktop, width=1360, height=920, min_size=(600, 500),
                                                    frameless=not LINUX, easy_drag=False, background_color="#eef5fb")
            if not LINUX:
                desktop._controller.attach_window(desktop._window)
            desktop._window.events.closing += desktop._guard_close
            webview.start(gui="gtk" if LINUX else "edgechromium", private_mode=False, storage_path=str(DATA / "WebView"))
        finally:
            server.should_exit = True
            worker.join(35)


if __name__ == "__main__":
    main()
