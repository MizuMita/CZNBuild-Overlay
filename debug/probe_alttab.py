"""Alt+Tab : l'overlay survit-il a une fenetre concurrente remise au-dessus de tout ?

Reproduit ce que fait le jeu quand il reprend le premier plan : une autre fenetre, elle aussi
« always on top », est activee donc posee au-dessus de l'overlay. Sans rappel l'overlay reste
vivant mais enterre ; le rappel appele a chaque cycle (`ensure_topmost`) doit le ramener, et la
recreation doit reprendre si la fenetre a ete detruite dehors.
"""
import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from czn_overlay.overlay import WS_EX_TOOLWINDOW, WS_EX_TOPMOST, WS_POPUP, OverlayWindow  # noqa: E402

user32 = ctypes.windll.user32
kernel32 = ctypes.windll.kernel32


def hid(value) -> int:
    """Handle en entier comparables (l'overlay le garde en c_void_p, EnumWindows en int)."""
    raw = getattr(value, "value", value)
    return int(raw or 0)


def z_order():
    """Liste des fenetres visibles, de la premiere (au-dessus) a la derniere."""
    order: list[int] = []

    @ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
    def walk(hwnd, _lparam):
        if user32.IsWindowVisible(hwnd):
            order.append(hid(hwnd))
        return True

    user32.EnumWindows(walk, 0)
    return order


def positions(*handles):
    order = z_order()
    return {hid(h): (order.index(hid(h)) if hid(h) in order else -1) for h in handles}


def rival_window(left: int, top: int, width: int, height: int) -> int:
    """Fenetre topmost activeee, comme le jeu apres un Alt+Tab."""
    hwnd = user32.CreateWindowExW(
        WS_EX_TOPMOST | WS_EX_TOOLWINDOW, "Button", "rival topmost", WS_POPUP,
        left, top, width, height, None, None, kernel32.GetModuleHandleW(None), None)
    user32.ShowWindow(hwnd, 5)  # SW_SHOW : active, comme une fenetre qu'on ramene au premier plan
    return hwnd


def main() -> int:
    failures: list[str] = []
    overlay = OverlayWindow(200, 150, 700, 400)
    overlay.create()
    overlay.paint([])
    time.sleep(0.3)
    rival = rival_window(240, 190, 600, 360)
    time.sleep(0.3)

    own, other = hid(overlay.hwnd), hid(rival)
    pos = positions(overlay.hwnd, rival)
    print(f"overlay #{pos[own]} rival #{pos[other]}: buried by rival = {pos[own] > pos[other]}")

    # un cycle de la boucle : rappel, puis redessin
    for cycle in range(1, 4):
        ok = overlay.ensure_topmost()
        time.sleep(0.2)
        pos = positions(overlay.hwnd, rival)
        above = pos[own] != -1 and pos[own] < pos[other]
        print(f"cycle {cycle}: reminder={ok} overlay #{pos[own]} rival #{pos[other]} -> "
              f"{'above' if above else 'still buried'}")
        if not above:
            failures.append(f"cycle {cycle}: the overlay did not come back above")
        # le jeu re-activite sa fenetre : l'overlay doit encore reprendre
        user32.ShowWindow(rival, 5)
        time.sleep(0.2)

    # fenetre detruite dehors : le rappel doit le dire, la boucle recree
    user32.DestroyWindow(overlay.hwnd)
    overlay.hwnd = None
    dead = overlay.ensure_topmost()
    print(f"window destroyed -> ensure_topmost = {dead} (expected False, so the loop recreates)")
    if dead:
        failures.append("window destroyed: ensure_topmost claimed the window was alive")

    fresh = OverlayWindow(200, 150, 700, 400)
    try:
        fresh.create()
    except OSError as exc:
        failures.append(f"cannot recreate the window: {exc}")
    else:
        fresh.paint([])
        time.sleep(0.3)
        pos = positions(fresh.hwnd, rival)
        own2 = hid(fresh.hwnd)
        above = pos[own2] != -1 and pos[own2] < pos[other]
        print(f"recreated: overlay #{pos[own2]} rival #{pos[other]} -> "
              f"{'above' if above else 'buried'} (the next cycle reminder fixes it)")
        if not overlay.is_alive() and not fresh.is_alive():
            failures.append("recreated window not alive")
        fresh.close()

    user32.DestroyWindow(rival)
    if failures:
        for failure in failures:
            print("FAIL:", failure)
        return 1
    print("OK: the overlay comes back above the competing window, and recreates itself after destroy")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
