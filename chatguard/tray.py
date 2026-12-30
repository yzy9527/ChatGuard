from __future__ import annotations

import sys
import winreg
from pathlib import Path

from PyQt6.QtCore import QObject, Qt, pyqtSignal
from PyQt6.QtGui import QAction, QColor, QIcon, QPainter, QPixmap, QPolygon
from PyQt6.QtCore import QPoint
from PyQt6.QtWidgets import QMenu, QSystemTrayIcon


def _create_shield_icon(color_hex: str) -> QIcon:
    """用 QPainter 动态绘制简洁盾牌托盘图标，无需外部图标资源。"""
    size = 64
    pixmap = QPixmap(size, size)
    pixmap.fill(Qt.GlobalColor.transparent)

    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)

    shield = QPolygon(
        [
            QPoint(32, 4),
            QPoint(56, 14),
            QPoint(52, 40),
            QPoint(32, 60),
            QPoint(12, 40),
            QPoint(8, 14),
        ]
    )
    painter.setBrush(QColor(color_hex))
    painter.setPen(QColor("#FFFFFF"))
    painter.drawPolygon(shield)

    # 中央白色感叹号
    painter.setBrush(QColor("#FFFFFF"))
    painter.setPen(Qt.PenStyle.NoPen)
    painter.drawRoundedRect(29, 17, 6, 20, 3, 3)
    painter.drawEllipse(29, 41, 6, 6)

    painter.end()
    return QIcon(pixmap)


class TrayManager(QObject):
    manage_requested = pyqtSignal()
    toggle_pause_requested = pyqtSignal()
    calibrate_requested = pyqtSignal()
    button_requested = pyqtSignal()
    reload_config_requested = pyqtSignal()
    open_config_requested = pyqtSignal()
    open_logs_requested = pyqtSignal()
    quit_requested = pyqtSignal()

    def __init__(self, base_dir: Path, parent: QObject | None = None):
        super().__init__(parent)
        self._icon_active = _create_shield_icon("#16A34A")   # 绿：监控中
        self._icon_paused = _create_shield_icon("#6B7280")   # 灰：已暂停
        self._icon_alert = _create_shield_icon("#DC2626")    # 红：高危预警中

        self._tray = QSystemTrayIcon(self._icon_active, parent)
        self._tray.setToolTip("ChatGuard - 企业微信防错发提醒（监控中）")

        self._menu = menu = QMenu()

        self._status_action = QAction("状态：监控中", menu)
        self._status_action.setEnabled(False)
        menu.addAction(self._status_action)

        self._title_action = QAction("最近会话：尚未识别", menu)
        self._protection = QAction("保护状态：—", menu)
        self._match = QAction("命中关键词：—", menu)
        for action in (self._title_action, self._protection, self._match):
            action.setEnabled(False)
            menu.addAction(action)

        menu.addSeparator()

        manage = QAction("黑名单管理…", menu)
        manage.triggered.connect(self.manage_requested.emit)
        menu.addAction(manage)

        self._pause_action = QAction("暂停监控", menu)
        self._pause_action.triggered.connect(self.toggle_pause_requested.emit)
        menu.addAction(self._pause_action)

        calibrate_action = QAction("校准标题区域（框选企微标题）", menu)
        calibrate_action.triggered.connect(self.calibrate_requested.emit)
        menu.addAction(calibrate_action)
        button_action = QAction("校准发送按钮（框选整个按钮）", menu)
        button_action.triggered.connect(self.button_requested.emit)
        menu.addAction(button_action)

        menu.addSeparator()

        launcher = base_dir / ".venv" / "Scripts" / "pythonw.exe"
        self._command = f'"{launcher}" "{base_dir / "run.py"}"'
        if getattr(sys, "frozen", False):
            self._command = f'"{sys.executable}"'
        self._startup = QAction("开机自启", menu)
        self._startup.setCheckable(True)
        self._startup.triggered.connect(self._toggle_startup)
        menu.addAction(self._startup)
        menu.aboutToShow.connect(self._sync_startup)
        self._sync_startup()

        reload_action = QAction("重新加载配置", menu)
        reload_action.triggered.connect(self.reload_config_requested.emit)
        menu.addAction(reload_action)

        open_cfg_action = QAction("打开配置文件 (config.json)", menu)
        open_cfg_action.triggered.connect(self.open_config_requested.emit)
        menu.addAction(open_cfg_action)

        open_log_action = QAction("打开日志目录", menu)
        open_log_action.triggered.connect(self.open_logs_requested.emit)
        menu.addAction(open_log_action)

        menu.addSeparator()

        quit_action = QAction("退出程序", menu)
        quit_action.triggered.connect(self.quit_requested.emit)
        menu.addAction(quit_action)

        self._tray.setContextMenu(menu)
        self._tray.show()

    _run_key = r"Software\Microsoft\Windows\CurrentVersion\Run"

    def _startup_value(self):
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, self._run_key) as key:
                return winreg.QueryValueEx(key, "ChatGuard")[0]
        except FileNotFoundError:
            return None

    def _sync_startup(self):
        try:
            value = self._startup_value()
            self._startup.setChecked(value == self._command)
            self._startup.setEnabled(value in (None, self._command))
        except OSError:
            self._startup.setEnabled(False)

    def _toggle_startup(self, enabled):
        try:
            if self._startup_value() not in (None, self._command):
                raise OSError("Conflicting startup entry")
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, self._run_key,
                                    0, winreg.KEY_SET_VALUE) as key:
                if enabled:
                    winreg.SetValueEx(key, "ChatGuard", 0, winreg.REG_SZ, self._command)
                elif self._startup_value() == self._command:
                    winreg.DeleteValue(key, "ChatGuard")
        except OSError:
            self.notify("开机自启设置失败", "请检查当前用户的启动项权限或同名启动项")
        self._sync_startup()

    def set_state(self, paused: bool, alert_active: bool = False) -> None:
        icon = self._icon_paused if paused else self._icon_alert if alert_active else self._icon_active
        self._tray.setIcon(icon)
        status = "已暂停" if paused else "监控中"
        self._tray.setToolTip(f"ChatGuard - {status}")
        self._status_action.setText(f"运行状态：{status}")
        self._pause_action.setText("恢复监控" if paused else "暂停监控")

    def show_recent(self, risk):
        # Display only. Never pass this information back into the input hooks.
        title = risk.title.replace("&", "&&") or "未识别"
        keyword = risk.matched_rule.replace("&", "&&") or "—"
        self._title_action.setText(f"最近会话：{title}")
        result = "需二次确认" if risk.matched_rule else "直接发送"
        self._protection.setText(f"最近会话规则：{result}")
        self._match.setText(f"命中关键词：{keyword}")

    def notify(self, title: str, message: str, duration_ms: int = 3000) -> None:
        self._tray.showMessage(title, message, QSystemTrayIcon.MessageIcon.Information, duration_ms)

    def hide(self) -> None:
        self._tray.hide()
