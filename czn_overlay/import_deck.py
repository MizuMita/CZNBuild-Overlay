"""Import d'un build depuis cznmetadecks.com.

Une equipe partagee (/team/<identifiant>) est lue par l'API JSON publique du site
(/api/shared-team/<identifiant>) : la reponse porte le build encodé en base64, puis
les ids sont remplaces par les noms du catalogue public du site. Si l'API est
indisponible, on retombe sur la version texte de la page (rendu texte via r.jina.ai).
Un code de build (/decks/…/<code>) est toujours lu depuis sa page publique.
Tout est mis en cache localement pour eviter de rappeler le site.
Aucun acces au jeu, aucune modification du site : lecture de pages deja publiees.

Formats acceptes en entree :
  - code de partage : a1b2c3
  - lien complet : https://cznmetadecks.com/decks/<nom-du-deck>/<code>
  - lien d'equipe partagee : https://cznmetadecks.com/team/<identifiant>
    (ou https://cznmetadecks.com/build?team=<identifiant>)
"""

from __future__ import annotations

import base64
import datetime as dt
import json
import re
import sys
from pathlib import Path
from typing import Any, Iterable

import requests

from .catalog import Catalog
from .schema import DEFAULT_COLORS, Character, Deck, Entry

BASE = "https://cznmetadecks.com"
READER = "https://r.jina.ai/"
TIMEOUT = 45
HEADERS = {"User-Agent": "czn-overlay/1.0 (import de build, lecture de page publique)"}

CODE_RE = re.compile(r"/decks/[^/\s]+/([A-Za-z0-9_-]{4,12})")
BARE_CODE_RE = re.compile(r"^[A-Za-z0-9_-]{4,12}$")
THUMB_RE = re.compile(r"!\[[^\]]*\]\((https://cdn\.czndecksmeta\.com/thumbnails/([A-Za-z0-9_]+)\.webp)")
ALT_RE = re.compile(r"!\[Image \d+: ([^\]]+)\]\([^)]*thumbnails/([A-Za-z0-9_]+)\.webp\)")
FACE_RE = re.compile(r"face_character_map_(\d+)")
RELIC_RE = re.compile(r"!\[Image \d+: ([^\]]+)\]\((https://cdn\.czndecksmeta\.com/item/relics/relic_(\d+))\.webp\)")
CATEGORY_RE = re.compile(r"icon_category_card_(\w+)")
TAG_RE = re.compile(r"^\[.+\]$")
CARD_COUNT_RE = re.compile(r"(\d+)\s+cards? total")
TITLE_RE = re.compile(r"^Title:\s*(.+)$", re.MULTILINE)
SECTION_START = "## Full Deck Preview"
SECTION_ENDS = ("## Save card", "Verified Featured")

SECTION_MARKERS = ("![Image", "[Video", "X", "180/180")

# page « Shared Team » : lien https://cznmetadecks.com/team/<identifiant>
# (le bouton « Import in Builder » donne la meme chose sous /build?team=<identifiant>)
TEAM_RE = re.compile(r"(?:/team[=/]|[?&]team=)([A-Za-z0-9]{16,128})")
LONG_ID_RE = re.compile(r"^[A-Za-z0-9]{16,128}$")
TEAM_HEAD_RE = re.compile(r"^#\s*(.+)$", re.MULTILINE)
TEAM_SEPARATOR = "◆"
TEAM_ENDS = ("CZN **META**", "#### Tools")
TEAM_BLOCK_MARK = "180/180"
# Sur une page d'equipe, chaque carte tient sur une seule ligne markdown (images + texte
# collés). On recoupe cette ligne pour retrouver la meme forme que la page de build :
# image de carte / nom / icone de categorie / type / etiquette / effet.
TEAM_CARD_BREAK_RE = re.compile(r"\[(?=!\[Image \d+\]\()")
TEAM_CARD_END_RE = re.compile(r"\]\((?:https://cznmetadecks\.com/cards/[a-z0-9_]+)\)")
# Les images utiles (carte, relique, visage, icone de categorie) sont gardees et
# isolees sur leur ligne, les images decoratives deviennent un simple saut de ligne.
TEAM_KEEP_IMAGE_RE = re.compile(
    r"!\[[^\]]*\]\((?:https://cdn\.czndecksmeta\.com/(?:thumbnails|item/relics)/[^)]*"
    r"|[^)]*(?:/face/character/|icon_category_card_)[^)]*)\)"
)
TEAM_DECOR_IMAGE_RE = re.compile(
    r"!\[[^\]]*\]\((?!https://cdn\.czndecksmeta\.com/(?:thumbnails|item/relics)/)"
    r"(?![^)]*(?:/face/character/|icon_category_card_))[^)]*\)"
)
# lien "Video" du site suivi du nombre d'exemplaires : sans interet pour la reconnaissance
TEAM_VIDEO_LINK_RE = re.compile(r"\[Video[^\]]*\]\([^)]*\)\s*\d*")
TEAM_TAG_BREAK_RE = re.compile(r"(?=\[[A-Za-z][A-Za-z ]{1,18}\])")
# mot de categorie affiche (Attack, Skill, Basic Skill, Upgrade) colle a l'icone :
# on le detache de l'effet pour que le parseur le prenne comme type
TEAM_TYPE_LINE_RE = re.compile(
    r"(!\[[^\]]*\]\([^)\n]*icon_category_card_[a-z_]+\.png\)\s)"
    r"((?:Basic )?(?:Attack|Skill|Upgrade|Spell|Movement))(?=\s|\[)"
)
# liens markdown interieurs (renvois vers d'autres cartes) : on garde seulement le libelle.
# Les images markdown sont laissees intactes : le `[` d'une image est precede de `!`.
TEAM_INLINE_LINK_RE = re.compile(
    r"(?<!!)\[([^\]\[\n!]{1,60})\]\((?:https://cznmetadecks\.com|https://cdn\.czndecksmeta\.com)[^)\n]*\)"
)
TEAM_CATEGORY_IMAGE_RE = r"!\[[^\]]*\]\([^)\n]*icon_category_card_[a-z_]+\.png\)"


def deck_code(source: str) -> str:
    """Extraire le code de partage d'un lien ou d'un code brut."""
    text = (source or "").strip()
    if not text:
        raise ValueError("empty source: expected a share code or a cznmetadecks.com link")
    match = CODE_RE.search(text)
    if match:
        return match.group(1)
    if BARE_CODE_RE.match(text):
        return text
    trailing = [part for part in re.split(r"[/?#]", text) if part]
    if trailing and BARE_CODE_RE.match(trailing[-1]):
        return trailing[-1]
    raise ValueError(f"could not find the deck code in: {source}")


def deck_url(code: str) -> str:
    # le slug n'a pas d'importance : le code suffit a resoudre le build
    return f"{BASE}/decks/x/{code}"


def team_url(identifier: str) -> str:
    return f"{BASE}/team/{identifier}"


def resolve_source(source: str) -> tuple[str, str]:
    """(type, identifiant) : ("deck", code court) ou ("team", identifiant long)."""
    text = (source or "").strip()
    if not text:
        raise ValueError("empty source: expected a share code or a cznmetadecks.com link")
    match = TEAM_RE.search(text)
    if match:
        return "team", match.group(1)
    if LONG_ID_RE.match(text):
        # un identifiant d'equipe colle sans lien
        return "team", text
    return "deck", deck_code(text)


def page_url(kind: str, identifier: str) -> str:
    return team_url(identifier) if kind == "team" else deck_url(identifier)


def fetch_page_text(kind: str, identifier: str, cache_dir: str | Path = "cache",
                    refresh: bool = False) -> tuple[str, Path]:
    """Texte de la page (build ou equipe), depuis le cache local si disponible."""
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = cache_dir / (f"team_{identifier[:16]}.md" if kind == "team" else f"deck_{identifier}.md")
    if cache_file.exists() and not refresh:
        return cache_file.read_text(encoding="utf-8"), cache_file

    url = READER + page_url(kind, identifier)
    try:
        response = requests.get(url, headers=HEADERS, timeout=TIMEOUT)
        response.raise_for_status()
    except requests.RequestException as error:
        raise RuntimeError(
            f"could not read the deck page ({error}). "
            f"Try again later (the text converter is rate limited) or import "
            f"the deck by hand into {cache_file}."
        ) from error

    text = response.text
    if kind == "team":
        if TEAM_BLOCK_MARK not in text or TEAM_HEAD_RE.search(text) is None:
            raise RuntimeError(
                f"the page fetched contains no team (characters, cards, items). "
                f"Check the link {team_url(identifier)}."
            )
    elif SECTION_START not in text:
        raise RuntimeError(
            f"the page fetched contains no deck preview. "
            f"Check the code '{identifier}' on {deck_url(identifier)}."
        )
    cache_file.write_text(text, encoding="utf-8")
    return text, cache_file


def fetch_deck_text(code: str, cache_dir: str | Path = "cache", refresh: bool = False) -> tuple[str, Path]:
    """Version texte d'une page de build (code de partage) : voir fetch_page_text."""
    return fetch_page_text("deck", code, cache_dir=cache_dir, refresh=refresh)


API_HEADERS = {"User-Agent": "Mozilla/5.0 (compatible; czn-overlay/1.0)", "Accept": "application/json"}
# categories du catalogue du jeu -> libelles courts utilises par la reconnaissance
CATEGORY_LABELS = {"card_atk": "attack", "atk": "attack", "attack": "attack",
                   "card_skill": "skill", "skill": "skill",
                   "card_power": "power", "power": "power", "upgrade": "upgrade",
                   "basic_skill": "basic skill", "card_basic_skill": "basic skill"}


def team_api_url(identifier: str) -> str:
    return f"{BASE}/api/shared-team/{identifier}"


def team_cache_path(identifier: str, cache_dir: str | Path = "cache") -> Path:
    return Path(cache_dir) / f"team_{identifier[:16]}.json"


def fetch_shared_team(identifier: str, cache_dir: str | Path = "cache",
                      refresh: bool = False) -> dict[str, Any]:
    """Build d'une equipe partagee, lu par l'API JSON publique du site.

    La reponse contient `payload` = "<version>.<base64>" : le base64 decode donne le
    build complet (personnages, cartes, variante de carte, reliques et leurs niveaux).
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_file = team_cache_path(identifier, cache_dir)
    if cache_file.exists() and not refresh:
        return json.loads(cache_file.read_text(encoding="utf-8"))

    url = team_api_url(identifier)
    problems: list[str] = []
    for candidate in (url, READER + url):
        try:
            response = requests.get(candidate, headers=API_HEADERS, timeout=TIMEOUT)
            response.raise_for_status()
            body = json.loads(response.text)
        except (requests.RequestException, ValueError, UnicodeDecodeError) as error:
            problems.append(f"{candidate} : {error}")
            continue
        payload = body.get("payload")
        if not isinstance(payload, str) or "." not in payload:
            problems.append(f"{candidate}: response has no payload field")
            continue
        try:
            decoded = json.loads(base64.b64decode(payload.split(".", 1)[1]))
        except (ValueError, UnicodeDecodeError) as error:
            problems.append(f"{candidate}: unreadable payload ({error})")
            continue
        if not decoded.get("b"):
            problems.append(f"{candidate}: payload has no character")
            continue
        cache_file.write_text(json.dumps(decoded, ensure_ascii=False), encoding="utf-8")
        return decoded
    raise RuntimeError("shared team unreadable through the site API: " + "; ".join(problems))


def _category_label(card: dict[str, Any]) -> str:
    raw = str(card.get("cardCategory") or card.get("category") or "").lower()
    raw = raw.removeprefix("category_")
    return CATEGORY_LABELS.get(raw, raw or "carte")


EPHANY_ID_RE = re.compile(r"^(?P<base>.+)_rsp(?P<number>\d+)$")


def _variant_map(cards: dict[str, dict[str, Any]]) -> dict[str, dict[str, str]]:
    """Pour chaque carte : {numero d'epiphanie (rsp1, rsp2…) : id catalogue}."""
    variants: dict[str, dict[str, str]] = {}
    for card_id in cards:
        match = EPHANY_ID_RE.match(card_id)
        if match:
            variants.setdefault(match.group("base"), {})[match.group("number")] = card_id
    return variants


def _variant_card_id(base_id: str, code: str, cards: dict[str, dict[str, Any]]) -> str:
    """Code de variante du site -> id catalogue.

    Le site ecrit la variante avant la carte (« rsp4_c_1055_uni1 »), le catalogue
    l'ecrit apres (« c_1055_uni1_rsp4 ») : sans cette conversion l'effet prevu par le
    build n'etait jamais recupere.
    """
    if not code:
        return ""
    if code in cards:
        return code
    if base_id:
        for candidate in (f"{base_id}_{code}", code + f"_{base_id}"):
            if candidate in cards:
                return candidate
        if code.endswith(base_id):
            prefix = code[: len(code) - len(base_id)].strip("_")
            candidate = f"{base_id}_{prefix}" if prefix else ""
            if candidate in cards:
                return candidate
    return ""


def _variant_number(card_id: str) -> int:
    """Numero d'epiphanie d'un id de variante (0 = carte de base, pas d'epiphanie prevue)."""
    match = EPHANY_ID_RE.match(card_id or "")
    return int(match.group("number")) if match else 0


def _effect_lines(description: Any) -> list[str]:
    """Description du catalogue -> lignes d'effet lisibles, comparables a l'OCR."""
    text = re.sub(r"<br\s*/?>", "\n", str(description or ""))
    lines: list[str] = []
    for chunk in re.split(r"[\r\n]+", text):
        chunk = re.sub(r"</?[#A-Za-z0-9_]*>", " ", chunk)      # <cc>, </>, <#6FC7FF>
        chunk = re.sub(r"\[/?[a-z]{0,6}\]", " ", chunk)         # [fc] … [/], [nfc]
        chunk = re.sub(r"\^\w+@[^\s,;<]+", " ", chunk)          # ^card@c_30115_uni1
        chunk = re.sub(r"#[A-Za-z0-9_]+#", " ", chunk)          # #result_coeff_ev_0#
        chunk = chunk.replace("$", "")                          # mots-cles colorees
        chunk = re.sub(r"\s+", " ", chunk).strip()
        if len(chunk) >= 4:
            lines.append(chunk)
    return lines[:8]


def _epiphany_options(cards: dict[str, dict[str, Any]], variants: dict[str, dict[str, str]],
                      base_id: str) -> dict[str, list[str]]:
    """Textes d'effet de la carte de base ("0") et de chacune de ses epiphanies ("1".."5")."""
    options: dict[str, list[str]] = {}
    base_lines = _effect_lines((cards.get(base_id) or {}).get("description"))
    if base_lines:
        options["0"] = base_lines
    for number, card_id in sorted((variants.get(base_id) or {}).items()):
        lines = _effect_lines((cards.get(card_id) or {}).get("description"))
        if lines:
            options[number] = lines
    return options


def parse_team_payload(payload: dict[str, Any], catalog: Catalog | None = None) -> Deck:
    """Payload de l'API (ids) -> Deck, avec les noms du catalogue public du site."""
    members = payload.get("b") or []
    if not members:
        raise RuntimeError("team with no character in the site response")
    catalog = catalog or Catalog()
    cards = catalog.cards()
    fighters = catalog.combatants()
    gear = catalog.equipment()
    epiphany_variants = _variant_map(cards)
    try:
        sparks = catalog.sparks()
    except Exception:  # le catalogue peut changer de forme : l'import reste possible
        sparks = {}

    deck = Deck(entries=[], characters=[], meta={
        "source": "cznmetadecks.com", "page_kind": "team", "import": "api",
    })
    for slot, member in enumerate(members, start=1):
        char_id = str(member.get("c") or "")
        fighter = fighters.get(char_id, {})
        name = str(fighter.get("name") or "").strip() or f"personnage {char_id}"
        if deck.character(name) is None:
            deck.characters.append(Character(
                name=name,
                slot=slot,
                color=DEFAULT_COLORS[(slot - 1) % len(DEFAULT_COLORS)],
                aliases=[char_id, f"character_map_{char_id}"],
            ))
        for card_ref in member.get("d") or []:
            base_id = str(card_ref.get("c") or "")
            variant_code = str(card_ref.get("s") or "")
            variant_id = _variant_card_id(base_id, variant_code, cards)
            planned = _variant_number(variant_id)
            card = cards.get(variant_id) or cards.get(base_id) or {}
            notes: list[str] = []
            if not card:
                notes.append("card missing from the catalog: refresh it (catalog --refresh)")
            # `g` = le spark applique par le build : c'est l'epiphanie choisie par le
            # joueur, et sa `description` est la ligne que le jeu affiche sur la carte.
            spark_id = str(card_ref.get("g") or "")
            spark = sparks.get(spark_id) or {}
            bonus_lines = _effect_lines(spark.get("description"))
            god = str(spark.get("god") or "").lower()
            if not god and spark_id.startswith("add_r_spark_"):
                god = spark_id.split("_")[3] if spark_id.count("_") >= 4 else ""
            if variant_id and variant_id != base_id:
                notes.append("card modified")
            if spark_id:
                notes.append(f"spark applied: {spark_id}")
            if bonus_lines:
                notes.append(f"expected bonus: {' / '.join(bonus_lines)}")
            if planned:
                notes.append(f"planned epiphany: variant {planned}")
            deck.entries.append(Entry(
                name=str(card.get("name") or base_id),
                character=name,
                type=_category_label(card),
                cost=card.get("cost") if isinstance(card.get("cost"), int) else None,
                text=_effect_lines(card.get("description")),
                notes=" ; ".join(notes),
                id=base_id,
                epiphany_id=variant_id if planned else "",
                epiphany_variant=planned,
                epiphany_options=_epiphany_options(cards, epiphany_variants, base_id),
                epiphany_bonus=bonus_lines,
                epiphany_spark=spark_id,
                epiphany_god=god,
                priority=1 if (planned or spark_id) else 0,
                # `k: true` = copie supplementaire de la carte : a obtenir par « Duplicate »
                duplicate=1 if card_ref.get("k") else 0,
            ))
        for item in member.get("e") or []:
            relic_id = str(item.get("r") or "")
            relic = gear.get(relic_id, {})
            level = item.get("s")
            slot_name = EQUIP_SLOTS.get(str(relic.get("relicType") or ""), "")
            descriptions = relic.get("descriptions") or {}
            description = (descriptions.get(f"s{level}") or relic.get("description")
                           or next(iter(descriptions.values()), "")) if isinstance(descriptions, dict) else ""
            deck.entries.append(Entry(
                name=str(relic.get("name") or relic_id),
                character=name,
                type="relic",
                text=_effect_lines(description),
                notes=(f"{slot_name or 'item'} equipped level {level}" if level
                       else f"{slot_name or 'item'} equipped"),
                id=relic_id,
                priority=1,
                equip_slot=slot_name,
            ))
    deck.entries = _merge_duplicates(deck.entries)
    return deck


def import_team(identifier: str, cache_dir: str | Path = "cache", refresh: bool = False) -> Deck:
    """Equipe partagee : API JSON du site, sinon version texte de la page."""
    problems: list[str] = []
    try:
        payload = fetch_shared_team(identifier, cache_dir=cache_dir, refresh=refresh)
        # un import doit toujours lire le catalogue courant du site : c'est ainsi
        # qu'un personnage qui sort (Dahlia) est nomme au lieu de rester un id brut.
        deck = parse_team_payload(payload, Catalog(cache_dir=cache_dir, manifest_refresh=True))
        deck.meta["cache"] = str(team_cache_path(identifier, cache_dir))
        return deck
    except (RuntimeError, requests.RequestException) as error:
        problems.append(str(error))
    text, cache_file = fetch_page_text("team", identifier, cache_dir=cache_dir, refresh=refresh)
    deck = parse_deck_page(text)
    deck.meta["cache"] = str(cache_file)
    if problems:
        deck.meta["import_note"] = problems[0]
    return deck


def _clean_line(line: str) -> str:
    """Enlever les images markdown d'une ligne et garder le texte restant."""
    stripped = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", line)
    stripped = re.sub(r"\[(Video|Image)[^\]]*\]\([^)]*\)", "", stripped)
    return stripped.strip()


def _is_image_line(line: str) -> bool:
    return "](http" in line and line.lstrip().startswith("![")


class _CardBlock:
    def __init__(self, key: str, alt: str = "") -> None:
        self.key = key
        self.alt = alt
        self.name: str = ""
        self.type: str = ""
        self.cost: int | None = None
        self.tags: list[str] = []
        self.lines: list[str] = []

    def finish(self) -> Entry | None:
        name = self.name or self.alt
        if not name:
            return None
        return Entry(
            name=name,
            type=self.type or "unknown",
            cost=self.cost,
            text=self.lines[:8],
            id=self.key,
        )


def _normalize_team_section(section: str) -> str:
    """Recouper les lignes geantes d'une page d'equipe en blocs de carte lisibles."""
    section = TEAM_CARD_BREAK_RE.sub("\n", section)
    section = TEAM_CARD_END_RE.sub("\n", section)
    section = TEAM_VIDEO_LINK_RE.sub("\n", section)
    section = TEAM_TYPE_LINE_RE.sub(lambda match: f"\n{match.group(1).rstrip()}\n{match.group(2)}\n", section)
    section = TEAM_KEEP_IMAGE_RE.sub(lambda match: f"\n{match.group(0)}\n", section)
    section = TEAM_DECOR_IMAGE_RE.sub("\n", section)
    section = TEAM_INLINE_LINK_RE.sub(lambda match: match.group(1), section)
    section = TEAM_TAG_BREAK_RE.sub("\n", section)
    return section


def _page_section(text: str) -> tuple[str, str, list[str]]:
    """(type de page, section utile, noms de personnages dans l'ordre affiche)."""
    start = text.find(SECTION_START)
    if start >= 0:
        section = text[start:]
        for marker in SECTION_ENDS:
            cut = section.find(marker)
            if cut > 0:
                section = section[:cut]
        return "deck", section, []

    head = TEAM_HEAD_RE.search(text)
    if head is not None and TEAM_BLOCK_MARK in text:
        names = [name.strip() for name in head.group(1).split(TEAM_SEPARATOR) if name.strip()]
        if names:
            section = _normalize_team_section(text[head.start():])
            for marker in TEAM_ENDS:
                cut = section.find(marker)
                if cut > 0:
                    section = section[:cut]
            return "team", section, names

    raise RuntimeError(
        "deck preview not found in the page: check the link "
        "(a deck link /decks/... or a team link /team/...)"
    )


def parse_deck_page(text: str) -> Deck:
    """Construire un Deck a partir du texte de la page d'apercu (build ou equipe partagee)."""
    kind, section, expected_names = _page_section(text)

    title_match = TITLE_RE.search(text)
    total_match = CARD_COUNT_RE.search(section)

    deck = Deck(
        entries=[],
        characters=[],
        meta={
            "source": "cznmetadecks.com",
            "page_kind": kind,
            "imported_at": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
            "cards_total_declared": int(total_match.group(1)) if total_match else None,
            "title": (title_match.group(1).strip() if title_match else ""),
        },
    )

    lines = section.splitlines()
    current_character: Character | None = None
    face_to_character: dict[str, Character] = {}
    card: _CardBlock | None = None
    pending_type = False

    def close_card() -> None:
        nonlocal card
        if card is None:
            return
        entry = card.finish()
        if entry is not None and current_character is not None:
            entry.character = current_character.name
            deck.entries.append(entry)
        card = None

    index = 0
    while index < len(lines):
        raw = lines[index].strip()
        index += 1
        if not raw:
            continue

        faces = FACE_RE.findall(raw)
        if faces:
            close_card()
            known = face_to_character.get(faces[0])
            if known is not None:
                # separateur de groupe de cartes : le personnage change
                current_character = known
                pending_type = False
                continue
            # en-tete de personnage : suivi de ses reliques ou de '180/180'
            lookahead = "\n".join(lines[index:index + 12])
            if "180/180" not in lookahead and not RELIC_RE.search(lookahead):
                continue
            name = ""
            if len(deck.characters) < len(expected_names):
                # page d'equipe : les noms sont dans le titre, dans l'ordre des blocs
                name = expected_names[len(deck.characters)]
            else:
                for follow in lines[index:index + 6]:
                    candidate = _clean_line(follow)
                    if candidate and not _is_image_line(follow):
                        name = candidate
                        break
            slot = len(deck.characters) + 1
            if not name or deck.character(name):
                continue
            deck.characters.append(Character(
                name=name,
                slot=slot,
                color=DEFAULT_COLORS[(slot - 1) % len(DEFAULT_COLORS)],
                aliases=[f"character_map_{faces[0]}", faces[0]],
            ))
            current_character = deck.characters[-1]
            face_to_character.setdefault(faces[0], current_character)
            pending_type = False
            continue

        relics = RELIC_RE.findall(raw)
        if relics and current_character is not None:
            for relic_name, _url, relic_id in relics:
                deck.entries.append(Entry(
                    name=relic_name.strip(),
                    character=current_character.name,
                    type="relic",
                    id=f"relic_{relic_id}",
                    notes="item (relic) equipped",
                    priority=1,
                ))
            continue

        thumbs = THUMB_RE.search(raw)
        if thumbs:
            close_card()
            alt_match = ALT_RE.search(raw)
            card = _CardBlock(thumbs.group(2), alt_match.group(1) if alt_match else "")
            pending_type = False
            continue

        if card is None:
            continue

        if _is_image_line(raw):
            pending_type = bool(CATEGORY_RE.search(raw))
            continue

        if pending_type:
            card.type = raw
            pending_type = False
            continue

        if TAG_RE.match(raw):
            card.tags.append(raw.strip("[] "))
            continue

        if card.cost is None and re.fullmatch(r"\d+", raw):
            card.cost = int(raw)
            continue

        if raw in SECTION_MARKERS:
            continue

        # la premiere ligne texte d'une carte est son nom, les suivantes son son effet
        if not card.name:
            card.name = raw
            continue

        card.lines.append(raw)

    close_card()

    deck.entries = _merge_duplicates(deck.entries)
    if not deck.characters:
        raise RuntimeError("no character detected in the deck preview")
    if not deck.entries:
        raise RuntimeError("no card detected in the deck preview")
    return deck


# relicType du catalogue -> emplacement d'equipement du personnage
EQUIP_SLOTS = {"EQUIP_WEAPON": "weapon", "EQUIP_ARMOR": "armor", "EQUIP_ACC": "accessory"}


def _merge_duplicates(entries: list[Entry]) -> list[Entry]:
    """Garder une entree par carte (le jeu affiche plusieurs exemplaires du meme nom)."""
    unique: dict[str, Entry] = {}
    for entry in entries:
        key = str((entry.name or entry.id, entry.character, entry.type))
        known = unique.get(key)
        if known is None:
            unique[key] = entry
            continue
        if not known.text and entry.text:
            known.text = entry.text
        if known.cost is None:
            known.cost = entry.cost
        # des copies differentes d'une meme carte peuvent porter des epiphanies
        # differentes (Hollow Verdict : Diallos x3 + Vitor x1) : on garde chaque bonus
        # attendu, la carte a l'ecran est bonne si l'un d'eux est pose.
        for line in entry.epiphany_bonus:
            if line not in known.epiphany_bonus:
                known.epiphany_bonus.append(line)
        for value, current_attr in ((entry.epiphany_spark, "epiphany_spark"),
                                    (entry.epiphany_god, "epiphany_god")):
            current = getattr(known, current_attr)
            if value and value not in current:
                setattr(known, current_attr, f"{current}+{value}" if current else value)
        if not known.epiphany_options and entry.epiphany_options:
            known.epiphany_options = entry.epiphany_options
        known.priority = max(known.priority, entry.priority)
        known.duplicate += entry.duplicate
    merged: list[Entry] = list(unique.values())
    counts: dict[str, int] = {}
    for entry in entries:
        key = str((entry.name or entry.id, entry.character, entry.type))
        counts[key] = counts.get(key, 0) + 1
    for entry in merged:
        count = counts.get(str((entry.name or entry.id, entry.character, entry.type)), 1)
        entry.copies = count
        entry.notes = f"{entry.notes} x{count}".strip() if entry.notes else f"x{count}"
    return merged


def import_from_source(source: str, lang: str = "en", refresh: bool = False,
                       cache_dir: str | Path = "cache") -> Deck:
    """source = code de partage ou lien cznmetadecks.com -> Deck pret a sauvegarder.

    Formats acceptes : code de partage, lien /decks/… ou lien d'equipe partagee
    /team/<identifiant> (aussi accepte : un identifiant d'equipe seul).

    Le jeu et le site n'ont pas d'interface francaise : la langue de reference
    des noms reste l'anglais (`lang` n'est garde que pour tracer l'appel).
    """
    kind, identifier = resolve_source(source)
    if kind == "team":
        deck = import_team(identifier, cache_dir=cache_dir, refresh=refresh)
    else:
        text, cache_file = fetch_page_text(kind, identifier, cache_dir=cache_dir, refresh=refresh)
        deck = parse_deck_page(text)
        deck.meta["cache"] = str(cache_file)
    deck.meta.update({
        "code": identifier if kind == "deck" else f"team-{identifier[:8]}",
        "url": page_url(kind, identifier),
        "lang": lang,
    })
    if not deck.meta.get("title"):
        names = " + ".join(character.name for character in deck.characters)
        deck.meta["title"] = names or ("team " if kind == "team" else "build ") + identifier[:8]
    return deck


if __name__ == "__main__":  # usage direct : python -m czn_overlay.import_deck <code|lien>
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    if len(sys.argv) < 2:
        raise SystemExit("usage: python -m czn_overlay.import_deck <deck code or link>")
    built = import_from_source(sys.argv[1])
    print(built.meta.get("title"), "|", len(built.entries), "entries")
    for character in built.characters:
        print(f"  {character.slot}. {character.name}")
