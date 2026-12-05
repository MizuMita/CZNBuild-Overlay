"""Le comparateur d'epiphanies choisit-il la bonne variante quand le texte est propre ?"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import Matcher  # noqa: E402
from czn_overlay.schema import load_deck  # noqa: E402

cfg = load_config(None)
deck_path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
if not deck_path.exists():
    print(f"no active deck at {deck_path}: this probe needs an imported deck")
    raise SystemExit(0)
deck = load_deck(deck_path)
matcher = Matcher(deck, 78.0)
entry = next((e for e in deck.entries if e.name == "Flametouch" and e.epiphany_options), None)
if entry is None:
    print("the active deck has no Flametouch card with epiphany variants: nothing to check")
    raise SystemExit(0)

CASES = [
    ("base card", "1 Melting 150% Defense-Based Damage", 0),
    ("variant 1", "1 Melting 250% Defense-Based Damage", 1),
    ("variant 2", "1 Melting to all enemies 200 % Defense-Based Damage", 2),
    ("variant 3", "1 Melting 150% Defense-Based Damage Create 1", 3),
    ("variant 4", "1 Melting 100% Defense-Based Damage", 4),
    ("variant 5", "At the start of the turn, 1 Melting to the enemy with the highest HP, then create 1", 5),
    ("variant 1 with OCR errors", "1 Mclting 250% Defense Based Damagc Flametouch Attack", 1),
    ("variant 5 with OCR errors", "Al the start of the turn, 1 Mclting to the encmy with the highcst HP, then crcatc 1 Blue Flame", 5),
    ("unreadable number: no choice", "1 Melting 171% Defense-Based Damage", None),
]

print(f"{entry.name}: planned variant {entry.epiphany_variant}")
ok = True
wrong = 0
for label, sample, expected in CASES:
    number, best, second = matcher.epiphany_choice(entry, sample)
    wrong += 0 if number in (None, expected) else 1
    ok = ok and number in (None, expected)
    print(f"  [{'ok' if number in (None, expected) else 'WRONG'}] {label:<32} -> {number} "
          f"(expected {expected} or undetermined) scores {best:5.1f} / {second:5.1f}")

if wrong:
    print(f"\n{wrong} cases where the comparator picks a wrong variant: unacceptable")
else:
    print("\nno wrong variant picked; ambiguous texts stay undetermined")
