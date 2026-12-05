"""Pourquoi un groupe OCR est (ou non) marque « a supprimer ».

Rejoue le tri de `Matcher._collect_offers` groupe par groupe, en disant quelle regle
a rejete chaque groupe : forme de carte, libelle d'interface, ressemblance au build.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import (Matcher, _bbox, _offer_title_guess, _title_like,  # noqa: E402
                               _ui_label, cluster_blocks, filter_self_drawn)
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.schema import load_deck  # noqa: E402


def main() -> None:
    cfg = load_config(str(ROOT / "config.json"))
    deck_path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
    if not deck_path.exists():
        print(f"no deck at {deck_path}: this probe compares cards against an imported deck")
        raise SystemExit(0)
    default_samples = sorted(str(p) for p in (ROOT / "samples").glob("*.png"))
    image_path = sys.argv[1] if len(sys.argv) > 1 else (default_samples[0] if default_samples else "")
    deck = load_deck(deck_path)
    image = cv2.imread(str(ROOT / image_path)) if image_path else None
    if image is None:
        print(f"unreadable screenshot: {image_path or ROOT / 'samples'} (screenshots are not in the repo)")
        raise SystemExit(0)
    height, width = image.shape[:2]
    engine = create_engine(cfg)
    blocks = engine.read(image, min_score=0.35)
    blocks = filter_self_drawn(blocks, [])   # etiquettes d'un precedent overlay : hors debit
    matcher = Matcher(deck, float(cfg.get("detect.match_threshold", 78)),
                      name_threshold=float(cfg.get("detect.name_threshold", 92)))
    hits = matcher.find(blocks, width, None, height)
    remove_screen = matcher.last_remove_screen
    print(f"{image_path}: {width}x{height} | {len(blocks)} blocks | {len(hits)} hit(s) | "
          f"{len(matcher.last_offers)} marked | remove card = {remove_screen}")

    groups = cluster_blocks([b for b in blocks if not _ui_label(b.text)], width, frame_height=height)
    stripped = [b.text for b in blocks if _ui_label(b.text)]
    if stripped:
        print("skipped as interface text: " + " | ".join(text[:38] for text in stripped))
    uncertain = (matcher.name_threshold - 3.0) if remove_screen \
        else min(matcher.name_threshold, matcher.threshold) - 6.0
    print(f"doubt threshold applied: {uncertain:.0f}\n")
    for group in groups:
        region = _bbox(group)
        texts = [b.text for b in group]
        reasons = []
        if len(group) < 2:
            reasons.append("fewer than 2 blocks")
        if any(_ui_label(text) for text in texts):
            reasons.append("interface label")
        if region.h < 0.16 * height:
            reasons.append(f"too short ({region.h} < {0.16 * height:.0f})")
        if region.w > 0.45 * width:
            reasons.append(f"too wide ({region.w})")
        if region.w < 0.055 * width:
            reasons.append(f"too narrow ({region.w} < {0.055 * width:.0f})")
        if region.h < 1.2 * region.w:
            reasons.append(f"not taller than wide ({region.h}x{region.w})")
        words = sum(len(text.split()) for text in texts)
        if words < 4:
            reasons.append(f"too few words ({words})")
        title = None
        for block in sorted(group, key=lambda b: (b.y, b.x)):
            if _title_like(block.text) and not _ui_label(block.text):
                title = block
                break
        if title is None:
            reasons.append("no title")
        elif title.bottom >= region.bottom - 4:
            reasons.append("nothing below the title")
        near, why = matcher._near_miss(group, names_only=remove_screen)
        if near >= uncertain:
            reasons.append(f"looks like the build ({near:.0f}: {why})")
        label = _offer_title_guess(group) or "?"
        state = "MARKED" if not reasons else "rejected"
        print(f"  {state:8} ({region.x},{region.y},{region.w},{region.h}) read={label!r} :: {'; '.join(reasons) or 'ok'}")
        for text in texts:
            print(f"            {text[:64]!r}")


if __name__ == "__main__":
    main()
