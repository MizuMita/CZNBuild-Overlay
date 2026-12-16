"""Verifie les objets partages entre personnages et l'ecran « Duplicate ».

1. Un objet que le build donne a deux personnages (Crown of Corruption : Rossweisse ET
   Dahlia) est etiquete avec son emplacement et ses deux destinataires.
2. L'ecran « Select 1 card(s) to Duplicate » est reconnu ; les cartes que le build veut en
   plusieurs exemplaires sont encadrees « Duplicate xN » + panneau de la liste du build.
3. L'entree de boutique « Duplicate Card » seule n'est PAS cet ecran.
Rendu : debug/overlay_duplicate_probe.png. Usage : python debug\\probe_duplicate_gear.py
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from czn_overlay.app import OverlayApp  # noqa: E402
from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.match import Matcher, is_duplicate_screen  # noqa: E402
from czn_overlay.ocr import TextBlock  # noqa: E402
from czn_overlay.overlay import OverlayWindow  # noqa: E402

W, H = 1904, 1071
cfg = load_config(None)
app = OverlayApp(cfg)
deck = app.deck
failures: list[str] = []


def check(condition: bool, message: str) -> None:
    print(("OK   " if condition else "FAIL ") + message)
    if not condition:
        failures.append(message)


def card(x: int, title: str, *lines: str) -> list[TextBlock]:
    blocks = [TextBlock(title, x + 40, 230, 260, 34, 0.95)]
    for index, line in enumerate(lines):
        blocks.append(TextBlock(line, x + 30, 560 + 36 * index, 300, 30, 0.9))
    return blocks


def entry(name: str):
    return next(e for e in deck.entries if e.name == name)


# -- 1. objet partage ------------------------------------------------------------
shop = (card(300, "Crown of Corruption", "Decrease max HP by 10 %",
             "+10% Critical Chance to Justice Attack Cards of this unit")
        + card(760, "Runic Hammer", "+20% Critical Damage to ally Unique Attack Cards (cannot stack)")
        + [TextBlock("Leave", 1700, 980, 90, 30, 0.9)])
matcher = Matcher(deck, 78.0, name_threshold=92.0)
hits = {h.entry.name: h for h in matcher.find(shop, W, [], H)}
crown = hits.get("Crown of Corruption")
check(crown is not None, "Crown of Corruption recognized")
if crown:
    print("     label:", crown.label())
    check("Rossweisse" in crown.label() and "Dahlia" in crown.label() and "Armor" in crown.label(),
          "shared item names both characters and its slot")
hammer = hits.get("Runic Hammer")
if hammer:
    print("     label:", hammer.label())
    check(hammer.label().endswith("Weapon → Blazebell"), "weapon goes to Blazebell only")
else:
    check(False, "Runic Hammer recognized")

# -- 2. ecran Duplicate ------------------------------------------------------------
to_dup = [e for e in deck.entries if e.duplicate and e.type != "relic"]
check(bool(to_dup), f"build lists cards to duplicate: {[(e.name, e.duplicate) for e in to_dup]}")
first, other = to_dup[0], next(e for e in deck.entries if not e.duplicate and e.type != "relic")
prompt = [TextBlock("Select 1 card(s) to Duplicate", 700, 70, 500, 36, 0.95),
          TextBlock("Skip", 1700, 980, 80, 30, 0.95)]
screen = (prompt + card(300, first.name, *first.text[:2]) + card(760, other.name, *other.text[:2]))
check(is_duplicate_screen(screen), "duplicate screen recognized from its prompt")
check(not is_duplicate_screen([TextBlock("Duplicate Card", 300, 300, 200, 30, 0.9),
                               TextBlock("Leave", 1700, 980, 90, 30, 0.9)]),
      "shop entry « Duplicate Card » alone is not the duplicate screen")
matcher = Matcher(deck, 78.0, name_threshold=92.0)
found = matcher.find(screen, W, [], H)
check(matcher.last_duplicate_screen, "matcher flags the duplicate screen")
for hit in found:
    hit.color = deck.color_for(hit.entry, app.slot_order)
items = app.duplicate_items(found)
framed = [getattr(i, "label", "") for i in items if hasattr(i, "state")]
print("     frames:", framed)
check(any(first.name in label and "Duplicate x" in label for label in framed),
      f"{first.name} framed « Duplicate x{first.duplicate} »")
check(not any(other.name in label for label in framed), f"{other.name} (no copy planned) not framed")
image = OverlayWindow(0, 0, W, H).build_image(items)
out = ROOT / "debug" / "overlay_duplicate_probe.png"
image.save(out)
print("     render:", out)

print("\n" + ("all checks passed" if not failures else f"{len(failures)} failure(s)"))
sys.exit(1 if failures else 0)
