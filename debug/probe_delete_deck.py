"""Verifie la suppression de deck depuis l'interface : bouton, deck actif protege, liste rafraichie."""

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from czn_overlay import gui as gui_module  # noqa: E402

answers = {"yes": True, "warnings": []}
gui_module.messagebox.askyesno = lambda *a, **k: answers["yes"]
gui_module.messagebox.showinfo = lambda *a, **k: answers["warnings"].append(("info", a))
gui_module.messagebox.showwarning = lambda *a, **k: answers["warnings"].append(("warning", a))

gui = gui_module.DeckGui()
gui.root.update_idletasks()
gui.root.update()

# un deck temporaire, copie d'un existant (les decks importes ne sont pas dans le depot)
existing = sorted(gui.builds_dir.glob("*.json"))
if not existing:
    print("no imported deck in builds/: this probe needs a deck to copy")
    raise SystemExit(0)
victim = gui.builds_dir / "probe_a_supprimer.json"
shutil.copy(existing[0], victim)
gui.refresh_builds()
index = next(i for i, p in enumerate(gui._build_paths) if p == victim)
gui.build_list.selection_clear(0, "end")
gui.build_list.selection_set(index)

# 1) tenter de supprimer le deck actif -> refuse
active_index = next(i for i, p in enumerate(gui._build_paths)
                    if p == gui.cfg.resolve(gui.cfg.get("build_file", "builds/current.json")))
gui.build_list.selection_clear(0, "end")
gui.build_list.selection_set(active_index)
gui.delete_build()
assert any(kind == "warning" for kind, _a in answers["warnings"]), "the active deck should have been refused"
print("active deck: deletion refused as expected")

# 2) supprimer le deck temporaire -> fichier parti, liste a jour
answers["warnings"].clear()
gui.build_list.selection_clear(0, "end")
gui.build_list.selection_set(index)
gui.delete_build()
assert not victim.exists(), "the deleted deck file should be gone"
assert victim not in gui._build_paths, "the list should be refreshed"
assert not any(kind == "warning" for kind, _a in answers["warnings"]), "no blocking for a non-active deck"
print("deleted deck: file removed, list refreshed")

gui.on_close()
print("OK deck deletion")
