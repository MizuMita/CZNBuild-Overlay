"""Boucle de l'overlay : capture de la fenetre du jeu -> OCR -> appariement build -> dessin.

Deroulement d'un cycle :
  1. retrouver la fenetre du jeu (fenetre mode : l'overlay se pose exactement dessus)
  2. capturer cette zone ecran (lecture d'ecran, comme une capture d'ecran)
  3. lire le texte des cartes par OCR
  4. comparer au build importe : carte posee = carte du build
  5. dessiner un cadre de la couleur du personnage concerne, avec le nom
Aucune interaction avec le jeu : les clics traversent l'overlay.
"""

from __future__ import annotations

import logging
import time
from dataclasses import replace
from pathlib import Path

import cv2
import numpy as np

from .capture import ScreenGrabber, WindowPixelGrabber, find_game_window, primary_monitor_region
from .config import load_config
from .hotkeys import KeyWatcher
from .match import Matcher, filter_self_drawn, screen_kind
from .ocr import create_engine
from .overlay import DELETE_RGB, DrawItem, OverlayHost, Panel
from .regions import Region, profile_slots
from .schema import load_deck

log = logging.getLogger("czn.overlay")

# capture.mode : "window" (contenu de la fenetre du jeu) | "auto" | "screen".
# Les valeurs francaises utilisees jusqu'ici sont acceptees pour ne casser aucun reglage.
CAPTURE_MODES = {"window": "window", "auto": "auto", "screen": "screen",
                 "fenetre": "window", "ecran": "screen"}


def setup_logging(cfg) -> Path:
    path = cfg.resolve(cfg.get("log_file", "logs/run.log"))
    path.parent.mkdir(parents=True, exist_ok=True)
    root = logging.getLogger("czn")
    if not root.handlers:
        handler = logging.FileHandler(path, encoding="utf-8")
        handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(message)s"))
        root.addHandler(handler)
        root.setLevel(logging.INFO)
    return path


def _sleep_interruptible(seconds: float, should_stop) -> bool:
    """Dort par tranches courtes : une demande d'arret ne doit pas attendre la fin du cycle."""
    deadline = time.time() + max(0.0, seconds)
    while True:
        if should_stop():
            return True
        remaining = deadline - time.time()
        if remaining <= 0:
            return False
        time.sleep(min(0.1, remaining))


class OverlayApp:
    def __init__(self, cfg, build_path: str | None = None, report=None) -> None:
        self.cfg = cfg
        self.build_path = build_path or cfg.get("build_file", "builds/current.json")
        self.deck = load_deck(self.build_path)
        self.engine = create_engine(cfg)
        self.grabber = ScreenGrabber()
        # "window" : on lit le contenu de la fenetre du jeu (l'overlay n'est pas dans
        # l'image). "screen" : capture d'ecran, avec filtrage de nos propres etiquettes.
        # Les anciens reglages (« fenetre », « ecran ») restent compris.
        self.capture_mode = CAPTURE_MODES.get(
            str(cfg.get("capture.mode", "window")).strip().lower(), "window")
        self.window_grabber = WindowPixelGrabber()
        self.last_hwnd: int | None = None
        self.capture_note = ""
        self.overlay: OverlayHost | None = None
        self.keys = KeyWatcher(cfg.get("hotkeys", {}) or {})
        self.enabled = True
        self.profile: str | None = cfg.get("detect.active_profile")
        self.slot_order: list[int] = [c.slot for c in self.deck.characters] or [1, 2, 3]
        self.last_signature: tuple = ()
        # Fenetre dimensionnee sur les cartes (pas fullscreen) : boite englobante courante
        # en coords du jeu, et decalage des etiquettes peintes (coords locales -> jeu).
        self._overlay_box: tuple | None = None
        self._label_shift = (0, 0)
        self._empty_cycles = 0   # hystérésis : ne masquer qu'apres 2 cycles vides
        self.last_frames: tuple = (0, 0)
        self.report = report or (lambda text: print(text))
        self.stop_requested = False
        self._missing_warned = False
        self._remove_warned = False
        self._combat_warned = False
        self._bonus_lines: list[str] | None = None
        self.last_screen_epiphany = ""
        self.last_duplicate_screen = False
        # optimize : le Matcher et le dernier scan sont reutilises tant que le build,
        # les seuils et l'image du jeu ne changent pas (l'OCR est le poste couteux).
        self._matcher: Matcher | None = None
        self._scan_cache: tuple | None = None
        self._scan_sig: bytes | None = None
        self._rescan_once = False

    # -- pieces de service -------------------------------------------------
    def reload_build(self) -> None:
        self.deck = load_deck(self.build_path)
        self.slot_order = [c.slot for c in self.deck.characters] or self.slot_order
        self._matcher = None      # le build a change : l'appariement est a refaire
        self._scan_cache = None
        log.info("deck reloaded: %s (%d entries)", self.build_path, len(self.deck.entries))

    def bounds(self) -> tuple[int, int, int, int, str] | None:
        """Cadre de la fenetre du jeu. None si introuvable : jamais d'overlay plein ecran."""
        title = self.cfg.get("game_window.title_match", "Chaos Zero Nightmare")
        window = find_game_window(title, self.cfg.get("game_window.process_names", []) or [])
        self.last_hwnd = window.hwnd if window is not None else None
        if window is not None:
            return window.left, window.top, window.width, window.height, window.title
        if bool(self.cfg.get("overlay.cover_screen_when_game_missing", False)):
            left, top, width, height = primary_monitor_region()
            return left, top, width, height, "primary monitor (cover_screen_when_game_missing option)"
        return None

    def matcher(self) -> Matcher:
        if self._matcher is not None:
            return self._matcher  # reutilise : construit a la lecture du build
        expand = self.cfg.get("overlay.expand", {}) or {}
        self._matcher = Matcher(
            self.deck,
            float(self.cfg.get("detect.match_threshold", 78)),
            expand=(
                int(expand.get("left", 14)), int(expand.get("top", 12)),
                int(expand.get("right", 14)), int(expand.get("bottom", 26)),
            ),
            name_threshold=float(self.cfg.get("detect.name_threshold", 92)),
            epiphany_min_score=float(self.cfg.get("detect.epiphany_min_score", 60)),
            epiphany_lead=float(self.cfg.get("detect.epiphany_lead", 6)),
            known_bonuses=self.known_bonuses(),
            bonus_threshold=float(self.cfg.get("detect.bonus_threshold", 90)),
            variant_lead=float(self.cfg.get("detect.variant_lead", 0.12)),
        )
        return self._matcher

    def known_bonuses(self) -> list[str]:
        """Toutes les lignes de bonus d'epiphanie du jeu (les « sparks » du catalogue).

        Elles permettent de designer l'epiphanie posee par ce qu'elle ajoute a la carte
        (« Reduce Cost of this card by 1 », « Apply Retain to this card ») plutot que par
        un texte d'effet que les variantes d'une meme carte partagent presque entierement.
        Vides si le catalogue est injoignable : l'appariement reste possible.
        """
        if self._bonus_lines is None:
            lines: list[str] = []
            try:
                from .catalog import Catalog
                from .import_deck import _effect_lines
                for spark in Catalog(self.cfg.get("cache_dir", "cache")).sparks().values():
                    lines.extend(_effect_lines(spark.get("description")))
            except Exception as error:  # pas de reseau, catalogue absent...
                log.info("epiphany bonus catalog unavailable: %s", error)
            self._bonus_lines = lines
        return self._bonus_lines

    # -- un cycle -----------------------------------------------------------
    @staticmethod
    def _frame_signature(frame) -> bytes:
        """Empreinte minuscule de l'image : sert a detecter un ecran de jeu immobile."""
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY) if frame.ndim == 3 else frame
        return cv2.resize(gray, (96, 54), interpolation=cv2.INTER_AREA).tobytes()

    def scan(self, origin: tuple[int, int], width: int, height: int):
        """Capture la zone du jeu et y cherche les cartes.

        Capture du contenu de la fenetre en priorite : l'overlay n'y apparait pas, il ne
        peut donc pas reconnaitre les etiquettes qu'il vient de dessiner (cercle qui
        multipliait les cadres sur du vide). En capture d'ecran, on ecarte ces etiquettes.

        Retourne (image, blocs OCR, cartes du build, zones, type d'ecran, cartes a supprimer,
        ecran « Remove card ») — ou None si l'arret a ete demande en cours de route. Si l'image
        est identique au scan precedent, l'OCR est saute : un ecran de choix immobile n'a rien
        a apprendre une deuxieme fois.
        """
        left, top = origin
        if self.stop_requested:
            return None
        frame = None
        from_window = False
        if self.capture_mode in ("window", "auto") and self.last_hwnd:
            frame = self.window_grabber.grab(self.last_hwnd, width, height)
            from_window = frame is not None
            if not from_window:
                self.capture_note = "window capture is refused by this game: using a screenshot instead"
        if frame is None:
            frame = self.grabber.grab((left, top, width, height))
        signature = self._frame_signature(frame)
        if (self._scan_cache is not None and signature == self._scan_sig
                and not self._rescan_once and bool(self.cfg.get("detect.skip_unchanged_frames", True))):
            self._rescan_once = False
            blocks, hits, slots, kind, offers, remove_screen = self._scan_cache
            for hit in hits:
                hit.color = self.deck.color_for(hit.entry, self.slot_order)  # couleurs a jour
            return frame, blocks, hits, slots, kind, offers, remove_screen
        if self.stop_requested:
            return None   # l'OCR est la partie lente : ne pas la lancer pour rien
        blocks = self.engine.read(frame, min_score=float(self.cfg.get("detect.min_confidence", 0.55)))
        if self.stop_requested:
            return None   # l'arret ne doit pas attendre la fin d'un cycle
        if not from_window:
            blocks = filter_self_drawn(blocks, self._labels_game())
        slots = profile_slots(self.cfg, self.profile, width, height)
        matcher = self.matcher()
        hits = matcher.find(blocks, width, slots, height)
        # le matcher a deja classifie l'ecran, lui : meme verdict des deux cotes du dessin
        kind = matcher.last_screen_kind or screen_kind(blocks, height)
        offers = list(matcher.last_offers)
        remove_screen = bool(matcher.last_remove_screen)
        self.last_duplicate_screen = bool(matcher.last_duplicate_screen)
        self.last_screen_epiphany = matcher.screen_epiphany
        for hit in hits:
            hit.color = self.deck.color_for(hit.entry, self.slot_order)
        self._scan_sig = signature
        self._scan_cache = (blocks, hits, slots, kind, offers, remove_screen)
        return frame, blocks, hits, slots, kind, offers, remove_screen

    def off_build_items(self, offers, width: int, height: int, remove_screen: bool = True) -> list:
        """Les cadres rouges : cartes proposees qui n'appartiennent pas au build.

        Sur le menu « Remove card » le mot est le bon : cette carte, il faut la detruire.
        Ailleurs (ecran de choix) la meme carte n'est pas a detruire mais a ecarter du
        picking : l'etiquette doit le dire, sinon le rouge ment.
        """
        if not offers:
            return []
        show_names = bool(self.cfg.get("overlay.show_names", True))
        word = "To remove" if remove_screen else "Off build"
        items: list = []
        for offer in offers:
            label = word
            if offer.label_guess:
                label = f"{word} ({offer.label_guess})"
            items.append(DrawItem(
                region=offer.region,
                color=DELETE_RGB,
                label=label if show_names else "",
                outline_width=int(self.cfg.get("overlay.outline_width", 5)),
                label_height=int(self.cfg.get("overlay.label_height", 30)),
                show_label=show_names,
                kind="carte",
                state="off",
                badge="",
            ))
        return items

    def duplicate_items(self, hits) -> list:
        """Ecran « Select a card to Duplicate » : les cartes que le build veut en plusieurs
        exemplaires, cadre epais + etoile + « Duplicate xN », et un panneau qui liste toutes
        les copies prevues par le build (visible meme si l'OCR rate une carte)."""
        outline = int(self.cfg.get("overlay.outline_width", 5))
        label_height = int(self.cfg.get("overlay.label_height", 30))
        items: list = []
        for hit in hits:
            count = int(getattr(hit.entry, "duplicate", 0) or 0)
            if count <= 0:
                continue
            items.append(DrawItem(
                region=hit.region,
                color=tuple(int(c) for c in hit.color),
                label=f"Duplicate x{count}  {hit.entry.name}",
                outline_width=outline,
                label_height=label_height,
                show_label=True,
                kind="carte",
                state="prevue",
                badge="star",
            ))
        lines: list = []
        badges: list[str] = []
        for entry in self.deck.entries:
            count = int(getattr(entry, "duplicate", 0) or 0)
            if count > 0 and entry.type != "relic":
                color = tuple(int(c) for c in self.deck.color_for(entry, self.slot_order))
                lines.append((f"Duplicate x{count}  {entry.name}  ({entry.character})", color))
                badges.append("star")
        if lines:
            rows = [("Build: cards to duplicate", (235, 235, 235))] + lines[:11]
            # zone reelle du panneau (la fenetre se dimensionne sur les zones : une zone trop
            # petite rognerait le panneau)
            width = 60 + 10 * max(len(text) for text, _ in rows)
            items.append(Panel(Region(8, 8, width, 16 + 22 * len(rows)), rows,
                               outline_width=2, badges=[""] + badges[:11]))
        return items

    def draw_items(self, hits, width: int, height: int, keep_label: str = "") -> list:
        outline = int(self.cfg.get("overlay.outline_width", 5))
        label_height = int(self.cfg.get("overlay.label_height", 30))
        show_names = bool(self.cfg.get("overlay.show_names", True))
        show_badges = bool(self.cfg.get("overlay.show_badges", True))
        items: list = []
        for hit in hits:
            # Sur le menu « Remove card », ce que l'etiquette doit dire n'est pas le nom de la
            # carte (le jeu l'ecrit deja dessus) mais ce qu'il en faut faire : la garder.
            label = keep_label if (keep_label and show_names) else (hit.label() if show_names else "")
            items.append(DrawItem(
                region=hit.region,
                color=tuple(int(c) for c in hit.color),
                label=label,
                outline_width=outline,
                label_height=label_height,
                show_label=show_names,
                kind=getattr(hit.entry, "type", "carte"),
                state=getattr(hit, "epiphany_state", ""),
                badge=(getattr(hit, "badge", "") if show_badges else ""),
            ))
        if self.cfg.get("overlay.show_missing", False):
            seen = {hit.entry.name for hit in hits}
            lines = []
            badges: list[str] = []
            for entry in self.deck.entries:
                if entry.name in seen:
                    continue
                color = tuple(int(c) for c in self.deck.color_for(entry, self.slot_order))
                lines.append((f"{entry.name}  ({entry.character})", color))
                if not show_badges:
                    badges.append("")
                elif entry.type == "relic":
                    badges.append("diamond")
                else:
                    badges.append("star" if getattr(entry, "priority", 0) else "")
            if lines:
                items.append(Panel(Region(8, 8, 200, 40), lines[:12], outline_width=2, badges=badges[:12]))
        return items

    # -- boucle --------------------------------------------------------------
    def stop(self) -> None:
        """Demande l'arret propre de la boucle (utilise par l'interface graphique)."""
        self.stop_requested = True

    def _poll_hotkeys(self) -> bool:
        """Raccourcis lus en DEBUT de cycle. Faux quand il faut quitter.

        Apres un Alt+Tab la fenetre du jeu devient parfois introuvable (reduite, remplacee).
        Si les touches n'etaient lues qu'apres ce test — dans la partie du cycle qui ne
        s'execute que quand le jeu est trouve — F8 et F12 ne repondaient plus du tout :
        l'overlay semblait mort sans l'etre.
        """
        for action in self.keys.poll():
            if action == "quit":
                return False
            if action == "toggle":
                self.enabled = not self.enabled
                self._rescan_once = True
                log.info("overlay %s", "active" if self.enabled else "hidden")
                self.report(f"overlay {'active' if self.enabled else 'hidden'}")
            elif action == "rescan":
                self._rescan_once = True   # force un OCR meme si l'image semble identique
            elif action == "reload_build":
                self.reload_build()
            elif action == "cycle_slot_order":
                self.slot_order = self.slot_order[1:] + self.slot_order[:1]
                log.info("color order: %s", self.slot_order)
            elif action == "cycle_profile":
                names = [p.get("name") for p in (self.cfg.get("detect.profiles", []) or [])]
                names = [None] + names if self.profile is None else names + [None]
                try:
                    self.profile = names[names.index(self.profile) + 1]
                except (ValueError, IndexError):
                    self.profile = None
                self._scan_cache = None   # les zones changent : le scan doit etre refait
                log.info("zone profile: %s", self.profile or "none (OCR only)")
        return True

    # -- fenetre dimensionnee sur les cartes ---------------------------------
    def _content_box(self, items, width: int = 0, height: int = 0) -> tuple[int, int, int, int] | None:
        """Boite englobante des items (coords du jeu), quantifiee a 32 px.

        La quantification evite un redimensionnement a chaque micro-mouvement de carte :
        la fenetre ne bouge que quand les cartes changent vraiment de zone.
        """
        regions = [it.region for it in items if getattr(it, "region", None) is not None]
        if not regions:
            return None
        # marge large en horizontal : une etiquette (« Crown of Corruption  Armor → … »)
        # est plus large que sa carte ; trop serree, elle etait rognee par la fenetre
        pad_x, pad_y = 220, 64
        step = 32
        x0 = max(0, (min(r.x for r in regions) - pad_x) // step * step)
        y0 = max(0, (min(r.y for r in regions) - pad_y) // step * step)
        x1 = (max(r.right for r in regions) + pad_x + step - 1) // step * step
        y1 = (max(r.bottom for r in regions) + pad_y + step - 1) // step * step
        if width > 0:
            x1 = min(x1, max(x0 + step, width))
        if height > 0:
            y1 = min(y1, max(y0 + step, height))
        return (x0, y0, max(step, x1 - x0), max(step, y1 - y0))

    def _labels_game(self) -> list:
        """Etiquettes peintes ramenees aux coords du jeu, pour filter_self_drawn."""
        labels = list(getattr(self.overlay, "last_labels", []) or []) if self.overlay else []
        sx, sy = self._label_shift
        return [(Region(r.x + sx, r.y + sy, r.w, r.h), text) for r, text in labels]

    def _paint_to_content_box(self, items, left: int, top: int,
                              width: int, height: int) -> None:
        """Dessine dans une fenetre colle aux cartes, pas a tout le jeu.

        La fenetre fullscreen au-dessus du jeu etait ce qui le perturbait ; une fenetre
        dimensionnee sur les cartes ne sollicite que cette zone. Redimensionnement seul
        quand la boite quantifiee change ; le paint saute quand le contenu est identique.
        """
        box = self._content_box(items, width, height)
        if box is None:
            self.overlay.hide()
            return
        if self.overlay.hidden:
            self.overlay.show()
        if box != self._overlay_box:
            self._overlay_box = box
            bx, by, bw, bh = box
            self.overlay.move(left + bx, top + by, bw, bh)
        bx, by = box[0], box[1]
        self._label_shift = (bx, by)
        local = [replace(it, region=Region(it.region.x - bx, it.region.y - by,
                                           it.region.w, it.region.h)) for it in items]
        self.overlay.paint(local)

    def run(self, once: bool = False, dump: bool = False) -> int:
        log_path = setup_logging(self.cfg)
        self.report("CZN overlay running. " + self.keys.describe())
        self.report(f"deck: {self.build_path} | log: {log_path}")
        self.report(f"screen capture mode: {self.capture_mode}")
        self.report("F12 = quit, F8 = show/hide, F9 = force rescan, F11 = reload deck, F10 = cycle zone profile.")

        running = True
        try:
            while running:
                started = time.time()
                if self.stop_requested:
                    break
                if not self._poll_hotkeys():
                    running = False
                    break
                # Un cycle defaillant ne doit pas tuer l'overlay : l'erreur est journalisee
                # et la boucle passe au cycle suivant (avant, une seule exception montait
                # jusqu'au fil et fermait tout — « ca crash au bout de quelques secondes »).
                try:
                    bounds = self.bounds()
                    if bounds is None:
                        self.last_frames = (0, 0)
                        if not self._missing_warned:
                            self._missing_warned = True
                            self.report("game window not found: the overlay shows nothing. "
                                        "Run the game in windowed mode (not fullscreen).")
                            log.info("game window not found: waiting, nothing drawn")
                        if self.overlay is not None:
                            self.overlay.clear()
                            if not self.overlay.pump():
                                break
                        if once:
                            break
                        if _sleep_interruptible(1.0, lambda: self.stop_requested):
                            break
                        continue
                    self._missing_warned = False
                    left, top, width, height, source = bounds
                    if self.overlay is None:
                        self.overlay = OverlayHost(left, top, width, height)
                        self.overlay.create()
                        self.report(f"overlay placed on: {source} {width}x{height} @ ({left},{top})")
                    elif (left, top, width, height) != self.last_frames:
                        self.overlay.move(left, top, width, height)
                        self.report(f"overlay moved/resized: {source} {width}x{height}")
                    self.last_frames = (left, top, width, height)

                    # Rappel a chaque cycle : sans lui, un Alt+Tab laisse l'overlay vivant mais
                    # enterre sous le jeu (le jeu est topmost lui aussi) et rien ne revient.
                    if not self.overlay.ensure_topmost():
                        log.info("overlay window lost: recreating it")
                        try:
                            self.overlay.close()
                        except Exception:
                            pass
                        self.overlay = OverlayHost(left, top, width, height)
                        self.overlay.create()
                        self.overlay.ensure_topmost()
                        self.last_signature = ()
                        self.report("overlay recreated: its window had disappeared from the screen")

                    if not self.overlay.pump():
                        break

                    if not self.enabled:
                        self.overlay.clear()
                    else:
                        scanned = self.scan((left, top), width, height)
                        if scanned is None:   # arret demande pendant la capture : rien a dessiner
                            break
                        frame, blocks, hits, slots, kind, offers, remove_screen = scanned
                        marks_elsewhere = bool(self.cfg.get("overlay.mark_off_build", False))
                        marks_remove = bool(self.cfg.get("overlay.remove_card_marks", True))
                        items: list | None = None
                        marked: list = []
                        if kind == "combat" and bool(self.cfg.get("overlay.hide_in_combat", True)):
                            # En combat la main du joueur occupe le bas de l'ecran : ses cartes
                            # sont inclinées, deja connues, et les cadres y seraient mal poses.
                            # Le menu force « Select a card to Discard » en est une etape : y
                            # encadrer la main n'apporte rien. L'overlay ne sert que sur les
                            # ecrans de choix -> il s'efface.
                            self.overlay.clear()
                            self.last_signature = ()
                            if not self._combat_warned:
                                self._combat_warned = True
                                self.report("combat: overlay hidden (press F8 to force it back)")
                                log.info("combat screen: overlay hidden")
                        elif self.last_duplicate_screen:
                            # Ecran « Select a card to Duplicate » : seules les cartes que le
                            # build veut en plusieurs exemplaires sont encadrees.
                            items = self.duplicate_items(hits)
                        elif remove_screen and marks_remove:
                            # Ecran « Remove card » du shop : le jeu y montre les cartes DU DECK.
                            # Le rouge designe celles qui ne font pas partie du build (a detruire) ;
                            # les cartes du build restent encadrees de la couleur du personnage :
                            # ce sont celles a garder. C'est le seul ecran ou « a supprimer » veut
                            # litteralement dire supprimer.
                            items = self.draw_items(hits, width, height, keep_label="In build")
                            marked = offers
                            items += self.off_build_items(offers, width, height, remove_screen=True)
                        elif remove_screen and bool(self.cfg.get("overlay.hide_on_remove_card", True)):
                            # ancien comportement : ecran masque (garde si le marquage est desactive)
                            self.overlay.clear()
                            if not self._remove_warned:
                                self._remove_warned = True
                                self.report("shop \"Remove card\" screen: overlay hidden")
                                log.info("shop \"Remove card\" screen: overlay hidden")
                        else:
                            items = self.draw_items(hits, width, height)
                            if marks_elsewhere:
                                marked = offers
                                items += self.off_build_items(offers, width, height, remove_screen=False)
                        if items is not None:
                            self._empty_cycles = 0
                            self._remove_warned = False
                            self._combat_warned = False
                            self._paint_to_content_box(items, left, top, width, height)
                            if dump:
                                debug_dir = self.cfg.resolve(self.cfg.get("debug_dir", "debug"))
                                debug_dir.mkdir(parents=True, exist_ok=True)
                                out = debug_dir / "overlay_preview.png"
                                self.overlay.build_image(items).save(out)
                                print(f"overlay preview (what would be drawn): {out}")
                            signature = tuple(sorted(
                                [(h.entry.name, h.region.x, h.region.y) for h in hits]
                                + [("to remove", o.region.x, o.region.y) for o in marked]
                            ))
                            if signature != self.last_signature:
                                self.last_signature = signature
                                detail = " | ".join(
                                    f"{h.entry.name}[{h.badge or '-'}]" + (f" {h.verdict}" if h.verdict else "")
                                    for h in hits) or "none"
                                log.info("%d build card(s) | %d to remove | OCR %d blocks | screen %s%s | %s | god read: %s",
                                         len(hits), len(marked), len(blocks), kind,
                                         " (remove card)" if remove_screen else
                                         (" (duplicate)" if self.last_duplicate_screen else ""), detail,
                                         self.last_screen_epiphany or "-")
                        else:
                            # rien a dessiner : retirer la fenetre de l'ecran (pas seulement
                            # l'effacer) pour ne pas solliciter le jeu. Hystérésis de 2 cycles
                            # pour ne pas clignoter quand la detection vacille d'un cycle.
                            self._empty_cycles += 1
                            if self._empty_cycles >= 2 and not self.overlay.hidden:
                                self.overlay.hide()
                            self.last_signature = ()

                    if once:
                        running = False

                    if not self.overlay.pump():
                        break
                except Exception as exc:
                    log.exception("overlay cycle error: %s", exc)
                    self.report(f"overlay cycle error: {exc}")
                elapsed = time.time() - started
                rate = float(self.cfg.get("detect.scan_fps", 1.5))  # relu a chaque cycle : reglable depuis l'interface
                if _sleep_interruptible(max(0.05, 1.0 / max(0.5, rate) - elapsed),
                                        lambda: self.stop_requested):
                    break
        except KeyboardInterrupt:
            print("\ninterrupted.")
        finally:
            if self.overlay:
                self.overlay.close()
            self.grabber.close()
            self.window_grabber.release()
            log.info("overlay stopped")
        return 0


def run_overlay(args) -> int:
    cfg = load_config(getattr(args, "config", None))
    app = OverlayApp(cfg, getattr(args, "build", None))
    profile = getattr(args, "profile", None)
    if profile is not None:
        app.profile = profile
    return app.run(once=bool(getattr(args, "once", False)), dump=bool(getattr(args, "dump", False)))
