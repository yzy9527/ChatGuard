from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import re
from typing import Any


class RiskLevel(str, Enum):
    SAFE = "safe"
    CRITICAL = "critical"


@dataclass(frozen=True)
class RiskResult:
    level: RiskLevel
    title: str
    reason: str = ""
    matched_rule: str = ""


class RiskEngine:
    """Require confirmation when the title contains any manually configured keyword."""

    def __init__(self, config: dict[str, Any]):
        self.update_config(config)

    def update_config(self, config: dict[str, Any]) -> None:
        names = config.get("high_risk_names", [])
        self._keywords = tuple(
            "".join(name.split()) for name in names
            if isinstance(name, str) and name.strip()
        ) if isinstance(names, list) else ()

    def evaluate(self, title: str) -> RiskResult:
        title = (title or "").strip()
        compact = "".join(title.split())
        without_count = re.sub(r"[(（]\d+[)）]$", "", compact)
        for keyword in self._keywords:
            if keyword in without_count or keyword == compact:
                return RiskResult(RiskLevel.CRITICAL, title, "手动关键词", keyword)
        return RiskResult(RiskLevel.SAFE, title)
