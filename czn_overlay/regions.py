"""Zones de l'ecran et detection automatique des cartes affichees par le jeu.

Le jeu presente les cartes proposes dans une rangee de grands panneaux verticaux
(aspect ~0.41, nom imprime en haut, barre coloree sur le bord gauche). On detecte
ces panneaux par saturation/luminance, puis on retombe sur les zones calibrees.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np


@dataclass(frozen=True)
class Region:
    """Rectangle en coordonnees d'ecran (pixels)."""

    x: int
    y: int
    w: int
    h: int

    @property
    def right(self) -> int:
        return self.x + self.w

    @property
    def bottom(self) -> int:
        return self.y + self.h

    def crop(self, image: np.ndarray) -> np.ndarray:
        height, width = image.shape[:2]
        x0 = max(0, min(self.x, width))
        y0 = max(0, min(self.y, height))
        x1 = max(x0, min(self.right, width))
        y1 = max(y0, min(self.bottom, height))
        return image[y0:y1, x0:x1]

    def inset(self, left: int = 0, top: int = 0, right: int = 0, bottom: int = 0) -> "Region":
        return Region(self.x + left, self.y + top, max(1, self.w - left - right), max(1, self.h - top - bottom))

    def pad(self, left: int = 0, top: int = 0, right: int = 0, bottom: int = 0) -> "Region":
        """Agrandit la zone vers l'exterieur (marges positives)."""
        return self.inset(left=-left, top=-top, right=-right, bottom=-bottom)

    def clamped(self, width: int, height: int) -> "Region":
        """Ramene la zone a l'interieur d'une image width x height."""
        x0 = max(0, min(self.x, width - 1))
        y0 = max(0, min(self.y, height - 1))
        return Region(x0, y0, max(1, min(self.w, width - x0)), max(1, min(self.h, height - y0)))

    def name_strip(self, ratio: float = 0.16, side_margin: float = 0.06) -> "Region":
        """Bande du haut de la carte, la ou le nom est imprime."""
        band = max(24, int(self.h * ratio))
        margin = int(self.w * side_margin)
        return self.inset(left=margin, top=int(self.h * 0.02), right=margin, bottom=self.h - band)

    def scaled(self, factor: float) -> "Region":
        return Region(int(self.x * factor), int(self.y * factor), max(1, int(self.w * factor)), max(1, int(self.h * factor)))

    def to_dict(self) -> dict[str, int]:
        return {"x": self.x, "y": self.y, "w": self.w, "h": self.h}

    @staticmethod
    def from_dict(data: dict[str, int]) -> "Region":
        return Region(int(data["x"]), int(data["y"]), int(data["w"]), int(data["h"]))

    def overlaps(self, other: "Region", threshold: float = 0.25) -> bool:
        inter_w = max(0, min(self.right, other.right) - max(self.x, other.x))
        inter_h = max(0, min(self.bottom, other.bottom) - max(self.y, other.y))
        inter = inter_w * inter_h
        if inter == 0:
            return False
        smaller = min(self.w * self.h, other.w * other.h)
        return inter / max(1, smaller) >= threshold

    def contains(self, other: "Region", tolerance: int = 6) -> bool:
        """`other` (aux marges pres) tient entierement dans cette zone."""
        return (other.x >= self.x - tolerance and other.y >= self.y - tolerance
                and other.right <= self.right + tolerance and other.bottom <= self.bottom + tolerance)


def _saturated_mask(image: np.ndarray) -> np.ndarray:
    """Cartes = zones colorees et claires ; fond du menu = sombre et desature."""
    hsv = cv2.cvtColor(image, cv2.COLOR_BGR2HSV)
    sat, val = hsv[:, :, 1], hsv[:, :, 2]
    mask = ((sat > 80) & (val > 70)).astype(np.uint8) * 255
    kernel = cv2.getStructuringElement(cv2.MORPH_RECT, (11, 11))
    return cv2.morphologyEx(mask, cv2.MORPH_CLOSE, kernel)


def _dedupe(regions: list[Region]) -> list[Region]:
    kept: list[Region] = []
    for region in sorted(regions, key=lambda r: r.w * r.h, reverse=True):
        if any(region.overlaps(other) for other in kept):
            continue
        kept.append(region)
    return sorted(kept, key=lambda r: r.x)


def detect_card_slots(
    image: np.ndarray,
    presets: list[Region] | None = None,
    min_height_ratio: float = 0.28,
    min_area_ratio: float = 0.02,
    aspect_range: tuple[float, float] = (0.28, 0.85),
) -> list[Region]:
    """Detecte les panneaux de cartes. Retourne les presets si rien n'est trouve."""
    height, width = image.shape[:2]
    mask = _saturated_mask(image)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)

    found: list[Region] = []
    for contour in contours:
        area = cv2.contourArea(contour)
        if area < min_area_ratio * width * height:
            continue
        x, y, w, h = cv2.boundingRect(contour)
        if h < min_height_ratio * height:
            continue
        aspect = w / max(1, h)
        if not (aspect_range[0] <= aspect <= aspect_range[1]):
            continue
        fill = area / max(1, w * h)
        if fill < 0.45:  # une carte remplit son cadre ; un contour etire ne doit pas passer
            continue
        found.append(Region(x, y, w, h))

    found = _dedupe(found)
    if len(found) >= 2:
        return found
    return list(presets or [])


def card_bar_color(image: np.ndarray, card: Region) -> tuple[int, int, int]:
    """Couleur moyenne de la barre de gauche (indique la famille de carte dans le jeu)."""
    strip = card.inset(right=int(card.w * 0.9), top=int(card.h * 0.12), bottom=int(card.h * 0.12)).crop(image)
    if strip.size == 0:
        return (200, 200, 200)
    mean = cv2.mean(strip)[:3]
    return int(mean[2]), int(mean[1]), int(mean[0])  # -> RGB


def annotate(image: np.ndarray, regions: list[Region], labels: list[str] | None = None, width: int = 4) -> np.ndarray:
    """Copie de l'image avec les zones dessinees (outil de reglage)."""
    out = image.copy()
    palette = [(255, 210, 74), (74, 208, 255), (255, 111, 165), (185, 255, 74)]
    for index, region in enumerate(regions):
        color = palette[index % len(palette)]
        cv2.rectangle(out, (region.x, region.y), (region.right, region.bottom), color, width)
        strip = region.name_strip()
        cv2.rectangle(out, (strip.x, strip.y), (strip.right, strip.bottom), color, 1)
        label = (labels or [None] * len(regions))[index] or f"zone {index + 1}"
        cv2.putText(out, label, (region.x, max(20, region.y - 10)), cv2.FONT_HERSHEY_SIMPLEX, 0.7, color, 2)
    return out


def profile_slots(cfg, name: str | None, width: int, height: int) -> list[Region]:
    """Zones de cartes d'un profil calibre, retranslees vers une image width x height.

    name=None -> profil actif de la config. Sans profil actif, on retombe sur
    detect.card_slots (ancien format) pour ne casser aucun reglage existant.
    """
    profiles = cfg.get("detect.profiles", []) or []
    wanted = name if name is not None else cfg.get("detect.active_profile")

    entry = None
    if wanted:
        entry = next((p for p in profiles if p.get("name") == wanted), None)
        if entry is None:
            if profiles:
                available = ", ".join(str(p.get("name")) for p in profiles)
                print(f"profile {wanted!r} not found (available: {available})")
            return []
    else:
        legacy = cfg.get("detect.card_slots", []) or []
        if legacy:
            entry = {"slots": legacy, "reference": cfg.get("detect.reference", {}) or {}}

    if not entry:
        return []

    reference = entry.get("reference") or {}
    ref_w = int(reference.get("width") or width)
    ref_h = int(reference.get("height") or height)
    scale_x = width / max(1, ref_w)
    scale_y = height / max(1, ref_h)
    return [
        Region(int(s["x"] * scale_x), int(s["y"] * scale_y), max(1, int(s["w"] * scale_x)), max(1, int(s["h"] * scale_y)))
        for s in entry.get("slots", [])
    ]
