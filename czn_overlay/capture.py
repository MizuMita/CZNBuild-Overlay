"""Capture d'ecran: localise la fenetre du jeu et en lit des zones (lecture seule).

Lecture de pixels deja affiches. La capture par fenetre (PrintWindow) envoie
WM_PRINTCLIENT a la fenetre du jeu et peut se bloquer si celle-ci ne repond pas :
elle est donc chronometree et repliee sur la capture d'ecran (voir WindowPixelGrabber).
"""

from __future__ import annotations

import ctypes
import threading
from ctypes import wintypes
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Iterable

import numpy as np

user32 = ctypes.WinDLL("user32", use_last_error=True)
kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
dwmapi = ctypes.WinDLL("dwmapi", use_last_error=True)
gdi32 = ctypes.WinDLL("gdi32", use_last_error=True)

GWL_STYLE = -16
WS_VISIBLE = 0x10000000
DWMWA_EXTENDED_FRAME_BOUNDS = 9
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

EnumWindowsProc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)
user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
user32.IsWindowVisible.restype = wintypes.BOOL
user32.GetWindowTextW.restype = ctypes.c_int
user32.GetWindowTextLengthW.restype = ctypes.c_int
user32.GetWindowLongW.restype = wintypes.LONG
dwmapi.DwmGetWindowAttribute.restype = ctypes.HRESULT
kernel32.QueryFullProcessImageNameW.restype = wintypes.BOOL
kernel32.OpenProcess.restype = wintypes.HANDLE

# Prototype GDI / PrintWindow (capture du contenu d'une fenetre).
user32.GetDC.argtypes = [wintypes.HWND]
user32.GetDC.restype = wintypes.HDC
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.PrintWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.c_uint]
user32.PrintWindow.restype = wintypes.BOOL
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleBitmap.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int]
gdi32.CreateCompatibleBitmap.restype = wintypes.HBITMAP
gdi32.SelectObject.argtypes = [wintypes.HDC, wintypes.HGDIOBJ]
gdi32.SelectObject.restype = wintypes.HGDIOBJ
gdi32.GetBitmapBits.argtypes = [wintypes.HBITMAP, ctypes.c_long, ctypes.c_void_p]
gdi32.GetBitmapBits.restype = ctypes.c_long
gdi32.DeleteObject.argtypes = [wintypes.HGDIOBJ]
gdi32.DeleteObject.restype = wintypes.BOOL
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.restype = wintypes.BOOL


@dataclass
class WindowInfo:
    hwnd: int
    title: str
    left: int
    top: int
    width: int
    height: int
    process: str = ""

    @property
    def region(self) -> tuple[int, int, int, int]:
        return self.left, self.top, self.width, self.height

    @property
    def area(self) -> int:
        return self.width * self.height


def _window_title(hwnd: int) -> str:
    length = user32.GetWindowTextLengthW(hwnd)
    if not length:
        return ""
    buffer = ctypes.create_unicode_buffer(length + 1)
    user32.GetWindowTextW(hwnd, buffer, length + 1)
    return buffer.value or ""


def _window_bounds(hwnd: int) -> tuple[int, int, int, int] | None:
    rect = wintypes.RECT()
    if dwmapi.DwmGetWindowAttribute(
        wintypes.HWND(hwnd),
        ctypes.c_int(DWMWA_EXTENDED_FRAME_BOUNDS),
        ctypes.byref(rect),
        ctypes.sizeof(rect),
    ) != 0:
        if user32.GetWindowRect(wintypes.HWND(hwnd), ctypes.byref(rect)) == 0:
            return None
    left, top, right, bottom = rect.left, rect.top, rect.right, rect.bottom
    if right <= left or bottom <= top:
        return None
    return left, top, right - left, bottom - top


def _window_process_name(hwnd: int) -> str:
    """Nom de l'executable proprietaire de la fenetre (sert a ne pas se tromper de fenetre)."""
    pid = wintypes.DWORD()
    user32.GetWindowThreadProcessId(wintypes.HWND(hwnd), ctypes.byref(pid))
    if not pid.value:
        return ""
    handle = kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid.value)
    if not handle:
        return ""
    try:
        buffer = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if kernel32.QueryFullProcessImageNameW(handle, 0, buffer, ctypes.byref(size)):
            return Path(buffer.value).name.lower()
    finally:
        kernel32.CloseHandle(handle)
    return ""


def list_windows(with_process: bool = True) -> list[WindowInfo]:
    windows: list[WindowInfo] = []

    def callback(hwnd: int, _lparam: int) -> bool:
        if not user32.IsWindowVisible(hwnd):
            return True
        if not (user32.GetWindowLongW(hwnd, GWL_STYLE) & WS_VISIBLE):
            return True
        title = _window_title(hwnd)
        if not title:
            return True
        bounds = _window_bounds(hwnd)
        if bounds is None:
            return True
        process = _window_process_name(hwnd) if with_process else ""
        windows.append(WindowInfo(hwnd, title, *bounds, process))
        return True

    user32.EnumWindows(EnumWindowsProc(callback), 0)
    return windows


def _title_score(title: str, needle: str) -> int:
    lowered = title.strip().lower()
    if lowered == needle:
        return 3
    if lowered.startswith(needle):
        return 2
    if needle in lowered:
        return 1
    return 0


def find_game_window(
    title_match: str = "Chaos Zero Nightmare",
    process_names: Iterable[str] = (),
) -> WindowInfo | None:
    """Fenetre du jeu.

    Le titre seul suffit rarement (un navigateur ouvert sur le site du jeu fait aussi
    "Chaos Zero Nightmare"). On filtre donc par executable quand process_names est
    renseignee, puis on prend la meilleure correspondance de titre, taille a l'appui.
    """
    needle = title_match.strip().lower()
    if not needle:
        return None
    wanted = {str(name).strip().lower() for name in (process_names or ()) if str(name).strip()}

    candidates: list[WindowInfo] = []
    for window in list_windows():
        score = _title_score(window.title, needle)
        if not score:
            continue
        if wanted:
            if not window.process:
                continue
            if not any(name in window.process for name in wanted):
                continue
        candidates.append(window)

    if not candidates:
        return None
    candidates.sort(key=lambda w: (_title_score(w.title, needle), w.area), reverse=True)
    return candidates[0]


class ScreenGrabber:
    """Enveloppe mss: une capture par appel, reutilisee en boucle."""

    def __init__(self, monitor: int = 1) -> None:
        import mss  # import differe: échec clair si le paquet manque

        self._sct = mss.mss()
        self.monitor = self._sct.monitors[monitor]

    def grab(self, region: tuple[int, int, int, int] | None = None) -> np.ndarray:
        """Retourne une image numpy BGR (h, w, 3)."""
        box = region or {k: self.monitor[k] for k in ("left", "top", "width", "height")}
        if isinstance(box, tuple):
            left, top, width, height = box
            box = {"left": left, "top": top, "width": width, "height": height}
        shot = self._sct.grab(box)
        channels = len(shot.bgra) // max(1, shot.width * shot.height)
        arr = np.frombuffer(shot.bgra, dtype=np.uint8).reshape(shot.height, shot.width, channels)
        return arr[:, :, :3].copy()  # BGRA -> BGR (convention OpenCV)

    def close(self) -> None:
        self._sct.close()


PW_RENDERFULLCONTENT = 2


def frame_is_blank(image: np.ndarray) -> bool:
    """Vrai si l'image est inexploitable (tout noir): PrintWindow peut rendre du noir."""
    if image is None or image.size == 0:
        return True
    return float(image.max()) < 8.0 or float(image.std()) < 1.5


class WindowPixelGrabber:
    """Lit les pixels d'UNE fenetre (PrintWindow), pas ceux de l'ecran.

    Interet decisif : l'overlay n'est pas dans l'image. Sinon l'overlay lirait ses
    propres etiquettes de carte par OCR et se mettrait a les surligner elles-memes.

    Attention : PrintWindow est SYNCHRONE. Il envoie WM_PRINTCLIENT a la procedure
    de fenetre du jeu et attend son retour. Un jeu fenetre Unity en pleine
    transition de scene peut cesser de repondre : PrintWindow bloque alors
    l'appelant indefiniment (observe sur CZN : boucle d'overlay silencieuse, jeu
    reste au noir tant que l'overlay est actif). PrintWindow tourne donc dans un
    fil de travail daemon avec un delai ; au-de-la, ou si la fenetre refuse, elle
    est marquee echouee et l'appelant bascule sur la capture d'ecran. Apres
    plusieurs blocages consecutifs, la fenetre reste degadee pour la session.
    """

    def __init__(self, timeout: float = 0.4, max_stalls: int = 3) -> None:
        self._cache: dict[tuple[int, int, int], dict] = {}
        self.failed: set[int] = set()
        self._timeout = timeout
        self._max_stalls = max_stalls
        self._stalls = 0
        self._worker = None
        self._worker_done = threading.Event()
        self._worker_result = None
        self._worker_lock = threading.Lock()

    def _buffers(self, hwnd: int, width: int, height: int) -> dict | None:
        key = (hwnd, width, height)
        entry = self._cache.get(key)
        if entry is not None:
            return entry
        screen_dc = user32.GetDC(0)
        if not screen_dc:
            return None
        try:
            mem_dc = gdi32.CreateCompatibleDC(screen_dc)
            bitmap = gdi32.CreateCompatibleBitmap(screen_dc, width, height)
            if not mem_dc or not bitmap:
                return None
            previous = gdi32.SelectObject(mem_dc, bitmap)
            entry = {
                "screen_dc": screen_dc,
                "mem_dc": mem_dc,
                "bitmap": bitmap,
                "previous": previous,
                "buffer": ctypes.create_string_buffer(width * height * 4),
                "size": width * height * 4,
            }
        except Exception:
            user32.ReleaseDC(0, screen_dc)
            return None
        self._cache[key] = entry
        return entry

    def _print_job(self, hwnd: int, entry: dict, width: int, height: int) -> None:
        """Tour de travail : PrintWindow + copie des pixels. Ne leve jamais d'exception.

        Peut rester bloquee indefiniment si la fenetre du jeu ne repond pas a
        WM_PRINTCLIENT ; l'appelant vit ce blocage via un delai et ne l'attend pas.
        """
        try:
            ok = user32.PrintWindow(wintypes.HWND(hwnd), entry["mem_dc"], PW_RENDERFULLCONTENT)
            result = None
            if ok:
                copied = gdi32.GetBitmapBits(entry["bitmap"], entry["size"], entry["buffer"])
                if copied:
                    image = np.frombuffer(entry["buffer"], dtype=np.uint8, count=entry["size"])
                    result = image.reshape(height, width, 4)[:, :, :3].copy()
            self._worker_result = result
        except Exception:
            self._worker_result = None
        finally:
            self._worker_done.set()

    def grab(self, hwnd: int, width: int, height: int) -> np.ndarray | None:
        """Image BGR du contenu de la fenetre, ou None si PrintWindow refuse ou bloque.

        Jamais plus d'un fil de travail a la fois : si le PrintWindow precedent
        bloque encore, ce cycle-ci bascule directement sur la capture d'ecran.
        """
        if not hwnd or (hwnd, width, height) in self.failed:
            return None
        entry = self._buffers(hwnd, width, height)
        if entry is None:
            self.failed.add(hwnd)
            return None
        with self._worker_lock:
            if self._worker is not None and self._worker.is_alive():
                return None   # blocage precedant toujours en cours : pas de deuxieme PrintWindow
            self._worker_done.clear()
            self._worker_result = None
            self._worker = threading.Thread(
                target=self._print_job, args=(hwnd, entry, width, height), daemon=True,
            )
            self._worker.start()
        if not self._worker_done.wait(self._timeout):
            # Le jeu ne repond pas a PrintWindow : on le note, l'appelant bascule.
            self._stalls += 1
            if self._stalls >= self._max_stalls:
                self.failed.add(hwnd)   # degadee pour le reste de la session
            return None
        image = self._worker_result
        if image is None:
            self.failed.add(hwnd)
            return None
        if frame_is_blank(image):
            # Fenetre 3D qui ne rend rien dans un bitmap GDI : on le note, l'appelant bascule.
            self.failed.add(hwnd)
            return None
        self._stalls = 0
        return image

    def release(self) -> None:
        for entry in self._cache.values():
            try:
                gdi32.SelectObject(entry["mem_dc"], entry["previous"])
                gdi32.DeleteObject(entry["bitmap"])
                gdi32.DeleteDC(entry["mem_dc"])
                user32.ReleaseDC(0, entry["screen_dc"])
            except Exception:
                pass
        self._cache.clear()


def primary_monitor_region() -> tuple[int, int, int, int]:
    import mss

    with mss.mss() as sct:
        mon = sct.monitors[1]
    return mon["left"], mon["top"], mon["width"], mon["height"]


def describe_windows(printer: Callable[[str], None] | None = None) -> list[WindowInfo]:
    printer = printer or print
    windows = list_windows()
    for win in sorted(windows, key=lambda w: w.area, reverse=True)[:25]:
        printer(f"  {win.width}x{win.height} @({win.left},{win.top})  [{win.process or '?'}]  {win.title}")
    return windows
