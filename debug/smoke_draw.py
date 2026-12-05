"""Test sans fenetre : dessin des cadres (cartes + reliques) a partir d'une capture connue."""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from czn_overlay.app import OverlayApp  # noqa: E402
from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.overlay import DrawItem, OverlayWindow  # noqa: E402
from czn_overlay.regions import profile_slots  # noqa: E402

cfg = load_config(None)
sample = ROOT / "samples" / "report_epiphany.png"
deck_path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
if not sample.exists() or not deck_path.exists():
    print(f"probe unusable without your local files: {sample} and {deck_path} "
          "(samples/ and builds/ are not in the repo)")
    raise SystemExit(0)
app = OverlayApp(cfg)
image = cv2.imread(str(sample))
height, width = image.shape[:2]
blocks = create_engine(cfg).read(image, min_score=float(cfg.get("detect.min_confidence", 0.55)))
slots = profile_slots(cfg, app.profile, width, height)
hits = app.matcher().find(blocks, width, slots, height)
items = app.draw_items(hits, width, height)
print(f"{len(hits)} hits | {len(items)} objects to draw")
print("relics:", sum(1 for item in items if item.kind == "relic"))

window = OverlayWindow(0, 0, width, height)
relic_item = next((item for item in items if item.kind == "relic"), None)
if relic_item is None and items:
    # On force un cadre de relique pour verifier ce dessin aussi (entete de la capture).
    from czn_overlay.regions import Region
    relic_item = DrawItem(region=Region(40, 40, 300, 260), color=(255, 111, 165),
                          label="Sneering Dagger", outline_width=5, label_height=30, kind="relic")
    items = items + [relic_item]
    print("relic frame added for the test")

frame = window.build_image(items)
print(f"overlay image: {frame.size} | labels: {len(window.last_labels)}")
out = cfg.resolve("debug/smoke_draw.png")
out.parent.mkdir(parents=True, exist_ok=True)
cv2.imwrite(str(out), cv2.cvtColor(np.asarray(frame), cv2.COLOR_RGB2BGR))
print("ok:", out)
