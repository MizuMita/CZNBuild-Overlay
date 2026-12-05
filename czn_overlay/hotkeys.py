"""Raccourcis clavier globaux (GetAsyncKeyState) : aucune capture de clavier, aucun hook.

Le programme demande seulement "cette touche est-elle enfoncee en ce moment", comme
n'importe quelle application au premier plan. Les touches sont dans config.json (hotkeys).
"""

from __future__ import annotations

import ctypes

user32 = ctypes.windll.user32

VK = {
    "F1": 0x70, "F2": 0x71, "F3": 0x72, "F4": 0x73, "F5": 0x74, "F6": 0x75,
    "F7": 0x76, "F8": 0x77, "F9": 0x78, "F10": 0x79, "F11": 0x7A, "F12": 0x7B,
    "HOME": 0x24, "END": 0x23, "INSERT": 0x2D, "DELETE": 0x2E,
    "PAUSE": 0x13, "ESCAPE": 0x1B, "PRINTSCREEN": 0x2C,
    "0": 0x30, "1": 0x31, "2": 0x32, "3": 0x33, "4": 0x34,
    "5": 0x35, "6": 0x36, "7": 0x37, "8": 0x38, "9": 0x39,
}


def key_code(name: str) -> int | None:
    if not name:
        return None
    return VK.get(str(name).strip().upper())


class KeyWatcher:
    """Detect les passages a l'etat enfonce (front montant), pas l'auto-repetition."""

    def __init__(self, bindings: dict[str, str]) -> None:
        self.bindings: dict[int, str] = {}
        self.labels: dict[str, str] = {}
        self._down: set[int] = set()
        for action, name in (bindings or {}).items():
            code = key_code(name)
            if code:
                self.bindings[code] = action
                self.labels[action] = str(name).strip().upper()

    def poll(self) -> list[str]:
        """Retourne les actions declenchees depuis le dernier appel."""
        fired: list[str] = []
        for code, action in self.bindings.items():
            pressed = bool(user32.GetAsyncKeyState(code) & 0x8000)
            if pressed and code not in self._down:
                fired.append(action)
            if pressed:
                self._down.add(code)
            else:
                self._down.discard(code)
        return fired

    def describe(self) -> str:
        words = {"toggle": "show/hide", "rescan": "force rescan", "quit": "quit",
                 "reload_build": "reload deck", "cycle_slot_order": "cycle color order",
                 "cycle_profile": "cycle zone profile"}
        return ", ".join(f"{label} = {words.get(action, action)}"
                         for action, label in sorted(self.labels.items()))
