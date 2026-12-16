"""Appariement du texte reconnu vers les cartes/objets du build.

Deux signaux, du plus sur au plus permissif :
  1. le nom de carte (imprime en haut de la carte, parfois style / illisible)
  2. le texte d'effet (net a l'OCR, et connu pour chaque carte du build)
Les blocs OCR sont d'abord regroupes par proximite : un groupe = une carte proposee.
"""

from __future__ import annotations

import re
from collections import Counter
from dataclasses import dataclass, field

from rapidfuzz import fuzz

from .regions import Region
from .schema import Deck, Entry, normalize

NUMBER_RE = re.compile(r"\d+")
# Ecran d'epiphanie : le jeu affiche « Epiphany: Vytor » sur la carte proposee.
EPIPHANY_LABEL_RE = re.compile(r"e\w{2,10}phany\W*([A-Za-z]{4,12})\b", re.IGNORECASE)
KNOWN_EPIPHANY_NAMES = ("vytor", "secred", "nihilum", "caligo", "circen", "diallos")
# Boutique : la categorie « Remove Card » propose de DETRUIRE des cartes : le build n'y
# sert a rien, l'overlay doit s'effacer. Le libelle vu par l'OCR : « Remove Card » ou
# « Select 1 card(s) to Remove ».
REMOVE_CARD_RE = re.compile(r"remove card|\bto remove\b")
REMOVE_PROMPT_RE = re.compile(r"\bto remove\b|cards? to remove")
# Flux « Select 1 card(s) to Duplicate » : la carte choisie est copiee dans le deck.
DUPLICATE_PROMPT_RE = re.compile(r"\bto (duplicate|copy|clone)\b")
DUPLICATE_WORDS = frozenset({"duplicate", "copy", "clone"})
# emplacement d'equipement -> mot affiche sur l'etiquette d'un objet
SLOT_WORDS = {"weapon": "Weapon", "armor": "Armor", "accessory": "Accessory"}
# Ecran de combat : la main du joueur occupe le bas de l'ecran, les cartes sont inclinées
# et deja connues. Le build n'y apporte rien. Ancres relevees sur les captures du jeu :
# une barre de vie « 1234/1234 » et plusieurs nombres isolés dans le tiers superieur
# (vie ennemie, degats : 2217, 2284, 2741).
HP_FRACTION_RE = re.compile(r"\d{3,5}\s*/\s*\d{3,5}")
COMBAT_WORD_RE = re.compile(r"^(mc|ep|end turn|speed|signature)\b")
# Boutique : ces mots excluent le combat (la barre de vie du personnage y reste affichee).
SHOP_WORD_RE = re.compile(r"\b(on sale|remaining|leave|buy|free)\b")
SHOP_NOISE_RE = re.compile(r"^(?P<texte>\d{1,5}|\d{1,3}\s*/\s*\d{1,3}|on sale|remaining:? ?\d*|free|leave|gold)$")
# Consigne d'ecran imposee par le jeu (ligne d'instruction, pas le texte d'une carte) :
# « Select 1 card(s) to Remove », « Tap and hold the card to view its details. ».
SCREEN_PROMPT_RE = re.compile(r"select \d+ card|tap and hold|view its details|hold the card")
# Menu de discard en plein combat : la consigne « … to Discard » s'affiche en haut d'ecran.
# Les lignes d'effet qui disent « Discard 1 random card » sont dans le corps des cartes :
# elles ne classent pas l'ecran.
DISCARD_PROMPT_RE = re.compile(r"\bdiscard\w*\b")
# Libellés d'interface : enseignes de boutique, boutons, menus. Ce ne sont jamais des noms
# de carte — les encoder en carte produisait des cadres rouges sur « Meditation » ou
# « Remove Card ». Comparaison en phrase entiere : un effet qui ecrit « Remove 1 buff »
# reste un effet de carte.
UI_LABELS = frozenset({
    "remove", "remove card", "remove cards", "skip", "meditation", "training", "shop",
    "buy", "sell", "upgrade", "enhance", "craft", "continue", "confirm", "cancel", "back",
    "leave", "exit", "gold", "free", "remaining", "on sale", "discard", "hand", "end turn",
    "inventory", "party", "deck", "details", "new", "select", "choose",
    "duplicate", "duplicate card", "duplicate cards", "copy", "copy card", "clone",
})
# Textes d'autres fenetres pouvant se trouver sur la zone capturee (Explorateur, bureau).
SHELL_LABELS = frozenset({"bureau", "nouveau", "nouveau dossier", "python file", "png file",
                          "file explorer", "explorer", "desktop", "file", "dossier",
                          "new folder", "this pc", "quick access"})
# Ce que l'overlay peint lui-meme. Le jeu n'ecrit jamais ces mots-la : les relire dans une
# capture d'ecran, c'est l'overlay qui se lit lui-meme (et qui se met a encadrer ses propres
# etiquettes, y compris hors du jeu). Les formes francaises restent acceptees : une capture
# prise avec une version precedente de l'overlay les contient encore. Le jeu, lui, ecrit
# « Epiphany: Vytor » : seuls les mots qui ne peuvent pas commencer une ligne du jeu sont ici.
OWN_LABEL_RE = re.compile(
    r"^(to remove|off build|in build|a supprimer|hors build|duplicate x\d|to duplicate"
    r"|epiphanie prevue|epiphanie \w+ prevue"
    r"|epiphany (planned|other|unclear))\b"
)


def _shop_noise(text: str) -> bool:
    """Prix, compteurs et enseignes de la boutique : alignes sous les cartes, ils ne sont
    pas le contenu d'une carte et allongent les cadres jusqu'en bas d'ecran s'ils sont
    absorbés dans la colonne d'une carte."""
    return bool(SHOP_NOISE_RE.match(normalize(text)))


def _ui_label(text: str) -> bool:
    """Ce bloc est un libellé d'interface, pas le contenu d'une carte ?

    Boutons (« Remove », « Skip »), enseignes (« Meditation », « Training »), consignes
    affichees par le jeu, et textes des autres fenetres passant sur la zone capturee.
    La comparaison porte sur la ligne entiere : « Remove 1 buff » reste un effet de carte.
    """
    key = normalize(text)
    if not key:
        return True
    if key in UI_LABELS or key in SHELL_LABELS:
        return True
    return bool(SCREEN_PROMPT_RE.search(key))


def _word_tokens(text: str) -> list[str]:
    return [token for token in text.split() if len(token) >= 2]


DIGITS_RE = re.compile(r"\d+")


def _word_key(text: str) -> str:
    """Cle de comparaison d'une ligne de bonus : ses mots, sans ses chiffres.

    Le jeu affiche ses propres valeurs (le catalogue dit « 60 % Damage », la carte posee
    « 67 % Damage ») : un bonus doit donc se reconnaitre a ses mots, pas a ses nombres.
    """
    return " ".join(token for token in normalize(DIGITS_RE.sub(" ", text)).split() if token)


@dataclass
class CardHit:
    """Une carte posee a l'ecran, identifiee comme appartenant au build."""

    entry: Entry
    region: Region
    score: float
    via: str                     # "name" (titre lu) ou "text" (texte d'effet)
    matched_text: str
    snapped: bool = False        # zone = cadre de carte calibre (pas la boite de texte)
    blocks: list = field(default_factory=list)
    epiphany_state: str = ""     # "prevue" / "autre" / "normale" / "" (indeterminable)
    epiphany_variant: int = 0    # variante d'epiphanie reconnue a l'ecran
    epiphany_name: str = ""      # nom du dieu lu sur l'ecran (« Epiphany: Vytor »)
    planned_variant: int = 0     # variante prevue par le build (0 = carte de base)
    planned_lines: list = field(default_factory=list)  # texte d'effet prevu, rappele si besoin
    epiphany_bonus_seen: str = ""  # ligne de bonus reellement posee sur la carte
    planned_bonus: list = field(default_factory=list)  # bonus attendu par le build
    owners: list = field(default_factory=list)  # objet : tous les personnages du build qui l'equipent

    @property
    def color(self) -> tuple[int, int, int]:
        return self._color

    @color.setter
    def color(self, value: tuple[int, int, int]) -> None:
        self._color = value

    @property
    def badge(self) -> str:
        """Symbole pose sur le cadre : ✓ = l'epiphanie posee est bien celle du build,
        ✗ = ce n'est pas la bonne, etoile = carte prioritaire du build,
        losange = objet/relique equipe."""
        if self.epiphany_state == "prevue":
            return "check"
        if self.epiphany_state == "autre":
            return "cross"
        if getattr(self.entry, "type", "") == "relic":
            return "diamond"
        if self.planned_variant or getattr(self.entry, "priority", 0):
            return "star"
        return ""

    def label(self) -> str:
        """Etiquette de la carte, volontairement courte : le verdict d'epiphanie est dit
        par le symbole pose sur le cadre (✓ / ✗) et par le poids du cadre. Le detail
        (bonus pose vs bonus attendu) est ecrit dans le journal, pas par-dessus le jeu."""
        parts = [self.entry.name]
        if getattr(self.entry, "type", "") == "relic":
            # un objet doit indiquer a qui il est destine — a TOUS ceux du build qui
            # l'equipent (Crown of Corruption : Rossweisse et Dahlia), pas au premier lu
            owners = self.owners or [self.entry.character]
            slot = SLOT_WORDS.get(getattr(self.entry, "equip_slot", ""), "")
            parts.append(f"{slot} → {' / '.join(owners)}".strip())
        elif getattr(self.entry, "copies", 1) > 1:
            parts.append(f"x{self.entry.copies}")
        return "  ".join(parts)

    @property
    def verdict(self) -> str:
        """Ligne de journal : ce qui a fait dire ✓ ou ✗ (les details restent hors ecran)."""
        if self.epiphany_state == "prevue":
            return f"epiphany PLANNED: bonus {self.epiphany_bonus_seen}"
        if self.epiphany_state == "autre":
            attendu = " / ".join(self.planned_bonus) or f"variant {self.planned_variant}"
            pose = self.epiphany_bonus_seen or f"variant {self.epiphany_variant}"
            return f"epiphany OTHER: played {pose} / expected {attendu}"
        if self.planned_bonus or self.planned_variant:
            attendu = " / ".join(self.planned_bonus) or f"variant {self.planned_variant}"
            return f"epiphany UNCLEAR: expected {attendu}"
        return ""


@dataclass
class OffOffer:
    """Une carte proposee a l'ecran qui n'appartient pas au build : carte a supprimer."""

    region: Region
    label_guess: str = ""      # titre tel que l'OCR l'a lu, quand il est lisible
    score_near: float = 0.0    # ressemblance maximale avec le build (0 = hors build sur)


def _offer_title_guess(group) -> str:
    for block in sorted(group, key=lambda b: (b.y, b.x)):
        if _title_like(block.text) and not _ui_label(block.text) and 3 <= len(block.text) <= 40:
            return block.text.strip()
    return ""


def _bbox(blocks) -> Region:
    x0 = min(b.x for b in blocks)
    y0 = min(b.y for b in blocks)
    x1 = max(b.right for b in blocks)
    y1 = max(b.bottom for b in blocks)
    return Region(x0, y0, x1 - x0, y1 - y0)


def cluster_blocks(blocks, image_width: int, max_gap_x: int = 110, max_gap_y: int = 150,
                   wide_ratio: float = 0.45, frame_height: int | None = None) -> list[list]:
    """Regroupe les blocs OCR qui appartiennent a la meme carte.

    Les grilles de cartes sont alignees en colonnes : on forme d'abord les colonnes
    (centres horizontaux proches), puis on coupe une colonne quand l'ecart vertical
    est trop grand (changement de rangee). Les tres larges lignes d'instruction de
    l'ecran sont ecartees pour ne pas coller toutes les cartes entre elles.

    Avec `frame_height`, la coupe se juge sur la hauteur d'une carte : le milieu d'une
    carte est illustre, donc le trou entre son titre et son texte d'effet depasse
    largement un interligne — sans cela une carte est coupee en deux (titre d'un cote,
    effet de l'autre) et l'effet apparie une autre carte du build.
    """
    usable = [b for b in blocks if b.w < image_width * wide_ratio]
    if not usable:
        return []

    columns: list[list] = []  # chaque colonne: [centre_courant, [blocs]]
    for block in sorted(usable, key=lambda b: b.x + b.w / 2):
        center = block.x + block.w / 2.0
        if columns and abs(center - columns[-1][0]) <= max_gap_x:
            anchor, items = columns[-1]
            items.append(block)
            columns[-1] = [(anchor * (len(items) - 1) + center) / len(items), items]
        else:
            columns.append([center, [block]])

    groups: list[list] = []
    for _, items in columns:
        card_span = None
        if frame_height:
            card_span = min(0.62 * frame_height, 2.3 * max(b.w for b in items))
        current: list = []
        last_center: float | None = None
        for block in sorted(items, key=lambda b: b.y + b.h / 2):
            center = block.y + block.h / 2.0
            if current and last_center is not None:
                gap = block.y - _bottom(current)
                if card_span is None:
                    cut = gap > max_gap_y
                else:
                    span = block.bottom - min(b.y for b in current)
                    cut = span > card_span or gap > max(max_gap_y, 0.5 * card_span)
                if cut:
                    groups.append(current)
                    current = []
            current.append(block)
            last_center = center
        if current:
            groups.append(current)
    return groups


def _bottom(blocks) -> int:
    return max(b.bottom for b in blocks)


def _epiphany_variants(entry: Entry) -> list[tuple[int, str, list[str], set[str], set[str]]]:
    """Variantes d'epiphanie pretes a comparer : (variante, texte, lignes, chiffres, chiffres propres).

    Variante 0 = carte de base (pas encore epiphanisee). Une carte dont on ne connait
    qu'une seule variante n'a rien a differencier : liste vide.
    « chiffres propres » = valeurs numeriques qui n'appartiennent qu'a cette variante :
    ce sont souvent les seuls indices qui separent deux epiphanies au texte quasi identique.
    """
    variants: list[tuple[int, str, list[str]]] = []
    for number, lines in (getattr(entry, "epiphany_options", None) or {}).items():
        try:
            index = int(number)
        except (TypeError, ValueError):
            continue
        joined = normalize(" ".join(lines))
        if len(joined) < 8:
            continue
        kept = [normalize(line) for line in lines if len(normalize(line)) >= 5]
        variants.append((index, joined, kept))
    if not variants:
        return []
    seen = Counter()
    for _, joined, _ in variants:
        seen.update(set(NUMBER_RE.findall(joined)))
    out: list[tuple[int, str, list[str], set[str], set[str]]] = []
    for index, joined, lines in variants:
        numbers = set(NUMBER_RE.findall(joined))
        out.append((index, joined, lines, numbers, {n for n in numbers if seen[n] == 1}))
    return out


def _seen_epiphany_name(raw: str) -> str:
    """Nom d'epiphanie affiche par le jeu (« Epiphany: Vytor »), si l'OCR est sur.

    Le site ne rattache pas une variante a un nom : on ne retient que les noms connus,
    pour ne pas inventier du bruit d'OCR.
    """
    found = EPIPHANY_LABEL_RE.search(raw)
    if not found:
        return ""
    word = normalize(found.group(1))
    if len(word) < 4:
        return ""
    for name in KNOWN_EPIPHANY_NAMES:
        if fuzz.ratio(word, name) >= 82:
            return name.capitalize()
    return ""


class Matcher:
    def __init__(self, deck: Deck, threshold: float = 78.0, expand: tuple[int, int, int, int] = (0, 0, 0, 0),
                 name_threshold: float = 92.0, epiphany_min_score: float = 60.0,
                 epiphany_lead: float = 6.0, known_bonuses: list[str] | None = None,
                 bonus_threshold: float = 90.0, variant_lead: float = 0.12) -> None:
        self.deck = deck
        self.threshold = float(threshold)
        # Le nom est imprime sur la carte : on l'exige presque exact. Un seuil bas fait
        # surligner une carte voisine (ex. « Protect Me » pris pour « Protect Us »).
        self.name_threshold = max(float(threshold), float(name_threshold))
        # Une epiphanie ne se reconnait qu'a son texte d'effet (le nom ne change pas) :
        # il faut un score solide ET une avance nette sur la variante la plus proche.
        self.epiphany_min_score = float(epiphany_min_score)
        self.epiphany_lead = float(epiphany_lead)
        self.expand = tuple(int(v) for v in expand)  # (gauche, haut, droite, bas)
        self._names: list[tuple[str, Entry]] = []
        self._texts: list[tuple[str, Entry]] = []
        self._epiphanies: dict[int, list[tuple[int, str, list[str], set[str]]]] = {}
        for entry in deck.entries:
            for key in entry.keys():
                self._names.append((key, entry))
            for line in entry.text:
                key = normalize(line)
                # trop court = trop de faux positifs ; un objet n'est reconnu par son effet
                # que sur une ligne longue (« Decrease max HP by 10 % » ressemble a une carte)
                if len(key) >= (24 if entry.type == "relic" else 8):
                    self._texts.append((key, entry))
            self._epiphanies[id(entry)] = _epiphany_variants(entry)
        # Lignes de bonus du catalogue (les « sparks ») : elles permettent de dire
        # « l'ecran pose une AUTRE epiphanie que celle du build » sans deviner laquelle.
        self.bonus_threshold = float(bonus_threshold)
        self.variant_lead = float(variant_lead)
        self.screen_epiphany = ""
        self.last_offers: list[OffOffer] = []   # cartes poseees hors build (a supprimer)
        self.last_remove_screen = False          # l'ecran apparu etait le menu « Remove card »
        self.last_duplicate_screen = False       # l'ecran apparu etait le menu « Duplicate »
        # objet -> personnages du build qui l'equipent, dans l'ordre de l'equipe
        self._owners: dict[str, list[str]] = {}
        for entry in deck.entries:
            if entry.type == "relic":
                owners = self._owners.setdefault(normalize(entry.name or entry.id), [])
                if entry.character not in owners:
                    owners.append(entry.character)
        self.last_screen_kind = ""               # « combat » / « boutique » / « choix »
        self._bonuses: list[tuple[str, str]] = []
        for line in (known_bonuses or []):
            text = " ".join(str(line).split())
            key = _word_key(text)
            if len(key.split()) >= 2 and len(key) >= 8:
                self._bonuses.append((key, text))

    # ---- lignes de bonus --------------------------------------------------
    def _match_bonus(self, wanted: str, lines: list[str]) -> tuple[float, str]:
        """Score (0..100) de reconnaissance d'une ligne de bonus du build dans les lignes lues."""
        key = _word_key(wanted)
        words = len(key.split())
        if words < 2:
            return 0.0, ""
        best, best_line = 0.0, ""
        for line in lines:
            sample = _word_key(line)
            seen = len(sample.split())
            if seen < words or seen > words + 3:
                continue  # « Draw 1 » lu a l'interieur d'une phrase d'effet n'est pas le bonus
            score = max(fuzz.token_set_ratio(key, sample), fuzz.token_sort_ratio(key, sample))
            if score >= 92 and words <= 3 and seen <= words + 1:
                score = 100.0  # une ligne courte et identique mot pour mot
            if score > best:
                best, best_line = float(score), line
        return best, best_line

    def _other_known_bonus(self, lines: list[str], planned: list[str]) -> str:
        """Un bonus du catalogue, different de ceux du build, reellement pose sur la carte."""
        forbidden = {_word_key(value) for value in planned}
        best_key, best_length = "", 0
        for key, text in self._bonuses:
            if key in forbidden:
                continue
            score, _line = self._match_bonus(text, lines)
            if score < self.bonus_threshold:
                continue
            if len(key) > best_length:  # la lecture la plus precise l'emporte
                best_key, best_length = text, len(key)
        return best_key

    # ---- signaux ---------------------------------------------------------
    def name_score(self, text: str) -> tuple[Entry | None, float]:
        key = normalize(text)
        if len(key) < 6:  # 'he', '04'... : trop court pour etre significatif
            return None, 0.0
        best: Entry | None = None
        best_score = 0.0
        for candidate, entry in self._names:
            score = fuzz.token_set_ratio(candidate, key)
            if len(key) >= max(6, len(candidate) - 4):
                # partial_ratio n'est utile que si le texte reconnu couvre le nom attendu
                score = max(score, fuzz.partial_ratio(candidate, key))
            strict = fuzz.ratio(candidate, key)
            if strict >= 88:
                # Un nom lu lettre a lettre (« Flametpuch » pour « Flametouch ») est plus
                # fiable qu'un recouvrement de mots : « Protect Me » et « Protect Us »
                # partagent un mot mais different vraiment.
                score = min(100.0, max(score, strict + 8.0))
            if score > best_score:
                best, best_score = entry, float(score)
        return best, best_score

    def text_score(self, text: str) -> tuple[Entry | None, float]:
        key = normalize(text)
        if len(key) < 8:
            return None, 0.0
        scores: dict[int, list[float]] = {}
        for candidate, entry in self._texts:
            score = fuzz.token_set_ratio(candidate, key)
            scores.setdefault(id(entry), []).append(float(score))
        if not scores:
            return None, 0.0
        # moyenne des 2 meilleures lignes d'effet : un seul segment commun ne suffit pas
        best_entry: Entry | None = None
        best_score = 0.0
        by_entry = {id(e): e for _, e in self._texts}
        for key_id, values in scores.items():
            values.sort(reverse=True)
            combined = sum(values[:2]) / min(2, len(values))
            if combined > best_score:
                best_score = combined
                best_entry = by_entry[key_id]
        return best_entry, best_score

    # ---- epiphanies ------------------------------------------------------
    @staticmethod
    def _line_best_score(line: str, samples: list[str]) -> float:
        """Score de recouvrement d'une ligne d'effet du catalogue sur les lignes lues a l'ecran.

        L'ecran du jeu coupe les effets sur plusieurs lignes et ajoute des lignes que le
        catalogue ne connait pas : chaque ligne attendue est donc comparee a CHAQUE ligne
        OCR (et au bloc recolle, par l'appelant), et on garde la meilleure lecture.
        Seuls des comparaisons « plein texte » : WRatio et token_set_ratio sont ecartes,
        ils annoncent 100 des qu'un fragment (« 1 Melting ») est un sous-ensemble de la
        ligne attendue — ce qui ne distingue plus deux variantes d'une meme carte.
        """
        best = 0.0
        for sample in samples:
            score = max(fuzz.token_ratio(line, sample), fuzz.ratio(line, sample))
            if score > best:
                best = score
        return best

    @staticmethod
    def _token_in(token: str, sample: str) -> bool:
        if re.search(rf"\b{re.escape(token)}\b", sample):
            return True
        # mot casse par l'OCR (« Attacn ») : rapprochement lettre a lettre, mais seulement
        # sur des mots de meme taille (sinon « at » se croirait vu dans « attack »).
        for word in sample.split():
            if len(word) >= 4 and fuzz.ratio(token, word) >= 88:
                return True
        return False

    def _variant_agreement(self, variant: tuple, samples: list[str]) -> tuple[float, float]:
        """(score, couverture) d'une variante face a toutes les lignes lues.

        score = moyenne des deux lignes d'effet les mieux reconnues + boni de chiffres.
        La couverture (part des mots entiers de l'effet retrouves a l'ecran) est le seul
        signal qui ne sature pas : les ratios flous annoncent 100 des qu'un fragment lu
        (« 1 Melting », « Damage ») est un sous-ensemble du texte attendu.
        """
        _, joined, lines, numbers, unique = variant
        values = sorted((self._line_best_score(line, samples) for line in lines), reverse=True)
        if not values:
            return 0.0, 0.0
        line_score = values[0] if len(values) == 1 else (values[0] + values[1]) / 2.0
        score = line_score
        sample_numbers = set(NUMBER_RE.findall(" ".join(samples)))
        if numbers and sample_numbers:
            # Les chiffres lus a l'ecran comptent : presence simple (aucune penalite
            # quand l'OCR les rate, sinon toutes les variantes seraient decalees).
            score += 10.0 * sum(1 for token in numbers if token in sample_numbers) / len(numbers)
            if unique:
                score += 10.0 * sum(1 for token in unique if token in sample_numbers) / len(unique)
        wanted = set(_word_tokens(joined))
        if wanted:
            found = 0
            for token in wanted:
                if any(self._token_in(token, sample) for sample in samples):
                    found += 1
            coverage = found / len(wanted)
            score += 30.0 * coverage  # l'essentiel des mots de l'effet est-il a l'ecran ?
            return score, coverage
        return score, 0.0

    def _planned_variant(self, entry: Entry):
        """Variante prevue par le build, prete a comparer (texte du catalogue,
        ou texte importe dans le build si le catalogue ne la connait pas)."""
        planned = int(entry.epiphany_variant or 0)
        options = self._epiphanies.get(id(entry)) or []
        variant = next((v for v in options if v[0] == planned), None)
        if variant is not None:
            return variant
        joined = normalize(" ".join(entry.text))
        if planned and len(joined) >= 8:
            lines = [normalize(line) for line in entry.text if len(normalize(line)) >= 5]
            return (planned, joined, lines, set(NUMBER_RE.findall(joined)), set())
        return None

    def planned_match(self, entry: Entry, samples: list[str]) -> float:
        """Score (0..100+) entre le texte lu a l'ecran et l'epiphanie PREVUE par le build :
        comparaison directe, base sur les mots entiers de l'effet attendu."""
        variant = self._planned_variant(entry)
        if variant is None:
            return 0.0
        score, _ = self._variant_agreement(variant, samples)
        return score

    def epiphany_choice(self, entry: Entry, samples: list[str]) -> tuple[int | None, float, float]:
        """De quelle epiphanie il s'agit a l'ecran : (variante, meilleur score, score suivant).

        Echantillon = TOUTES les lignes OCR de la carte. Le nom de la carte est identique
        pour toutes ses epiphanies : seul le texte d'effet les distingue. Aucun choix n'est
        rendu si les variantes se ressemblent trop (le surlignage normal est conserve).
        """
        options = self._epiphanies.get(id(entry)) or []
        samples = [key for key in (normalize(sample) for sample in samples) if len(key) >= 4]
        joined = " ".join(samples)
        if not options or len(joined) < 12:
            return None, 0.0, 0.0
        scores: list[tuple[float, int]] = []
        for variant in options:
            score, _coverage = self._variant_agreement(variant, samples)
            scores.append((max(0.0, score), variant[0]))
        scores.sort(reverse=True)
        best_score, best_number = scores[0]
        runner_up = scores[1][0] if len(scores) > 1 else 0.0
        if best_score < self.epiphany_min_score or best_score - runner_up < self.epiphany_lead:
            return None, float(best_score), float(runner_up)
        return best_number, float(best_score), float(runner_up)

    def _classify_epiphany(self, hit: CardHit, group, blocks) -> None:
        """Pose l'etat d'epiphanie du hit : prevue par le build, autre epiphanie, indeterminee."""
        entry = hit.entry
        planned = int(entry.epiphany_variant or 0)
        hit.planned_variant = planned
        hit.planned_bonus = list(getattr(entry, "epiphany_bonus", []) or [])
        if not (getattr(entry, "epiphany_options", None) or hit.planned_bonus):
            return
        sample_blocks = list(group)
        reach = hit.region.bottom + max(140, int(0.9 * hit.region.h))
        for block in blocks:
            if any(block is other for other in sample_blocks):
                continue
            block_region = Region(block.x, block.y, block.w, block.h)
            if block_region.overlaps(hit.region, 0.5):
                sample_blocks.append(block)  # le corps de la carte etait dans un autre groupe
            elif (block_region.y >= hit.region.y and block_region.bottom <= reach
                  and _same_column(hit.region, block_region, 0.5)):
                # l'ecran d'epiphanie imprime « Epiphany: Vytor » sous la carte proposee
                sample_blocks.append(block)
        raw = " ".join(b.text for b in sample_blocks)
        hit.epiphany_name = self.screen_epiphany or _seen_epiphany_name(raw)
        # Dieu d'epiphanie affiche a l'ecran (« Epiphany: Vytor ») contre celui que le
        # build prevu (epiphany_god du deck importe de cznmetadecks). S'ils different,
        # l'epiphanie posee n'est pas celle du build : le texte du bonus ne le trahira
        # pas (les variantes d'une carte partagent ses mots), mais le dieu lu le dit.
        screen_god = normalize(self.screen_epiphany)
        planned_god = normalize(getattr(entry, "epiphany_god", "") or "")
        god_mismatch = bool(screen_god and planned_god and screen_god != planned_god)
        lines = [b.text for b in sample_blocks]
        samples = [key for key in (normalize(b.text) for b in sample_blocks) if len(key) >= 4]
        # 1) LA ligne de bonus accordee par le spark (« Reduce Cost of this card by 1 ») :
        #    c'est la seule information qui distingue deux epiphanies d'une meme carte a
        #    l'ecran, et le build la connait (le site enregistre le spark de chaque copie).
        #    Comparaison mot a mot, chiffres exclus : le jeu affiche ses propres valeurs
        #    (le catalogue dit 60 %, la carte posee affiche 67 %).
        if hit.planned_bonus:
            best_seen, best_bonus = 0.0, ""
            for wanted in hit.planned_bonus:
                score, _line = self._match_bonus(wanted, lines)
                if score > best_seen:
                    best_seen, best_bonus = score, wanted
            if best_seen >= self.bonus_threshold:
                hit.epiphany_state = "prevue"
                hit.epiphany_variant = planned
                hit.epiphany_bonus_seen = best_bonus
                return
            if god_mismatch:
                # Le dieu affiche a l'ecran n'est pas celui prevu par le build : ce n'est
                # pas l'epiphanie du build, meme si aucun autre bonus connu ne se lit.
                hit.epiphany_state = "autre"
                hit.epiphany_bonus_seen = f"epiphany {self.screen_epiphany}"
                return
            other = self._other_known_bonus(lines, hit.planned_bonus)
            if other:
                hit.epiphany_state = "autre"
                hit.epiphany_bonus_seen = other
                return
            # Ni le bonus prevu ni un autre bonus connu : le texte d'effet seul ne suffit
            # pas a designer une epiphanie (les variantes d'une carte partagent ses mots).
            return
        # 2) a defaut de bonus enregistre : comparaison avec la variante prevue, seulement
        #    si elle domine vraiment les autres variantes. Sans cette avance, les trois
        #    offres d'un ecran d'epiphanie seraient toutes declarees « prevues » : elles
        #    partagent le meme corps d'effet et ne different que par leur bonus.
        variants = self._epiphanies.get(id(entry)) or []
        covs: dict[int, float] = {}
        for variant in variants:
            covs[variant[0]] = self._variant_agreement(variant, samples)[1]
        if planned and covs:
            hit.planned_lines = list((getattr(entry, "epiphany_options", None) or {}).get(str(planned), []))
            planned_cov = covs.get(planned, 0.0)
            rivals = [cov for number, cov in covs.items() if number != planned]
            lead = max(rivals) if rivals else 0.0
            if planned_cov >= 0.55 and planned_cov >= lead + self.variant_lead and not god_mismatch:
                hit.epiphany_state = "prevue"
                hit.epiphany_variant = planned
                return
        # 2) sinon, une AUTRE variante clairement mieux lue que la prevue ? (couverture
        #    netement superieure, et aucune autre variante ne fait aussi bien : sinon on
        #    ne designe rien au hasard)
        if planned and covs:
            planned_cov = covs.get(planned, 0.0)
            better = [number for number, cov in covs.items()
                      if number != planned and cov >= 0.6 and cov >= planned_cov + 0.2]
            if better:
                top_cov = max(covs[number] for number in better)
                tied = [number for number in better if covs[number] >= top_cov - 0.05]
                if len(tied) == 1:
                    hit.epiphany_state = "autre"
                    hit.epiphany_variant = tied[0]
                    return
        # 3) sinon identification de la variante posee (ratio + avance nette)
        number, best_score, runner_up = self.epiphany_choice(entry, samples)
        if number is None:
            return
        hit.epiphany_variant = number
        if number == planned:
            # Si le dieu affiche a l'ecran differe du dieu prevu par le build, ce n'est
            # pas l'epiphanie du build meme si le texte de la variante correspond.
            hit.epiphany_state = "autre" if god_mismatch else "prevue"
        elif number == 0:
            hit.epiphany_state = "normale"  # carte posee sans epiphanie : rien a signaler
        else:
            hit.epiphany_state = "autre"

    # ---- decision --------------------------------------------------------
    # Hauteur d'une carte du jeu ~ 2,2 x largeur du corps de texte (titre + effet).
    CARD_ASPECT = 2.2

    def _card_region(self, name_block, group, frame_height: int, entry: "Entry | None" = None) -> Region:
        """Etend la zone du nom vers le corps de la carte (texte d'effet aligne dessous).

        L'extension est bornee a une vraie hauteur de carte : sans cette borne un titre
        seul engendrait un cadre de 400 px sur du vide.
        """
        limit = int(0.62 * frame_height)
        selected = [name_block]
        for block in group:
            if block is name_block:
                continue
            # Le nom d'une AUTRE carte (rangee voisine absorbee dans le meme groupe
            # colonne) ne fait pas partie du corps de celle-ci : le laisser gonflait le
            # cadre jusqu'a la rangee du dessous, et ce cadre deformait la rangee
            # d'en dessous (les titres mal places partaient « dans tous les sens »).
            if _title_like(block.text):
                continue
            # Un nom court (moins de 6 caracteres, ex. « Mend ») n'est ni « titre-like »
            # pour _title_like ni reconnu par name_score (qui exige 6 caracteres) : il
            # passait a travers et gonflait le cadre de la rangee du dessus. On ecarte
            # donc tout bloc court, sans chiffre ni ponctuation, qui correspond nettement
            # au nom d'une AUTRE carte du build. Les lignes d'effet (chiffres,
            # ponctuation, ou texte long) ne sont jamais echos et restent au cadre.
            if entry is not None:
                key = normalize(block.text)
                short_name = (4 <= len(key) <= 34 and not any(c.isdigit() for c in key)
                              and not any(c in block.text for c in ",.;"))
                if short_name and any(
                    other is not entry and fuzz.ratio(candidate, key) >= self.name_threshold
                    for candidate, other in self._names
                ):
                    continue
            overlap = min(name_block.right, block.right) - max(name_block.x, block.x)
            narrow = min(name_block.w, block.w)
            aligned = narrow > 0 and overlap >= 0.4 * narrow
            below = block.y >= name_block.y - 10
            near = block.y <= name_block.y + limit
            if aligned and below and near:
                selected.append(block)
        region = _bbox(selected)
        body_width = max(block.w for block in selected)
        wanted = min(limit, max(int(Matcher.CARD_ASPECT * body_width), int(0.30 * frame_height)))
        if len(selected) >= 2:
            # Le corps de la carte est reellement lu : on s'arrete a sa derniere ligne,
            # augmentee de la bordure. Poursuire au « ratio de carte » inventerait une
            # hauteur et le cadre descendrait dans les prix de la boutique ou hors de
            # l'ecran (le decalage constate sur les captures).
            line = sorted(block.h for block in selected)[len(selected) // 2]
            bottom = min(region.bottom + int(min(64, max(12, 2.0 * line))), frame_height)
            return Region(region.x, region.y, region.w, bottom - region.y)
        if region.h < wanted:
            bottom = min(name_block.y + wanted, frame_height)
            region = Region(region.x, region.y, region.w, max(region.h, bottom - region.y))
        return region

    # ---- cartes hors build (« a supprimer ») -------------------------------
    def _near_miss(self, group, names_only: bool = False) -> tuple[float, str]:
        """Ressemblance maximale d'un groupe non apparie avec le build.

        Un groupe peut etre une carte du build dont l'OCR a rate le titre ET l'effet :
        la marquer « a supprimer » serait un contre-conseil. On ecarte du marquage tout
        groupe qui ressemble encore de pres a une carte du build (nom, effet ou bonus).

        `names_only` (menu « Remove card ») : les cartes du deck y partagent leurs lignes
        d'effet (« +30% Damage Amount » sur trois cartes differentes). Juger sur l'effet
        effacait tout le marquage ; la, seul un titre qui se lit comme un nom du build
        protege la carte.
        """
        best, best_key = 0.0, ""
        lines = [b.text for b in group]
        for text in lines:
            _, score = self.name_score(text)
            if score > best:
                best, best_key = float(score), text[:30]
            if names_only:
                continue
            _, score = self.text_score(text)
            if score > best:
                best, best_key = float(score), text[:30]
        if names_only:
            return best, best_key
        joined = " ".join(lines)
        _, score = self.text_score(joined)
        if score > best:
            best, best_key = float(score), joined[:30]
        for bonus_key, bonus_text in self._bonuses:
            score, _line = self._match_bonus(bonus_text, lines)
            if score > best:
                best, best_key = float(score), bonus_key
        return best, best_key

    def _looks_like_offer(self, group, frame_height: int, image_width: int) -> bool:
        """Le groupe a-t-il la forme d'une carte proposee (et non un texte d'interface) ?

        Une offre possede au moins un titre et un effet : assez de blocs, une empreinte
        verticale (la carte est plus haute que large), une largeur de carte, et son titre
        imprime en haut du bloc. Les libellés d'interface sont ecartes avant tout le reste :
        une entree de menu (« Meditation », « Remove Card ») n'est pas une carte.
        """
        if len(group) < 2:
            return False
        texts = [b.text for b in group]
        if any(_ui_label(text) for text in texts):
            return False
        region = _bbox(group)
        if region.h < 0.16 * frame_height or region.w > 0.45 * image_width:
            return False
        if region.w < 0.055 * image_width:
            return False  # colonne trop etrope : suite de chiffres ou de menus alignes
        if region.h < 1.2 * region.w:
            return False  # une carte est plus haute que large : pas une banniere horizontale
        words = sum(len(str(text).split()) for text in texts)
        if words < 4:
            return False
        title = None
        for block in sorted(group, key=lambda b: (b.y, b.x)):
            if _title_like(block.text) and not _ui_label(block.text):
                title = block
                break
        if title is None:
            return words >= 8 and any(NUMBER_RE.search(str(text)) for text in texts)
        if title.bottom >= region.bottom - 4:
            return False  # rien sous le titre : une ligne de menu, pas une carte
        return True

    def _collect_offers(self, unmatched, hits: list[CardHit], image_width: int,
                        frame_height: int, remove_screen: bool = False) -> list[OffOffer]:
        """Les cartes poseees a l'ecran qui ne sont pas dans le build : a supprimer.

        `remove_screen` : sur le menu « Select 1 card(s) to Remove », le jeu montre les
        cartes DU DECK. N'y effacer le rouge que devant la moindre ressemblance laissait cet
        ecran totalement vierge (les cartes du deck ressemblent toutes a celles du build) :
        le doute n'est plus admis que si le titre se lit vraiment comme une carte du build.
        """
        offers: list[OffOffer] = []
        uncertain = (self.name_threshold - 3.0) if remove_screen \
            else min(self.name_threshold, self.threshold) - 6.0
        for group in unmatched:
            if not self._looks_like_offer(group, frame_height, image_width):
                continue
            near, _why = self._near_miss(group, names_only=remove_screen)
            if near >= uncertain:
                continue  # peut-etre une carte du build mal lue : on ne conseille pas de la detruire
            region = _bbox(group).pad(10, 12, 10, 16).clamped(image_width, frame_height)
            if any(_overlap_ratio(region, hit.region) >= 0.2 for hit in hits):
                continue  # recouvre une carte deja identifiee : re-lecture, pas carte de plus
            offers.append(OffOffer(region=region, label_guess=_offer_title_guess(group), score_near=near))
        return offers

    def match_cluster(self, blocks, frame_height: int = 1080) -> CardHit | None:
        blocks = sorted(blocks, key=lambda b: (b.y, b.x))
        best: CardHit | None = None

        for index, block in enumerate(blocks):
            # Seuls les blocs qui ressemblent a un titre portent le nom du card : un texte
            # d'effets qui cite une autre carte ne doit pas devenir son nom.
            if index and not _title_like(block.text):
                continue
            entry, score = self.name_score(block.text)
            if entry and score >= self.name_threshold:
                region = self._card_region(block, blocks, frame_height, entry)
                hit = CardHit(entry, region, score, "name", block.text, blocks=[block])
                if best is None or hit.score > best.score:
                    best = hit

        joined = " ".join(b.text for b in blocks)
        entry, score = self.text_score(joined)
        if entry is None or score * 0.92 < self.threshold:
            return best
        if best is not None:
            # Un nom lisible sur la carte est plus sur qu'un texte d'effet : le texte
            # d'une carte peut ressembler a celui d'une autre (degats partages, mots-cles).
            if best.entry is entry:
                best.score = max(best.score, score * 0.92)
            return best
        return CardHit(entry, _bbox(blocks), score * 0.92, "text", joined[:120], blocks=blocks)

    def find(self, blocks, image_width: int, slots: list[Region] | None = None, image_height: int | None = None) -> list[CardHit]:
        """Retourne les cartes du build posee a l'ecran (une par zone detectee).

        Remplit aussi `self.last_offers` : les cartes poseees qui ne sont pas du build
        (les cartes a supprimer).
        """
        frame_height = image_height or (max(b.bottom for b in blocks) if blocks else 1080)
        self.last_offers = []
        self.last_remove_screen = is_remove_card_screen(blocks)
        self.last_duplicate_screen = is_duplicate_screen(blocks)
        # Le type d'ecran se decide sur la lecture complete, avant d'epurer les libellés :
        # ce sont justement ces libellés (« End Turn », « Remaining: », « … to Remove »)
        # qui le designent.
        self.last_screen_kind = screen_kind(blocks, frame_height)
        # Le titre d'epiphanie de l'ecran (« Epiphany: Caligo ») est commun aux trois
        # cartes proposees : ce n'est le texte d'aucune d'elles. Le laisser dans un groupe
        # elargissait le cadre de la carte du milieu et faisait recrachet le libelle comme
        # effet de carte.
        blocks, self.screen_epiphany = _split_epiphany_title(blocks)
        if self.last_screen_kind == "shop":
            blocks = [block for block in blocks if not _shop_noise(block.text)]
        # Boutons, enseignes et consignes ne sont le texte d'aucune carte : les laisser,
        # c'etait coller un cadre rouge sur « Remove Card » ou sur l'entree « Meditation »,
        # et coller leur ligne au corps d'une carte voisine.
        blocks = [block for block in blocks if not _ui_label(block.text)]

        leftovers: list = []
        candidates: list[tuple[list, Region]] = []
        if slots:
            groups: list[list] = [[] for _ in slots]
            for block in blocks:
                center_x, center_y = block.x + block.w / 2.0, block.y + block.h / 2.0
                for index, slot in enumerate(slots):
                    # centre dans la zone : tolerant aux cadres legerement decales
                    if slot.x <= center_x <= slot.right and slot.y <= center_y <= slot.bottom:
                        groups[index].append(block)
                        break
                else:
                    leftovers.append(block)
            accepted: list[tuple[list, Region]] = []
            for group, slot in zip(groups, slots):
                if len(group) < 2:
                    # Une vraie carte fournie offre au moins un titre ET un texte d'effet :
                    # un seul bloc (souvent le nom d'une carte voisine qui deborde sur la
                    # zone) ne suffit pas a poser un cadre calibre.
                    leftovers.extend(group)
                    continue
                accepted.append((group, slot))
            if len(accepted) * 3 < len(slots) * 2 or (self.screen_epiphany and len(accepted) != len(slots)):
                # Le profil calibre ne correspond pas a l'ecran montre : soit trop de cases
                # restent vides (ex. profil « grille-6 » pendant un ecran a 3 cartes), soit
                # l'ecran est un ecran d'epiphanie (etagette « Epiphany: … ») dont la
                # disposition n'est pas celle des grilles. S'y fier produirait des cadres
                # fantomes ou amputes : on repart en OCR seul pour ce cycle.
                slots = []
                leftovers = list(blocks)
            candidates = [(g, slot) for g, slot in accepted] if slots else []
        if not slots:
            candidates += [(g, None) for g in cluster_blocks(blocks, image_width, frame_height=frame_height)]
        elif leftovers:
            # un bloc hors zones qui chevauche une zone calibre valide est deja la
            # lecture d'une carte posee : il ne peut pas fonder une carte distincte
            active_slots = [slot for _, slot in candidates]
            leftovers = [b for b in leftovers
                         if not any(_in_slot(Region(b.x, b.y, b.w, b.h), slot) for slot in active_slots)]
            if leftovers:
                candidates += [(g, None) for g in cluster_blocks(leftovers, image_width, frame_height=frame_height)]

        def overlaps_any_slot(region: Region) -> bool:
            active = [s for _, s in candidates if s is not None]
            return any(_overlap_ratio(region, slot) >= 0.15 for slot in active)

        hits: list[CardHit] = []
        unmatched: list[list] = []
        for group, slot in candidates:
            hit = self.match_cluster(group, frame_height)
            if hit is None:
                unmatched.append(group)
                continue
            if slot is None and not hit.snapped and overlaps_any_slot(hit.region):
                # la zone de ce hit recouvre une carte deja cadre par une zone calibree :
                # c'est une re-lecture (titre imprime deux fois, cadran deprecie), pas une
                # carte de plus
                continue
            if slot is not None:
                # zone calibree = cadre reel de la carte : on surligne la carte entiere
                hit.region = slot
                hit.snapped = True
            elif not hit.snapped:
                # La zone est deja une carte estimee : seulement une marge, pas une extension.
                left, top, right, bottom = self.expand if hit.via == "name" else (12, 14, 12, 18)
                left, top = min(left, 20), min(top, 12)
                right, bottom = min(right, 20), min(bottom, 28)
                hit.region = hit.region.pad(left, top, right, bottom).clamped(image_width, frame_height)
            duplicate = _find_duplicate(hits, hit)
            if duplicate is not None:
                if hit.score > duplicate.score:
                    # garder le cadre le plus fiable : un cadre pose sur une zone calibree
                    # est plus juste qu'une estimation obtenue par le texte ; entre deux
                    # estimations, la carte reelle est l'ensemble des deux lectures
                    keep_snapped = duplicate.snapped and not hit.snapped
                    duplicate.score = max(duplicate.score, hit.score)
                    if not keep_snapped:
                        if duplicate.snapped:
                            hit.region = duplicate.region
                            hit.snapped = True
                        elif not hit.snapped:
                            hit.region = _union(duplicate.region, hit.region)
                        hits[hits.index(duplicate)] = hit
                continue
            hit.color = self.deck.color_for(hit.entry)
            hits.append(hit)
        # les titres mal lus (« Flalnetouch ») qui n'ont rien apparie sont rattaches a
        # l'hit de leur carte deja trouve : un seul cadre par carte, pas un cadre debraille
        _claim_stray_titles(hits, blocks, frame_height)
        _stretch_to_card_top(hits, blocks, frame_height)
        merged = _merge_same_card(hits, frame_height)
        _align_rows(merged, frame_height, blocks)
        ordered = sorted(merged, key=lambda h: (h.via != "text", h.score), reverse=True)
        kept: list[CardHit] = []
        for hit in ordered:
            if any(_overlap_ratio(hit.region, other.region) >= 0.45 for other in kept):
                # une carte ne peut pas etre deux cartes differentes : cette lecture est la
                # re-lecture du texte d'effets d'une voisine, pas une carte de plus
                continue
            kept.append(hit)
        if len(kept) != len(merged):
            merged = sorted(kept, key=lambda h: h.region.y)
        for hit in merged:
            # l'etat d'epiphanie se juge sur la zone finale de la carte (titre + effet)
            self._classify_epiphany(hit, hit.blocks, blocks)
        self.last_offers = self._collect_offers(unmatched, merged, image_width, frame_height,
                                                self.last_remove_screen)
        if slots:
            # Une carte hors-build posee sur une zone calibree cale son cadre sur la zone,
            # comme les cartes du build : sans cela son cadre, mesure sur le texte seul,
            # reste plus petit ou decale que la carte (« ne s'adapte pas autour de la
            # carte »). On ne cale que si le centre de l'offre tombe dans la zone ou que
            # l'offre la recouvre nettement, pour ne pas toucher une offre hors zones.
            for offer in self.last_offers:
                for slot in slots:
                    if _center_in(slot, offer.region) or _overlap_ratio(offer.region, slot) >= 0.3:
                        offer.region = slot
                        break
        for hit in merged:
            if hit.entry.type == "relic":
                hit.owners = list(self._owners.get(normalize(hit.entry.name or hit.entry.id),
                                                   [hit.entry.character]))
        return merged


def _split_epiphany_title(blocks):
    """Separe le libelle d'epiphanie de l'ecran (« Epiphany: Caligo ») des blocs de cartes."""
    kept: list = []
    god = ""
    for block in blocks:
        key = normalize(block.text)
        name = _seen_epiphany_name(key)
        if name and len(key) <= 28:
            god = god or name
            continue
        kept.append(block)
    return kept, god


def _same_row(a: Region, b: Region) -> bool:
    """Deux cadres de la meme rangee de cartes (elles sont posees côte a cote)."""
    overlap = min(a.bottom, b.bottom) - max(a.y, b.y)
    if overlap < 0.45 * min(a.h, b.h):
        return False
    distance = abs((a.x + a.w / 2.0) - (b.x + b.w / 2.0))
    return distance <= 1.8 * max(a.w, b.w)


def _align_rows(hits: list[CardHit], frame_height: int, blocks=()) -> None:
    """Met les cadres d'une meme rangee d'offres a la meme geometrie, mesuree sur le texte.

    Les offres d'un ecran (3 epiphanies, grille de recompense) sont des cartes jumelles
    posees côte a cote. L'OCR, lui, ne lit pas la meme partie de chaque carte, et la
    hauteur « ratio de carte » inventee par `_card_region` descend plus bas que la carte :
    les cadres d'une rangee finissent décalés les uns par rapport aux autres. La geometrie
    de la rangee est donc mesuree sur le texte reellement lu dans ses colonnes — titre le
    plus haut, derniere ligne d'effet la plus basse — puis etendue d'une marge
    proportionnelle a la largeur (la bordure de carte). Toute la rangee recoite la meme
    boite, centreée sur sa carte.
    """
    rows: list[list[CardHit]] = []
    for hit in sorted(hits, key=lambda h: h.region.y):
        if hit.snapped:
            continue  # une zone calibree est deja le cadre exact de la carte
        for row in rows:
            if _same_row(row[0].region, hit.region):
                row.append(hit)
                break
        else:
            rows.append([hit])
    for row in rows:
        if len(row) < 2:
            continue
        widths = sorted(hit.region.w for hit in row)
        if widths[-1] > 1.45 * widths[0]:
            continue  # largeurs trop differentes : ce ne sont pas des offres jumelles
        median = widths[len(widths) // 2]
        top_guess = min(hit.region.y for hit in row)
        left = min(hit.region.x for hit in row)
        right = max(hit.region.right for hit in row)
        # Plafond mesure sur la rangee elle-meme, pas sur la hauteur d'ecran : avec
        # 0,62 * frame_height il descendait jusqu'a la rangee du dessous et en
        # absorbait les titres, gonflant les cadres de la rangee du haut vers le bas
        # (et « dans tous les sens »). On s'arrete au bas des cadres de la rangee,
        # plus une marge proportionnelle a la largeur (la bordure de la carte).
        row_bottom = max(hit.region.bottom for hit in row)
        ceiling = row_bottom + int(0.25 * median)
        inside = [block for block in blocks
                  if top_guess - 20 <= block.y <= ceiling
                  and left <= block.x + block.w / 2.0 <= right]
        if inside:
            top = min(block.y for block in inside)
            bottom = max(block.bottom for block in inside)
            text_width = max(block.w for block in inside)
        else:
            top, bottom, text_width = top_guess, max(hit.region.bottom for hit in row), widths[-1]
        # largeur : une carte ne peut pas etre plus large que l'espace qui la separe de sa
        # voisine. Sans ce plafond, une etiquette large (ou un texte d'effet qui deborde)
        # elargit le cadre au-dela de la carte.
        centers = sorted(hit.region.x + hit.region.w / 2.0 for hit in row)
        gap = min(centers[index + 1] - centers[index] for index in range(len(centers) - 1))
        width = int(min(right - left, max(1.22 * text_width, median), 0.88 * gap))
        # marge = bordure de carte : proportionnelle a la hauteur d'une ligne de texte,
        # pas a la largeur de la rangee.
        line = sorted(block.h for block in inside)[len(inside) // 2] if inside else 24
        top = max(0, top - int(min(56, max(12, 1.25 * line))))
        bottom = min(frame_height, bottom + int(min(64, max(12, 1.6 * line))))
        if bottom - top > 0.72 * frame_height:
            bottom = top + int(0.72 * frame_height)
        for hit in row:
            center = hit.region.x + hit.region.w / 2.0
            x = max(0, int(center - width / 2.0))
            hit.region = Region(x, top, min(width, right - x), bottom - top)


def _center_in(region: Region, other: Region) -> bool:
    """Le centre de `other` tombe-t-il dans `region` ?"""
    cx, cy = other.x + other.w / 2.0, other.y + other.h / 2.0
    return region.x <= cx <= region.right and region.y <= cy <= region.bottom


def _in_slot(block_region: Region, slot: Region) -> bool:
    """Le bloc fait-il partie du contenu de cette zone calibree ?

    Comme dans `_classify_epiphany` : le bas d'une carte deborde parfois la zone calibre
    (marge verticale 140 px ou 90 % de la hauteur de zone) — ce n'est pas un bloc « hors
    zones » pour autant.
    """
    overlap = min(block_region.right, slot.right) - max(block_region.x, slot.x)
    if overlap <= 0 or overlap < 0.5 * min(block_region.w, slot.w):
        return False
    return block_region.bottom <= slot.bottom + max(140, int(0.9 * slot.h))


def _find_duplicate(hits: list[CardHit], hit: CardHit) -> CardHit | None:
    """Un hit precedent qui designe deja la meme carte.

    Un hit cale sur une zone calibree est une carte entiere : tout hit texte dont la
    boite chevauche ce cadre (ou dont le centre tombe dedans) est la meme carte lue
    une deuxieme fois. Sans ce controle, une carte recevait deux cadres decalés.
    """
    for other in hits:
        if _overlap_ratio(other.region, hit.region) >= 0.30:
            return other
        if other.snapped and _center_in(other.region, hit.region):
            return other
        if hit.snapped and _center_in(hit.region, other.region):
            return other
    return None


def is_remove_card_screen(blocks) -> bool:
    """L'ecran est-il le flux « Select 1 card(s) to Remove » (on DETRUIT une carte) ?

    Pas n'importe quel ecran contenant les mots « Remove Card » : dans la boutique, « Remove
    Card » est une entree de menu qu'on achete. Encadrer les cartes mises en vente comme
    « a supprimer » etait exactement le contre-sens reproche. Le flux de suppression, lui,
    ecrit sa consigne (« … to Remove ») et ses deux boutons « Remove » / « Skip ».
    """
    keys = [normalize(block.text) for block in blocks]
    if any(REMOVE_PROMPT_RE.search(key) for key in keys):
        return True
    return "remove" in keys and "skip" in keys


def is_duplicate_screen(blocks) -> bool:
    """L'ecran est-il le flux « Select 1 card(s) to Duplicate » (on COPIE une carte) ?

    Meme prudence que pour « Remove » : l'entree de boutique « Duplicate Card » n'est pas
    l'ecran de choix ; celui-ci ecrit sa consigne ou ses boutons Duplicate / Skip.
    """
    keys = [normalize(block.text) for block in blocks]
    if any(DUPLICATE_PROMPT_RE.search(key) for key in keys):
        return True
    return "skip" in keys and any(key in DUPLICATE_WORDS for key in keys)


def screen_kind(blocks, image_height: int = 1080) -> str:
    """Quel ecran du jeu est pose la : « combat », « boutique » ou « choix ».

    L'overlay n'a d'interet que sur les ecrans de choix (cartes proposees, recompenses,
    epiphanies, boutique). En combat il ne ferait qu'encadrer la main du joueur, avec des
    cadres mal poses sur des cartes inclinees : il doit s'effacer. Le menu force de discard
    (« Select a card to Discard ») fait partie du combat : encadrer la main n'y sert a rien.
    """
    shop = False
    combat_words = 0
    top_numbers = 0
    life_bar = False
    discard_prompt = False
    for block in blocks:
        key = normalize(block.text)
        if not key:
            continue
        if SHOP_WORD_RE.search(key) or REMOVE_CARD_RE.search(key):
            shop = True
        if COMBAT_WORD_RE.match(key):
            combat_words += 1
        if HP_FRACTION_RE.search(block.text.replace(" ", "")):
            life_bar = True
        if re.fullmatch(r"\d{3,5}", key) and (block.y + block.h / 2.0) < 0.32 * image_height:
            top_numbers += 1
        # la consigne de discard est une ligne large, posee en haut de l'ecran ; le texte
        # d'une carte qui dit « Discard 1 random card » est dans le corps de la carte.
        if (DISCARD_PROMPT_RE.search(key) and len(key) >= 8
                and (block.y + block.h / 2.0) < 0.22 * image_height
                and block.w >= 0.22 * image_height):  # une ligne de consigne, pas un effet
            discard_prompt = True
    if shop:
        return "shop"
    if life_bar or top_numbers >= 3 or discard_prompt or (top_numbers >= 1 and combat_words >= 2):
        return "combat"
    return "choice"


def _union(a: Region, b: Region) -> Region:
    left, top = min(a.x, b.x), min(a.y, b.y)
    return Region(left, top, max(a.right, b.right) - left, max(a.bottom, b.bottom) - top)


def _same_column(a: Region, b: Region, min_ratio: float = 0.35) -> bool:
    """Les deux zones appartiennent-elles a la meme colonne de cartes ?"""
    overlap = min(a.right, b.right) - max(a.x, b.x)
    return overlap > 0 and overlap >= min_ratio * min(a.w, b.w)


def _same_card_band(a: Region, b: Region) -> bool:
    """Deux zones qui designent la meme carte posee.

    L'ecran d'epiphanie imprime le nom de la carte deux fois (titre puis nom dans le
    corps) : les deux lectures ne donnent pas la meme boite, et l'ecart horizontal depasse
    la tolérance de colonne. Deux exemplaires cote a cote dans une grille restent separes :
    leurs centres sont ecartes d'une largeur de carte.
    """
    distance = abs((a.x + a.w / 2.0) - (b.x + b.w / 2.0))
    overlap = min(a.bottom, b.bottom) - max(a.y, b.y)
    if overlap < 0.4 * min(a.h, b.h):
        return False  # pas la meme rangee de cartes
    return distance <= 0.7 * max(a.w, b.w)


def _stacked_fragments(a: Region, b: Region, frame_height: int) -> bool:
    """Meme carte, mais l'OCR a coupe la carte en deux fragments empiles (titre illisible
    au milieu d'une grande illustration, par exemple).

    Exige : forte colonne, petit vide vertical, union a hauteur de carte. Reserve aux hits
    non calibres — dans une grille calibree, deux exemplaires empiles sont deux cartes et
    l'appariement par zones les separe deja.
    """
    if _overlap_ratio(a, b) < 0.10:
        gap = max(a.y, b.y) - min(a.bottom, b.bottom)
        if gap < 0 or gap > 0.2 * frame_height:
            return False
    if _same_column(a, b, 0.5):
        return True
    distance = abs((a.x + a.w / 2.0) - (b.x + b.w / 2.0))
    return distance <= 0.6 * max(a.w, b.w)


def filter_self_drawn(blocks, painted):
    """Ecarte les blocs OCR qui sont en realite l'overlay en train de se lire lui-meme.

    `painted` : liste (zone, texte) de ce qui a ete dessine au cycle precedent, utile
    quand la capture vient de l'ecran (l'overlay est alors dans l'image). Un bloc n'est
    jete que s'il tombe sur une etiquette deja peinte ET dit la meme chose qu'elle :
    un vrai nom de carte affiche a cet endroit reste reconnu.

    Les etiquettes que l'overlay peint commencent toutes par un mot que le jeu n'affiche
    jamais (« À supprimer », « Hors build ») : la releve par le texte suffit, et elle tient
    meme quand l'etiquette a change de place entre deux cycles.
    """
    kept = []
    for block in blocks:
        key = normalize(block.text)
        if OWN_LABEL_RE.match(key):
            continue
        if not painted:
            kept.append(block)
            continue
        block_region = Region(block.x, block.y, block.w, block.h)
        own = any(
            _overlap_ratio(block_region, label_region.pad(4, 4, 4, 4)) >= 0.5
            and fuzz.token_sort_ratio(key, normalize(label_text)) >= 85
            for label_region, label_text in painted
        )
        if not own:
            kept.append(block)
    return kept


def _title_like(text: str) -> bool:
    """Ce bloc peut-il etre un nom de carte ? (un nom n'a ni chiffre ni ponctuation de phrase)

    Sans ce filtre, « Blue.Flame HP, then create » — du texte d'effets qui cite une autre
    carte — etait pris pour le nom de la carte affichee.
    """
    key = normalize(text)
    if len(key) < 6 or len(key) > 34:
        return False
    if any(char.isdigit() for char in key):
        return False
    return not any(char in text for char in ",.;")


def _name_like_score(block, entry) -> float:
    """Ressemblance entre un bloc reconnu et le nom de cette carte (titres deformes inclus)."""
    key = normalize(block.text)
    if len(key) < 5:
        return 0.0
    return max(fuzz.token_set_ratio(key, name) for name in entry.keys())


def _claim_stray_titles(hits: list[CardHit], blocks, frame_height: int) -> None:
    """Rattache a leur carte les lignes que l'OCR n'a pas reliees au bon cadre.

    Le nom d'une carte peut etre lu trois fois differentes (« Flametouch », « Flametbuch »,
    « Flalnetouch ») : seul le lu propre declenche l'appariement. Les titres deformes et
    les lignes d'effet restees hors du cadre (titre etroit dans une carte large) ne doivent
    pas creer un second cadre ni laisser un cadre plus etroit que la carte : ils agrandissent
    le cadre deja pose, sans jamais depasser une vraie hauteur de carte.
    """
    if not hits:
        return
    tallest = 0.72 * frame_height
    claimed: set = set()
    for hit in hits:
        for block in hit.blocks:
            claimed.add(id(block))

    def region_of(block) -> Region:
        return Region(block.x, block.y, block.w, block.h)

    def extendable(hit: CardHit) -> bool:
        # un cadre pose sur une zone calibree ne doit pas etre agrandi par OCR :
        # la calibration est plus juste que la lecture du texte
        return not hit.snapped

    # 1) les lignes d'effet dans le prolongement du cadre (carte plus large que son
    #    titre) — les plus larges d'abord, pour que la colonne du cadre s'elargisse
    #    avant d'y rattacher les blocs etroits
    for block in sorted(blocks, key=lambda b: -b.w):
        if id(block) in claimed or not _title_like_effect(block.text):
            continue
        block_region = region_of(block)
        owner: CardHit | None = None
        owner_overlap = 0.0
        for hit in hits:
            if not extendable(hit):
                continue
            if block_region.y < hit.region.y - 10:
                continue  # rangee au-dessus
            if block_region.y > hit.region.bottom + max(60, int(0.25 * hit.region.h)):
                continue  # rangee en dessous (les effets collants prolongent le cadre)
            if block_region.bottom > hit.region.bottom + max(140, int(0.9 * hit.region.h)):
                continue
            if not _same_column(hit.region, block_region, 0.35):
                continue
            if any(other is not hit and _center_in(other.region, block_region) for other in hits):
                continue  # cette ligne appartient a une autre carte cadre
            ratio = _overlap_ratio(hit.region, block_region)
            if ratio > owner_overlap:
                owner, owner_overlap = hit, ratio
        if owner is None:
            continue
        union = _union(owner.region, block_region)
        if union.h <= 0.88 * frame_height:
            owner.region = union
            claimed.add(id(block))

    # 2) les titres mal lus (qui n'ont rien apparie) rejoignent leur carte
    for block in blocks:
        key = normalize(block.text)
        if len(key) < 6 or not _title_like(block.text):
            continue
        if any(_name_like_score(block, hit.entry) >= 85 and hit.region.contains(block) for hit in hits):
            continue  # deja a l'interieur de son cadre
        owner: CardHit | None = None
        owner_score = 0.0
        for hit in hits:
            score = _name_like_score(block, hit.entry)
            if score < 70:
                continue
            block_region = region_of(block)
            if block_region.y >= hit.region.bottom + 8 or block_region.bottom < hit.region.y:
                continue  # hors de la carte (rangee au-dessus ou en dessous)
            if block_region.bottom - hit.region.y > tallest:
                continue
            if not _same_column(hit.region, block_region, 0.35):
                continue
            if score > owner_score:
                owner, owner_score = hit, score
        if owner is None:
            continue
        union = _union(owner.region, region_of(block))
        if union.h <= 0.88 * frame_height:
            owner.region = union


def _title_like_effect(text: str) -> bool:
    """Bloc de type ligne d'effet (et non bandeau d'instruction tres large) : borne de
    largeur decidee par l'appelant via la geometrie, ici simple filtre de forme."""
    key = normalize(text)
    return len(key) >= 5


def _stretch_to_card_top(hits, blocks, frame_height: int) -> None:
    """Remonte un cadre obtenu par texte d'effet jusqu'au titre de sa carte.

    Le milieu d'une carte est illustre : l'OCR saute le titre (parfois deforme,
    « Flalnetouch » pour « Flametouch ») et le corps, si bien qu'un cadre reste colle
    sur la moitie basse. On ne remonte que vers un bloc qui ressemble au nom de cette
    carte et que personne d'autre ne reclame : la rangee du dessus n'est pas avalee.
    """
    strong, weak = 0.55 * frame_height, 0.30 * frame_height
    tallest = 0.72 * frame_height
    for hit in hits:
        if hit.snapped:
            continue
        top = hit.region.y
        for block in blocks:
            if block.bottom > hit.region.y + 8:  # pas un bloc place au-dessus du cadre
                continue
            score = _name_like_score(block, hit.entry)
            reach = strong if score >= 85 else weak
            if score < 70 or block.y < hit.region.y - reach:
                continue
            block_region = Region(block.x, block.y, block.w, block.h)
            if any(other is not hit and other.region.overlaps(block_region, 0.5) for other in hits):
                continue
            top = min(top, block.y)
        if top < hit.region.y and hit.region.bottom - top <= tallest:
            hit.region = Region(hit.region.x, top, hit.region.w, hit.region.bottom - top)


def _overlap_ratio(a: Region, b: Region) -> float:
    """Surface commune rapportee a la plus petite des deux zones (0 = aucune)."""
    width = min(a.right, b.right) - max(a.x, b.x)
    height = min(a.bottom, b.bottom) - max(a.y, b.y)
    if width <= 0 or height <= 0:
        return 0.0
    smallest = min(a.w * a.h, b.w * b.h)
    return (width * height) / max(1, smallest)


def _merge_same_card(hits: list[CardHit], frame_height: int) -> list[CardHit]:
    """Rassemble les hits d'une meme carte (titre et effet lus separement).

    Sans zone calibree, le nom d'une carte peut etre lu d'un cote et son texte
    de l'autre : on obtiendrait deux cadres. On fusionne si la hauteur totale reste
    compatible avec une seule carte, ou si les deux zones se recouvrent vraiment
    (deux exemplaires poses sur deux rangees ne se recouvrent pas).
    """
    # d'abord : deux lectures qui se recouvrent nettement designent la meme carte,
    # meme si l'OCR leur a donne des noms differentes (fentes d'un profil decale)
    overlapping: list[CardHit] = []
    for hit in sorted(hits, key=lambda h: -h.score):
        target = next((other for other in overlapping
                       if _overlap_ratio(other.region, hit.region) >= 0.30), None)
        if target is None:
            overlapping.append(hit)
        else:
            target.score = max(target.score, hit.score)
            target.region = _union(target.region, hit.region)
            target.matched_text = _join_text(target.matched_text, hit.matched_text)
    merged: list[CardHit] = []
    for hit in overlapping:
        target = None
        for other in merged:
            if other.entry is not hit.entry:
                continue
            stacked = (not other.snapped and not hit.snapped
                       and _stacked_fragments(other.region, hit.region, frame_height))
            if not (_same_column(other.region, hit.region) or _same_card_band(other.region, hit.region)
                    or stacked):
                continue
            union = _union(other.region, hit.region)
            if union.h > 0.88 * frame_height:
                continue
            # deux zones disjointes ne fusionnent que si l'ensemble tient dans une vraie
            # hauteur de carte (0,08 : le recouvrement minimal qui prouve qu'elles lisent
            # la meme carte) ; les fragments empiles sont autorises sans recouvrement
            if (union.h > 0.62 * frame_height and _overlap_ratio(other.region, hit.region) < 0.08
                    and not stacked):
                continue
            target = other
            break
        if target is None:
            merged.append(hit)
        else:
            target.region = _union(target.region, hit.region)
            target.matched_text = _join_text(target.matched_text, hit.matched_text)
    return merged


def _join_text(a: str, b: str) -> str:
    if not b:
        return a
    if not a or b in a:
        return a
    return f"{a} | {b}" if a else b
