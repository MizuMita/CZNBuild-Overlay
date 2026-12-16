"""Fenetre d'overlay transparente, cliquable a travers, au-dessus du jeu.

Technique : fenetre Win32 WS_POPUP + WS_EX_LAYERED + WS_EX_TRANSPARENT + WS_EX_TOPMOST,
mise a jour par UpdateLayeredWindow avec un bitmap 32 bits a alpha par pixel.
Rien ne touche le jeu : pas de hook, pas de lecture de memoire, pas de clic envoye.
Les clics traversent la fenetre (WS_EX_TRANSPARENT) et arrivent au jeu normalement.
"""

from __future__ import annotations

import ctypes
import logging
import math
import queue
import threading
import time
from ctypes import wintypes
from dataclasses import dataclass, field
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .regions import Region

log = logging.getLogger("czn.overlay")


@dataclass
class DrawItem:
    """Ce que l'overlay doit dessiner autour d'une carte posee."""

    region: Region
    color: tuple[int, int, int]
    label: str = ""
    outline_width: int = 4
    label_height: int = 24
    show_label: bool = True
    kind: str = "carte"
    state: str = ""      # "prevue" / "autre" / "normale" / "" : etat d'epiphanie de la carte
    badge: str = ""      # "check" ✓ / "cross" ✗ : epiphanie du build ou non ; "star" carte
                         # prioritaire ; "diamond" objet equipe


@dataclass
class Panel:
    """Petit panneau de texte (par exemple les cartes du build absentes de l'ecran)."""

    region: Region
    lines: list[tuple[str, tuple[int, int, int]]] = field(default_factory=list)
    color: tuple[int, int, int] = (235, 235, 235)
    outline_width: int = 1
    label: str = ""
    label_height: int = 18
    show_label: bool = False
    badges: list[str] = field(default_factory=list)  # "star"/"diamond"/"" par ligne

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
WS_EX_NOACTIVATE = 0x08000000

SW_SHOWNOACTIVATE = 4
SW_HIDE = 0
SWP_NOSIZE = 0x0001
SWP_NOMOVE = 0x0002
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
HWND_NOTOPMOST = -2
HWND_TOP = 0
GWL_EXSTYLE = -20

PM_REMOVE = 1
WM_QUIT = 0x0012

ULW_ALPHA = 2
ULW_COLORKEY = 1
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
# Mesures de debug/probe_alpha_lab.py : sur cette machine l'alpha par pixel de
# UpdateLayeredWindow est ignore (variantes A a K rendues opaques, variante P
# transparente). La transparence est donc obtenue par couleur cle : tout pixel
# laisse en KEY_RGB montre le jeu, tout pixel dessine est opaque.
KEY_RGB = (255, 0, 255)      # fond de l'overlay = transparent a l'ecran
KEY_COLORREF = 0x00FF00FF    # KEY_RGB au format GDI (0x00BBGGRR)
SHADOW_RGB = (12, 12, 16)    # liseré sombre : cadres lisibles sur fond clair et sombre
OFF_BUILD_RGB = (122, 128, 140)  # cadre discret : carte posee, mais epiphanie differente du build
DELETE_RGB = (232, 62, 62)   # cadre rouge : carte proposee hors build = carte a supprimer
BADGE_OUTLINE_RGB = (8, 8, 12)   # contour des icones de priorite (visible sur toute couleur)
BADGE_FILL_RGB = (250, 250, 252)
BADGE_INNER_RGB = (18, 18, 26)   # cœur sombre : l'icone se lit comme un logo, pas comme une tache
BI_RGB = 0
DIB_RGB_COLORS = 0

QS_ALLINPUT = 0x04FF
WM_APP_WAKE = 0x8001         # WM_APP + 1 : reveille le fil de la fenetre quand un ordre arrive

# LRESULT = entier de la taille d'un pointeur. L'ancien type (c_int) tronquait les
# valeurs 64 bits et, sans argtypes, DefWindowProcW recevait des LPARAM tronques.
LRESULT = ctypes.c_ssize_t
WNDPROCTYPE = ctypes.WINFUNCTYPE(
    LRESULT, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM
)
user32.DefWindowProcW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.DefWindowProcW.restype = LRESULT
user32.PostThreadMessageW.argtypes = (wintypes.DWORD, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
user32.MsgWaitForMultipleObjects.argtypes = (wintypes.DWORD, ctypes.c_void_p, wintypes.BOOL,
                                             wintypes.DWORD, wintypes.DWORD)
user32.MsgWaitForMultipleObjects.restype = wintypes.DWORD

# Cause du « ecran noir + Python ne repond pas » : une fenetre dont le fil ne lit pas ses
# messages pendant 5 s est remplacee par Windows par une fenetre fantome OPAQUE (noire pour
# une fenetre layered) a la meme place — pile sur les cartes. Le fil de la fenetre traite
# desormais ses messages en continu (OverlayHost) ; on coupe aussi le fantome par securite.
try:
    user32.DisableProcessWindowsGhosting()
except Exception:  # pragma: no cover - API toujours presente sur Windows >= XP
    pass


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [
        ("cbSize", wintypes.UINT),
        ("style", wintypes.UINT),
        ("lpfnWndProc", WNDPROCTYPE),
        ("cbClsExtra", ctypes.c_int),
        ("cbWndExtra", ctypes.c_int),
        ("hInstance", wintypes.HINSTANCE),
        ("hIcon", wintypes.HICON),
        ("hCursor", wintypes.HANDLE),
        ("hbrBackground", wintypes.HBRUSH),
        ("lpszMenuName", wintypes.LPCWSTR),
        ("lpszClassName", wintypes.LPCWSTR),
        ("hIconSm", wintypes.HICON),
    ]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [
        ("biSize", wintypes.DWORD),
        ("biWidth", ctypes.c_long),
        ("biHeight", ctypes.c_long),
        ("biPlanes", wintypes.WORD),
        ("biBitCount", wintypes.WORD),
        ("biCompression", wintypes.DWORD),
        ("biSizeImage", wintypes.DWORD),
        ("biXPelsPerMeter", ctypes.c_long),
        ("biYPelsPerMeter", ctypes.c_long),
        ("biClrUsed", wintypes.DWORD),
        ("biClrImportant", wintypes.DWORD),
    ]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [
        ("BlendOp", ctypes.c_ubyte),
        ("AlphaFormat", ctypes.c_ubyte),
        ("SourceConstantAlpha", ctypes.c_ubyte),
        ("AlphaBlendFlags", ctypes.c_ubyte),
    ]


class OverlayWindow:
    """Overlay opaque seulement la ou on dessine (rectangles + etiquettes)."""

    CLASS_NAME = "CZNOverlayWindow"
    _class_registered = False   # la classe Win32 est partagee par le processus

    def __init__(self, left: int, top: int, width: int, height: int, title: str = "CZN Overlay") -> None:
        self.left, self.top, self.width, self.height = int(left), int(top), int(width), int(height)
        self.title = title
        self.hwnd = None
        self._hwnd_screen = None
        self._mem_dc = None
        self._bitmap = None
        self._buffer = None
        self._old_bitmap = None
        self._font_cache: dict[int, object] = {}
        self._registered = False
        self._last_paint_key: tuple | None = None
        self._last_topmost_fix = 0.0
        self.hidden = False   # masque volontaire (watchdog) : ne pas rappeler au-dessus du jeu
        self._wnd_proc = WNDPROCTYPE(self._wnd_proc)  # reference garde vie

    # -- creation ---------------------------------------------------------
    def _register_class(self) -> None:
        # La classe Win32 est partagee par le processus : si l'overlay doit etre recree
        # (fenetre perdue), une seconde instance ne peut pas la reinventer — et l'erreur
        # remonte alors comme un echec. Le drapeau est donc de classe, pas d'instance.
        if OverlayWindow._class_registered:
            self._registered = True
            return
        instance = kernel32.GetModuleHandleW(None)
        cursor = user32.LoadCursorW(0, 0x7F)  # IDC_ARROW

        info = WNDCLASSEXW()
        info.cbSize = ctypes.sizeof(WNDCLASSEXW)
        info.style = 0
        info.lpfnWndProc = self._wnd_proc
        info.cbClsExtra = 0
        info.cbWndExtra = 0
        info.hInstance = instance
        info.hIcon = None
        info.hCursor = cursor
        info.hbrBackground = 0
        info.lpszMenuName = None
        info.lpszClassName = self.CLASS_NAME
        info.hIconSm = None
        if not user32.RegisterClassExW(ctypes.byref(info)):
            # Une classe du meme nom existe deja (autre instance, autre run dans le meme
            # processus) : ce n'est pas genant, CreateWindowExW tranchera.
            log.warning("RegisterClassExW refused: class %s is already in use", self.CLASS_NAME)
        OverlayWindow._class_registered = True
        self._registered = True

    def _wnd_proc(self, hwnd, message, wparam, lparam) -> int:
        if message == WM_QUIT:
            user32.PostQuitMessage(0)
            return 0
        return user32.DefWindowProcW(hwnd, message, wparam, lparam)

    def _destroy_stale_overlays(self) -> None:
        """Detruit les fenetres « CZN Overlay» orphannees d'un run precedent.

        Un run tue brutalement (Force / crash) laisse sa fenetre derriere lui : le fil
        qui la possedait est mort, mais Windows/DWM la conserve et la dessine opaque
        au-dessus du jeu. Elle masque alors le jeu (ecran blanc ou noir) alors que le
        jeu, lui, va bien. On purge les fenetres du meme titre dont le processus
        proprietaire n'est pas celui-ci ; la fenetre de ce processus est preservee.
        """
        current = kernel32.GetCurrentProcessId()
        victims: list[int] = []
        buf = ctypes.create_unicode_buffer(256)
        enum_proc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def callback(hwnd, _lparam) -> bool:
            user32.GetWindowTextW(wintypes.HWND(hwnd), buf, 256)
            if buf.value == self.title:
                pid = wintypes.DWORD()
                user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
                if pid.value and pid.value != current:
                    victims.append(int(hwnd))
            return True

        user32.EnumWindows(enum_proc(callback), 0)
        for hwnd in victims:
            try:
                user32.DestroyWindow(wintypes.HWND(hwnd))
            except Exception:
                pass

    def create(self) -> None:
        self._register_class()
        self._destroy_stale_overlays()
        instance = kernel32.GetModuleHandleW(None)
        # WS_EX_NOACTIVATE : la fenetre ne prend jamais le focus, le jeu garde le sien.
        styles = (WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST
                  | WS_EX_TOOLWINDOW | WS_EX_NOACTIVATE)
        hwnd = user32.CreateWindowExW(
            styles, self.CLASS_NAME, self.title, WS_POPUP,
            self.left, self.top, self.width, self.height,
            None, None, instance, None,
        )
        if not hwnd:
            raise OSError(f"CreateWindowExW failed ({ctypes.get_last_error()})")
        self.hwnd = wintypes.HWND(hwnd)

        user32.SetWindowPos(
            self.hwnd, HWND_TOPMOST, self.left, self.top, self.width, self.height,
            SWP_NOACTIVATE | SWP_SHOWWINDOW,
        )
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

        self._hwnd_screen = user32.GetDC(0)
        self._mem_dc = gdi32.CreateCompatibleDC(self._hwnd_screen)
        self._allocate()

    def _allocate(self) -> None:
        if self._bitmap and gdi32:
            gdi32.SelectObject(self._mem_dc, self._old_bitmap)
            gdi32.DeleteObject(self._bitmap)
            self._bitmap = None

        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = self.width
        header.biHeight = -self.height  # ligne par ligne, de haut en bas
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = BI_RGB

        bits = ctypes.c_void_p()
        bitmap = gdi32.CreateDIBSection(
            self._mem_dc, ctypes.byref(header), DIB_RGB_COLORS, ctypes.byref(bits), None, 0
        )
        if not bitmap:
            raise OSError("CreateDIBSection failed")
        self._old_bitmap = gdi32.SelectObject(self._mem_dc, bitmap)
        self._bitmap = bitmap
        self._buffer = (ctypes.c_ubyte * (self.width * self.height * 4)).from_address(bits.value)
        # Remplir immediatement de la couleur cle (transparent) : CreateDIBSection laisse
        # le DIB non initialise (souvent noir), donc entre la creation / un redimensionnement
        # et le premier paint l'overlay montrait un rectangle noir opaque par-dessus le jeu
        # (« ecran noir »). Le colorkey ne peut plus le masquer : tout est deja cle.
        self._buffer[:] = bytes((255, 0, 255, 255)) * (self.width * self.height)

    # -- rendu ------------------------------------------------------------
    def _font(self, size: int):
        font = self._font_cache.get(size)
        if font is not None:
            return font
        for candidate in ("arial.ttf", "segoeui.ttf", "tahoma.ttf"):
            try:
                font = ImageFont.truetype(candidate, size)
                break
            except OSError:
                continue
        if font is None:
            font = ImageFont.load_default()
        self._font_cache[size] = font
        return font

    @staticmethod
    def _safe(color) -> tuple[int, int, int]:
        """Evite la couleur cle : un trait de cette couleur serait invisible."""
        color = tuple(int(c) for c in color)
        if color == KEY_RGB:
            return (254, 0, 254)
        return color

    def build_image(self, items) -> Image.Image:
        """Dessine l'overlay : fond en couleur cle (transparent), traits opaques.

        Memorise aussi les etiquettes peintes (zone + texte) : sert a ignorer ces
        etiquettes quand la capture vient de l'ecran, pour ne pas se relire soi-meme.
        """
        image = Image.new("RGB", (self.width, self.height), KEY_RGB)
        draw = ImageDraw.Draw(image)
        labels: list[tuple[Region, str]] = []
        self.last_labels = labels

        frames: list[Region] = []
        label_boxes: list[Region] = []
        deferred: list[tuple] = []

        for item in items:
            if isinstance(item, Panel):
                self._draw_panel(draw, item)
                continue

            region: Region = item.region
            color = self._safe(item.color)
            outline = max(1, int(item.outline_width))
            if item.state == "autre":
                # La carte est bien du build, mais l'epiphanie posee n'est pas celle prevue :
                # cadre gris fin + ✗, pour ne pas la presenter comme un choix a prendre.
                color = OFF_BUILD_RGB
                outline = max(1, outline // 2)
            elif item.state == "off":
                # Carte proposee qui n'appartient pas au build : cadre rouge = a supprimer.
                color = DELETE_RGB
                outline = max(2, outline - 1)
            elif item.state == "prevue":
                # L'epiphanie posee est celle du build : cadre le plus marque de l'ecran.
                outline = outline + 2
            for grow in (outline + 2, outline + 1):
                draw.rectangle(
                    [region.x - grow, region.y - grow, region.right - 1 + grow, region.bottom - 1 + grow],
                    outline=SHADOW_RGB,
                )
            for offset in range(outline):
                draw.rectangle(
                    [region.x + offset, region.y + offset, region.right - 1 - offset, region.bottom - 1 - offset],
                    outline=color,
                )
            if item.kind == "relic":
                # Un objet equipe (relique) se distingue d'une carte par un second cadre.
                inset = outline + 7
                for offset in range(max(2, outline // 2)):
                    draw.rectangle(
                        [region.x + inset + offset, region.y + inset + offset,
                         region.right - 1 - inset - offset, region.bottom - 1 - inset - offset],
                        outline=color,
                    )
            if item.badge:
                self._draw_badge(draw, region, item.badge)
            frames.append(region)
            if item.label and item.show_label:
                deferred.append((item, region, color))

        for item, region, color in deferred:
            placed = self._place_label(draw, item, region, color, frames, label_boxes)
            if placed is not None:
                labels.append(placed)
        return image

    # -- icones de priorite --------------------------------------------------
    @staticmethod
    def _star_points(cx: float, cy: float, radius: float) -> list[tuple[float, float]]:
        points: list[tuple[float, float]] = []
        for index in range(10):
            distance = radius if index % 2 == 0 else radius * 0.45
            angle = -math.pi / 2 + index * math.pi / 5
            points.append((cx + distance * math.cos(angle), cy + distance * math.sin(angle)))
        return points

    def _draw_badge(self, draw: ImageDraw.ImageDraw, region: Region, badge: str, radius: int = 13) -> None:
        """Logo pose sur le coin haut-droit du cadre : ✓ = l'epiphanie posee est celle du
        build, ✗ = ce n'est pas la bonne, etoile = carte prioritaire, losange = objet equipe.
        Tous en polygones : aucun glyph suppose disponible dans la police."""
        cx, cy = region.right, region.y
        if badge in ("check", "cross"):
            # ✓ / ✗ en traits (jamais en glyph : la police pourrait ne pas le contenir)
            good = badge == "check"
            fill = (56, 220, 122) if good else (244, 74, 74)
            segments = ([[(cx - radius, cy), (cx - radius * 0.25, cy + radius * 0.8),
                          (cx + radius, cy - radius * 0.85)]] if good else
                        [[(cx - radius * 0.85, cy - radius * 0.85), (cx + radius * 0.85, cy + radius * 0.85)],
                         [(cx + radius * 0.85, cy - radius * 0.85), (cx - radius * 0.85, cy + radius * 0.85)]])
            for segment in segments:
                draw.line(segment, fill=BADGE_OUTLINE_RGB, width=max(5, radius // 2) + 4)
                draw.line(segment, fill=fill, width=max(4, radius // 2))
            return
        if badge == "diamond":
            points = [(cx, cy - radius), (cx + radius, cy), (cx, cy + radius), (cx - radius, cy)]
        else:
            points = self._star_points(cx, cy, radius)
        draw.polygon(points, fill=BADGE_FILL_RGB, outline=BADGE_OUTLINE_RGB)
        inner = [(cx + (px - cx) * 0.55, cy + (py - cy) * 0.55) for px, py in points]
        draw.polygon(inner, fill=BADGE_INNER_RGB, outline=BADGE_OUTLINE_RGB)

    # -- etiquettes ------------------------------------------------------------
    def _truncate(self, draw: ImageDraw.ImageDraw, label: str, font) -> tuple[str, int, int]:
        """Raccourcit une etiquette trop longue (elle deborderait sur la carte voisine)."""
        box = draw.textbbox((0, 0), label, font=font)
        width, height = box[2] - box[0], box[3] - box[1]
        # Limite en pixels absolus : la fenetre est dimensionnee sur les cartes, une limite
        # « tiers de la fenetre » tombait a 200 px et coupait toutes les etiquettes.
        limit = max(260, min(720, self.width - 16))
        # Ancienne boucle : « retirer 3 caracteres puis ajouter "..." » ne raccourcissait
        # jamais l'etiquette (3 de moins, 3 de plus) -> boucle infinie, fenetre gelee,
        # fantome noir et « Python ne repond pas » des qu'une etiquette depassait.
        base = label
        while width > limit and len(base) > 8:
            base = base[:-1].rstrip()
            label = base + "..."
            box = draw.textbbox((0, 0), label, font=font)
            width, height = box[2] - box[0], box[3] - box[1]
        return label, width, height

    @staticmethod
    def _covered_ratio(rect: Region, other: Region) -> float:
        """Part de `rect` qui chevauche `other` (0 = aucun, 1 = `rect` dans `other`)."""
        width = min(rect.right, other.right) - max(rect.x, other.x)
        height = min(rect.bottom, other.bottom) - max(rect.y, other.y)
        if width <= 0 or height <= 0:
            return 0.0
        return (width * height) / max(1, rect.w * rect.h)

    def _place_label(self, draw: ImageDraw.ImageDraw, item, region: Region,
                     color: tuple[int, int, int], frames: list[Region],
                     label_boxes: list[Region]) -> tuple[Region, str] | None:
        """Pose l'etiquette autour du cadre, centre sur la carte.

        Placement stable d'un cycle a l'autre (avant « ca part dans tous les sens ») :
        1. Cote primaire d'après la POSITION de la carte (pas d'après un recouvrement qui
           vacille) : une carte dont le haut est dans la moitie haute de l'ecran est
           etiquetee au-dessus, une carte de la moitie basse en dessous. Dans une grille
           a deux rangees, la rangee du haut garde « au-dessus » et la rangee du bas
           « dessous », d'un cycle a l'autre.
        2. Recouvrement mesure : chaque position candidate est indexee par la part de
           carte et d'etiquettes voisines qu'elle couvrirait. Le cote primaire recoit une
           avance (-0.02) ; il ne cede sa place que devant une position nettement moins
           couverte. Avant, on prenait la premiere position sous un seuil de 0,2 : un
           passage de 0,19 a 0,21 faisait sauter l'etiquette d'un cote a l'autre.
        Si toutes les positions sont occupes, la moins couverte est quand meme posee :
        mieux vaut une etiquette un peu superposee qui fluctue pas.
        """
        font = self._font(max(14, int(item.label_height)))
        label, width, height = self._truncate(draw, item.label, font)
        pad = max(4, int(item.outline_width) + 3)
        box_w, box_h = width + 12, height + 10
        cx = region.x + region.w // 2
        cy = region.y + region.h // 2
        above = (cx - box_w // 2, region.y - box_h - 6)
        below = (cx - box_w // 2, region.bottom + pad)
        right = (region.right + pad, cy - box_h // 2)
        left = (region.x - box_w - pad, cy - box_h // 2)
        # Cote primaire d'après la position de la carte, pas d'après un recouvrement qui
        # vacille : une carte dont le haut est dans la moitie haute de l'ecran est
        # etiquetee au-dessus, une carte de la moitie basse en dessous. Dans une grille
        # a deux rangees, la rangee du haut garde « au-dessus » et la rangee du bas
        # « dessous », d'un cycle a l'autre. Le recouvrement ne tranche que si le cote
        # primaire est nettement pire (il recoit une avance au score).
        primary_above = region.y < self.height // 2
        candidates = [above, below, right, left] if primary_above else [below, above, right, left]
        best: tuple[Region, float] | None = None
        for index, (x, y) in enumerate(candidates):
            x = max(0, min(int(x), self.width - box_w))
            y = max(0, min(int(y), self.height - box_h))
            rect = Region(x, y, box_w, box_h)
            score = sum(self._covered_ratio(rect, frame) for frame in frames if frame is not region)
            score += sum(self._covered_ratio(rect, box) for box in label_boxes)
            if index == 0:
                score -= 0.02  # avance au cote primaire : a egalite, il gagne
            if best is None or score < best[1]:
                best = (rect, score)
        if best is None:
            return None
        rect, _score = best
        self._paint_label(draw, rect, label, width, height, color, font)
        label_boxes.append(rect)
        return rect, label

    def _paint_label(self, draw: ImageDraw.ImageDraw, rect: Region, label: str,
                     width: int, height: int, color: tuple[int, int, int], font) -> None:
        x, y = rect.x, rect.y
        draw.rectangle([x - 2, y - 2, x + width + 14, y + height + 12], outline=SHADOW_RGB)
        draw.rectangle([x, y, x + width + 12, y + height + 10], fill=color, outline=color)
        light = 0.299 * color[0] + 0.587 * color[1] + 0.114 * color[2] < 150
        draw.text((x + 6, y + 4), label, font=font, fill=(255, 255, 255) if light else (14, 14, 14))

    def _draw_panel(self, draw: ImageDraw.ImageDraw, panel: Panel) -> None:
        if not panel.lines:
            return
        font = self._font(max(13, int(panel.label_height)))
        width = max([draw.textbbox((0, 0), text, font=font)[2] for text, _ in panel.lines] + [80]) + 16
        if any(panel.badges):
            width += 20   # les lignes a icone sont decalees de 20 px
        height = 12 + 22 * len(panel.lines)
        region = panel.region
        x, y = region.x, region.y
        draw.rectangle([x - 2, y - 2, x + width + 2, y + height + 2], outline=SHADOW_RGB)
        draw.rectangle([x, y, x + width, y + height], fill=(16, 16, 22), outline=self._safe(panel.color))
        for index, (text, color) in enumerate(panel.lines):
            row_y = y + 8 + 22 * index
            if index < len(panel.badges) and panel.badges[index]:
                # icone de priorite alignee sur la ligne : etoile = carte que le build
                # veut prendre, losange = objet a equiper
                self._draw_badge(draw, Region(x + 10, row_y + 9, 6, 12), panel.badges[index], radius=7)
                draw.text((x + 28, row_y), text, font=font, fill=self._safe(color))
            else:
                draw.text((x + 8, row_y), text, font=font, fill=self._safe(color))

    def paint(self, items) -> None:
        if not self.hwnd:
            return
        image = self.build_image(items)
        pixels = np.frombuffer(image.tobytes(), dtype=np.uint8).reshape(self.height, self.width, 3)
        alpha = np.full((self.height, self.width, 1), 255, dtype=np.uint8)
        bgra = np.ascontiguousarray(np.dstack((pixels[..., 2], pixels[..., 1], pixels[..., 0], alpha)))
        raw = bgra.tobytes()
        # Meme contenu et meme geometrie que le dernier paint : ne pas remapper la fenetre
        # layered. UpdateLayeredWindow a chaque cycle recomposait la DWM au-dessus du jeu
        # pour un identique ; sauter les paint inutiles laisse le jeu respirer et evite
        # d'accumuler du recomposition sur un jeu fenetre D3D.
        key = (self.left, self.top, self.width, self.height, hash(raw))
        if key == self._last_paint_key:
            return
        self._buffer[:] = raw
        self._update()
        self._last_paint_key = key

    def _update(self) -> None:
        point = wintypes.POINT(self.left, self.top)
        size = wintypes.SIZE(self.width, self.height)
        source = wintypes.POINT(0, 0)
        ok = user32.UpdateLayeredWindow(
            self.hwnd, self._hwnd_screen, ctypes.byref(point), ctypes.byref(size),
            self._mem_dc, ctypes.byref(source), KEY_COLORREF, None, ULW_COLORKEY,
        )
        if not ok:
            raise OSError(f"UpdateLayeredWindow failed ({ctypes.get_last_error()})")

    def clear(self) -> None:
        self.paint([])

    def move(self, left: int, top: int, width: int, height: int) -> None:
        width, height = max(1, int(width)), max(1, int(height))
        if (left, top, width, height) == (self.left, self.top, self.width, self.height):
            return
        self.left, self.top, self.width, self.height = int(left), int(top), width, height
        if self.hwnd:
            user32.SetWindowPos(self.hwnd, HWND_TOPMOST, self.left, self.top, width, height, SWP_NOACTIVATE)
            self._allocate()
            self._last_paint_key = None  # geometrie neuve : le prochain paint doit remapper

    # -- au-dessus du jeu ---------------------------------------------------
    def ensure_topmost(self) -> bool:
        """Rappelle la fenetre en tete de la bande « toujours au-dessus ». Faux si elle n'est plus.

        Alt+Tab : la fenetre activee remonte au-dessus de l'overlay dans cette meme bande
        (le jeu est lui-meme topmost). L'overlay reste vivant mais cache derriere le jeu :
        sans rappel, plus aucun dessin ne se voit, et F8 n'y change rien.

        Attention mesuree sur Windows : `HWND_TOPMOST` sur une fenetre deja topmost ne deplace
        rien (Windows ne reordonne pas une fenetre deja dans la bande). Le rappel qui remet
        vraiment au-dessus est `HWND_TOP`, qui garde le style topmost mais replace en tete.
        Appele a chaque cycle : ne vole ni focus ni clic (SWP_NOACTIVATE, rien ne bouge).
        """
        if not self.hwnd or not user32.IsWindow(self.hwnd):
            return False
        if self.hidden:
            return True   # retiree volontairement par le watchdog : ne pas la rappeler au-dessus du jeu
        if not user32.IsWindowVisible(self.hwnd):
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        # Le re-ordonnancement Z (SetWindowPos HWND_TOP) a CHAQUE cycle sollicitait le jeu
        # fenetre D3D au-dessus duquel cette fenetre vit ; le throtter a ~1 s garde la
        # recuperation Alt+Tab rapide (sous la seconde) sans toucher le jeu a chaque cycle.
        now = time.monotonic()
        if now - self._last_topmost_fix >= 1.0:
            user32.SetWindowPos(
                self.hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
            )
            self._last_topmost_fix = now
        if not (user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST):
            # un autre logiciel lui a retire le style : le rendre, puis remonter en tete
            user32.SetWindowPos(
                self.hwnd, HWND_TOPMOST, 0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
            )
            user32.SetWindowPos(
                self.hwnd, HWND_TOP, 0, 0, 0, 0,
                SWP_NOSIZE | SWP_NOMOVE | SWP_NOACTIVATE,
            )
        return bool(user32.GetWindowLongW(self.hwnd, GWL_EXSTYLE) & WS_EX_TOPMOST)

    # -- masque volontaire (watchdog) --------------------------------------
    def hide(self) -> None:
        """Retire la fenetre de l'ecran sans la detruire : laisse le jeu noir respirer."""
        self.hidden = True
        if self.hwnd:
            user32.ShowWindow(self.hwnd, SW_HIDE)

    def show(self) -> None:
        """Reaffiche la fenetre masquee par le watchdog, sans voler le focus."""
        self.hidden = False
        if self.hwnd:
            user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)

    # -- messages ----------------------------------------------------------
    def pump(self) -> bool:
        """Traite les messages de la fenetre. Faux si la fenetre doit fermer."""
        if not self.hwnd:
            return True
        message = wintypes.MSG()
        while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_REMOVE):
            if message.message == WM_QUIT:
                return False
            user32.TranslateMessage(ctypes.byref(message))
            user32.DispatchMessageW(ctypes.byref(message))
        return True

    def close(self) -> None:
        if not self.hwnd:
            return
        try:
            if self._bitmap:
                gdi32.SelectObject(self._mem_dc, self._old_bitmap)
                gdi32.DeleteObject(self._bitmap)
            if self._mem_dc:
                gdi32.DeleteDC(self._mem_dc)
            if self._hwnd_screen:
                user32.ReleaseDC(0, self._hwnd_screen)
            user32.DestroyWindow(self.hwnd)
        finally:
            self.hwnd = None
            self._bitmap = None
            self._mem_dc = None
            self._hwnd_screen = None

    def is_alive(self) -> bool:
        return bool(self.hwnd) and bool(user32.IsWindow(self.hwnd))


class OverlayHost:
    """L'overlay sur un fil dedie, qui ne fait QUE traiter les messages de sa fenetre.

    Avant, la fenetre appartenait au fil de la boucle (capture + OCR) et ses messages
    n'etaient lus que deux fois par cycle. Un OCR long (chargement du modele, ecran a
    100+ blocs), une capture lente ou un sleep suffisaient a depasser 5 s : Windows
    declarait la fenetre gelee (« Python ne repond pas ») et posait a sa place un fantome
    opaque noir sur les cartes. Ici, le fil de la fenetre attend ses messages en continu
    (MsgWaitForMultipleObjects) et execute les ordres de la boucle (peindre, deplacer,
    masquer) qu'on lui poste ; la boucle peut mettre 10 s a faire son OCR, la fenetre
    reste vivante. Meme interface que OverlayWindow pour app.py.
    """

    def __init__(self, left: int, top: int, width: int, height: int, title: str = "CZN Overlay") -> None:
        self.window = OverlayWindow(left, top, width, height, title)
        self._calls: queue.SimpleQueue = queue.SimpleQueue()
        self._thread: threading.Thread | None = None
        self._thread_id = 0
        self._alive = False
        self._stopping = False
        self._quit = False

    # -- attributs lus par la boucle ----------------------------------------------
    @property
    def hidden(self) -> bool:
        return self.window.hidden

    @property
    def last_labels(self) -> list:
        return list(getattr(self.window, "last_labels", []) or [])

    @property
    def hwnd(self):
        return self.window.hwnd

    # -- fil de la fenetre --------------------------------------------------------
    def create(self, timeout: float = 10.0) -> None:
        ready = threading.Event()
        failure: list[BaseException] = []

        def main() -> None:
            self._thread_id = kernel32.GetCurrentThreadId()
            try:
                self.window.create()
            except BaseException as exc:  # remonte a l'appelant
                failure.append(exc)
                ready.set()
                return
            self._alive = True
            ready.set()
            try:
                self._loop()
            except Exception:
                log.exception("overlay window thread crashed")
            finally:
                self._alive = False
                self._drain(cancel=True)
                try:
                    self.window.close()   # DestroyWindow doit venir du fil proprietaire
                except Exception:
                    log.exception("overlay window close failed")

        self._thread = threading.Thread(target=main, name="czn-overlay-window", daemon=True)
        self._thread.start()
        if not ready.wait(timeout):
            raise OSError("overlay window thread did not start")
        if failure:
            raise failure[0]

    def _loop(self) -> None:
        message = wintypes.MSG()
        while not self._stopping:
            while user32.PeekMessageW(ctypes.byref(message), None, 0, 0, PM_REMOVE):
                if message.message == WM_QUIT:
                    self._quit = True
                    return
                user32.TranslateMessage(ctypes.byref(message))
                user32.DispatchMessageW(ctypes.byref(message))
            self._drain()
            if self._stopping:
                break
            # dort jusqu'au prochain message ou ordre, 50 ms maximum
            user32.MsgWaitForMultipleObjects(0, None, False, 50, QS_ALLINPUT)

    def _drain(self, cancel: bool = False) -> None:
        while True:
            try:
                fn, args, done, box = self._calls.get_nowait()
            except queue.Empty:
                return
            if not cancel:
                try:
                    box["value"] = fn(*args)
                except BaseException as exc:
                    box["error"] = exc
            done.set()

    def _call(self, fn, *args, default=None, timeout: float = 4.0):
        """Execute `fn` sur le fil de la fenetre et rend son resultat (jamais de blocage infini)."""
        if not self._alive or self._thread is None:
            return default
        if threading.get_ident() == self._thread.ident:
            return fn(*args)
        done = threading.Event()
        box: dict = {}
        self._calls.put((fn, args, done, box))
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_APP_WAKE, 0, 0)
        if not done.wait(timeout):
            log.warning("overlay window thread busy: %s skipped", getattr(fn, "__name__", fn))
            return default
        if "error" in box:
            raise box["error"]
        return box.get("value", default)

    # -- meme interface que OverlayWindow --------------------------------------
    def paint(self, items) -> None:
        self._call(self.window.paint, list(items))

    def clear(self) -> None:
        self._call(self.window.clear)

    def build_image(self, items):
        if not self._alive:
            return self.window.build_image(items)
        return self._call(self.window.build_image, list(items))

    def move(self, left: int, top: int, width: int, height: int) -> None:
        self._call(self.window.move, left, top, width, height)

    def hide(self) -> None:
        self._call(self.window.hide)

    def show(self) -> None:
        self._call(self.window.show)

    def ensure_topmost(self) -> bool:
        if not self._alive:
            return False
        # pas de reponse a temps = fil occupe, pas fenetre perdue : ne pas la recreer
        return bool(self._call(self.window.ensure_topmost, default=True))

    def pump(self) -> bool:
        """Les messages sont traites par le fil de la fenetre : rien a faire ici."""
        return not self._quit

    def is_alive(self) -> bool:
        return self._alive and self.window.is_alive()

    def close(self) -> None:
        self._stopping = True
        if self._thread_id:
            user32.PostThreadMessageW(self._thread_id, WM_APP_WAKE, 0, 0)
        if self._thread is not None and self._thread is not threading.current_thread():
            self._thread.join(timeout=3.0)
