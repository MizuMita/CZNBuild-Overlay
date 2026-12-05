"""Verifie le rendu de l'overlay sans toucher a l'ecran.

Reconstruit exactement l'image que l'overlay afficherait (cadres + noms),
la enregistre en PNG transparent, puis la compose sur la capture du jeu
pour kontroler visuellement placement et couleurs.
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cv2  # noqa: E402
import numpy as np  # noqa: E402

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import Matcher  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.overlay import DrawItem, OverlayWindow  # noqa: E402
from czn_overlay.regions import profile_slots  # noqa: E402
from czn_overlay.schema import load_deck  # noqa: E402

cfg = load_config(None)
source = sys.argv[1] if len(sys.argv) > 1 else str(ROOT / "samples" / "capture_20261012_222616.png")
build = sys.argv[2] if len(sys.argv) > 2 else cfg.resolve(cfg.get("build_file", "builds/current.json"))
profile = sys.argv[3] if len(sys.argv) > 3 else None

deck = load_deck(build)
image = cv2.imread(source)
if image is None:
    raise SystemExit(f"image not found: {source}")
height, width = image.shape[:2]

engine = create_engine(cfg)
blocks = engine.read(image, min_score=float(cfg.get("detect.min_confidence", 0.55)))
slots = profile_slots(cfg, profile, width, height)
expand = cfg.get("overlay.expand", {}) or {}
matcher = Matcher(deck, float(cfg.get("detect.match_threshold", 78)),
                  expand=(expand.get("left", 14), expand.get("top", 120),
                          expand.get("right", 14), expand.get("bottom", 20)))
hits = matcher.find(blocks, width, slots, height)

items = []
for hit in hits:
    color = tuple(int(c) for c in deck.color_for(hit.entry, [c.slot for c in deck.characters]))
    items.append(DrawItem(region=hit.region, color=color, label=hit.label(),
                          outline_width=int(cfg.get("overlay.outline_width", 5)),
                          label_height=int(cfg.get("overlay.label_height", 30)),
                          kind=getattr(hit.entry, "type", "carte"),
                          state=getattr(hit, "epiphany_state", ""),
                          badge=getattr(hit, "badge", "")))
    print(f"  {hit.entry.name:<28} {hit.entry.character:<12} #{''.join(f'{c:02X}' for c in color)} "
          f"zone=({hit.region.x},{hit.region.y},{hit.region.w},{hit.region.h}) via={hit.via} "
          f"snapped={hit.snapped} badge={getattr(hit, 'badge', '')} epiphany={getattr(hit, 'epiphany_state', '') or '-'}")

window = OverlayWindow(0, 0, width, height)
overlay = window.build_image(items)
stem = source.replace("\\", "/").rsplit("/", 1)[-1].rsplit(".", 1)[0]
out_dir = cfg.resolve(cfg.get("debug_dir", "debug"))
out_dir.mkdir(parents=True, exist_ok=True)
overlay.save(str(out_dir / f"overlay_draw_{stem}.png"))

base = cv2.cvtColor(image, cv2.COLOR_BGR2RGB)
rgba = np.asarray(overlay.convert("RGB"), dtype=np.uint8)
key = (rgba[:, :, 0] == 255) & (rgba[:, :, 1] == 0) & (rgba[:, :, 2] == 255)  # couleur cle = transparent
blended = np.where(key[:, :, None], base, rgba).astype(np.uint8)
cv2.imwrite(str(out_dir / f"overlay_composite_{stem}.png"), cv2.cvtColor(blended, cv2.COLOR_RGB2BGR))

print(f"{len(hits)} build card(s) drawn")
print(f"{out_dir / f'overlay_draw_{stem}.png'}      (overlay image, transparent background)")
print(f"{out_dir / f'overlay_composite_{stem}.png'} (overlay composited on the game screenshot)")
