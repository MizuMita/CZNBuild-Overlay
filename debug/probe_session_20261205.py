"""Probe session 2026-12-05 : cartes a supprimer, OCR saute quand l'ecran est immobile.

Chaine complete testee sans lancer le jeu : la capture d'echantillon est injectee
comme fausse « fenetre du jeu », puis scan 1 (OCR) / scan 2 (cache) / rescan force.
"""

import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cv2  # noqa: E402

from czn_overlay.app import OverlayApp  # noqa: E402
from czn_overlay.config import load_config  # noqa: E402


class FakeGrabber:
    """Fausse capture : renvoie toujours la meme image du banc d'essai."""

    def __init__(self, frame) -> None:
        self.frame = frame

    def grab(self, _arg, *_rest):
        return self.frame

    def release(self) -> None:
        pass


cfg = load_config(None)
app = OverlayApp(cfg, cfg.resolve(cfg.get("build_file", "builds/current.json")))
frame = cv2.imread(str(ROOT / "samples" / "capture_20261012_213349.png"), cv2.IMREAD_COLOR)
assert frame is not None, "sample screenshot not present"
height, width = frame.shape[:2]
app.window_grabber = FakeGrabber(frame)
app.grabber = FakeGrabber(frame)
app.last_hwnd = 1234  # pretend la fenetre du jeu est trouvee

t0 = time.time()
out1 = app.scan((0, 0), width, height)
t1 = time.time()
out2 = app.scan((0, 0), width, height)
t2 = time.time()
print(f"scan 1 (full OCR)      : {t1 - t0:.2f} s")
print(f"scan 2 (identical image) : {t2 - t1:.3f} s  <- OCR skipped")

frame_, blocks, hits, slots, kind, offers, remove_screen = out1
print(f"scan 1: {len(blocks)} blocks | {len(hits)} build card(s) | {len(offers)} to remove | "
      f"screen {kind}{' (remove card)' if remove_screen else ''}")
assert out2[5] == offers, "the cache did not return the same cards to remove"
assert out2[6] == remove_screen, "the cache forgot the screen type"
print(f"scan 2: {len(out2[2])} build card(s) | {len(out2[5])} to remove | screen {out2[4]} (identity checked)")

app._rescan_once = True
t3 = time.time()
out3 = app.scan((0, 0), width, height)
print(f"forced rescan (F9)   : {time.time() - t3:.2f} s  <- OCR redone")

items = app.off_build_items(offers, width, height)
for item in items:
    print(f"drawn item: label={item.label!r} state={item.state!r} color={item.color} zone={item.region}")
print("OK")
