"""Le build importé connait-il la variante d'epiphanie prevue et ses alternatives ?

Sans argument : le deck actif de `builds/` est inspecte (aucun telechargement).
Avec un argument : `python debug/probe_epiphany_build.py <code ou lien du deck>`
re-telecharge ce deck et vérifie ce que le site fournit.
"""

import sys
from pathlib import Path

sys.stdout.reconfigure(encoding="utf-8", errors="replace")
root = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(root))

from czn_overlay.config import load_config  # noqa: E402
from czn_overlay.import_deck import import_from_source  # noqa: E402
from czn_overlay.schema import load_deck, validate_deck  # noqa: E402

cfg = load_config(None)
if len(sys.argv) > 1:
    deck = import_from_source(sys.argv[1], cache_dir=root / "cache")
    print(f"downloaded deck: {sys.argv[1]}")
else:
    path = cfg.resolve(cfg.get("build_file", "builds/current.json"))
    if not path.exists():
        print(f"no active deck at {path}: import a deck first "
              "(python -m czn_overlay import <code>) or pass a deck link as argument")
        raise SystemExit(0)
    deck = load_deck(path)
    print(f"active deck: {path}")

planned = [e for e in deck.entries if e.epiphany_variant]
known = [e for e in deck.entries if e.epiphany_options]
print(f"entries: {len(deck.entries)} | with planned epiphany: {len(planned)} | with known variants: {len(known)}")
print("build problems:", validate_deck(deck) or "none")

for entry in planned:
    options = entry.epiphany_options
    print(f"\n{entry.name} ({entry.character}) -> planned: variant {entry.epiphany_variant} | variants: {sorted(options)}")
    print(f"   stored text: {entry.text[0][:80] if entry.text else '(none)'}")
    for number, lines in sorted(options.items(), key=lambda item: int(item[0])):
        marker = "<<< planned" if int(number) == entry.epiphany_variant else ""
        print(f"   var {number}: {lines[0][:70]} {marker}")
