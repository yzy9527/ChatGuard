import unittest
from unittest.mock import patch
from ctypes import wintypes

from chatguard import key_guard as kg
from chatguard.config import DEFAULT_CONFIG
from chatguard.rules import RiskEngine, RiskLevel


class GuardTests(unittest.TestCase):
    def setUp(self):
        self.win = kg.WindowInfo(123, 1, "WXWork.exe", "WeWorkWindow", 0, 0, 1920, 1032)
        self.api = self.enterContext(patch.object(kg, "user32"))
        self.api.GetForegroundWindow.return_value = self.win.hwnd
        self.api.GetAncestor.return_value = self.win.hwnd
        self.api.GetDpiForWindow.return_value = 96
        self.api.GetAsyncKeyState.return_value = 0
        for name, value in [("target_window_info", self.win),
                            ("get_foreground_target_window", self.win),
                            ("get_class_name", self.win.class_name)]:
            self.enterContext(patch.object(kg, name, return_value=value))
        config = dict(DEFAULT_CONFIG,
                      send_region=dict(right=15, bottom=15, width=65, height=38, dpi=96),
                      group_send_region=dict(right=215, bottom=15, width=65, height=38, dpi=96))
        self.guard = kg.SendKeyGuard(config, lambda w, digest: digest == "A", lambda: None)
        self.guard.set_session(kg.Session(self.win, "A", True))

    def key(self, vk=kg.VK_RETURN, msg=kg.WM_KEYDOWN):
        return self.guard._event(False, msg, kg.KBDLLHOOKSTRUCT(vkCode=vk))

    def press(self):
        blocked = self.key()
        self.assertEqual(self.key(msg=kg.WM_KEYUP), blocked)
        return blocked

    def click(self, x):
        pt = wintypes.POINT(x, 995)
        blocked = self.guard._event(True, kg.LEFT_DOWN, pt)
        self.assertEqual(self.guard._event(True, kg.LEFT_UP, pt), blocked)
        return blocked

    def test_repeat_and_release(self):
        self.assertTrue(self.key())
        self.assertTrue(self.key())
        self.assertTrue(self.key(msg=kg.WM_KEYUP))
        self.assertFalse(self.key())
        self.assertTrue(self.key())
        self.assertFalse(self.key(msg=kg.WM_KEYUP))
        self.assertTrue(self.press())

    def test_edit_and_escape(self):
        self.assertTrue(self.press())
        self.assertFalse(self.key(65))
        self.assertTrue(self.press())
        self.assertTrue(self.key(27))
        self.assertTrue(self.press())

    def test_same_method_required(self):
        self.assertTrue(self.press())
        self.assertTrue(self.click(1873))
        self.assertFalse(self.click(1873))
        self.assertTrue(self.click(1672))
        self.assertFalse(self.click(1672))
        self.assertFalse(self.click(800))

    def test_inactive_or_other_window(self):
        self.api.GetForegroundWindow.return_value = 456
        self.assertFalse(self.click(1873))
        self.assertFalse(self.click(1873))
        with patch.object(kg, "get_foreground_target_window", return_value=None):
            self.assertFalse(self.press())

    def test_changing_layout_cannot_confirm(self):
        self.assertTrue(self.click(1873))
        self.assertTrue(self.click(1672))
        self.assertFalse(self.click(1672))

    def test_timeout(self):
        self.assertTrue(self.guard.attempt(self.win, "key", 10))
        self.assertTrue(self.guard.attempt(self.win, "key", 12))
        self.assertFalse(self.guard.attempt(self.win, "key", 13))

    def test_change_and_stale_safe(self):
        self.assertTrue(self.press())
        self.guard.set_session(kg.Session(self.win, "A", True))
        self.assertTrue(self.press())
        self.guard.set_session(kg.Session(self.win, "B", True))
        self.assertFalse(self.press())
        self.guard.set_session(None)
        self.assertFalse(self.press())
        self.assertFalse(self.click(1873))
        self.guard.set_session(kg.Session(self.win, "A", False))
        self.assertFalse(self.press())
        self.assertFalse(self.click(1873))

    def test_pause_and_newline(self):
        self.api.GetAsyncKeyState.side_effect = lambda k: 0x8000 if k == kg.VK_SHIFT else 0
        self.assertFalse(self.press())
        self.api.GetAsyncKeyState.side_effect = None
        self.guard.enabled = False
        self.assertFalse(self.press())
        self.assertFalse(self.click(1672))

    def test_manual_keywords(self):
        engine = RiskEngine({"high_risk_names": [" ", "画室", "会", "星光", "提琴"]})
        for title in ("晨曦画室", "周末读书会(38)", "星 光剧场", "小提琴"):
            self.assertEqual(engine.evaluate(title).level, RiskLevel.CRITICAL)
        self.assertEqual(engine.evaluate("橡树").level, RiskLevel.SAFE)
        engine.update_config({"high_risk_names": []})
        self.assertEqual(engine.evaluate("画室会").level, RiskLevel.SAFE)

    def test_rules(self):
        engine = RiskEngine(dict(DEFAULT_CONFIG, high_risk_names=["张三", "项目会"]))
        for title in ("张 三", "张三丰", "项目会（38）"):
            self.assertEqual(engine.evaluate(title).level, RiskLevel.CRITICAL)
        for title in ("", "东 岸", "外部会", "琥珀", "普通会(5)", "@松林"):
            self.assertEqual(engine.evaluate(title).level, RiskLevel.SAFE)


class LayoutTests(unittest.TestCase):
    def test_divider_moves_and_missing(self):
        import numpy as np
        from chatguard.title_reader import find_divider
        for pos in (325, 495, 531):
            header = np.full((39, 1000), 247, dtype=np.uint8)
            header[:, 59] = 220
            header[:20, 190] = 0
            self.assertIsNone(find_divider(header, 1))
            header[:, pos] = 224
            self.assertEqual(find_divider(header, 1), pos)

    def test_toolbar_moves(self):
        import numpy as np
        from chatguard.title_reader import toolbar_anchor
        for y in (215, 700):
            channel = np.full((900, 510), 247, dtype=np.uint8)
            channel[y] = 229
            channel[y+1:] = 255
            self.assertIsNone(toolbar_anchor(channel, 1))
            for x in range(12, 364, 40):
                channel[y+14:y+30, x:x+16] = 80
            self.assertEqual(toolbar_anchor(channel, 1), (373, y+22))

    def test_ocr_disagreement_and_partial_name(self):
        from chatguard.title_reader import TitleReader
        reader = TitleReader(dict(DEFAULT_CONFIG, high_risk_names=["蓝色风筝"]))
        for a, b in [("色风筝", "蓝色风筝"), ("张三", "张四"), ("张…", "张…")]:
            self.assertEqual(reader.reconcile(a, b), "")
        self.assertEqual(reader.reconcile("+ 蓝色风筝", "色风筝"), "")
        self.assertEqual(reader.reconcile("李四", "李四"), "李四")

    def test_unknown_layout_invalidates_confirmation(self):
        import numpy as np
        from chatguard.title_reader import TitleReader
        reader = TitleReader(DEFAULT_CONFIG)
        win = kg.WindowInfo(0, 1, "WXWork.exe", "WeWorkWindow", 0, 0, 1920, 1032)
        pixels = np.full((48, 1400, 4), 247, dtype=np.uint8)
        with patch.object(reader, "_grab", return_value=pixels):
            self.assertEqual(reader.capture_if_changed(win), (True, None))
            previous = reader.digest
            pixels[18, 500] = 0
            self.assertFalse(reader.matches(win, previous))
