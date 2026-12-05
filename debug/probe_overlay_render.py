"""Verifie le rendu reel de l'overlay (mode couleur cle) sur le bureau.

Peint un cadre + une etiquette, capture la zone avant/apres et compare :
le fond doit rester le bureau, seuls les traits et l'etiquette changent.
"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import numpy as np  # noqa: E402

from czn_overlay.capture import ScreenGrabber  # noqa: E402
from czn_overlay.overlay import DrawItem, OverlayWindow, Panel  # noqa: E402
from czn_overlay.regions import Region  # noqa: E402

LEFT, TOP, W, H = 200, 200, 700, 460
CARD = Region(60, 60, 300, 340)


def main() -> int:
    grabber = ScreenGrabber()
    region = (LEFT, TOP, W, H)
    before = grabber.grab(region)

    window = OverlayWindow(LEFT, TOP, W, H)
    window.create()
    items = [
        DrawItem(region=CARD, color=(255, 210, 74), label="Fierté du Nord", outline_width=5,
                 label_height=30, show_label=True),
        DrawItem(region=Region(420, 120, 200, 260), color=(74, 208, 255), label="Relic test",
                 outline_width=4, label_height=26, show_label=True),
        Panel(Region(10, 10, 120, 30), [("Build: Rossweisse", (255, 210, 74))], outline_width=2),
    ]
    window.paint(items)
    during = grabber.grab(region)
    window.clear()
    cleared = grabber.grab(region)
    window.close()
    grabber.close()

    changed = np.count_nonzero(np.any(during != before, axis=2))
    total = W * H
    band = (slice(410, 460), slice(0, 700))  # bande sans rien de dessine
    background = int(np.count_nonzero(np.all(during[band] == before[band], axis=2)))
    band_total = 50 * 700
    print(f"changed pixels: {changed} / {total}")
    print(f"control band stayed identical: {background} / {band_total}")
    print("background corner:", tuple(int(v) for v in before[5, 5]), "->", tuple(int(v) for v in during[5, 5]))
    print("frame interior:", tuple(int(v) for v in before[200, 200]), "->",
          tuple(int(v) for v in during[200, 200]))
    print("on the outline:", tuple(int(v) for v in during[62, 200]))
    print("after clear():", "identical to the desktop" if np.array_equal(cleared, before) else "background changed")
    interior_free = np.array_equal(during[150:350, 100:300], before[150:350, 100:300])
    ok = (changed < total * 0.15 and background > band_total * 0.99
          and interior_free and np.array_equal(cleared, before))
    print("frame interior not drawn:", "yes" if interior_free else "no")
    print("VERDICT:", "transparent overlay, only the outline strokes are painted" if ok else "rendering still suspicious")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
