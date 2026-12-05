"""Quelle sequence de SetWindowPos ramene vraiment l'overlay au-dessus d'une fenetre topmost.

Cas reel : le jeu est lui-meme « always on top ». Apres un Alt+Tab il est active, donc place
au-dessus de l'overlay dans la meme bande. HWND_TOPMOST seul ne suffit pas (Windows ignore le
rappel sur une fenetre deja topmost) : ce test compare les strategies.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from czn_overlay.overlay import (HWND_NOTOPMOST, HWND_TOP, HWND_TOPMOST, SWP_NOACTIVATE,
                                 SWP_NOMOVE, SWP_NOSIZE, WS_EX_TOOLWINDOW, WS_EX_TOPMOST,
                                 WS_POPUP, OverlayWindow)

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


def hid(value) -> int:
    raw = getattr(value, "value", value)
    return int(raw or 0)


def z_positions(*handles):
    wanted = {hid(h) for h in handles}
    order: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def walk(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            order.append(hid(hwnd))
        return True

    user32.EnumWindows(walk, 0)
    return {handle: (order.index(handle) if handle in order else -1) for handle in wanted}


def rival_window(left, top, width, height):
    hwnd = user32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "Button", "rival topmost", WS_POPUP,
        left, top, width, height, None, None, kernel32.GetModuleHandleW(None), None)
    user32.ShowWindow(hwnd, 5)  # SW_SHOW : active, comme un Alt+Tab vers le jeu
    return hwnd


STRATEGIES = {
    "HWND_TOPMOST only": lambda hwnd: user32.SetWindowPos(
        hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE),
    "HWND_TOP only": lambda hwnd: user32.SetWindowPos(
        hwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE),
    "NOTOPMOST then TOPMOST": lambda hwnd: (
        user32.SetWindowPos(hwnd, HWND_NOTOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE),
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)),
    "TOP then TOPMOST": lambda hwnd: (
        user32.SetWindowPos(hwnd, HWND_TOP, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE),
        user32.SetWindowPos(hwnd, HWND_TOPMOST, 0, 0, 0, 0, SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE)),
}


def main() -> int:
    results: dict[str, bool] = {}
    for name, apply in STRATEGIES.items():
        overlay = OverlayWindow(200, 150, 700, 400)
        overlay.create()
        overlay.paint([])
        time.sleep(0.3)
        rival = rival_window(240, 190, 600, 360)
        time.sleep(0.3)
        before = z_positions(overlay.hwnd, rival)
        apply(overlay.hwnd)
        time.sleep(0.3)
        after = z_positions(overlay.hwnd, rival)
        own, other = hid(overlay.hwnd), hid(rival)
        won = after[own] != -1 and after[own] < after[other]
        results[name] = won
        print(f"{name:24} before: overlay #{before[own]} rival #{before[other]} -> "
              f"after: overlay #{after[own]} rival #{after[other]} -> {'OK' if won else 'no effect'}")
        overlay.close()
        user32.DestroyWindow(rival)
        time.sleep(0.2)

    good = [name for name, won in results.items() if won]
    print("strategies that bring the overlay back above:", ", ".join(good) or "none")
    return 0 if good else 1


if __name__ == "__main__":
    raise SystemExit(main())
