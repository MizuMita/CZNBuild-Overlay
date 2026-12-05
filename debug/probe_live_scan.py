"""Probe en direct : balayage reel de la fenetre du jeu, sans rien dessiner a l'ecran.

Simule des cycles successifs (les etiquettes calculees au cycle N servent de
« deja peint » au cycle N+1) pour verifier que l'overlay ne s'auto-alimente plus.
Aucune fenetre d'overlay n'est creee : rien ne s'affiche pendant le test.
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
from czn_overlay.match import Matcher  # noqa: E402
from czn_overlay.overlay import DrawItem, OverlayWindow  # noqa: E402

cfg = load_config(None)
deck_path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
if not deck_path.exists():
    print(f"no deck at {deck_path}: this probe needs an imported deck (builds/ is not in the repo)")
    raise SystemExit(0)
app = OverlayApp(cfg)
print("build:", app.build_path, "| entries:", len(app.deck.entries), "| capture mode:", app.capture_mode)

bounds = app.bounds()
if bounds is None:
    print("GAME WINDOW NOT FOUND: the game must be running in windowed mode.")
    sys.exit(0)
left, top, width, height, title = bounds
print(f"window chosen: {title} {width}x{height} @ ({left},{top}) | hwnd={app.last_hwnd}")

fake = OverlayWindow(0, 0, width, height)   # sert only a memoriser les etiquettes, jamais affichee
app.overlay = fake

for cycle in range(1, 5):
    started = time.time()
    frame, blocks, hits, slots = app.scan((left, top), width, height)
    items = [
        DrawItem(region=hit.region, color=tuple(int(c) for c in hit.color), label=hit.entry.name,
                 outline_width=int(cfg.get("overlay.outline_width", 5)),
                 label_height=int(cfg.get("overlay.label_height", 30)), show_label=True)
        for hit in hits
    ]
    fake.build_image(items)              # memorise fake.last_labels comme le ferait l'overlay
    print(f"\ncycle {cycle}: {len(blocks)} OCR blocks -> {len(hits)} build card(s) "
          f"| labels painted {len(fake.last_labels)} | {time.time() - started:.2f}s "
          f"| note: {app.capture_note or 'window capture OK'}")
    for hit in hits:
        r = hit.region
        print(f"  {hit.entry.name:<26} zone=({r.x},{r.y},{r.w},{r.h}) score={hit.score:.1f} via={hit.via}")
    if cycle == 1:
        out = cfg.resolve("debug/live_scan.png")
        out.parent.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out), frame)
        print(f"  saved capture: {out}")
    time.sleep(1.0)

app.window_grabber.release()

print("\n--- OCR blocks from the static game screenshot (offered card) ---")
from czn_overlay.ocr import create_engine  # noqa: E402

image = cv2.imread(str(ROOT / "samples" / "report_epiphany.png"))
if image is None:
    print("\n--- static test screenshot not present (samples/ is not in the repo) ---")
    raise SystemExit(0)
for block in sorted(create_engine(cfg).read(image, min_score=0.55), key=lambda b: (b.y, b.x)):
    print(f"  ({block.x},{block.y},{block.w},{block.h})  {block.text[:70]}")
