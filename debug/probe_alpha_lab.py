"""Laboratoire : quelle variante de rendu Win32 rend reellement transparent.

Pour chaque variante : cree une fenetre superposee, dessine un rectangle rouge,
capture l'ecran et verifie si les zones NON dessinees restent intactes
(transparent) ou deviennent noires (opaque).
"""

from __future__ import annotations

import ctypes
import sys
import time
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")
except Exception:
    pass

import numpy as np
from PIL import Image, ImageDraw

from czn_overlay.capture import ScreenGrabber

user32 = ctypes.windll.user32
gdi32 = ctypes.windll.gdi32
kernel32 = ctypes.windll.kernel32

WS_POPUP = 0x80000000
WS_EX_LAYERED = 0x00080000
WS_EX_TRANSPARENT = 0x00000020
WS_EX_TOPMOST = 0x00000008
WS_EX_TOOLWINDOW = 0x00000080
SW_SHOWNOACTIVATE = 4
SWP_NOACTIVATE = 0x0010
SWP_SHOWWINDOW = 0x0040
HWND_TOPMOST = -1
ULW_ALPHA = 2
ULW_OPAQUE = 4
AC_SRC_OVER = 0
AC_SRC_ALPHA = 1
LWA_ALPHA = 2
DIB_RGB_COLORS = 0
IDC_ARROW = 0x7F

Grabber = ScreenGrabber()
LEFT, TOP, W, H = 200, 200, 420, 300
BOX = (60, 60, 200, 120)
for _name, _type in (("HDC", ctypes.c_void_p), ("COLORREF", wintypes.DWORD),
                     ("HBITMAP", ctypes.c_void_p), ("HMENU", ctypes.c_void_p),
                     ("LRESULT", ctypes.c_ssize_t)):
    if not hasattr(wintypes, _name):
        setattr(wintypes, _name, _type)

WNDPROC = ctypes.CFUNCTYPE(ctypes.c_int, wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)

# prototypes explicites : evite toute troncature de handle/pointeur sur 64 bits
kernel32.GetModuleHandleW.restype = wintypes.HINSTANCE
user32.DefWindowProcW.restype = wintypes.LRESULT
user32.DefWindowProcW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
user32.LoadCursorW.restype = wintypes.HANDLE
user32.LoadCursorW.argtypes = [wintypes.HINSTANCE, ctypes.c_void_p]
user32.RegisterClassExW.restype = wintypes.ATOM
user32.RegisterClassExW.argtypes = [ctypes.POINTER(WNDCLASSEXW)] if False else [ctypes.c_void_p]
user32.CreateWindowExW.restype = wintypes.HWND
user32.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD,
                                   ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int, wintypes.HWND,
                                   wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
user32.SetWindowPos.restype = wintypes.BOOL
user32.SetWindowPos.argtypes = [wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                                ctypes.c_int, wintypes.UINT]
user32.ShowWindow.restype = wintypes.BOOL
user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
user32.GetDC.restype = wintypes.HDC
user32.GetDC.argtypes = [wintypes.HWND]
user32.ReleaseDC.argtypes = [wintypes.HWND, wintypes.HDC]
user32.DestroyWindow.restype = wintypes.BOOL
user32.DestroyWindow.argtypes = [wintypes.HWND]
user32.UnregisterClassW.restype = wintypes.BOOL
user32.UnregisterClassW.argtypes = [wintypes.LPCWSTR, wintypes.HINSTANCE]
user32.SetLayeredWindowAttributes.restype = wintypes.BOOL
user32.SetLayeredWindowAttributes.argtypes = [wintypes.HWND, wintypes.COLORREF, ctypes.c_ubyte, wintypes.DWORD]
user32.UpdateLayeredWindow.restype = wintypes.BOOL
user32.UpdateLayeredWindow.argtypes = [wintypes.HWND, wintypes.HDC, ctypes.POINTER(wintypes.POINT),
                                       ctypes.POINTER(wintypes.SIZE), wintypes.HDC,
                                       ctypes.POINTER(wintypes.POINT), wintypes.COLORREF,
                                       ctypes.c_void_p, wintypes.DWORD]
gdi32.CreateCompatibleDC.restype = wintypes.HDC
gdi32.CreateCompatibleDC.argtypes = [wintypes.HDC]
gdi32.DeleteDC.argtypes = [wintypes.HDC]
gdi32.CreateDIBSection.restype = wintypes.HBITMAP
gdi32.CreateDIBSection.argtypes = [wintypes.HDC, ctypes.c_void_p, wintypes.UINT, ctypes.POINTER(ctypes.c_void_p),
                                   ctypes.c_void_p, wintypes.UINT]
gdi32.SelectObject.restype = ctypes.c_void_p
gdi32.SelectObject.argtypes = [wintypes.HDC, ctypes.c_void_p]
gdi32.DeleteObject.argtypes = [ctypes.c_void_p]
gdi32.BitBlt.restype = wintypes.BOOL
gdi32.BitBlt.argtypes = [wintypes.HDC, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                         wintypes.HDC, ctypes.c_int, ctypes.c_int, wintypes.DWORD]


class WNDCLASSEXW(ctypes.Structure):
    _fields_ = [("cbSize", wintypes.UINT), ("style", wintypes.UINT), ("lpfnWndProc", WNDPROC),
                ("cbClsExtra", ctypes.c_int), ("cbWndExtra", ctypes.c_int), ("hInstance", wintypes.HINSTANCE),
                ("hIcon", wintypes.HICON), ("hCursor", wintypes.HANDLE), ("hbrBackground", wintypes.HBRUSH),
                ("lpszMenuName", wintypes.LPCWSTR), ("lpszClassName", wintypes.LPCWSTR), ("hIconSm", wintypes.HICON)]


class BITMAPINFOHEADER(ctypes.Structure):
    _fields_ = [("biSize", wintypes.DWORD), ("biWidth", ctypes.c_long), ("biHeight", ctypes.c_long),
                ("biPlanes", wintypes.WORD), ("biBitCount", wintypes.WORD), ("biCompression", wintypes.DWORD),
                ("biSizeImage", wintypes.DWORD), ("biXPelsPerMeter", ctypes.c_long),
                ("biYPelsPerMeter", ctypes.c_long), ("biClrUsed", wintypes.DWORD), ("biClrImportant", wintypes.DWORD)]


class BLENDFUNCTION(ctypes.Structure):
    _fields_ = [("BlendOp", ctypes.c_ubyte), ("AlphaFormat", ctypes.c_ubyte),
                ("SourceConstantAlpha", ctypes.c_ubyte), ("AlphaBlendFlags", ctypes.c_ubyte)]


def sample(region):
    return Grabber.grab(region)


def base_image():
    img = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(img)
    d.rectangle([BOX[0], BOX[1], BOX[0] + BOX[2] - 1, BOX[1] + BOX[3] - 1], fill=(255, 0, 0, 90))
    d.rectangle([BOX[0], BOX[1], BOX[0] + BOX[2] - 1, BOX[1] + BOX[3] - 1], outline=(255, 0, 0, 255))
    return img


def bgra_variants(img):
    px = np.frombuffer(img.tobytes(), dtype=np.uint8).reshape(H, W, 4)
    straight = np.dstack((px[..., 2], px[..., 1], px[..., 0], px[..., 3]))
    a = px[..., 3:4].astype(np.uint16)
    rgb = (px[..., :3].astype(np.uint16) * a // 255).astype(np.uint8)
    premul = np.dstack((rgb[..., 2], rgb[..., 1], rgb[..., 0], px[..., 3]))
    return np.ascontiguousarray(straight), np.ascontiguousarray(premul)


STRAIGHT, PREMUL = bgra_variants(base_image())


class Lab:
    def __init__(self, name, topdown=True, use_pvbits=False, dst_screen=True):
        self.name = name
        self.topdown = topdown
        self.use_pvbits = use_pvbits
        self.dst_screen = dst_screen
        self.hwnd = None
        self.mem_dc = None
        self.screen_dc = None
        self.bitmap = None
        self.buffer = None
        self.bits = None
        self.proc = WNDPROC(self._proc)

    def _proc(self, hwnd, msg, wparam, lparam):
        return user32.DefWindowProcW(hwnd, msg, wparam, lparam)

    def create(self):
        cls = f"CZNLab{self.name}"
        info = WNDCLASSEXW()
        info.cbSize = ctypes.sizeof(WNDCLASSEXW)
        info.lpfnWndProc = self.proc
        instance = kernel32.GetModuleHandleW(None)
        info.hInstance = instance
        info.hCursor = user32.LoadCursorW(0, IDC_ARROW)
        info.lpszClassName = cls
        user32.RegisterClassExW(ctypes.byref(info))
        self.hwnd = user32.CreateWindowExW(
            WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW,
            cls, "CZN lab", WS_POPUP, LEFT, TOP, W, H, None, None, instance, None)
        user32.SetWindowPos(self.hwnd, HWND_TOPMOST, LEFT, TOP, W, H, SWP_NOACTIVATE | SWP_SHOWWINDOW)
        user32.ShowWindow(self.hwnd, SW_SHOWNOACTIVATE)
        time.sleep(0.25)

    def allocate(self):
        self.screen_dc = user32.GetDC(0) if self.dst_screen else user32.GetDC(self.hwnd)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        header = BITMAPINFOHEADER()
        header.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        header.biWidth = W
        header.biHeight = -H if self.topdown else H
        header.biPlanes = 1
        header.biBitCount = 32
        header.biCompression = 0
        self.buffer = (ctypes.c_ubyte * (W * H * 4))()
        if self.use_pvbits:
            self.bits = ctypes.cast(self.buffer, ctypes.c_void_p)
        else:
            self.bits = None
        bits_ptr = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.mem_dc, ctypes.byref(header), DIB_RGB_COLORS,
                                            ctypes.byref(bits_ptr), self.bits, 0)
        if not self.bitmap:
            raise OSError("CreateDIBSection failed")
        if not self.use_pvbits:
            self.buffer = (ctypes.c_ubyte * (W * H * 4)).from_address(bits_ptr.value)
        gdi32.SelectObject(self.mem_dc, self.bitmap)

    def upload(self, data):
        self.buffer[:] = bytes(np.asarray(data, dtype=np.uint8).tobytes())

    def update(self, alpha_format=AC_SRC_ALPHA, constant=255, flags=ULW_ALPHA):
        point = wintypes.POINT(LEFT, TOP)
        size = wintypes.SIZE(W, H)
        src = wintypes.POINT(0, 0)
        blend = BLENDFUNCTION(AC_SRC_OVER, alpha_format, constant, 0)
        ok = user32.UpdateLayeredWindow(self.hwnd, self.screen_dc, ctypes.byref(point), ctypes.byref(size),
                                        self.mem_dc, ctypes.byref(src), 0, ctypes.byref(blend), flags)
        if not ok:
            print(f"  [{self.name}] UpdateLayeredWindow failed ({ctypes.get_last_error()})")

    def layered_attr(self, alpha):
        # temoin : fenetre superposee via SetLayeredWindowAttributes + dessin GDI dans la fenetre
        user32.SetLayeredWindowAttributes(self.hwnd, 0, alpha, LWA_ALPHA)
        window_dc = user32.GetDC(self.hwnd)
        gdi32.BitBlt(window_dc, 0, 0, W, H, self.mem_dc, 0, 0, 0x00CC0020)
        user32.ReleaseDC(self.hwnd, window_dc)

    def close(self):
        if self.bitmap:
            gdi32.DeleteObject(self.bitmap)
        if self.mem_dc:
            gdi32.DeleteDC(self.mem_dc)
        if self.screen_dc:
            user32.ReleaseDC(0 if self.dst_screen else self.hwnd, self.screen_dc)
        if self.hwnd:
            user32.DestroyWindow(self.hwnd)
        user32.UnregisterClassW(f"CZNLab{self.name}", kernel32.GetModuleHandleW(None))


def measure(label, before):
    time.sleep(0.5)
    after = sample((LEFT, TOP, W, H))
    import re
    import cv2
    from pathlib import Path
    from PIL import ImageGrab
    pil = ImageGrab.grab(bbox=(LEFT, TOP, LEFT + W, TOP + H))
    pil_px = pil.convert("RGB").getpixel((10, 10))
    pil_box = pil.convert("RGB").getpixel((BOX[0] + 100, BOX[1] + 60))
    print(f"   [Pillow/DXGI] background={pil_px} interior={pil_box}")
    out_dir = ROOT / "debug" / "alpha_lab"
    out_dir.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r"[^a-z0-9]+", "_", label.lower())[:36]
    cv2.imwrite(str(out_dir / f"{slug}.png"), after)
    trans_before = before[10, 10]
    trans_after = after[10, 10]
    box_after = after[BOX[1] + 60, BOX[0] + 100]
    border_after = after[BOX[1] + 60, BOX[0] + 2]
    unchanged = bool(np.array_equal(trans_before, trans_after))
    changed = int((np.abs(after.astype(int) - before.astype(int)).sum(axis=2) > 12).sum())
    verdict = "TRANSPARENT ok" if unchanged else f"OPAQUE ({changed}/{W * H} pixels changed outside the drawing)"
    print(f"{label:44s} background={tuple(int(v) for v in trans_before)}->{tuple(int(v) for v in trans_after)} "
          f"interior={tuple(int(v) for v in box_after)} border={tuple(int(v) for v in border_after)}  -> {verdict}")
    return unchanged


def run_variant(label, data, topdown=True, use_pvbits=False, dst_screen=True,
                alpha_format=AC_SRC_ALPHA, constant=255, flags=ULW_ALPHA, attr_alpha=None):
    before = sample((LEFT, TOP, W, H))
    lab = Lab(label.replace(" ", "_")[:8] if False else f"V{len(RUN_LOG)}", topdown, use_pvbits, dst_screen)
    lab.create()
    lab.allocate()
    lab.upload(data)
    probe_index = (BOX[1] + 60) * W + (BOX[0] + 100)
    print(f"   [DIB memory] transparent pixel={tuple(lab.buffer[0:4])} "
          f"rectangle pixel={tuple(lab.buffer[probe_index * 4:probe_index * 4 + 4])}")
    if attr_alpha is not None:
        lab.layered_attr(attr_alpha)
    else:
        lab.update(alpha_format, constant, flags)
    ok = measure(label, before)
    lab.close()
    time.sleep(0.35)
    RUN_LOG.append((label, ok))


RUN_LOG: list[tuple[str, bool]] = []

flip = lambda arr: arr[::-1]  # DIB bottom-up = lignes de bas en haut

class BITMAPINFO(ctypes.Structure):
    _fields_ = [("bmiHeader", BITMAPINFOHEADER), ("bmiColors", wintypes.DWORD * 4)]


class LabBF(Lab):
    """DIB 32 bits avec masques BI_BITFIELDS : variante ou l'alpha serait pris en compte."""

    def allocate(self):
        self.screen_dc = user32.GetDC(0)
        self.mem_dc = gdi32.CreateCompatibleDC(self.screen_dc)
        info = BITMAPINFO()
        info.bmiHeader.biSize = ctypes.sizeof(BITMAPINFOHEADER)
        info.bmiHeader.biWidth = W
        info.bmiHeader.biHeight = -H
        info.bmiHeader.biPlanes = 1
        info.bmiHeader.biBitCount = 32
        info.bmiHeader.biCompression = 3  # BI_BITFIELDS
        info.bmiColors[0] = 0x00FF0000
        info.bmiColors[1] = 0x0000FF00
        info.bmiColors[2] = 0x000000FF
        bits_ptr = ctypes.c_void_p()
        self.bitmap = gdi32.CreateDIBSection(self.mem_dc, ctypes.byref(info), DIB_RGB_COLORS,
                                             ctypes.byref(bits_ptr), None, 0)
        if not self.bitmap:
            raise OSError("CreateDIBSection BI_BITFIELDS failed")
        self.buffer = (ctypes.c_ubyte * (W * H * 4)).from_address(bits_ptr.value)
        gdi32.SelectObject(self.mem_dc, self.bitmap)


before_n = sample((LEFT, TOP, W, H))
lab_n = LabBF("N")
lab_n.create()
lab_n.allocate()
lab_n.upload(PREMUL)
lab_n.update()
measure("N ULW_ALPHA + DIB BI_BITFIELDS", before_n)
lab_n.close()

run_variant("A current code (reference)", PREMUL)
run_variant("K all transparent (alpha 0 everywhere)", np.zeros((H, W, 4), dtype=np.uint8))
run_variant("H control SetLayeredWindowAttributes alpha 160", PREMUL, attr_alpha=160)
run_variant("I control SetLayeredWindowAttributes alpha 255", STRAIGHT, attr_alpha=255)
run_variant("G ULW_ALPHA SourceConstantAlpha 160", PREMUL, constant=160)
run_variant("F ULW_ALPHA hdcDst = window DC", PREMUL, dst_screen=False)

# M : UpdateLayeredWindow avec hdcDst = NULL (mise a jour de toute la fenetre)
before_m = sample((LEFT, TOP, W, H))
lab_m = Lab("M")
lab_m.create()
lab_m.allocate()
lab_m.upload(PREMUL)
lab_m.screen_dc = None
lab_m.update()
measure("M ULW_ALPHA hdcDst NULL", before_m)
lab_m.close()

# --- faits sur la machine -------------------------------------------------
dwmapi = ctypes.windll.dwmapi
enabled = ctypes.c_int(0)
try:
    dwmapi.DwmIsCompositionEnabled(ctypes.byref(enabled))
    print(f"DWM composition: {'enabled' if enabled.value else 'disabled'}")
except OSError as exc:
    print("DwmIsCompositionEnabled unavailable:", exc)
print("Windows:", sys.getwindowsversion())
print("GWL_EXSTYLE of a test window: ", end="")
_probe = Lab("Z")
_probe.create()
GWL_EXSTYLE = -16
print(hex(user32.GetWindowLongW(_probe.hwnd, GWL_EXSTYLE)))
_probe.close()

# --- O : couleur cle (LWA_COLORKEY) + dessin GDI : le fond doit devenir transparent
key_color = 0x00FF00FF  # RGB(255, 0, 255) = magenta, couleur jamais dessinee
img = Image.new("RGB", (W, H), (255, 0, 255))
d = ImageDraw.Draw(img)
d.rectangle([BOX[0], BOX[1], BOX[0] + BOX[2] - 1, BOX[1] + BOX[3] - 1], fill=(255, 0, 255))
for offset in range(5):
    d.rectangle([BOX[0] + offset, BOX[1] + offset, BOX[0] + BOX[2] - 1 - offset, BOX[1] + BOX[3] - 1 - offset],
                outline=(0, 200, 255))
px = np.asarray(img, dtype=np.uint8)
key_bgra = np.dstack((np.full((H, W), 255, np.uint8), px[..., 1], px[..., 0], np.full((H, W), 255, np.uint8)))
before_o = sample((LEFT, TOP, W, H))
lab_o = Lab("O")
lab_o.create()
lab_o.allocate()
lab_o.upload(key_bgra)
ok_attr = user32.SetLayeredWindowAttributes(lab_o.hwnd, key_color, 255, 1)  # LWA_COLORKEY
window_dc = user32.GetDC(lab_o.hwnd)
gdi32.BitBlt(window_dc, 0, 0, W, H, lab_o.mem_dc, 0, 0, 0x00CC0020)
user32.ReleaseDC(lab_o.hwnd, window_dc)
print("SetLayeredWindowAttributes(LWA_COLORKEY):", "ok" if ok_attr else "failed")
measure("O LWA_COLORKEY magenta background", before_o)
lab_o.close()

# --- P : UpdateLayeredWindow avec ULW_COLORKEY + crKey (meme pipeline que l'overlay)
before_p = sample((LEFT, TOP, W, H))
lab_p = Lab("P")
lab_p.create()
lab_p.allocate()
lab_p.upload(key_bgra)
pt = wintypes.POINT(LEFT, TOP)
sz = wintypes.SIZE(W, H)
src = wintypes.POINT(0, 0)
ok_ulw = user32.UpdateLayeredWindow(lab_p.hwnd, lab_p.screen_dc, ctypes.byref(pt), ctypes.byref(sz),
                                    lab_p.mem_dc, ctypes.byref(src), key_color, None, 1)  # ULW_COLORKEY
print("UpdateLayeredWindow(ULW_COLORKEY):", "ok" if ok_ulw else f"failed ({ctypes.get_last_error()})")
measure("P ULW_COLORKEY + crKey", before_p)
lab_p.close()

print()
print("transparent variants:", [name for name, ok in RUN_LOG if ok] or "none")
