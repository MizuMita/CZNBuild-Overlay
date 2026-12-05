"""Catalogue public de cznmetadecks.com : identifiants du jeu -> noms, types, niveaux.

Le site publie les donnees du jeu (cartes, personnages, objets) en JSON sur
https://cdn.czndecksmeta.com/catalog/ : un `manifest.json` designe les fichiers
du locale demande (en, ko, ja, zht). Les noms de fichiers portent un hash de
contenu : le cache reste valide tant que le manifest designe le meme fichier.

Lecture seule : ces fichiers sont deja publies par le site, on ne touche pas au jeu.
"""

from __future__ import annotations

import json
import re
import time
from pathlib import Path
from typing import Any

import requests

CATALOG_BASE = "https://cdn.czndecksmeta.com/catalog/"
MANIFEST_PATH = "v2/manifest.json"
HEADERS = {"User-Agent": "czn-overlay/1.0 (lecture du catalogue public)"}
TIMEOUT = 90
# Le manifest designe les fichiers du catalogue par leur hash de contenu : un personnage
# qui sort (Dahlia, 2026-12-02) change ce hash. On re-telecharge le manifest au-dela de
# ce delai pour que le catalogue local rattrape le jeu sans intervention manuelle.
MANIFEST_TTL_HOURS = 24


EPIPHANY_ID_RE = re.compile(r"_rsp\d+$")


class Catalog:
    """Index en memoire des ids du jeu, telecharges une fois puis mis en cache."""

    def __init__(self, cache_dir: str | Path = "cache", locale: str = "en",
                 manifest_refresh: bool = False) -> None:
        self.cache_dir = Path(cache_dir) / "catalog"
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self.locale = locale
        self.manifest_refresh = manifest_refresh

    def _manifest(self) -> dict[str, Any]:
        cache_file = self.cache_dir / "manifest.json"
        if cache_file.exists() and not self.manifest_refresh:
            age = time.time() - cache_file.stat().st_mtime
            if age < MANIFEST_TTL_HOURS * 3600.0:
                return json.loads(cache_file.read_text(encoding="utf-8"))
        try:
            data = self._download(MANIFEST_PATH)
        except Exception:
            # reseau absent : le dernier manifest connu vaut mieux que rien
            if cache_file.exists():
                return json.loads(cache_file.read_text(encoding="utf-8"))
            raise
        cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    def _download(self, relative: str) -> Any:
        response = requests.get(CATALOG_BASE + relative, headers=HEADERS, timeout=TIMEOUT)
        response.raise_for_status()
        return json.loads(response.text)

    def _lookup(self, key: str) -> Any:
        manifest = self._manifest()
        locales = manifest.get("locales") or {}
        relative = (locales.get(self.locale) or locales.get("en") or {}).get(key)
        if not relative:
            raise RuntimeError(f"the game catalog does not contain {key!r}")
        cache_file = self.cache_dir / Path(relative).name
        if cache_file.exists():
            return json.loads(cache_file.read_text(encoding="utf-8"))
        data = self._download(relative)
        cache_file.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
        return data

    @staticmethod
    def _index(data: Any, id_key: str) -> dict[str, dict[str, Any]]:
        """Liste d'objets -> {id: objet} (le catalogue peut changer de forme : on reste souple)."""
        if isinstance(data, dict):
            data = data.get("items") or data.get("data") or []
        index: dict[str, dict[str, Any]] = {}
        for item in data:
            if isinstance(item, dict) and item.get(id_key) is not None:
                index[str(item[id_key])] = item
        return index

    def cards(self) -> dict[str, dict[str, Any]]:
        return self._index(self._lookup("cards"), "cardId")

    def combatants(self) -> dict[str, dict[str, Any]]:
        return self._index(self._lookup("combatants"), "charId")

    def equipment(self) -> dict[str, dict[str, Any]]:
        return self._index(self._lookup("equipment"), "relicId")

    def sparks(self) -> dict[str, dict[str, Any]]:
        """Les « sparks » du jeu = les bonus d'epiphanie (`add_r_spark_diallos_06`).

        Chaque spark porte `god` (diallos, caligo…), `rarity` (UNIQUE = epiphanie d'un
        dieu, COMMON = simple amelioration) et surtout `description` : la ligne que le
        jeu affiche en bas de carte (« Reduce Cost of this card by 1 »). C'est cette
        ligne qui distingue deux epiphanies d'une meme carte a l'ecran.
        """
        return self._index(self._lookup("sparks"), "sparkId")

    def summary(self) -> dict[str, Any]:
        """Etat du catalogue telecharge : dates, volumes, derniers personnages."""
        manifest = self._manifest()
        cache_file = self.cache_dir / "manifest.json"
        fighters = sorted(
            (c for c in self.combatants().values() if c.get("released") and str(c.get("name", "")).strip()),
            key=lambda c: int(c.get("charId") or 0),
        )
        cards = self.cards()
        return {
            "published_at": manifest.get("publishedAt") or "?",
            "manifest_age_h": round((time.time() - cache_file.stat().st_mtime) / 3600.0, 1),
            "combatants": len(fighters),
            "cards": len(cards),
            "sparks": len(self.sparks()),
            "epiphanies": sum(1 for card_id in cards if EPIPHANY_ID_RE.search(str(card_id))),
            "last_characters": [str(c.get("name")) for c in fighters[-4:]],
        }
