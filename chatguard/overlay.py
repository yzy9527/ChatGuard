from __future__ import annotations

import ctypes
from ctypes import wintypes
import logging
from typing import Any, Optional

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QPainterPath, QPixmap, QColor, QFont, QGuiApplication, QKeyEvent, QMouseEvent, QPainter, QPen, QScreen
from PyQt6.QtWidgets import QHBoxLayout, QLabel, QWidget

from .key_guard import dpi
from .win_monitor import WindowInfo

logger = logging.getLogger(__name__)

user32 = ctypes.windll.user32
GWL_EXSTYLE = -20
WS_EX_TRANSPARENT = 0x00000020
WS_EX_LAYERED = 0x00080000
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000
WDA_EXCLUDEFROMCAPTURE = 0x00000011

user32.GetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetWindowLongW.restype = wintypes.LONG
user32.SetWindowLongW.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.LONG]
user32.SetWindowLongW.restype = wintypes.LONG
user32.SetWindowDisplayAffinity.argtypes = [wintypes.HWND, wintypes.DWORD]
user32.SetWindowDisplayAffinity.restype = wintypes.BOOL


def find_screen_for_physical_point(px: int, py: int) -> Optional[QScreen]:
    """根据 Win32 物理像素坐标定位对应的 QScreen。"""
    screens = QGuiApplication.screens()
    if not screens:
        return None
    for s in screens:
        geo = s.geometry()
        dpr = s.devicePixelRatio()
        # Qt6 Windows 平台下 screen.geometry().topLeft() 为物理虚拟桌面起点，宽高为逻辑尺寸
        s_left = geo.x()
        s_top = geo.y()
        s_right = s_left + int(round(geo.width() * dpr))
        s_bottom = s_top + int(round(geo.height() * dpr))
        if s_left <= px < s_right and s_top <= py < s_bottom:
            return s
    return QGuiApplication.primaryScreen()


def physical_to_qt_rect(left: int, top: int, width: int, height: int) -> QRect:
    """将 Win32 物理像素矩形转换为 PyQt6 逻辑坐标矩形（支持多屏不同 DPI）。"""
    cx = left + width // 2
    cy = top + height // 2
    screen = find_screen_for_physical_point(cx, cy)
    if screen is None:
        return QRect(left, top, width, height)

    geo = screen.geometry()
    dpr = screen.devicePixelRatio()
    if dpr <= 0:
        dpr = 1.0

    qt_x = geo.x() + int(round((left - geo.x()) / dpr))
    qt_y = geo.y() + int(round((top - geo.y()) / dpr))
    qt_w = max(1, int(round(width / dpr)))
    qt_h = max(1, int(round(height / dpr)))
    return QRect(qt_x, qt_y, qt_w, qt_h)


class WarningBanner(QWidget):
    """无边框、置顶、鼠标穿透、不抢焦点、且对截屏隐身的防呆警告横幅。"""

    def __init__(self, config: dict[str, Any]):
        super().__init__(None)
        self._config = config
        self._win32_styled = False
        self._capture_excluded = True
        self._current_text: str = ""

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
            | Qt.WindowType.WindowTransparentForInput
            | Qt.WindowType.WindowDoesNotAcceptFocus
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._label = QLabel(self)
        self._label.setTextFormat(Qt.TextFormat.PlainText)
        self._label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self._label.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        layout.addWidget(self._label)

        self._icons = {state: self._icon(state) for state in ("safe", "protected", "busy", "error")}
        self.update_config(config)

    @staticmethod
    def _icon(state):
        icon = QPixmap(48, 48)
        icon.fill(Qt.GlobalColor.transparent)
        painter = QPainter(icon)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.scale(3, 3)
        gray = QColor(100, 100, 100)
        painter.setPen(QPen(gray, 1.2))
        if state == "busy":
            painter.setBrush(gray)
            for x in (3, 8, 13):
                painter.drawEllipse(x - 1, 7, 2, 2)
        else:
            path = QPainterPath()
            path.moveTo(8, 1.5)
            path.lineTo(13.5, 3.6)
            path.cubicTo(13.5, 9, 13, 12, 8, 14.5)
            path.cubicTo(3, 12, 2.5, 9, 2.5, 3.6)
            path.closeSubpath()
            if state == "protected":
                painter.setBrush(gray)
            painter.drawPath(path)
            if state == "error":
                painter.setPen(QPen(gray, 1.6, Qt.PenStyle.SolidLine, Qt.PenCapStyle.RoundCap))
                painter.drawLine(8, 5, 8, 8)
                painter.drawPoint(8, 11)
        painter.end()
        icon.setDevicePixelRatio(3)
        return icon

    def update_config(self, config: dict[str, Any]) -> None:
        self._config = config
        banner_cfg = config.get("banner", {})
        opacity = float(banner_cfg.get("opacity", 0.92))
        self.setWindowOpacity(max(0.2, min(1.0, opacity)))

    def _apply_win32_flags(self) -> None:
        hwnd = int(self.winId())
        if not hwnd:
            return
        try:
            ex_style = user32.GetWindowLongW(hwnd, GWL_EXSTYLE)
            new_style = (
                ex_style
                | WS_EX_LAYERED
                | WS_EX_TRANSPARENT
                | WS_EX_NOACTIVATE
                | WS_EX_TOOLWINDOW
            )
            user32.SetWindowLongW(hwnd, GWL_EXSTYLE, new_style)
            # 关键：使悬浮条对截屏 API 隐身，避免遮挡企微标题导致 OCR 误读横幅自身
            ok = user32.SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)
            self._capture_excluded = bool(ok)
            if not ok:
                logger.debug("SetWindowDisplayAffinity 未生效（可能系统版本低于 Win10 2004）")
            self._win32_styled = True
        except Exception as exc:
            logger.warning("应用 Win32 鼠标穿透样式失败: %s", exc)

    def showEvent(self, event) -> None:
        super().showEvent(event)
        if not self._win32_styled:
            self._apply_win32_flags()

    def show_shield(self, win, toolbar, state):
        scale = dpi(win.hwnd) / 96
        if not toolbar:
            # Unknown layout: avoid covering any editor controls.
            state = "error"
            toolbar = (win.right - round(32 * scale), win.bottom - round(76 * scale))
        if state != self._current_text:
            self._current_text = state
            self._label.setStyleSheet("background: transparent; padding: 0; border: none;")
            self._label.setPixmap(self._icons[state])
            self.layout().activate()
        radius = round(8 * scale)
        rect = physical_to_qt_rect(toolbar[0] - radius, toolbar[1] - radius,
                                   radius * 2, radius * 2)
        if self.geometry() != rect:
            self.setGeometry(rect)
        if not self.isVisible():
            self.show()

    def show_notice(self, win, toolbar, text):
        if self._current_text != text:
            self._current_text = text
            self._label.setStyleSheet("""
                QLabel {
                    color: #555; background: #F5F5F5;
                    border: 1px solid #DDD; border-radius: 8px;
                    font: 13px "Microsoft YaHei UI"; padding: 7px 13px;
                }
            """)
            self._label.setText(text)
            self.layout().activate()
        scale = dpi(win.hwnd) / 96
        center = toolbar[0] if toolbar else win.left + win.width // 2
        bottom = toolbar[1] - round(34 * scale) if toolbar else win.bottom - round(255 * scale)
        point = physical_to_qt_rect(center, max(win.top + 60, bottom), 1, 1)
        size = self._label.sizeHint()
        self.setGeometry(point.x() - size.width() // 2, point.y() - size.height(),
                         size.width(), size.height())
        if not self.isVisible():
            self.show()

    def hide_alert(self) -> None:
        self._current_text = ""
        if self.isVisible():
            self.hide()


class RegionCalibrator(QWidget):
    """交互式框选器：让用户在企业微信窗口上拖动框选「聊天标题」所在区域。"""

    # 发出相对企微主窗口的物理像素偏移: (x_offset, y_offset, width, height)
    region_selected = pyqtSignal(int, int, int, int)
    cancelled = pyqtSignal()

    def __init__(self, target_win: WindowInfo, button=False):
        self._button = button
        super().__init__(None)
        self._win = target_win
        self._screen = find_screen_for_physical_point(
            target_win.left + target_win.width // 2,
            target_win.top + target_win.height // 2,
        ) or QGuiApplication.primaryScreen()
        self._dpr = self._screen.devicePixelRatio() if self._screen else 1.0
        self._origin: Optional[QPoint] = None
        self._current: Optional[QPoint] = None

        self.setWindowFlags(
            Qt.WindowType.FramelessWindowHint
            | Qt.WindowType.WindowStaysOnTopHint
            | Qt.WindowType.Tool
        )
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(Qt.CursorShape.CrossCursor)

        if self._screen:
            self.setGeometry(self._screen.geometry())

    def paintEvent(self, _event) -> None:
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)

        # 半透明暗色遮罩
        painter.fillRect(self.rect(), QColor(0, 0, 0, 95))

        # 标出企微主窗口轮廓
        win_qt = physical_to_qt_rect(
            self._win.left, self._win.top, self._win.width, self._win.height
        )
        win_local = QRect(
            win_qt.x() - self.geometry().x(),
            win_qt.y() - self.geometry().y(),
            win_qt.width(),
            win_qt.height(),
        )
        painter.setPen(QPen(QColor(52, 211, 153, 220), 2, Qt.PenStyle.DashLine))
        painter.drawRect(win_local)

        # 顶部引导提示条
        tip_rect = QRect(0, 16, self.width(), 44)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(QColor(17, 24, 39, 220))
        painter.drawRoundedRect(
            QRect(self.width() // 2 - 280, 16, 560, 42), 8, 8
        )
        painter.setPen(QColor(255, 255, 255))
        painter.setFont(QFont("Microsoft YaHei UI", 11, QFont.Weight.Bold))
        painter.drawText(
            tip_rect,
            Qt.AlignmentFlag.AlignCenter,
            "框选右下角整个【发送】按钮，避开下拉箭头（Esc 取消）" if self._button
            else "只框选聊天区顶部一行标题，留出长标题宽度（Esc 取消）",
        )

        # 绘制用户拖拽选区
        if self._origin is not None and self._current is not None:
            sel = QRect(self._origin, self._current).normalized()
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_Clear)
            painter.fillRect(sel, Qt.GlobalColor.transparent)
            painter.setCompositionMode(QPainter.CompositionMode.CompositionMode_SourceOver)
            painter.setPen(QPen(QColor(239, 68, 68), 2))
            painter.drawRect(sel)

    def mousePressEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton:
            self._origin = event.position().toPoint()
            self._current = self._origin
            self.update()
        elif event.button() == Qt.MouseButton.RightButton:
            self.cancelled.emit()
            self.close()

    def mouseMoveEvent(self, event: QMouseEvent) -> None:
        if self._origin is not None:
            self._current = event.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, event: QMouseEvent) -> None:
        if event.button() == Qt.MouseButton.LeftButton and self._origin is not None and self._current is not None:
            sel = QRect(self._origin, self._current).normalized()
            if sel.width() >= 20 and sel.height() >= 12:
                # 局部 Qt 逻辑坐标 -> 全局 Win32 物理坐标 -> 相对企微窗口偏移
                screen_origin_x = self.geometry().x()
                screen_origin_y = self.geometry().y()
                phys_left = screen_origin_x + int(round(sel.x() * self._dpr))
                phys_top = screen_origin_y + int(round(sel.y() * self._dpr))
                phys_w = int(round(sel.width() * self._dpr))
                phys_h = int(round(sel.height() * self._dpr))

                rel_x = phys_left - self._win.left
                rel_y = phys_top - self._win.top
                self.region_selected.emit(rel_x, rel_y, phys_w, phys_h)
                self.close()
                return
            self._origin = None
            self._current = None
            self.update()

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Escape:
            self.cancelled.emit()
            self.close()
