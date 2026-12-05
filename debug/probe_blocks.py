"""Liste les blocs OCR d'une capture, avec leur position : sert a choisir les
ancres qui distinguent un ecran de combat d'un ecran de choix/boutique.

Usage : python debug/probe_blocks.py samples/capture_20261012_213349.png
(sans argument : les captures du dossier samples/)
"""

from __future__ import annotations

import sys
from pathlib import Path

import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.ocr import create_engine  # noqa: E402


def main() -> None:
    cfg = load_config()
    engine = create_engine(cfg)
    default = sorted(str(p) for p in (ROOT / "samples").glob("*.png"))
    for path in sys.argv[1:] or default:
        image = cv2.imread(path)
        if image is None:
            print(f"{path}: unreadable")
            continue
        height, width = image.shape[:2]
        blocks = engine.read(image, min_score=0.45)
        print(f"\n=== {path} ({width}x{height}): {len(blocks)} blocks ===")
        for b in sorted(blocks, key=lambda b: (b.y, b.x)):
            print(f"  [{b.x:5d},{b.y:5d} {b.w:4d}x{b.h:3d}] centre_y={100*(b.y+b.h/2)/height:5.1f}% "
                  f"{b.text.splitlines()[0][:58]!r}")


if __name__ == "__main__":
    main()
