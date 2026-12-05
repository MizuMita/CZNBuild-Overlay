"""Ecrans reconnus : combat (main + discard force), choix, boutique.

Verifie que le menu force « Select a card to Discard » masque bien l'overlay, sans que les
lignes d'effet « Discard 1 random card » ne fassent passer un ecran de choix pour un combat.
"""
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from czn_overlay.ocr import TextBlock  # noqa: E402
from czn_overlay.match import is_remove_card_screen, screen_kind  # noqa: E402

HEIGHT = 1071


def block(text, x, y, w, h):
    return TextBlock(text=text, x=x, y=y, w=w, h=h, score=0.95)


CASES = {
    "combat (hand + end of turn)": [
        block("1234/1234", 320, 60, 170, 26),
        block("2217", 1300, 70, 61, 34),
        block("2284", 1500, 70, 61, 34),
        block("End Turn", 1700, 980, 150, 40),
        block("Flametouch", 400, 900, 160, 28),
        block("Sword Rain", 700, 900, 160, 28),
    ],
    "forced discard mid-combat": [
        block("Select a card to Discard", 760, 40, 480, 34),
        block("Flametouch", 400, 900, 160, 28),
        block("130% Damage", 400, 950, 160, 26),
        block("Sword Rain", 700, 900, 160, 28),
    ],
    "forced discard without HUD": [
        block("Select 1 card(s) to Discard", 740, 46, 520, 36),
        block("Blaze Bell", 300, 860, 180, 30),
    ],
    "choice of 3 cards (effect says Discard 1 random card)": [
        block("Protect Me", 1249, 602, 131, 23),
        block("Basic Skill", 1272, 629, 113, 23),
        block("Discard 1 random card at the end of the turn", 919, 911, 174, 25),
        block("107% Damage", 622, 882, 139, 30),
    ],
    'shop "Remove card"': [
        block("Select 1 card(s) to Remove", 198, 37, 421, 32),
        block("Tap and hold the card to view its details.", 1281, 41, 538, 28),
        block("Sword Flash", 613, 150, 150, 23),
        block("Remove", 1729, 989, 137, 36),
        block("Skip", 1434, 985, 81, 45),
    ],
}

for name, blocks in CASES.items():
    kind = screen_kind(blocks, HEIGHT)
    print(f"{name:52} -> screen {kind:9} | remove card: {is_remove_card_screen(blocks)}")
