"""Configuration and shortcut persistence for TopDock."""

from __future__ import annotations

import json
import os
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import List, Optional


def get_app_dir() -> Path:
    """Return the directory where TopDock stores its config."""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent


CONFIG_PATH = get_app_dir() / "config.json"


@dataclass
class ShortcutItem:
    """Represents a single application shortcut on the dock."""

    name: str
    path: str
    args: str = ""
    working_dir: str = ""

    def to_dict(self) -> dict:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict) -> "ShortcutItem":
        return cls(
            name=str(data.get("name", "App")),
            path=str(data.get("path", "")),
            args=str(data.get("args", "")),
            working_dir=str(data.get("working_dir", "")),
        )


@dataclass
class DockConfig:
    """Persistent settings and shortcut list."""

    shortcuts: List[ShortcutItem] = field(default_factory=list)
    icon_size: int = 40
    pinned: bool = False
    hide_delay_ms: int = 350
    trigger_height_px: int = 4
    theme: str = "dark"

    @classmethod
    def default(cls) -> "DockConfig":
        """Create a default config with common Windows utilities."""
        win_dir = Path(os.environ.get("WINDIR", r"C:\Windows"))
        defaults = [
            ShortcutItem(name="文件资源管理器", path=str(win_dir / "explorer.exe")),
            ShortcutItem(name="记事本", path=str(win_dir / "System32" / "notepad.exe")),
            ShortcutItem(name="计算器", path=str(win_dir / "System32" / "calc.exe")),
        ]
        existing = [item for item in defaults if Path(item.path).exists()]
        return cls(shortcuts=existing)

    def save(self, path: Optional[Path] = None) -> None:
        target_path = path if path is not None else CONFIG_PATH
        payload = {
            "icon_size": self.icon_size,
            "pinned": self.pinned,
            "hide_delay_ms": self.hide_delay_ms,
            "trigger_height_px": self.trigger_height_px,
            "theme": self.theme,
            "shortcuts": [s.to_dict() for s in self.shortcuts],
        }
        target_path.parent.mkdir(parents=True, exist_ok=True)
        target_path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "DockConfig":
        target_path = path if path is not None else CONFIG_PATH
        if not target_path.exists():
            cfg = cls.default()
            cfg.save(target_path)
            return cfg
        try:
            raw = json.loads(target_path.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError):
            cfg = cls.default()
            return cfg
        shortcuts = [
            ShortcutItem.from_dict(item)
            for item in raw.get("shortcuts", [])
            if isinstance(item, dict) and item.get("path")
        ]
        return cls(
            shortcuts=shortcuts,
            icon_size=int(raw.get("icon_size", 40)),
            pinned=bool(raw.get("pinned", False)),
            hide_delay_ms=int(raw.get("hide_delay_ms", 350)),
            trigger_height_px=int(raw.get("trigger_height_px", 4)),
            theme=str(raw.get("theme", "dark")),
        )
