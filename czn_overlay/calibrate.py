"""Calibration des zones de cartes (cadres) par profil d'ecran.

Le jeu presente plusieurs dispositions (grille de draft, ecran "select a card", etc.).
Chaque disposition est enregistree sous un NOM de profil, avec la taille d'ecran de
reference ; les coordonnees sont relatives a la fenetre du jeu, donc l'overlay peut les
retranslater si la fenetre bouge ou change de taille.

Trois facons d'obtenir les zones :
  --detect   detection automatique par contours (fiable sur les grilles)
  --roi      selection a la souris (cv2.selectROI), carte par carte
  --box x,y,w,h   saisie manuelle (replicable, utile pour les cartes a titre illisible)
"""

from __future__ import annotations

from pathlib import Path

import cv2
import numpy as np

from .capture import ScreenGrabber, find_game_window, primary_monitor_region
from .config import load_config
from .regions import Region, annotate, detect_card_slots, profile_slots


def _load_image(path: str | Path) -> np.ndarray:
    image = cv2.imread(str(path), cv2.IMREAD_COLOR)
    if image is None:
        raise SystemExit(f"unreadable image: {path}")
    return image


def _parse_boxes(values) -> list[Region]:
    regions: list[Region] = []
    for value in values or []:
        parts = [int(float(p)) for p in value.replace(";", ",").split(",") if p.strip()]
        if len(parts) != 4:
            raise SystemExit(f"--box expects x,y,w,h (got: {value!r})")
        regions.append(Region(*parts))
    return regions


def _roi_interactive(image: np.ndarray) -> list[Region]:
    """Demande de dessiner chaque carte. Entree 'c' (ou cadre vide) pour terminer."""
    regions: list[Region] = []
    print("select each card with the mouse, then Enter. Press c to finish.")
    while True:
        try:
            rect = cv2.selectROI("CZN calibration (c = finish)", image, showCrosshair=True, fromMask=False)
        except cv2.error:
            print("mouse selection unavailable on this system: use --box x,y,w,h")
            return regions
        x, y, w, h = (int(v) for v in rect)
        cv2.destroyWindow("CZN calibration (c = finish)")
        if w <= 4 or h <= 4:
            return regions
        regions.append(Region(x, y, w, h))
        print(f"  zone {len(regions)}: x={x} y={y} w={w} h={h}")


def run_calibrate(args) -> int:
    cfg = load_config(args.config)
    name = args.profile or "default"

    if getattr(args, "list", False):
        profiles = cfg.get("detect.profiles", []) or []
        if not profiles:
            print("no profile saved.")
            return 0
        active = cfg.get("detect.active_profile")
        for profile in profiles:
            slots = profile.get("slots", [])
            reference = profile.get("reference", {})
            mark = "*" if profile.get("name") == active else " "
            print(f" {mark} {profile.get('name'):<16} {len(slots)} zone(s) reference {reference.get('width')}x{reference.get('height')}")
        return 0

    window = None
    origin = (0, 0)
    if getattr(args, "image", None):
        image = _load_image(args.image)
        print(f"calibrating on image: {args.image} ({image.shape[1]}x{image.shape[0]})")
    else:
        title = cfg.get("game_window.title_match", "Chaos Zero Nightmare")
        window = find_game_window(title, cfg.get("game_window.process_names", []) or [])
        grabber = ScreenGrabber()
        if window is None:
            left, top, width, height = primary_monitor_region()
            print(f"window {title!r} not found -> primary monitor {width}x{height}")
            image = grabber.grab((left, top, width, height))
            origin = (left, top)
        else:
            print(f"window found: {window.title} {window.width}x{window.height} @({window.left},{window.top})")
            image = grabber.grab(window.region)
            origin = (window.left, window.top)
        grabber.close()

    manual = _parse_boxes(getattr(args, "box", None))
    if manual:
        regions, method = manual, "manual"
    elif getattr(args, "roi", False):
        regions, method = _roi_interactive(image), "mouse"
        if not regions:
            print("no zone selected.")
            return 1
    else:
        presets = profile_slots(cfg, name, image.shape[1], image.shape[0])
        regions = detect_card_slots(image, presets=presets)
        method = "auto"
        if not regions:
            print("no card detected automatically for this profile.")
            print("  try: --roi (mouse), --box x,y,w,h, or a screenshot of the right screen via --image.")
            return 1
        if presets and len(regions) == len(presets):
            method = "profile " + name

    if window is not None:
        regions = [Region(r.x - origin[0], r.y - origin[1], r.w, r.h) for r in regions]

    print(f"{len(regions)} zone(s) [{method}] for profile {name!r}:")
    for index, region in enumerate(regions, start=1):
        print(f"  zone {index}: x={region.x} y={region.y} w={region.w} h={region.h}")

    if getattr(args, "show", False):
        debug_dir = cfg.resolve(cfg.get("debug_dir", "debug"))
        debug_dir.mkdir(parents=True, exist_ok=True)
        out = debug_dir / f"calibrate_{name}.png"
        cv2.imwrite(str(out), annotate(image, regions))
        print(f"annotated image: {out}")

    save = getattr(args, "save", False)
    if not save and not getattr(args, "image", None):
        try:
            answer = input(f"save profile {name!r} in config.json? [y] : ").strip()
        except (EOFError, KeyboardInterrupt):
            answer = ""
        save = answer.lower() in ("o", "oui", "y", "yes", "")

    if save:
        profiles = [dict(p) for p in (cfg.get("detect.profiles", []) or [])]
        entry = {
            "name": name,
            "reference": {"width": image.shape[1], "height": image.shape[0]},
            "slots": [r.to_dict() for r in regions],
        }
        profiles = [p for p in profiles if p.get("name") != name] + [entry]
        cfg.set("detect.profiles", profiles)
        cfg.set("detect.active_profile", name)
        print(f"profile {name!r} saved: {cfg.save()}")
    else:
        print("zones not saved (use --save).")
    return 0
