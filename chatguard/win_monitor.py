from __future__ import annotations

import ctypes
from ctypes import wintypes
from dataclasses import dataclass
import os
from typing import Optional

# 仅调用只读 Windows API 获取前台窗口、进程名与窗口物理坐标
user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32
dwmapi = ctypes.windll.dwmapi

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
GA_ROOT = 2
DWMWA_EXTENDED_FRAME_BOUNDS = 9

WNDENUMPROC = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

user32.GetForegroundWindow.restype = wintypes.HWND
user32.GetAncestor.argtypes = [wintypes.HWND, wintypes.UINT]
user32.GetAncestor.restype = wintypes.HWND
user32.IsWindowVisible.argtypes = [wintypes.HWND]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.IsIconic.argtypes = [wintypes.HWND]
user32.IsIconic.restype = wintypes.BOOL
user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
user32.GetWindowThreadProcessId.restype = wintypes.DWORD
user32.GetWindowRect.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.RECT)]
user32.GetWindowRect.restype = wintypes.BOOL
user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
user32.GetClassNameW.restype = ctypes.c_int
user32.EnumWindows.argtypes = [WNDENUMPROC, wintypes.LPARAM]
user32.EnumWindows.restype = wintypes.BOOL

kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
kernel32.OpenProcess.restype = wintypes.HANDLE
kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE,
    wintypes.DWORD,
    wintypes.LPWSTR,
    ctypes.POINTER(wintypes.DWORD),
]
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
kernel32.CloseHandle.restype = wintypes.BOOL

dwmapi.DwmGetWindowAttribute.argtypes = [
    wintypes.HWND,
    wintypes.DWORD,
    ctypes.c_void_p,
    wintypes.DWORD,
]
dwmapi.DwmGetWindowAttribute.restype = ctypes.c_long

# 忽略阴影窗口等非主交互窗口类名
IGNORED_CLASSES = {"PerryShadowWnd", "TitleBarWindow"}


@dataclass(frozen=True)
class WindowInfo:
    hwnd: int
    pid: int
    process_name: str
    class_name: str
    left: int
    top: int
    right: int
    bottom: int

    @property
    def width(self) -> int:
        return self.right - self.left

    @property
    def height(self) -> int:
        return self.bottom - self.top


def get_process_info(hwnd: int) -> tuple[int, str]:
    pid = wintypes.DWORD(0)
    user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
    if not pid.value:
        return 0, ""

    h_proc = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not h_proc:
        return pid.value, ""

    try:
        buf_size = wintypes.DWORD(512)
        buf = ctypes.create_unicode_buffer(buf_size.value)
        if kernel32.QueryFullProcessImageNameW(h_proc, 0, buf, ctypes.byref(buf_size)):
            return pid.value, os.path.basename(buf.value)
        return pid.value, ""
    finally:
        kernel32.CloseHandle(h_proc)


def get_class_name(hwnd: int) -> str:
    buf = ctypes.create_unicode_buffer(256)
    user32.GetClassNameW(hwnd, buf, 256)
    return buf.value


def get_window_rect(hwnd: int) -> Optional[tuple[int, int, int, int]]:
    rc = wintypes.RECT()
    # 优先用 DwmGetWindowAttribute 获取不含透明阴影边框的精确窗口外框
    hr = dwmapi.DwmGetWindowAttribute(
        hwnd,
        DWMWA_EXTENDED_FRAME_BOUNDS,
        ctypes.byref(rc),
        ctypes.sizeof(rc),
    )
    if hr != 0:
        if not user32.GetWindowRect(hwnd, ctypes.byref(rc)):
            return None
    if rc.right <= rc.left or rc.bottom <= rc.top:
        return None
    return (rc.left, rc.top, rc.right, rc.bottom)


def target_window_info(hwnd: int, target_process: str) -> Optional[WindowInfo]:
    if not hwnd:
        return None
    root = user32.GetAncestor(hwnd, GA_ROOT) or hwnd
    if not user32.IsWindowVisible(root) or user32.IsIconic(root):
        return None

    pid, proc_name = get_process_info(root)
    if proc_name.lower() != target_process.lower():
        return None

    cls = get_class_name(root)
    if cls in IGNORED_CLASSES:
        return None

    rect = get_window_rect(root)
    if not rect:
        return None

    left, top, right, bottom = rect
    if (right - left) < 300 or (bottom - top) < 200:
        return None

    return WindowInfo(
        hwnd=root,
        pid=pid,
        process_name=proc_name,
        class_name=cls,
        left=left,
        top=top,
        right=right,
        bottom=bottom,
    )


def get_foreground_target_window(target_process: str = "WXWork.exe") -> Optional[WindowInfo]:
    """仅当目标进程（默认 WXWork.exe）处于前台激活且未最小化时返回窗口信息。"""
    hwnd = user32.GetForegroundWindow()
    return target_window_info(hwnd, target_process)


def find_visible_target_window(target_process: str = "WXWork.exe") -> Optional[WindowInfo]:
    """查找任意可见的企微主窗口（用于托盘校准标题区域时，不要求企微在前台）。"""
    found: list[WindowInfo] = []

    def enum_cb(hwnd, _lparam):
        info = target_window_info(hwnd, target_process)
        if info is not None:
            found.append(info)
            if info.class_name == "WeWorkWindow":
                return False
        return True

    user32.EnumWindows(WNDENUMPROC(enum_cb), 0)
    if not found:
        return None
    # 优先返回面积最大的主窗口
    found.sort(key=lambda w: w.width * w.height, reverse=True)
    return found[0]
