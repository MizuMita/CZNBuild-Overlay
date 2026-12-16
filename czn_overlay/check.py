"""Test hors jeu : lance la chaine complete (zones -> OCR -> appariement) sur une capture PNG.

C'est le banc d'essai de l'overlay : il permet de regler l'OCR et les seuils sans lancer le jeu.
"""

from __future__ import annotations

import cv2
import numpy as np

from .config import load_config
from .import_deck import _effect_lines
from .match import Matcher, filter_self_drawn, screen_kind
from .ocr import create_engine
from .overlay import DELETE_RGB, DrawItem, KEY_RGB, OverlayWindow
from .regions import profile_slots
from .schema import load_deck


def known_bonus_lines(cfg) -> list[str]:
    """Lignes de bonus d'epiphanie du catalogue du jeu (les « sparks »), vides si absent."""
    lines: list[str] = []
    try:
        from .catalog import Catalog
        for spark in Catalog(cfg.get("cache_dir", "cache")).sparks().values():
            lines.extend(_effect_lines(spark.get("description")))
    except Exception as error:
        print(f"epiphany bonus catalog unavailable: {error}")
    return lines


def run_check(args) -> int:
    cfg = load_config(args.config)
    deck = load_deck(args.build or cfg.get("build_file", "builds/current.json"))
    image = cv2.imread(str(args.image), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"image illisible: {args.image}")

    engine = create_engine(cfg)
    min_conf = float(cfg.get("detect.min_confidence", 0.55))
    blocks = engine.read(image, min_score=min(0.35, min_conf))
    # Une capture enregistree contient parfois l'overlay deja peint par la run precedente :
    # ses etiquettes sont ecartees comme dans la boucle, pour que le banc d'essai juge le
    # meme texte que celui que verrait l'overlay.
    blocks = filter_self_drawn(blocks, [])

    slots = profile_slots(cfg, getattr(args, "profile", None), image.shape[1], image.shape[0])
    expand = cfg.get("overlay.expand", {}) or {}
    matcher = Matcher(
        deck,
        float(cfg.get("detect.match_threshold", 78)),
        expand=(int(expand.get("left", 14)), int(expand.get("top", 120)), int(expand.get("right", 14)), int(expand.get("bottom", 20))),
        name_threshold=float(cfg.get("detect.name_threshold", 92)),
        epiphany_min_score=float(cfg.get("detect.epiphany_min_score", 60)),
        epiphany_lead=float(cfg.get("detect.epiphany_lead", 6)),
        known_bonuses=known_bonus_lines(cfg),
        bonus_threshold=float(cfg.get("detect.bonus_threshold", 90)),
        variant_lead=float(cfg.get("detect.variant_lead", 0.12)),
    )
    hits = matcher.find(blocks, image.shape[1], slots, image.shape[0])
    offers = list(matcher.last_offers)
    marks_remove = bool(cfg.get("overlay.remove_card_marks", True))
    marks_elsewhere = bool(cfg.get("overlay.mark_off_build", False))
    remove_shop = bool(matcher.last_remove_screen)
    kind = screen_kind(blocks, image.shape[0])
    marked = offers if (remove_shop and marks_remove) or (not remove_shop and marks_elsewhere) else []
    word = "To remove" if remove_shop else "Off build"

    print(f"image {image.shape[1]}x{image.shape[0]} | engine {getattr(engine, 'name', '?')} | "
          f"{len(blocks)} OCR blocks | {len(slots)} zone(s) | screen: {kind}{' (remove card)' if remove_shop else ''}"
          f"{' (duplicate)' if matcher.last_duplicate_screen else ''} | "
          f"screen epiphany: {matcher.screen_epiphany or '-'}")
    if kind == "combat":
        print("combat screen (or a forced discard): the overlay clears itself on this screen.")
    if not hits and not marked:
        if remove_shop:
            print("shop \"Remove card\" screen: nothing to mark, the overlay clears itself here.")
            return 0
        print("no card from the deck was recognized.")
        print("  hints: check the names (the game is in English), lower detect.match_threshold, "
              "or fill 'text' (the effect lines) in the deck file.")
        return 1

    if hits:
        print(f"{len(hits)} deck card(s) recognized:")
        for hit in hits:
            color = hit.color
            epiphany = ""
            if getattr(hit, "epiphany_state", "") or getattr(hit, "planned_bonus", []):
                epiphany = (f" epiphany={hit.epiphany_state or 'unclear'}"
                            f" played={getattr(hit, 'epiphany_bonus_seen', '') or '-'}"
                            f" expected={getattr(hit, 'planned_bonus', []) or '-'}"
                            f" variant={hit.epiphany_variant}/planned {getattr(hit, 'planned_variant', 0)}"
                            f" name={getattr(hit, 'epiphany_name', '') or '-'}")
            print(f"  {hit.entry.name:<28} [{hit.via}] score={hit.score:5.1f} "
                  f"character={hit.entry.character:<12} color=#{color[0]:02X}{color[1]:02X}{color[2]:02X} "
                  f"badge={getattr(hit, 'badge', '') or '-'} "
                  f"zone=({hit.region.x},{hit.region.y},{hit.region.w},{hit.region.h}){epiphany}")
            print(f"      text: {hit.matched_text[:90]}")
            if getattr(hit, "verdict", ""):
                print(f"      {'✓' if hit.epiphany_state == 'prevue' else ('✗' if hit.epiphany_state == 'autre' else '?')} "
                      f"{hit.verdict}")

    if marked:
        print(f"{len(marked)} off-build card(s) found, marked \"{word}\":")
        for offer in marked:
            print(f"  zone=({offer.region.x},{offer.region.y},{offer.region.w},{offer.region.h}) "
                  f"read={offer.label_guess or '?'} similarity to deck={offer.score_near:.0f}")

    if remove_shop:
        print("shop \"Remove card\" screen: deck cards that are not in the build are marked in red, "
              "build cards stay framed as cards to keep.")

    if getattr(args, "show", False):
        # Rendu fidele : les vrais traits de l'overlay (cadres, etiquettes, symboles ✓/✗)
        # poses par-dessus la capture. C'est exactement ce qui serait peint a l'ecran.
        debug_dir = cfg.resolve(cfg.get("debug_dir", "debug"))
        debug_dir.mkdir(parents=True, exist_ok=True)
        name = __import__("pathlib").Path(args.image).name
        outline = int(cfg.get("overlay.outline_width", 5))
        # meme etiquette que dans la boucle : sur le menu « Remove card », une carte du build
        # se lit « a garder », pas son nom (le jeu l'affiche deja sur la carte)
        keep = "In build" if remove_shop else ""
        show_names = bool(cfg.get("overlay.show_names", True))
        items = [DrawItem(
            region=hit.region, color=hit.color,
            label=(keep if (keep and show_names) else (hit.label() if show_names else "")),
            outline_width=outline, label_height=int(cfg.get("overlay.label_height", 30)),
            show_label=bool(cfg.get("overlay.show_names", True)),
            kind="relic" if getattr(hit.entry, "type", "") == "relic" else "carte",
            state=hit.epiphany_state,
            badge=hit.badge if bool(cfg.get("overlay.show_badges", True)) else "",
        ) for hit in hits]
        if marked:
            items += [DrawItem(
                region=offer.region, color=DELETE_RGB,
                label=(word + (f" ({offer.label_guess})" if offer.label_guess else ""))
                      if bool(cfg.get("overlay.show_names", True)) else "",
                outline_width=outline, label_height=int(cfg.get("overlay.label_height", 30)),
                show_label=bool(cfg.get("overlay.show_names", True)),
                state="off",
            ) for offer in marked]
        painted = OverlayWindow(0, 0, image.shape[1], image.shape[0]).build_image(items)
        canvas = cv2.cvtColor(np.asarray(painted), cv2.COLOR_RGB2BGR)
        key = np.array([KEY_RGB[2], KEY_RGB[1], KEY_RGB[0]], dtype=np.int16)  # RGB -> BGR
        background = np.all(np.abs(canvas.astype(np.int16) - key) <= 6, axis=2)
        merged = image.copy()
        merged[~background] = canvas[~background]
        out = debug_dir / ("overlay_" + name)
        cv2.imwrite(str(out), merged)
        print(f"overlay render placed on the screenshot: {out}")
    return 0
