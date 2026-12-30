from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path
import queue
import sys
import threading
import time
from .key_guard import SendKeyGuard, Session, dpi
from typing import Optional

import numpy as np
from PyQt6.QtCore import QObject, QTimer, pyqtSignal
from PyQt6.QtWidgets import QApplication

from . import __version__
from .blacklist_dialog import BlacklistDialog
from .config import ConfigManager
from .overlay import RegionCalibrator, WarningBanner
from .rules import RiskEngine, RiskLevel, RiskResult
from .title_reader import TitleReader
from .tray import TrayManager
from .win_monitor import (
    WindowInfo,
    find_visible_target_window,
    get_foreground_target_window,
)

logger = logging.getLogger(__name__)

ERROR_ALREADY_EXISTS = 183


class SingleInstanceLock:
    """基于 Windows Named Mutex 的单实例锁，避免重复启动多个托盘图标。"""

    def __init__(self, name: str = "Local\\ChatGuard_WXWork_SingleInstance"):
        self._kernel32 = ctypes.windll.kernel32
        self._kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        self._kernel32.CreateMutexW.restype = wintypes.HANDLE
        self._kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        self._kernel32.CloseHandle.restype = wintypes.BOOL
        self._handle = self._kernel32.CreateMutexW(None, False, name)
        self.already_running = self._kernel32.GetLastError() == ERROR_ALREADY_EXISTS

    def release(self) -> None:
        if self._handle:
            self._kernel32.CloseHandle(self._handle)
            self._handle = None


class OcrWorker(QObject):
    """后台单线程 OCR Worker，只保留最新一帧任务，确保不积压、不阻塞 UI。"""

    ocr_finished = pyqtSignal(str, int)

    def __init__(self, title_reader: TitleReader):
        super().__init__()
        self._reader = title_reader
        self._queue: queue.Queue[Optional[tuple[np.ndarray, int]]] = queue.Queue()
        self._stop_event = threading.Event()
        self._thread = threading.Thread(target=self._run, name="ChatGuard-OCR", daemon=True)
        self._thread.start()

    def submit(self, rgb_image: np.ndarray, request_id: int) -> None:
        # 丢弃队列中尚未处理的旧帧，只识别最新画面
        while True:
            try:
                self._queue.get_nowait()
            except queue.Empty:
                break
        self._queue.put((rgb_image, request_id))

    def _run(self) -> None:
        # 后台预热 RapidOCR 模型，避免首次切换会话时冷启动延迟
        try:
            self._reader._ensure_engine()
        except Exception as exc:
            logger.warning("RapidOCR 后台预热失败（将在首次识别时重试）: %s", exc)

        while not self._stop_event.is_set():
            try:
                item = self._queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None:
                break
            rgb_image, req_id = item
            try:
                title = self._reader.recognize_image(rgb_image)
                self.ocr_finished.emit(title, req_id)
            except Exception:
                logger.warning("OCR failed")
                self.ocr_finished.emit("", req_id)

    def stop(self) -> None:
        self._stop_event.set()
        self._queue.put(None)
        self._thread.join(timeout=2.0)


def setup_logging(log_dir: Path, level_name: str = "INFO") -> None:
    log_dir.mkdir(parents=True, exist_ok=True)
    log_file = log_dir / "chatguard.log"
    level = getattr(logging, level_name.upper(), logging.INFO)

    fmt = logging.Formatter(
        "%(asctime)s [%(levelname)s] %(name)s: %(message)s",
        datefmt="%Y-%m-%d %H:%M:%S",
    )
    file_handler = RotatingFileHandler(
        log_file, maxBytes=2 * 1024 * 1024, backupCount=3, encoding="utf-8"
    )
    file_handler.setFormatter(fmt)

    console_handler = logging.StreamHandler(sys.stdout)
    console_handler.setFormatter(fmt)

    root = logging.getLogger()
    root.setLevel(level)
    root.handlers.clear()
    root.addHandler(file_handler)
    if sys.stdout is not None:
        root.addHandler(console_handler)


class ChatGuardController(QObject):
    refresh_requested = pyqtSignal()

    def __init__(self, base_dir: Path):
        super().__init__()
        self._base_dir = base_dir
        self._log_dir = base_dir / "logs"
        self._config_mgr = ConfigManager(base_dir / "config.json")
        self._signature = self._config_mgr.signature()
        self._config_error = False
        self._reload_failed = False
        try:
            self._config = self._config_mgr.load(initial=True)
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            self._config = self._config_mgr.data
            self._config_error = True

        setup_logging(self._log_dir, str(self._config.get("log_level", "INFO")))
        logger.info("ChatGuard v%s 启动，工作目录: %s", __version__, base_dir)

        self._risk_engine = RiskEngine(self._config)
        self._title_reader = TitleReader(self._config)
        self._banner = WarningBanner(self._config)
        self._tray = TrayManager(base_dir, self)
        self._dialog = None
        self._tray.manage_requested.connect(self._open_blacklist)
        self._recent_title = None
        self._calibrator: Optional[RegionCalibrator] = None

        self._ocr_worker = OcrWorker(self._title_reader)
        self._ocr_worker.ocr_finished.connect(self._on_ocr_finished)

        self._paused = False
        self._active_win: Optional[WindowInfo] = None
        self._last_risk: RiskResult = RiskResult(RiskLevel.SAFE, "")
        self._req_counter = 0
        self._guard = SendKeyGuard(self._config, self._title_reader.matches,
                                   self.refresh_requested.emit, self._title_reader.close)
        self.refresh_requested.connect(self._on_tick)
        self._tray.button_requested.connect(lambda: self._start_calibration(True))

        # 绑定托盘菜单事件
        self._tray.toggle_pause_requested.connect(self._toggle_pause)
        self._tray.calibrate_requested.connect(self._start_calibration)
        self._tray.reload_config_requested.connect(self._reload_config)
        self._tray.open_config_requested.connect(self._open_config_file)
        self._tray.open_logs_requested.connect(self._open_log_dir)
        self._tray.quit_requested.connect(self._quit)

        # 定时轮询前台窗口（默认 250ms）
        self._timer = QTimer(self)
        self._timer.timeout.connect(self._on_tick)
        self._apply_timer_interval()
        self._timer.start()

        # Require two stable polls so a temporary editor file never clears the list.
        self._candidate = None
        self._watch = QTimer(self)
        self._watch.setInterval(500)
        self._watch.timeout.connect(self._check_config)
        self._watch.start()

        ok = self._guard.start()
        logger.info("Input hooks active=%s", ok)
        if self._config_error:
            self._tray.notify("配置读取失败", "当前没有启用名单保护，请修正 config.json 后保存")
            return
        self._tray.notify("ChatGuard 已启动" if ok else "拦截启动失败",
                          "高危会话请在 2 秒内重复同一发送操作确认" if ok
                          else "当前无法拦截键盘和鼠标发送，请退出后重试")

    def _apply_timer_interval(self) -> None:
        interval = max(100, int(self._config.get("poll_interval_ms", 250)))
        self._timer.setInterval(interval)

    def _invalidate(self):
        self._req_counter += 1
        self._guard.set_session(None)
        self._last_risk = RiskResult(RiskLevel.SAFE, "")
        self._active_win = None
        self._title_reader.reset_cache()
        self._banner.hide_alert()

    def _on_tick(self):
        if self._paused or self._calibrator is not None:
            return
        win = get_foreground_target_window(self._config["target_process"])
        if not win or win.class_name != "WeWorkWindow":
            if self._active_win:
                self._invalidate()
                self._tray.set_state(paused=False)
            return
        if win != self._active_win:
            self._invalidate()
            self._active_win = win
        try:
            changed, rgb = self._title_reader.capture_if_changed(win)
        except Exception:
            self._invalidate()
            self._active_win = win
            self._render()
            return
        if changed:
            self._req_counter += 1
            self._guard.set_session(None)
            self._last_risk = RiskResult(RiskLevel.SAFE, "")
            if rgb is None:
                self._on_ocr_finished("", self._req_counter)
                return
            self._ocr_worker.submit(rgb, self._req_counter)
        self._render()

    def _render(self):
        win = self._active_win
        risk = self._last_risk
        pending = self._guard.pending
        remaining = pending[2] - time.monotonic() if pending else 0
        try:
            toolbar = self._title_reader.locate_toolbar(win)
        except Exception:
            toolbar = None
        if self._config_error or not self._guard.healthy():
            state = "error"
        elif remaining > 0:
            action = "再点发送" if pending[1].startswith("mouse") else "再按 " + self._guard.key.title()
            name = risk.title if len(risk.title) <= 20 else risk.title[:12] + "…" + risk.title[-6:]
            notice = f"确认发送给「{name}」？  {action}确认 · {remaining:.1f}s"
            self._banner.show_notice(win, toolbar, notice)
            return
        elif not all(self._guard.buttons):
            state = "error"
        elif self._title_reader.digest is None:
            state = "safe"
        elif not self._guard.session:
            state = "busy"
        else:
            state = "protected" if self._guard.session.critical else "safe"
        self._banner.show_shield(win, toolbar, state)
        displayed = state if toolbar else "error"
        if displayed != getattr(self, "_displayed", None):
            logger.info("Indicator=%s toolbar=%s", displayed, bool(toolbar))
            self._displayed = displayed

    def _on_ocr_finished(self, title: str, req_id: int):
        win = self._active_win
        if req_id != self._req_counter or not win or self._paused or self._calibrator:
            return
        if win != get_foreground_target_window(self._config["target_process"]):
            self._invalidate()
            return
        risk = self._risk_engine.evaluate(title)
        self._last_risk = risk
        self._guard.set_session(Session(win, self._title_reader.digest,
                                        risk.level == RiskLevel.CRITICAL))
        logger.info("OCR title present=%s risk=%s", bool(title), risk.level.value)
        self._recent_title = risk.title
        self._tray.show_recent(risk)
        self._tray.set_state(paused=False, alert_active=risk.level == RiskLevel.CRITICAL)
        self._render()

    def _toggle_pause(self) -> None:
        self._paused = not self._paused
        self._invalidate()
        self._guard.enabled = not self._paused
        if self._paused:
            self._tray.set_state(paused=True)
            logger.info("用户已暂停监控。")
        else:
            self._title_reader.reset_cache()
            self._tray.set_state(paused=False)
            logger.info("用户已恢复监控。")

    def _start_calibration(self, button=False) -> None:
        target_proc = str(self._config.get("target_process", "WXWork.exe"))
        win = find_visible_target_window(target_proc)
        if win is None or win.class_name != "WeWorkWindow":
            self._tray.notify("无法校准", "未找到可见的企业微信主窗口，请先打开企业微信窗口。")
            return

        self._banner.hide_alert()
        self._invalidate()
        self._calibrator = RegionCalibrator(win, button)
        self._calibrator.region_selected.connect(
            lambda x, y, w, h: self._on_region_calibrated(win, x, y, w, h, button)
        )
        self._calibrator.cancelled.connect(self._on_calibration_cancelled)
        self._calibrator.show()
        self._calibrator.activateWindow()

    def _on_region_calibrated(self, win, x, y, w, h, button):
        self._calibrator = None
        resolution = dpi(win.hwnd)
        scale = resolution / 96
        valid = (0 <= x <= win.width - w and 0 <= y <= win.height - h
                 and 16 <= h <= 80 * scale and w >= 40)
        if button:
            right, bottom = win.width - x - w, win.height - y - h
            valid = valid and w <= 180 * scale and bottom < 100 * scale and right < 500 * scale
        else:
            valid = valid and y < 110 * scale and x >= 120 * scale
        if not valid:
            self._tray.notify("校准未保存", "请只框选顶部一行标题或右下角发送按钮")
            return
        if self._config_error or self._reload_failed or self._config_mgr.signature() != self._signature:
            if not self._reload_config(automatic=True):
                return
        if button:
            field = "group_send_region" if right > 120 * scale else "send_region"
            self._config[field] = dict(right=right, bottom=bottom, width=w, height=h, dpi=resolution)
        else:
            self._config["title_region"] = dict(x_offset=x, y_offset=y, width=w, height=h, dpi=resolution)
            self._config["title_calibrated"] = True
        self._config_mgr.data = self._config
        self._config_mgr.save()
        self._reload_config()

    def _on_calibration_cancelled(self) -> None:
        self._calibrator = None
        logger.info("用户取消了标题区域校准。")

    def _check_config(self):
        if self._calibrator is not None:
            return
        signature = self._config_mgr.signature()
        if signature is None or signature == self._signature:
            self._candidate = None
        elif signature != self._candidate:
            self._candidate = signature
        else:
            self._reload_config(automatic=True)

    def _reload_config(self, automatic=False):
        self._signature = self._config_mgr.signature()
        self._candidate = None
        try:
            config = self._config_mgr.load()
        except (OSError, ValueError, TypeError, KeyError, OverflowError):
            self._reload_failed = True
            logger.warning("Invalid configuration, ignoring reload")
            self._tray.notify("配置未生效", "请检查 config.json 格式，当前设置已保留")
            return False
        self._config_error = False
        self._reload_failed = False
        self._invalidate()
        self._config = config
        if self._dialog is not None:
            self._dialog.update_names(config["high_risk_names"])
        self._guard.configure(self._config)
        self._risk_engine.update_config(self._config)
        self._title_reader.update_config(self._config)
        self._banner.update_config(self._config)
        self._apply_timer_interval()
        self._last_risk = RiskResult(RiskLevel.SAFE, "")
        self._tray.set_state(paused=self._paused)
        if self._recent_title is not None:
            self._tray.show_recent(self._risk_engine.evaluate(self._recent_title))
        if not automatic:
            self._tray.notify("配置已重载", "已重新加载 config.json。")
        return True

    def _open_blacklist(self):
        if self._dialog is None:
            self._dialog = BlacklistDialog(self._save_names)
        self._dialog.update_names(self._config["high_risk_names"])
        self._dialog.show()
        self._dialog.raise_()
        self._dialog.activateWindow()

    def _save_names(self, names):
        if self._config_error or self._reload_failed or self._config_mgr.signature() != self._signature:
            # Never overwrite a simultaneous external edit with stale dialog contents.
            self._reload_config(automatic=True)
            return False
        try:
            self._config_mgr.save_names(names)
        except OSError:
            return False
        return self._reload_config(automatic=True)

    def _open_config_file(self) -> None:
        os.startfile(str(self._config_mgr.config_path))

    def _open_log_dir(self) -> None:
        self._log_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self._log_dir))

    def _quit(self) -> None:
        logger.info("正在退出 ChatGuard...")
        self._watch.stop()
        self._timer.stop()
        self._guard.stop()
        self._banner.hide_alert()
        if self._dialog is not None:
            self._dialog.close()
        self._tray.hide()
        self._ocr_worker.stop()
        self._title_reader.close()
        QApplication.quit()


def main() -> int:
    lock = SingleInstanceLock()
    if lock.already_running:
        print("ChatGuard 已在运行中（请查看右下角系统托盘图标）。")
        return 0

    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)

    if getattr(sys, "frozen", False):
        base_dir = Path(os.environ["LOCALAPPDATA"]) / "ChatGuard"
    else:
        base_dir = Path(__file__).resolve().parent.parent
    controller = ChatGuardController(base_dir)
    if not controller._config["high_risk_names"]:
        controller._open_blacklist()
        if not all(controller._guard.buttons):
            controller._tray.notify("首次设置", "请在托盘校准发送按钮，展开侧栏和收起侧栏各一次。")
    # 保持强引用防止被 GC
    app._chatguard_controller = controller  # type: ignore[attr-defined]

    try:
        return app.exec()
    finally:
        lock.release()
