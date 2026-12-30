from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
import threading
import time
from typing import Callable
from dataclasses import dataclass

from .win_monitor import WindowInfo, get_foreground_target_window, get_class_name, target_window_info

logger = logging.getLogger(__name__)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32

WH_KEYBOARD_LL = 13
HC_ACTION = 0
WM_KEYDOWN = 0x0100
WM_KEYUP = 0x0101
WM_SYSKEYDOWN = 0x0104
WM_SYSKEYUP = 0x0105
WM_QUIT = 0x0012
WM_CHECK = 0x8001

VK_RETURN = 0x0D
VK_SHIFT = 0x10
VK_CONTROL = 0x11
VK_MENU = 0x12  # Alt



class KBDLLHOOKSTRUCT(ctypes.Structure):
    _fields_ = [
        ("vkCode", wintypes.DWORD),
        ("scanCode", wintypes.DWORD),
        ("flags", wintypes.DWORD),
        ("time", wintypes.DWORD),
        ("dwExtraInfo", ctypes.c_size_t),
    ]


HOOKPROC = ctypes.WINFUNCTYPE(wintypes.LPARAM, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM)

user32.SetWindowsHookExW.argtypes = [ctypes.c_int, HOOKPROC, wintypes.HINSTANCE, wintypes.DWORD]
user32.SetWindowsHookExW.restype = wintypes.HHOOK
user32.CallNextHookEx.argtypes = [wintypes.HHOOK, ctypes.c_int, wintypes.WPARAM, wintypes.LPARAM]
user32.CallNextHookEx.restype = wintypes.LPARAM
user32.UnhookWindowsHookEx.argtypes = [wintypes.HHOOK]
user32.UnhookWindowsHookEx.restype = wintypes.BOOL
user32.GetMessageW.argtypes = [
    ctypes.POINTER(wintypes.MSG),
    wintypes.HWND,
    wintypes.UINT,
    wintypes.UINT,
]
user32.GetMessageW.restype = wintypes.BOOL
user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.PostThreadMessageW.restype = wintypes.BOOL
user32.GetAsyncKeyState.argtypes = [ctypes.c_int]
user32.GetAsyncKeyState.restype = ctypes.c_short
kernel32.GetCurrentThreadId.restype = wintypes.DWORD


def _is_key_down(vk: int) -> bool:
    return bool(user32.GetAsyncKeyState(vk) & 0x8000)


WH_MOUSE_LL = 14
LEFT_DOWN, LEFT_UP = 0x201, 0x202
user32.WindowFromPoint.argtypes = [wintypes.POINT]
user32.WindowFromPoint.restype = wintypes.HWND
user32.GetDpiForWindow.argtypes = [wintypes.HWND]
user32.GetDpiForWindow.restype = wintypes.UINT


def dpi(hwnd):
    return user32.GetDpiForWindow(hwnd) or 96


def hits_button(win, region, x, y):
    if not region:
        return False
    scale = dpi(win.hwnd) / region["dpi"]
    dx, dy = (win.right - x) / scale, (win.bottom - y) / scale
    return (region["right"] < dx <= region["right"] + region["width"]
            and region["bottom"] < dy <= region["bottom"] + region["height"])


@dataclass(frozen=True)
class Session:
    win: WindowInfo
    digest: str
    critical: bool


class SendKeyGuard:
    """Only pass the original second gesture. Never synthesize a send."""

    def __init__(self, config, verify: Callable, refresh: Callable, cleanup=None):
        self.cleanup = cleanup
        self._last_ack = 0.0
        self._last_ping = 0.0
        self.verify = verify
        self.refresh = refresh
        self.session = None
        self.pending = None
        self.enabled = True
        self.configure(config)
        self._held = {}
        self._ready = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)
        self._tid = 0
        self.running = False

    def configure(self, config):
        self.process = config["target_process"]
        self.buttons = (config.get("send_region"), config.get("group_send_region"))
        self.key = config.get("send_key", "enter").lower()
        self.set_session(None)

    def set_session(self, session):
        self.session = session
        self.pending = None

    def attempt(self, win, gesture, now):
        session = self.session
        if not self.enabled or not session or not session.critical:
            self.pending = None
            return False
        if session.win != win or not self.verify(win, session.digest):
            self.pending = None
            self.refresh()
            return False
        if (self.session is not session or not self.enabled
                or user32.GetForegroundWindow() != win.hwnd):
            self.pending = None
            return False
        pending = self.pending
        if pending and pending[0] is session and pending[1] == gesture and now < pending[2]:
            self.pending = None
            return False
        self.pending = (session, gesture, now + 2)
        self.refresh()
        return True

    def _event(self, mouse, msg, data):
        if mouse and msg not in (LEFT_DOWN, LEFT_UP, 0x204, 0x207, 0x20B):
            return False
        vk = None if mouse else data.vkCode
        up = msg in (LEFT_UP, WM_KEYUP, WM_SYSKEYUP)
        gesture = "mouse" if mouse else "key"
        candidate = msg in (LEFT_DOWN, LEFT_UP) if mouse else vk == VK_RETURN
        if candidate and gesture in self._held:
            if up:
                return self._held.pop(gesture)
            return True  # Ignore auto-repeat even on the confirming press.
        if up or not self.enabled:
            return False
        if vk == 0x1B and self.pending and self.pending[2] > time.monotonic():
            self.pending = None
            self.refresh()
            return True
        if not candidate:
            if vk not in (VK_CONTROL, 0xA2, 0xA3) or self.key != "ctrl+enter":
                self.pending = None
            return False
        # Non-members and unresolved titles bypass capture and key suppression.
        session = self.session
        if not session or not session.critical:
            return False
        if not mouse and (_is_key_down(VK_SHIFT) or _is_key_down(VK_MENU)
                          or _is_key_down(VK_CONTROL) != (self.key == "ctrl+enter")):
            self.pending = None
            return False
        if mouse:
            hwnd = user32.GetAncestor(user32.WindowFromPoint(data), 2)
            if not hwnd or get_class_name(hwnd) != "WeWorkWindow":
                self.pending = None
                return False
            win = target_window_info(hwnd, self.process)
            index = next((i for i, b in enumerate(self.buttons)
                          if win and hits_button(win, b, data.x, data.y)), None)
            if index is None:
                self.pending = None
                return False
            if user32.GetForegroundWindow() != hwnd:
                self.pending = None
                return False
        else:
            win = get_foreground_target_window(self.process)
            if not win or win.class_name != "WeWorkWindow":
                self.pending = None
                return False
        method = f"mouse-{index}" if mouse else gesture
        blocked = self.attempt(win, method, time.monotonic())
        self._held[gesture] = blocked
        return blocked

    def _callback(self, mouse, code, msg, ptr):
        if code == HC_ACTION:
            kind = wintypes.POINT if mouse else KBDLLHOOKSTRUCT
            data = ctypes.cast(ptr, ctypes.POINTER(kind)).contents
            if self._event(mouse, msg, data):
                return 1
        return user32.CallNextHookEx(None, code, msg, ptr)

    def healthy(self):
        """Check the message loop without injecting keystrokes or clicks."""
        if not self.running or not self._thread.is_alive():
            return False
        now = time.monotonic()
        if now - self._last_ping >= 1:
            self._last_ping = now
            if not user32.PostThreadMessageW(self._tid, WM_CHECK, 0, 0):
                return False
            # Returning from a long inactive period: wait for a fresh ack.
        return now - self._last_ack < 3

    def start(self):
        self._thread.start()
        self._ready.wait(2)
        return self.running

    def stop(self):
        self.enabled = False
        if self._tid:
            user32.PostThreadMessageW(self._tid, WM_QUIT, 0, 0)
        self._thread.join(timeout=2)

    def _run(self):
        self._tid = kernel32.GetCurrentThreadId()
        callbacks = [HOOKPROC(lambda *args: self._callback(False, *args)),
                     HOOKPROC(lambda *args: self._callback(True, *args))]
        hooks = []
        try:
            msg = wintypes.MSG()
            user32.PeekMessageW(ctypes.byref(msg), None, 0, 0, 0)
            for kind, callback in zip((WH_KEYBOARD_LL, WH_MOUSE_LL), callbacks):
                hook = user32.SetWindowsHookExW(kind, callback, None, 0)
                if not hook:
                    logger.error("Hook %d unavailable", kind)
                    return
                hooks.append(hook)
            self._last_ack = time.monotonic()
            self.running = True
            self._ready.set()
            while user32.GetMessageW(ctypes.byref(msg), None, 0, 0) > 0:
                if msg.message == WM_CHECK:
                    self._last_ack = time.monotonic()
        finally:
            self.running = False
            self._tid = 0
            for hook in hooks:
                user32.UnhookWindowsHookEx(hook)
            if self.cleanup:
                self.cleanup()
            self._ready.set()


