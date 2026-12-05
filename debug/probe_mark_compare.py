"""Avant / apres : ce que le nouveau tri des cartes « a supprimer » change sur les captures.

`avant` rejoue les anciennes regles (pas de liste de libellés d'UI, forme de carte souple,
doute juge aussi sur le texte d'effet). `apres` = le code en place. Les hits (cartes du
build encadrees) doivent rester identiques : le tri nouveau ne touche que le rouge.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

import cv2  # noqa: E402

import czn_overlay.match as M  # noqa: E402
from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402
from czn_overlay.schema import load_deck  # noqa: E402

SAMPLES = [
    "samples/capture_20261012_213349.png",   # menu « Remove card »
    "samples/capture_20261012_221830.png",   # grille 8 cartes
    "samples/capture_20261012_222616.png",   # 3 cartes proposees
    "samples/epiphany_propres.png",          # ecran d'epiphanie
    "samples/capture_20261106_221857.png",
    "debug/python_d4FcgyaHbV.png",           # capture d'ecran polluee (boutique + bureau)
]


def legacy_looks_like_offer(self, group, frame_height, image_width):
    if len(group) < 2:
        return False
    region = M._bbox(group)
    if region.h < 0.16 * frame_height or region.w > 0.45 * image_width:
        return False
    texts = [b.text for b in group]
    words = sum(len(str(t).split()) for t in texts)
    if words < 4:
        return False
    if any(M._title_like(t) for t in texts):
        return True
    return words >= 8 and any(M.NUMBER_RE.search(str(t)) for t in texts)


def legacy_near_miss(self, group, names_only=False):
    return _legacy_near(self, group)


def _legacy_near(matcher, group):
    best, best_key = 0.0, ""
    lines = [b.text for b in group]
    for text in lines:
        _, score = matcher.name_score(text)
        if score > best:
            best, best_key = float(score), text[:30]
        _, score = matcher.text_score(text)
        if score > best:
            best, best_key = float(score), text[:30]
    joined = " ".join(lines)
    _, score = matcher.text_score(joined)
    if score > best:
        best, best_key = float(score), joined[:30]
    for bonus_key, bonus_text in matcher._bonuses:
        score, _line = matcher._match_bonus(bonus_text, lines)
        if score > best:
            best, best_key = float(score), bonus_key
    return best, best_key


def main() -> None:
    cfg = load_config(str(ROOT / "config.json"))
    deck_path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
    if not deck_path.exists():
        print(f"no deck at {deck_path}: this probe compares cards against an imported deck")
        raise SystemExit(0)
    deck = load_deck(deck_path)
    engine = create_engine(cfg)
    current_ui_label = M._ui_label
    current_looks = M.Matcher._looks_like_offer
    current_near = M.Matcher._near_miss

    for sample in SAMPLES:
        path = ROOT / sample
        if not path.exists():
            continue
        image = cv2.imread(str(path))
        height, width = image.shape[:2]
        blocks = engine.read(image, min_score=0.35)
        # une capture enregistree peut contenir l'overlay deja peint par la run precedente :
        # ses etiquettes sont ecartees comme dans la boucle, pour juger le meme texte
        blocks = M.filter_self_drawn(blocks, [])
        matcher = M.Matcher(deck, float(cfg.get("detect.match_threshold", 78)),
                            name_threshold=float(cfg.get("detect.name_threshold", 92)))
        new_hits = matcher.find(blocks, width, None, height)
        new_state = (len(new_hits), len(matcher.last_offers), matcher.last_remove_screen,
                     sorted(o.label_guess for o in matcher.last_offers))
        # retour aux regles d'avant
        M._ui_label = lambda text: False
        M.Matcher._looks_like_offer = legacy_looks_like_offer
        M.Matcher._near_miss = legacy_near_miss
        old_hits = matcher.find(blocks, width, None, height)
        M._ui_label = current_ui_label
        M.Matcher._looks_like_offer = current_looks
        M.Matcher._near_miss = current_near
        old_state = (len(old_hits), len(matcher.last_offers), matcher.last_remove_screen,
                     sorted(o.label_guess for o in matcher.last_offers))

        print(f"\n{sample} ({width}x{height}) remove card screen: {new_state[2]}")
        print(f"  before: {old_state[0]} build card(s) | {old_state[1]} marked in red :: "
              + ", ".join(old_state[3]))
        print(f"  after: {new_state[0]} build card(s) | {new_state[1]} marked in red :: "
              + ", ".join(new_state[3]))
        if old_state[0] != new_state[0]:
            print("  WARNING: the number of framed build cards changed")


if __name__ == "__main__":
    main()
