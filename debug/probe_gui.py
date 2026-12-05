"""Verifie que l'interface se construit, lit les builds deja presents et journalise."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.stdout.reconfigure(encoding="utf-8", errors="replace")

from czn_overlay.gui import DeckGui  # noqa: E402

gui = DeckGui()
gui.root.update_idletasks()
gui.root.update()

print("window created:", gui.root.title())
print("decks listed  :", gui.build_list.size())
for index in range(gui.build_list.size()):
    print("   -", gui.build_list.get(index))
print("deck shown    :", gui.deck_path)
if gui.deck is not None:
    print("characters    :", [chr_.name for chr_ in gui.deck.characters])
print("color buttons  :", len(gui._color_buttons))
print("settings      :", gui.profile_var.get(), "| fps", gui.fps_var.get(),
      "| outline", gui.outline_var.get(), "| label", gui.label_var.get())
gui.write_log("test log")
gui.root.update()
print("log           :", repr(gui.log_view.get("1.0", "end").strip()))
print("folder        :", gui.builds_dir)
gui.on_close()
print("OK interface")
