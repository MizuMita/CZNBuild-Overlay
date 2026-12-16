"""Modele de donnees local d'un build CZN (fichier JSON simple et editable a la main).

Un build =
  meta        : provenance (url cznmetadecks, date, langue du jeu)
  characters  : les personnages du build, avec un slot (1..3) et une couleur
  cards       : cartes/objets suivis, rattaches a un personnage (ou "shared")
  items       : objets/reliques suivis (meme mecanisme de surbrillance)
"""

from __future__ import annotations

import json
import unicodedata
from dataclasses import dataclass, field, asdict
from pathlib import Path
from typing import Any, Iterable

# Types de cartes visibles dans le jeu (libelle sous le nom de carte).
CARD_TYPES = ("attack", "skill", "passive", "special", "item", "relic", "upgrade",
              "basic attack", "basic skill", "power", "unknown")

# Couleurs proposees pour les 3 personnages (RGB 0..255, ordre d'usage par defaut).
DEFAULT_COLORS = [
    (255, 210, 74),   # or
    (74, 208, 255),   # cyan
    (255, 111, 165),  # rose
]


def normalize(text: str) -> str:
    """Cle de comparaison: minuscules, sans accents, sans ponctuation.

    'Effulgent Évocation' -> 'effulgent evocation'
    """
    text = unicodedata.normalize("NFKD", text or "")
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.lower()
    text = "".join(ch if ch.isalnum() else " " for ch in text)
    return " ".join(text.split())


def hex_to_rgb(value: str) -> tuple[int, int, int]:
    value = (value or "").strip().lstrip("#")
    if len(value) != 6:
        raise ValueError(f"invalid color: {value!r}")
    return tuple(int(value[i : i + 2], 16) for i in (0, 2, 4))  # type: ignore[return-value]


def rgb_to_hex(rgb: Iterable[int]) -> str:
    return "#{:02X}{:02X}{:02X}".format(*rgb)


@dataclass
class Entry:
    """Une carte ou un objet a surveiller."""

    name: str
    character: str = "shared"          # nom du personnage, cle de `Deck.characters`, ou "shared"
    type: str = "unknown"              # attack / skill / passive / special / item
    cost: int | None = None
    name_alt: list[str] = field(default_factory=list)  # autres langues / variantes
    text: list[str] = field(default_factory=list)      # lignes du texte d'effet (secours si le nom est illisible)
    notes: str = ""
    id: str = ""                       # id cote du site d'origine, si connu
    epiphany_id: str = ""              # id catalogue de la variante d'epiphanie prevue
    epiphany_variant: int = 0          # 0 = pas d'epiphanie prevue pour cette carte
    # variantes d'epiphanie connues pour cette carte : "0" = carte de base, "1".."5" = rsp1..rsp5
    epiphany_options: dict[str, list[str]] = field(default_factory=dict)
    # bonus accorde par l'epiphanie prevue : la ligne que le jeu affiche en bas de carte
    # (« Reduce Cost of this card by 1 »). C'est le seul indice qui separe deux
    # epiphanies d'une meme carte a l'ecran, et le site l'enregistre pour chaque copie.
    epiphany_bonus: list[str] = field(default_factory=list)
    epiphany_spark: str = ""           # id du spark (add_r_spark_diallos_06)
    epiphany_god: str = ""             # dieu du spark : informatif (l'utilisateur s'en moque)
    priority: int = 0                  # 0 = normale, 1 = prioritaire (etoile sur l'overlay)
    copies: int = 1                    # exemplaires de cette carte dans le deck final
    duplicate: int = 0                 # exemplaires a obtenir par « Duplicate » (drapeau k du site)
    equip_slot: str = ""               # objet : "weapon" / "armor" / "accessory"

    def keys(self) -> list[str]:
        """Toutes les chaines normalisees acceptees pour reconnaitre cette carte a l'ecran."""
        raw = [self.name, *self.name_alt]
        out: list[str] = []
        for value in raw:
            key = normalize(value)
            if key and key not in out:
                out.append(key)
        return out

    def label(self) -> str:
        """Texte court affiche par l'overlay."""
        label = self.name
        if self.cost is not None:
            label = f"{self.cost} {label}"
        return label


def _read_options(raw: Any) -> dict[str, list[str]]:
    """Variantes d'epiphanie lises depuis le JSON : variante -> lignes d'effet."""
    options: dict[str, list[str]] = {}
    for key, value in (raw or {}).items():
        lines = [str(line).strip() for line in (value or []) if str(line).strip()]
        if lines:
            options[str(key)] = lines
    return options


@dataclass
class Character:
    """Un personnage du build: slot dans la party + couleur d'affichage."""

    name: str
    slot: int = 1
    color: tuple[int, int, int] = DEFAULT_COLORS[0]
    aliases: list[str] = field(default_factory=list)

    def keys(self) -> list[str]:
        raw = [self.name, *self.aliases]
        out: list[str] = []
        for value in raw:
            key = normalize(value)
            if key and key not in out:
                out.append(key)
        return out


@dataclass
class Deck:
    """Build complet, tel qu'il sera lu par le moteur de detection."""

    entries: list[Entry] = field(default_factory=list)
    characters: list[Character] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    # ---- recherche -------------------------------------------------------
    def character(self, name: str) -> Character | None:
        key = normalize(name)
        for chr_ in self.characters:
            if key == normalize(chr_.name) or key in chr_.keys():
                return chr_
        return None

    def color_for(self, entry: Entry, slot_order: list[int] | None = None) -> tuple[int, int, int]:
        """Couleur d'une carte: celle de son personnage, sinon une couleur de repli."""
        chr_ = self.character(entry.character)
        if chr_ is not None:
            if slot_order:  # recolore selon la position demandee a l'ecran
                index = slot_order.index(chr_.slot) if chr_.slot in slot_order else 0
                return DEFAULT_COLORS[index % len(DEFAULT_COLORS)]
            return chr_.color
        return DEFAULT_COLORS[-1]

    def by_normalized_key(self) -> dict[str, Entry]:
        return {key: entry for entry in self.entries for key in entry.keys()}

    # ---- counts ----------------------------------------------------------
    def counts_by_character(self) -> dict[str, int]:
        counts = {chr_.name: 0 for chr_ in self.characters}
        counts["shared"] = 0
        for entry in self.entries:
            chr_ = self.character(entry.character)
            key = chr_.name if chr_ else "shared"
            counts[key] = counts.get(key, 0) + 1
        return counts

    # ---- persistance -----------------------------------------------------
    def to_dict(self) -> dict[str, Any]:
        return {
            "meta": self.meta,
            "characters": [
                {
                    "name": chr_.name,
                    "slot": chr_.slot,
                    "color": rgb_to_hex(chr_.color),
                    "aliases": chr_.aliases,
                }
                for chr_ in self.characters
            ],
            "cards": [
                {
                    "name": e.name,
                    "character": e.character,
                    "type": e.type,
                    "cost": e.cost,
                    "name_alt": e.name_alt,
                    "text": e.text,
                    "notes": e.notes,
                    "id": e.id,
                    "epiphany_id": e.epiphany_id,
                    "epiphany_variant": e.epiphany_variant,
                    "epiphany_options": e.epiphany_options,
                    "epiphany_bonus": e.epiphany_bonus,
                    "epiphany_spark": e.epiphany_spark,
                    "epiphany_god": e.epiphany_god,
                    "priority": e.priority,
                    "copies": e.copies,
                    "duplicate": e.duplicate,
                    "equip_slot": e.equip_slot,
                }
                for e in self.entries
            ],
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Deck":
        deck = cls(meta=dict(data.get("meta") or {}))
        for index, raw in enumerate(data.get("characters") or []):
            color = raw.get("color")
            rgb = hex_to_rgb(color) if color else DEFAULT_COLORS[index % len(DEFAULT_COLORS)]
            deck.characters.append(
                Character(
                    name=str(raw.get("name") or f"Perso {index + 1}"),
                    slot=int(raw.get("slot") or index + 1),
                    color=rgb,
                    aliases=[str(a) for a in raw.get("aliases") or []],
                )
            )
        for raw in (data.get("cards") or data.get("entries") or []):
            deck.entries.append(
                Entry(
                    name=str(raw.get("name") or "").strip(),
                    character=str(raw.get("character") or "shared"),
                    type=str(raw.get("type") or "unknown"),
                    cost=raw.get("cost"),
                    name_alt=[str(a) for a in raw.get("name_alt") or []],
                    text=[str(t) for t in raw.get("text") or []],
                    notes=str(raw.get("notes") or ""),
                    id=str(raw.get("id") or ""),
                    epiphany_id=str(raw.get("epiphany_id") or ""),
                    epiphany_variant=int(raw.get("epiphany_variant") or 0),
                    epiphany_options=_read_options(raw.get("epiphany_options")),
                    epiphany_bonus=[str(line).strip() for line in raw.get("epiphany_bonus") or [] if str(line).strip()],
                    epiphany_spark=str(raw.get("epiphany_spark") or ""),
                    epiphany_god=str(raw.get("epiphany_god") or ""),
                    priority=int(raw.get("priority") or 0),
                    copies=int(raw.get("copies") or 1),
                    duplicate=int(raw.get("duplicate") or 0),
                    equip_slot=str(raw.get("equip_slot") or ""),
                )
            )
        return deck


def load_deck(path: str | Path) -> Deck:
    path = Path(path)
    if not path.exists():
        raise FileNotFoundError(
            f"deck {path} not found: import one first "
            "(python -m czn_overlay import <deck code>, or the \"CZN Decks Interface.bat\" shortcut)"
        )
    data = json.loads(path.read_text(encoding="utf-8"))
    return Deck.from_dict(data)


def save_deck(deck: Deck, path: str | Path) -> Path:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(deck.to_dict(), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return path


def restore_colors(new_deck: Deck, old_deck: Deck | None) -> Deck:
    """Reprendre les couleurs (et alias) deja choisies quand un deck est re-importe.

    Les couleurs sont enregistrees dans le fichier du deck : un re-import (nouvelle
    version du build, catalogue rafraichi) ne doit pas les perdre. Une carte nouvelle
    dans la party reprend la couleur du slot equivalent.
    """
    if old_deck is None:
        return new_deck
    for chr_ in new_deck.characters:
        previous = old_deck.character(chr_.name)
        if previous is None and 1 <= chr_.slot <= len(old_deck.characters):
            previous = old_deck.characters[chr_.slot - 1]
        if previous is None:
            continue
        chr_.color = previous.color
        for alias in previous.aliases:
            if alias and alias not in chr_.aliases:
                chr_.aliases.append(alias)
    return new_deck


def validate_deck(deck: Deck) -> list[str]:
    """Retourne la liste des problems trouves (vide = build valide)."""
    problems: list[str] = []
    if not deck.entries:
        problems.append("no cards in the deck")

    seen: dict[tuple[str, str], str] = {}
    for entry in deck.entries:
        if not entry.name:
            problems.append("card without a name")
            continue
        key = (normalize(entry.name), entry.character)
        if key in seen:
            problems.append(f"duplicate card: {entry.name!r} (vs {seen[key]!r})")
        seen[key] = entry.name
        if entry.type.strip().lower() not in CARD_TYPES:
            problems.append(f"{entry.name!r}: unknown type {entry.type!r}")
        if entry.character != "shared" and deck.character(entry.character) is None:
            problems.append(
                f"{entry.name!r}: character {entry.character!r} missing from the character list"
            )

    slots = [chr_.slot for chr_ in deck.characters]
    if len(set(slots)) != len(slots):
        problems.append(f"duplicate character slots: {slots}")
    colors = [chr_.color for chr_ in deck.characters]
    if len(set(colors)) != len(colors):
        problems.append("two characters share the same color")
    return problems
