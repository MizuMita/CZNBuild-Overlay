"""Chargement des reglages (config.json) avec valeurs par defaut tolerantes."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = ROOT / "config.json"

DEFAULTS: dict[str, Any] = {
    "game_window": {"title_match": "Chaos Zero Nightmare", "process_names": []},
    "characters": {
        "mode": "by_character",
        "colors": {"1": "#FFD24A", "2": "#4AD0FF", "3": "#FF6FA5"},
        "fallback_color": "#B9FF4A",
    },
    "detect": {
        "profiles": [],           # [{"name": "grille-6", "reference": {...}, "slots": [...]}]
        "active_profile": None,   # None = OCR seul, sans cadre de carte calibre
        "card_slots": [],         # ancien format, lu pour compatibilite
        "name_strip_ratio": 0.16,
        "min_confidence": 0.55,
        "match_threshold": 78,
        "ocr_upscale": 3,
        "scan_fps": 3.0,
        "skip_unchanged_frames": True,   # ecran immobile = pas d'OCR repeté
    },
    "overlay": {
        "outline_width": 5,
        "label_height": 30,
        "expand": {"left": 14, "top": 40, "right": 14, "bottom": 320},
        "show_names": True,
        "show_missing": False,
        "show_badges": True,         # ✓ / ✗ / étoile poses sur les cadres
        "mark_off_build": False,     # ailleurs : cadre « Hors build » sur les cartes hors build
        "remove_card_marks": True,   # menu « Remove card » : cadre rouge « À supprimer »
        "hide_in_combat": True,      # combat et discard force : l'overlay s'efface
        "hide_on_remove_card": True, # ne sert que si remove_card_marks est false
    },
    "ocr": {"engine": "auto", "tesseract_cmd": None},
    "hotkeys": {
        "toggle": "F8",
        "rescan": "F9",
        "cycle_slot_order": "F7",
        "cycle_profile": "F10",
        "reload_build": "F11",
        "quit": "F12",
    },
    "build_file": "builds/current.json",
    "log_file": "logs/run.log",
    "debug_dir": "debug",
}


def _deep_merge(base: dict[str, Any], extra: dict[str, Any]) -> dict[str, Any]:
    out = dict(base)
    for key, value in extra.items():
        if isinstance(value, dict) and isinstance(out.get(key), dict):
            out[key] = _deep_merge(out[key], value)
        else:
            out[key] = value
    return out


@dataclass
class Config:
    data: dict[str, Any] = field(default_factory=lambda: dict(DEFAULTS))
    path: Path | None = None

    def get(self, dotted: str, default: Any = None) -> Any:
        node: Any = self.data
        for part in dotted.split("."):
            if not isinstance(node, dict) or part not in node:
                return default
            node = node[part]
        return node

    def set(self, dotted: str, value: Any) -> None:
        parts = dotted.split(".")
        node = self.data
        for part in parts[:-1]:
            node = node.setdefault(part, {})
        node[parts[-1]] = value

    def save(self, path: Path | None = None) -> Path:
        path = Path(path or self.path or CONFIG_PATH)
        path.write_text(json.dumps(self.data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return path

    def resolve(self, relative: str | Path) -> Path:
        path = Path(relative)
        return path if path.is_absolute() else ROOT / path


def load_config(path: str | Path | None = None) -> Config:
    cfg_path = Path(path) if path else CONFIG_PATH
    if cfg_path.exists():
        merged = _deep_merge(DEFAULTS, json.loads(cfg_path.read_text(encoding="utf-8")))
        return Config(merged, cfg_path)
    return Config(dict(DEFAULTS), cfg_path if cfg_path.exists() else None)
