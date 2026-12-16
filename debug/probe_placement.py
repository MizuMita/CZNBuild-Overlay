"""Banc diagnostique du positionnement de l'overlay (sans ecran ni capture locale).

Genere des ecrans de choix synthetiques (cartes a positions connues), passe la chaine
reelle OCR -> appariement -> rendu, puis mesure :
  - l'IoU entre le cadre dessine et la vraie carte ;
  - le cote ou est posee chaque etiquette (au-dessus / dessous / gauche / droite) ;
  - la stabilite entre plusieurs rendu du meme ecran (jitter) ;
  - les chevauchements etiquette/carte.

Usage : python debug/probe_placement.py [--repeat N] [--rows 1|2]
"""

from __future__ import annotations

import argparse
import sys
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

import cv2  # noqa: E402
import numpy as np  # noqa: E402
from PIL import Image, ImageDraw, ImageFont  # noqa: E402

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import Matcher  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.overlay import DrawItem, OverlayWindow  # noqa: E402
from czn_overlay.regions import Region  # noqa: E402
from czn_overlay.schema import Deck, Entry, Character  # noqa: E402

W, H = 1904, 1071


@dataclass
class Truth:
    name: str
    region: Region


def make_deck(rows: int) -> Deck:
    names = [
        ("Flametouch", "Alice", ["94% Damage x 2", "Apply 2 Burn"]),
        ("Shield Wall", "Bruno", ["Gain 120% Defense", "for 1 turn"]),
        ("Effulgent Blade", "Chloe", ["Create 1 Effulgent Blade", "Deal 60% Damage"]),
        ("Frost Nail", "Alice", ["30% Damage", "Freeze 1 enemy"]),
        ("Mend", "Bruno", ["Heal 80% Defense", "to one ally"]),
        ("Vanish", "Chloe", ["Deal 70% Damage", "Draw 1 card"]),
    ]
    entries = [
        Entry(name=n, character=c, type="attack", cost=1, text=t)
        for (n, c, t) in names[: 3 if rows == 1 else 6]
    ]
    return Deck(
        characters=[Character("Alice", 1), Character("Bruno", 2), Character("Chloe", 3)],
        entries=entries,
    )


def card_layout(rows: int) -> list[tuple[int, int, int, int, str, list[str]]]:
    if rows == 1:
        return [
            (300, 150, 356, 562, "Flametouch", ["94% Damage x 2", "Apply 2 Burn"]),
            (728, 150, 356, 562, "Shield Wall", ["Gain 120% Defense", "for 1 turn"]),
            (1156, 150, 356, 562, "Effulgent Blade", ["Create 1 Effulgent Blade", "Deal 60% Damage"]),
        ]
    # 2 rangées de 3, cartes aux proportions du jeu (plus hautes que larges)
    return [
        (300, 60, 300, 460, "Flametouch", ["94% Damage x 2", "Apply 2 Burn"]),
        (728, 60, 300, 460, "Shield Wall", ["Gain 120% Defense", "for 1 turn"]),
        (1156, 60, 300, 460, "Effulgent Blade", ["Create 1 Effulgent Blade", "Deal 60% Damage"]),
        (300, 560, 300, 460, "Frost Nail", ["30% Damage", "Freeze 1 enemy"]),
        (728, 560, 300, 460, "Mend", ["Heal 80% Defense", "to one ally"]),
        (1156, 560, 300, 460, "Vanish", ["Deal 70% Damage", "Draw 1 card"]),
    ]


def font(size: int):
    for candidate in ("arial.ttf", "segoeui.ttf", "calibri.ttf"):
        try:
            return ImageFont.truetype(candidate, size)
        except OSError:
            continue
    return ImageFont.load_default()


def render(rows: int, jitter: int, rng: np.random.Generator):
    image = Image.new("RGB", (W, H), (18, 18, 24))
    draw = ImageDraw.Draw(image)
    truth: list[Truth] = []
    title_font, body_font = font(40), font(30)
    for (x, y, w, h, name, lines) in card_layout(rows):
        if jitter:
            x += int(rng.integers(-jitter, jitter + 1))
            y += int(rng.integers(-jitter, jitter + 1))
        draw.rectangle([x, y, x + w, y + h], fill=(40, 40, 52), outline=(120, 120, 140), width=3)
        draw.rectangle([x, y, x + 10, y + h], fill=(200, 60, 60))
        draw.text((x + 20, y + 24), name, fill=(250, 250, 250), font=title_font)
        for li, line in enumerate(lines):
            draw.text((x + 20, y + int(h * 0.55) + li * 44), line, fill=(230, 230, 230), font=body_font)
        truth.append(Truth(name, Region(x, y, w, h)))
    return np.asarray(image)[:, :, ::-1].copy(), truth


def iou(a: Region, b: Region) -> float:
    iw = max(0, min(a.right, b.right) - max(a.x, b.x))
    ih = max(0, min(a.bottom, b.bottom) - max(a.y, b.y))
    inter = iw * ih
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union else 0.0


def label_side(label_region: Region, card: Region) -> str:
    """Cote ou l'etiquette est posee par rapport a sa carte."""
    cx, cy = card.x + card.w / 2, card.y + card.h / 2
    lx, ly = label_region.x + label_region.w / 2, label_region.y + label_region.h / 2
    dx, dy = lx - cx, ly - cy
    if abs(dy) >= abs(dx):
        return "above" if dy < 0 else "below"
    return "left" if dx < 0 else "right"


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeat", type=int, default=4)
    parser.add_argument("--rows", type=int, default=2)
    args = parser.parse_args()

    cfg = load_config(None)
    deck = make_deck(args.rows)
    engine = create_engine(cfg)
    expand = cfg.get("overlay.expand", {}) or {}
    matcher = Matcher(deck, float(cfg.get("detect.match_threshold", 78)),
                      expand=(int(expand.get("left", 14)), int(expand.get("top", 12)),
                              int(expand.get("right", 14)), int(expand.get("bottom", 26))),
                      name_threshold=float(cfg.get("detect.name_threshold", 92)))

    print(f"screen {W}x{H} | rows={args.rows} | {args.repeat} passes\n")
    all_iou, all_sides = [], {}
    for run in range(args.repeat):
        image, truth = render(args.rows, 6 if run else 0, np.random.default_rng(run))
        height, width = image.shape[:2]
        blocks = engine.read(image, min_score=0.45)
        hits = matcher.find(blocks, width, None, height)
        items = [DrawItem(region=h.region, color=deck.color_for(h.entry, [c.slot for c in deck.characters]),
                          label=h.label(), outline_width=int(cfg.get("overlay.outline_width", 5)),
                          label_height=int(cfg.get("overlay.label_height", 30)),
                          kind=getattr(h.entry, "type", "carte"), state=getattr(h, "epiphany_state", ""))
                 for h in hits]
        window = OverlayWindow(0, 0, width, height)
        window.build_image(items)
        labels = window.last_labels

        ious = []
        for t in truth:
            best = max((iou(h.region, t.region) for h in hits), default=0.0)
            ious.append(best)
        all_iou.extend(ious)

        sides = []
        for (lregion, ltext) in labels:
            owner = min(truth, key=lambda t: abs((t.region.x + t.region.w / 2) - (lregion.x + lregion.w / 2)))
            side = label_side(lregion, owner.region)
            sides.append(f"{ltext}->{side}")
            all_sides[side] = all_sides.get(side, 0) + 1
        print(f"pass {run + 1}: hits={len(hits)} IoU={[round(i, 2) for i in ious]} labels={sides}")

    print(f"\nmean frame IoU: {np.mean(all_iou):.2f} | min: {min(all_iou):.2f}")
    print(f"label side distribution: {all_sides}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())