"""Preuve de la cause du « ecran noir + Python ne repond pas ».

Windows remplace une fenetre par un fantome opaque quand son fil ne lit plus ses messages
pendant 5 s (IsHungAppWindow vrai). On bloque le fil de la boucle 7 s, comme un OCR long :
- ancien modele (OverlayWindow possedee par le fil bloque)  -> attendu : GELEE
- nouveau modele (OverlayHost, fil de fenetre dedie)        -> attendu : vivante
Usage : python debug\\probe_hung_window.py
"""

from __future__ import annotations

import ctypes
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from czn_overlay.overlay import DrawItem, OverlayHost, OverlayWindow  # noqa: E402
from czn_overlay.regions import Region  # noqa: E402

user32 = ctypes.windll.user32
BLOCK = 7.0
ITEMS = [DrawItem(Region(40, 40, 200, 300), (255, 210, 74), "probe", outline_width=5)]


def hung(hwnd) -> bool:
    return bool(user32.IsHungAppWindow(hwnd))


def old_model() -> bool:
    window = OverlayWindow(100, 100, 400, 420, title="CZN Overlay probe")
    window.create()
    window.paint(ITEMS)
    window.pump()
    time.sleep(BLOCK)          # le fil proprietaire « fait son OCR » : aucun message lu
    result = hung(window.hwnd)
    window.pump()
    window.close()
    return result


def new_model() -> bool:
    host = OverlayHost(100, 100, 400, 420, title="CZN Overlay probe")
    host.create()
    host.paint(ITEMS)
    time.sleep(BLOCK)          # meme blocage du fil de la boucle
    result = hung(host.hwnd)
    host.paint(ITEMS[:0])      # la fenetre repond toujours aux ordres
    host.close()
    return result


if __name__ == "__main__":
    # le fantome est coupe par overlay.py ; IsHungAppWindow mesure quand meme le gel
    before = old_model()
    after = new_model()
    print(f"ancien modele, fil bloque {BLOCK:.0f} s : {'GELEE (fantome noir)' if before else 'vivante'}")
    print(f"OverlayHost,   fil bloque {BLOCK:.0f} s : {'GELEE (fantome noir)' if after else 'vivante'}")
    sys.exit(0 if (not after) else 1)
