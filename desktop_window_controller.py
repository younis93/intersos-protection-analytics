"""Shared native window controls for both INTERSOS desktop apps."""
from __future__ import annotations

import ctypes
import json
import sys
import threading
from typing import Any

GWL_STYLE = -16
WS_OVERLAPPEDWINDOW = 0x00CF0000
MONITOR_DEFAULTTONEAREST = 2
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOZORDER = 0x0004
SWP_NOOWNERZORDER = 0x0200
SWP_FRAMECHANGED = 0x0020

THEME_NAMES = {"glass-light", "glass-dark", "unhcr", "executive", "multicolor", "forest"}


class Point(ctypes.Structure):
    _fields_ = [("x", ctypes.c_long), ("y", ctypes.c_long)]


class Rect(ctypes.Structure):
    _fields_ = [("left", ctypes.c_long), ("top", ctypes.c_long), ("right", ctypes.c_long), ("bottom", ctypes.c_long)]


class WindowPlacement(ctypes.Structure):
    _fields_ = [
        ("length", ctypes.c_uint),
        ("flags", ctypes.c_uint),
        ("show_cmd", ctypes.c_uint),
        ("min_position", Point),
        ("max_position", Point),
        ("normal_position", Rect),
    ]


class MonitorInfo(ctypes.Structure):
    _fields_ = [("size", ctypes.c_uint), ("monitor", Rect), ("work", Rect), ("flags", ctypes.c_uint)]


class NativeWindowController:
    def __init__(self, title: str, version: str, log_directory, save_theme=None) -> None:
        self.title = title
        self.version = version
        self.log_directory = log_directory
        self.save_theme = save_theme
        self.fullscreen = False
        self.style = 0
        self.placement: WindowPlacement | None = None
        self.window: Any | None = None
        self._maximized = False
        self._fullscreen_restore = None
        self._frame = None
        self._state_lock = threading.Lock()
        self._state_timer = None
        self._last_published_state = None
        self._state_force = False
        self._state_pending = False
        self._closed = False
        self._resume = None

    def attach_window(self, window: Any, startup_theme: str | None = None) -> None:
        self.window = window
        self._maximized = bool(getattr(window, "maximized", False))
        for event_name, maximized in (("maximized", True), ("restored", False)):
            event = getattr(getattr(window, "events", None), event_name, None)
            if event is not None:
                def changed(*_args, value=maximized):
                    self._maximized = value
                    self.publish_state()
                event += changed
        before_show = getattr(getattr(window, "events", None), "before_show", None)
        if before_show is not None:
            before_show += self.configure_work_area
        closed = getattr(getattr(window, "events", None), "closed", None)
        if closed is not None:
            closed += self.cancel_state_updates
        if startup_theme is not None:
            # WinForms has created its HWND here, but has not shown the window.
            # Apply the app palette before Windows paints an OS-themed caption.
            def apply_startup_theme():
                self.set_title_bar_theme(startup_theme, persist=False)
            window.events.before_show += apply_startup_theme

    def toggle(self) -> bool:
        if self.window is not None:
            def transition(native):
                # Complete the transition on the UI thread before any queued
                # WebView2 layout or another window command can run.
                was_fullscreen = self.fullscreen
                if not was_fullscreen and native is not None:
                    maximized = str(native.WindowState) == "Maximized"
                    self._fullscreen_restore = maximized, native.RestoreBounds if maximized else native.Bounds
                self.fullscreen = True
                try:
                    self.window.toggle_fullscreen()
                except Exception:
                    self.fullscreen = was_fullscreen
                    raise
                self.fullscreen = not was_fullscreen
                if not self.fullscreen:
                    if self._frame is not None:
                        self._frame.apply_style()
                    if self._fullscreen_restore is not None:
                        from System.Windows.Forms import FormWindowState, Screen
                        maximized, bounds = self._fullscreen_restore
                        native.WindowState = FormWindowState.Normal
                        if any(bounds.IntersectsWith(screen.WorkingArea) for screen in Screen.AllScreens):
                            native.Bounds = bounds
                        if maximized:
                            native.WindowState = FormWindowState.Maximized
                        self._fullscreen_restore = None
                    self.refresh_work_area()
                return self.fullscreen

            fullscreen = self.on_native_ui(transition)
            self.publish_state()
            return fullscreen

        user32 = ctypes.windll.user32
        user32.FindWindowW.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
        user32.FindWindowW.restype = ctypes.c_void_p
        user32.GetWindowPlacement.argtypes = [ctypes.c_void_p, ctypes.POINTER(WindowPlacement)]
        user32.MonitorFromWindow.argtypes = [ctypes.c_void_p, ctypes.c_uint]
        user32.MonitorFromWindow.restype = ctypes.c_void_p
        user32.GetMonitorInfoW.argtypes = [ctypes.c_void_p, ctypes.POINTER(MonitorInfo)]
        user32.GetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int]
        user32.SetWindowLongW.argtypes = [ctypes.c_void_p, ctypes.c_int, ctypes.c_long]
        user32.SetWindowPlacement.argtypes = [ctypes.c_void_p, ctypes.POINTER(WindowPlacement)]
        user32.SetWindowPos.argtypes = [
            ctypes.c_void_p, ctypes.c_void_p,
            ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_uint,
        ]
        hwnd = user32.FindWindowW(None, self.title)
        if not hwnd:
            raise RuntimeError("The application window is not ready.")
        if not self.fullscreen:
            placement = WindowPlacement()
            placement.length = ctypes.sizeof(WindowPlacement)
            if not user32.GetWindowPlacement(hwnd, ctypes.byref(placement)):
                raise RuntimeError("Unable to read the application window state.")
            monitor = user32.MonitorFromWindow(hwnd, MONITOR_DEFAULTTONEAREST)
            info = MonitorInfo()
            info.size = ctypes.sizeof(MonitorInfo)
            if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
                raise RuntimeError("Unable to identify the application display.")
            self.style = user32.GetWindowLongW(hwnd, GWL_STYLE)
            self.placement = placement
            user32.SetWindowLongW(hwnd, GWL_STYLE, self.style & ~WS_OVERLAPPEDWINDOW)
            user32.SetWindowPos(
                hwnd, 0, info.monitor.left, info.monitor.top,
                info.monitor.right - info.monitor.left,
                info.monitor.bottom - info.monitor.top,
                SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
            )
        else:
            user32.SetWindowLongW(hwnd, GWL_STYLE, self.style)
            if self.placement is not None:
                user32.SetWindowPlacement(hwnd, ctypes.byref(self.placement))
            user32.SetWindowPos(
                hwnd, 0, 0, 0, 0, 0,
                SWP_NOMOVE | SWP_NOSIZE | SWP_NOZORDER | SWP_NOOWNERZORDER | SWP_FRAMECHANGED,
            )
        self.fullscreen = not self.fullscreen
        return self.fullscreen

    def on_native_ui(self, callback):
        native = getattr(self.window, "native", None)
        if native is None:
            return callback(None)
        if not native.InvokeRequired:
            return callback(native)
        from System import Action
        result = []
        def run(): result.append(callback(native))
        native.Invoke(Action(run))
        return result[0]

    def is_maximized(self) -> bool:
        def read(native):
            if native is None: return self._maximized
            state = str(native.WindowState)
            if state != "Minimized":
                self._maximized = state == "Maximized"
            return self._maximized
        return self.on_native_ui(read)

    def configure_work_area(self, *_args) -> None:
        if sys.platform != "win32" or getattr(self.window, "native", None) is None:
            return
        def configure(native):
            if self._frame is None:
                from windows_window_frame import WindowsWindowFrame
                self._frame = WindowsWindowFrame(native, self)
                from desktop_resume import DesktopResume
                self._resume = DesktopResume(self, self.log_directory)
                self._resume.attach(native)
                native.FormClosed += self.dispose_window_hooks
        self.on_native_ui(configure)

    def refresh_work_area(self) -> None:
        if self.fullscreen or getattr(self.window, "native", None) is None: return
        if self._frame is not None:
            self.on_native_ui(lambda _native: self._frame.refresh_work_area())
            return
        def refresh(native):
            from System.Drawing import Rectangle
            from System.Windows.Forms import Screen, FormWindowState
            screen = Screen.FromHandle(native.Handle)
            work, monitor = screen.WorkingArea, screen.Bounds
            # WM_GETMINMAXINFO uses monitor-relative coordinates, including
            # monitors to the left/above the primary screen and offset taskbars.
            bounds = Rectangle(work.X - monitor.X, work.Y - monitor.Y, work.Width, work.Height)
            if native.MaximizedBounds == bounds: return
            maximized = native.WindowState == FormWindowState.Maximized
            native.MaximizedBounds = bounds
            if maximized:
                # Reapply maximization so an already-maximized startup window
                # uses the work area too. Native restore bounds remain intact.
                native.WindowState = FormWindowState.Normal
                native.WindowState = FormWindowState.Maximized
        self.on_native_ui(refresh)

    def toggle_maximize(self) -> dict:
        def toggle(native):
            if self.fullscreen:
                return
            if native is None:
                target = not self._maximized
                if target: self.window.maximize()
                else: self.window.restore()
                self._maximized = target
            else:
                from System.Windows.Forms import FormWindowState
                self.refresh_work_area()
                native.WindowState = (FormWindowState.Normal if native.WindowState == FormWindowState.Maximized else FormWindowState.Maximized)
        self.on_native_ui(toggle)
        self.publish_state()
        return self.window_state()

    def window_state(self) -> dict:
        return {"maximized": self.is_maximized(), "fullscreen": self.fullscreen, "version": self.version, "nativeDrag": bool(self._frame and self._frame.native_drag)}

    def publish_state(self, force: bool = False) -> None:
        if self.window is None or self._closed: return
        with self._state_lock:
            self._state_force = self._state_force or force
            self._state_pending = True
            if self._state_timer is not None: return
            self._state_timer = threading.Timer(.035, self._flush_state)
            self._state_timer.daemon = True
            self._state_timer.start()

    def _flush_state(self) -> None:
        try:
            with self._state_lock:
                self._state_pending = False
            state = self.window_state()
            with self._state_lock:
                force = self._state_force
                self._state_force = False
                if self._closed or (state == self._last_published_state and not force): return
                self._last_published_state = state
            self.window.evaluate_js('window.dispatchEvent(new CustomEvent("desktopwindowstate", {detail:' + json.dumps(state) + '}))')
        except Exception:
            self._last_published_state = None  # A navigation may not have a renderer yet.
        finally:
            with self._state_lock:
                self._state_timer = None
                again = (self._state_force or self._state_pending) and not self._closed
            if again: self.publish_state()

    def cancel_state_updates(self, *_args) -> None:
        with self._state_lock:
            self._closed = True
            if self._state_timer is not None: self._state_timer.cancel()

    def dispose_window_hooks(self, _sender, _args) -> None:
        if self._resume is not None:
            self._resume.dispose()
        if self._frame is not None:
            self._frame.dispose()

    def begin_native_move(self, hit: int) -> bool:
        if self.window is None or self.fullscreen or sys.platform != "win32": return False
        # Queue on WinForms' UI thread so capture belongs to the correct thread.
        from System import Action
        native = self.window.native
        def move():
            user32 = ctypes.windll.user32
            from ctypes import wintypes
            cursor = wintypes.POINT()
            if not user32.GetCursorPos(ctypes.byref(cursor)):
                return
            position = (cursor.x & 0xFFFF) | ((cursor.y & 0xFFFF) << 16)
            user32.ReleaseCapture()
            send = user32.SendMessageW
            send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
            send.restype = ctypes.c_ssize_t
            send(native.Handle.ToInt64(), 0x00A1, hit, position)  # WM_NCLBUTTONDOWN
        native.BeginInvoke(Action(move))
        return True

    def set_title_bar_theme(self, theme: str, *, persist: bool = True) -> bool:
        """Synchronize the native Windows caption with the active app theme.

        Caption-color support is Windows-version dependent, so a failed DWM call
        intentionally leaves the standard native title bar in place.
        """
        try:
            if theme not in THEME_NAMES:
                return False
            if persist and self.save_theme is not None: self.save_theme(theme)
            native = getattr(self.window, "native", None)
            handle = getattr(native, "Handle", None)
            if handle is not None:
                hwnd = handle.ToInt64()
            else:
                find_window = ctypes.windll.user32.FindWindowW
                find_window.argtypes = [ctypes.c_wchar_p, ctypes.c_wchar_p]
                find_window.restype = ctypes.c_void_p
                hwnd = find_window(None, self.title)
            if not hwnd:
                return False
            colors = {
                "glass-light": (0x00FBF5EE, 0x00342212, False),  # #EEF5FB / #122234
                "glass-dark": (0x001E1307, 0x00FFF7ED, True),    # #07131E / #EDF7FF
                "unhcr": (0x00BC7200, 0x00FFFFFF, False),       # #0072BC / white
                "multicolor": (0x00F9F5F3, 0x00372818, False),  # #F3F5F9 / #182837
                "executive": (0x00EDF2F4, 0x00302A20, False),   # #F4F2ED / #202A30
            }
            caption, text, dark_mode = colors.get(theme, colors["glass-light"])
            dwm = ctypes.windll.dwmapi.DwmSetWindowAttribute
            dwm.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_uint]
            dwm.restype = ctypes.c_long
            caption_value, text_value = ctypes.c_uint(caption), ctypes.c_uint(text)
            dark_value = ctypes.c_int(int(dark_mode))
            dwm(hwnd, 20, ctypes.byref(dark_value), ctypes.sizeof(dark_value))
            caption_result = dwm(hwnd, 35, ctypes.byref(caption_value), ctypes.sizeof(caption_value))
            text_result = dwm(hwnd, 36, ctypes.byref(text_value), ctypes.sizeof(text_value))
            return caption_result == 0 and text_result == 0
        except Exception:
            return False

