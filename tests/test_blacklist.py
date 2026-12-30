import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PyQt6.QtCore import Qt
from PyQt6.QtTest import QTest
from PyQt6.QtWidgets import QApplication, QPushButton

from chatguard.blacklist_dialog import BlacklistDialog
from chatguard.config import ConfigManager
from chatguard.rules import RiskEngine, RiskLevel


class BlacklistTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        folder = self.enterContext(TemporaryDirectory())
        self.path = Path(folder) / "config.json"
        self.manager = ConfigManager(self.path)
        config = self.manager.load(initial=True)
        self.assertEqual(config["high_risk_names"], [])
        self.assertFalse(RiskEngine(config).evaluate("Blue Finch").matched_rule)
        self.dialog = BlacklistDialog(self.save)
        self.addCleanup(self.dialog.close)
        self.dialog.update_names([])
        self.dialog.show()

    def save(self, names):
        self.manager.save_names(names)
        return True

    def add(self, name):
        self.dialog.entry.setText(name)
        QTest.keyClick(self.dialog.entry, Qt.Key.Key_Return)

    def test_enter_duplicates_filter_and_delete(self):
        for name in ("   ", " Finch ", "Fi nch", "Stone"):
            self.add(name)
        self.assertEqual(self.manager.load()["high_risk_names"], ["Finch", "Stone"])
        self.dialog.search.setText("inc")
        self.assertEqual(self.dialog.items.count(), 1)
        item = self.dialog.items.item(0)
        self.dialog.items.itemWidget(item).findChild(QPushButton).click()
        self.assertEqual(self.manager.load()["high_risk_names"], ["Stone"])
        self.dialog.search.clear()
        self.assertEqual(self.dialog.items.count(), 1)
        self.assertEqual(RiskEngine(self.manager.data).evaluate("Blue Finch").level, RiskLevel.SAFE)

    def test_reopen_and_preserve_other_preferences(self):
        self.manager.data["send_key"] = "ctrl+enter"
        self.add("Stone")
        cfg = ConfigManager(self.path).load()
        self.assertEqual(cfg["send_key"], "ctrl+enter")
        self.assertEqual(RiskEngine(cfg).evaluate("Stone Road").matched_rule, "Stone")

    def test_failed_write_preserves_disk_and_memory(self):
        self.add("Finch")
        with patch.object(Path, "replace", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                self.manager.save_names([])
        self.assertEqual(self.manager.data["high_risk_names"], ["Finch"])
        self.assertEqual(json.loads(self.path.read_text("utf-8"))["high_risk_names"], ["Finch"])
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_external_edit_does_not_commit_stale_values(self):
        self.dialog._save = lambda names: False
        self.add("Stone")
        self.assertEqual(self.dialog.items.count(), 0)
        self.assertEqual(self.dialog.entry.text(), "Stone")

