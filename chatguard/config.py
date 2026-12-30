from __future__ import annotations

import copy
import json
import tempfile
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

DEFAULT_CONFIG: dict[str, Any] = {
    "target_process": "WXWork.exe",
    "send_key": "enter",
    "send_region": None,
    "group_send_region": None,
    "high_risk_names": [],
    "title_calibrated": False,
    "poll_interval_ms": 250,
    "title_region": {
        "x_offset": 340,
        "y_offset": 16,
        "width": 520,
        "height": 42,
    },
    "banner": {"opacity": 0.92},
    "ocr": {
        "min_confidence": 0.50,
        "upscale_factor": 1.5,
    },
    "log_level": "INFO",
}


def _deep_merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    result = copy.deepcopy(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(result.get(k), dict):
            result[k] = _deep_merge(result[k], v)
        else:
            result[k] = v
    return result


class ConfigManager:
    def __init__(self, config_path: Path):
        self.config_path = config_path
        self.data: dict[str, Any] = copy.deepcopy(DEFAULT_CONFIG)

    def signature(self):
        try:
            stat = self.config_path.stat()
            return stat.st_mtime_ns, stat.st_size, stat.st_ino
        except OSError:
            return None

    def load(self, *, initial=False) -> dict[str, Any]:
        if initial and not self.config_path.exists():
            self.save()
        raw = json.loads(self.config_path.read_text(encoding="utf-8-sig"))
        if not isinstance(raw, dict) or not isinstance(raw.get("high_risk_names"), list):
            raise ValueError("high_risk_names 须为列表，清空名单请填写 []")
        if not all(isinstance(n, str) for n in raw["high_risk_names"]):
            raise ValueError("名单内只能填写文字")
        data = _deep_merge(DEFAULT_CONFIG, raw)
        if not isinstance(data["target_process"], str) or data["send_key"] not in ("enter", "ctrl+enter"):
            raise ValueError("请检查进程名和发送键")
        if not 100 <= int(data["poll_interval_ms"]) <= 2147483647:
            raise ValueError("轮询间隔无效")
        for field in ("send_region", "group_send_region", "title_region"):
            region = data[field]
            if region is None and field != "title_region":
                continue
            axes = ("x_offset", "y_offset") if field == "title_region" else ("right", "bottom")
            if not isinstance(region, dict) or any(
                not isinstance(region.get(k), int) or region[k] < 0 for k in (*axes, "width", "height")
            ):
                raise ValueError("区域坐标无效")
            if field == "title_region":
                region.setdefault("dpi", 96)
            if not isinstance(region.get("dpi"), int) or min(region["dpi"], region["width"], region["height"]) <= 0:
                raise ValueError("区域尺寸无效")
        if not 0 <= float(data["banner"]["opacity"]) <= 1:
            raise ValueError("透明度无效")
        if not (0 <= float(data["ocr"]["min_confidence"]) <= 1
                and 0 < float(data["ocr"]["upscale_factor"]) <= 10):
            raise ValueError("识别设置无效")
        self.data = data
        logger.info("已加载配置: %s", self.config_path)
        return data

    def save_names(self, names: list[str]):
        updated = {**self.data, "high_risk_names": list(names)}
        self._write(updated)
        self.data = updated

    def save(self) -> None:
        self._write(self.data)

    def _write(self, data):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", dir=self.config_path.parent,
            prefix=self.config_path.name + ".", delete=False,
        ) as handle:
            tmp = Path(handle.name)
            try:
                json.dump(data, handle, ensure_ascii=False, indent=2)
                handle.write("\n")
                handle.close()
                tmp.replace(self.config_path)
            finally:
                handle.close()
                tmp.unlink(missing_ok=True)
