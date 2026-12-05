"""Regression : passe toutes les captures et signale les cadres anormaux.

Un cadre est « anormal » s'il chevauche fortement un autre cadre (carte encadree deux
fois) ou s'il depasse la hauteur reelle d'une carte. Sortie compacte, sans images.
"""

import glob
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cv2  # noqa: E402

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import Matcher, is_remove_card_screen  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.regions import profile_slots  # noqa: E402
from czn_overlay.schema import load_deck  # noqa: E402

cfg = load_config(None)
# les captures de test et les decks importes sont propres a chaque machine (ils ne sont
# pas dans le depot) : le banc s'arrete proprement s'ils ne sont pas la
samples_dir = ROOT / "samples"
build = sys.argv[1] if len(sys.argv) > 1 else None
deck_path = Path(build) if build else cfg.resolve(cfg.get("build_file", "builds/current.json"))
if not deck_path.exists():
    print(f"no deck at {deck_path}: this test bench needs an imported deck "
          "(python -m czn_overlay import <code>)")
    raise SystemExit(0)
deck = load_deck(deck_path)
engine = create_engine(cfg)
expand = cfg.get("overlay.expand", {}) or {}
matcher = Matcher(
    deck,
    float(cfg.get("detect.match_threshold", 78)),
    expand=(int(expand.get("left", 14)), int(expand.get("top", 120)),
            int(expand.get("right", 14)), int(expand.get("bottom", 20))),
    name_threshold=float(cfg.get("detect.name_threshold", 92)),
    epiphany_min_score=float(cfg.get("detect.epiphany_min_score", 60)),
    epiphany_lead=float(cfg.get("detect.epiphany_lead", 6)),
)

def overlap_ratio(a, b) -> float:
    width = min(a.right, b.right) - max(a.x, b.x)
    height = min(a.bottom, b.bottom) - max(a.y, b.y)
    if width <= 0 or height <= 0:
        return 0.0
    return width * height / min(a.w * a.h, b.w * b.h)

problems = 0
captures = sorted(glob.glob(str(samples_dir / "*.png")))
if not captures:
    print(f"no screenshot in {samples_dir}: this test bench needs your test screenshots, "
          "and the samples/ folder is not in the repo.")
    raise SystemExit(0)
for source in captures:
    image = cv2.imread(source, cv2.IMREAD_COLOR)
    height, width = image.shape[:2]
    blocks = engine.read(image, min_score=min(0.35, float(cfg.get("detect.min_confidence", 0.55))))
    slots = profile_slots(cfg, None, width, height)
    shop = is_remove_card_screen(blocks)
    hits = matcher.find(blocks, width, slots, height)
    print(f"{os.path.basename(source):<34} {width}x{height} blocks={len(blocks):3} "
          f"slots={len(slots)} hits={len(hits)}{' REMOVE-CARD' if shop else ''}")
    for hit in sorted(hits, key=lambda h: (h.region.y, h.region.x)):
        ratio = hit.region.h / height
        flags = []
        if ratio > 0.85:
            flags.append(f"height {ratio:.2f}")
        print(f"    {hit.entry.name:<24} zone=({hit.region.x:4},{hit.region.y:4},"
              f"{hit.region.w:4},{hit.region.h:4}) h={ratio:.2f} "
              f"snapped={'yes' if hit.snapped else 'no'} badge={hit.badge or '-':<7} "
              f"epiphany={hit.epiphany_state or '-':<10} {' '.join(flags)}")
    for i, a in enumerate(hits):
        for b in hits[i + 1:]:
            ratio = overlap_ratio(a.region, b.region)
            if ratio >= 0.25:
                problems += 1
                print(f"    !! overlap {ratio:.2f}: {a.entry.name} vs {b.entry.name}")

print(f"\n{problems} overlap(s) reported")
