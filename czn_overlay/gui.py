"""Interface graphique de l'assistant CZN : importer des decks, régler l'affichage, lancer l'overlay.

Trois zones :
  - Mes decks      : liste des builds deja importes, import depuis un lien cznmetadecks.com ou un code
  - Affichage      : couleur par personnage, profil de zones, epaisseur des cadres, vitesse de scan
  - Overlay        : demarrage/arret, journal de ce qui se passe, test sur une capture

Aucune interaction avec le jeu : lecture d'ecran + dessin d'une fenetre transparente.
"""

from __future__ import annotations

import logging
import queue
import threading
import time
import tkinter as tk
from pathlib import Path
from tkinter import colorchooser, messagebox, ttk

from .app import OverlayApp, setup_logging
from .config import load_config
from .import_deck import import_from_source
from .regions import annotate, profile_slots
from .schema import hex_to_rgb, load_deck, restore_colors, rgb_to_hex, save_deck, validate_deck

log = logging.getLogger("czn.gui")

BG = "#12141c"
BG_PANEL = "#1a1f2b"
BG_RAISED = "#262d3c"
FG = "#e9ecf5"
FG_MUTED = "#98a3b6"
ACCENT = "#4f8cff"
KEY_RGB = (255, 0, 255)

FAMILY = "Segoe UI"


class DeckGui:
    def __init__(self, config_path: str | None = None) -> None:
        self.cfg = load_config(config_path)
        self.builds_dir = self.cfg.resolve(self.cfg.get("builds_dir", "builds"))
        self.builds_dir.mkdir(parents=True, exist_ok=True)
        self.app: OverlayApp | None = None
        self.thread: threading.Thread | None = None
        self.deck = None
        self.deck_path: Path | None = None
        self._color_buttons: dict[str, tk.Button] = {}
        # Les fils (overlay, import) ne touchent jamais Tk : ils posent leurs messages dans
        # cette file, et l'interface vient les lire elle-meme dans sa boucle. Appeler Tk
        # depuis un autre fil — surtout pendant que le fil principal attend un join() —
        # c'est ce qui faisait planter l'overlay quand on cliquait sur « Arrêter ».
        self._messages: queue.Queue = queue.Queue()
        self._overlay_finished = False

        self.root = tk.Tk()
        self.root.title("Chaos Zero Nightmare overlay - decks and settings")
        self.root.geometry("1000x660")
        self.root.minsize(900, 560)
        self.root.configure(bg=BG)
        self._style()
        self._build_ui()
        self.refresh_builds()
        self.root.protocol("WM_DELETE_WINDOW", self.on_close)
        self.root.after(200, self._pump_messages)

    # -- presentation --------------------------------------------------------
    def _style(self) -> None:
        style = ttk.Style(self.root)
        try:
            style.theme_use("clam")
        except tk.TclError:
            pass
        style.configure("TFrame", background=BG)
        style.configure("Card.TFrame", background=BG_PANEL, relief="flat", borderwidth=1)
        style.configure("TLabel", background=BG, foreground=FG, font=(FAMILY, 10))
        style.configure("Card.TLabel", background=BG_PANEL, foreground=FG, font=(FAMILY, 10))
        style.configure("Title.TLabel", background=BG, foreground=FG, font=(FAMILY, 15, "bold"))
        style.configure("Muted.TLabel", background=BG_PANEL, foreground=FG_MUTED, font=(FAMILY, 9))
        style.configure("Vertical.TScrollbar", background=BG_RAISED, troughcolor=BG_PANEL,
                        borderwidth=0, arrowcolor=FG)

    def _button(self, parent, text: str, command, width: int = 18, primary: bool = False) -> tk.Button:
        background = ACCENT if primary else BG_RAISED
        return tk.Button(parent, text=text, command=command, font=(FAMILY, 10, "bold"),
                         bg=background, fg="#0d1117" if primary else FG, relief="flat",
                         activebackground="#3f7ce0" if primary else "#333c4f",
                         activeforeground="#0d1117" if primary else FG,
                         bd=0, padx=12, pady=6, width=width, cursor="hand2")

    def _build_ui(self) -> None:
        header = ttk.Frame(self.root, style="TFrame")
        header.pack(fill="x", padx=18, pady=(14, 6))
        ttk.Label(header, text="Chaos Zero Nightmare overlay", style="Title.TLabel").pack(side="left")
        ttk.Label(header, text="  screen reading and drawing only: nothing in the game is touched",
                  style="Muted.TLabel").pack(side="left", pady=(6, 0))

        body = ttk.Frame(self.root, style="TFrame")
        body.pack(fill="both", expand=True, padx=18, pady=6)
        body.columnconfigure(0, weight=5, uniform="col")
        body.columnconfigure(1, weight=4, uniform="col")
        body.rowconfigure(0, weight=1)

        self._build_decks_panel(body)
        self._build_display_panel(body)
        self._build_runner_panel(self.root)

    def _build_decks_panel(self, parent) -> None:
        card = ttk.Frame(parent, style="Card.TFrame")
        card.grid(row=0, column=0, sticky="nsew", padx=(0, 10))
        card.columnconfigure(0, weight=1)
        card.rowconfigure(2, weight=1)

        ttk.Label(card, text="Decks", style="Card.TLabel", font=(FAMILY, 12, "bold")
                  ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 2))
        self.deck_hint = ttk.Label(card, text="", style="Muted.TLabel")
        self.deck_hint.grid(row=1, column=0, sticky="w", padx=12)

        self.build_list = tk.Listbox(card, bg="#141824", fg=FG, font=(FAMILY, 10), height=10,
                                     selectbackground=ACCENT, selectforeground="#0d1117",
                                     highlightthickness=0, bd=0, activestyle="none")
        self.build_list.grid(row=2, column=0, sticky="nsew", padx=12, pady=8)
        self.build_list.bind("<<ListboxSelect>>", lambda _e: self.show_deck_details())
        self.build_list.bind("<Double-Button-1>", lambda _e: self.use_selected_build())

        actions = ttk.Frame(card, style="Card.TFrame")
        actions.grid(row=3, column=0, sticky="ew", padx=12, pady=(0, 12))
        self._button(actions, "Set active deck", self.use_selected_build, 14).pack(side="left", padx=(0, 6))
        self._button(actions, "Refresh", self.refresh_builds, 12).pack(side="left", padx=(0, 6))
        self._button(actions, "Open folder", self.open_builds_folder, 16).pack(side="left")
        self._button(actions, "Delete deck", self.delete_build, 16).pack(side="right")

        import_row = ttk.Frame(card, style="Card.TFrame")
        import_row.grid(row=4, column=0, sticky="ew", padx=12, pady=(0, 14))
        ttk.Label(import_row, text="Link or code:", style="Card.TLabel").pack(side="left")
        self.import_entry = tk.Entry(import_row, bg="#141824", fg=FG, insertbackground=FG,
                                     font=(FAMILY, 11), highlightthickness=1,
                                     highlightbackground="#333c4f", highlightcolor=ACCENT)
        self.import_entry.pack(side="left", fill="x", expand=True, padx=8, ipady=5)
        self.import_hint = "Link to a build or a shared team, or a share code"
        self.import_entry.insert(0, self.import_hint)
        self.import_entry.configure(fg="#8b93a6")
        self.import_entry.bind("<FocusIn>", self._clear_import_hint)
        self.import_entry.bind("<FocusOut>", self._restore_import_hint)
        self.import_entry.bind("<Return>", lambda _e: self.import_deck())
        self._button(import_row, "Import deck", self.import_deck, 12, primary=True).pack(side="left")

    def _build_display_panel(self, parent) -> None:
        card = ttk.Frame(parent, style="Card.TFrame")
        card.grid(row=0, column=1, sticky="nsew")
        card.columnconfigure(0, weight=1)

        ttk.Label(card, text="Settings", style="Card.TLabel", font=(FAMILY, 12, "bold")
                  ).grid(row=0, column=0, sticky="w", padx=12, pady=(12, 2))
        ttk.Label(card, text="Each card is framed with the color of its character.",
                  style="Muted.TLabel").grid(row=1, column=0, sticky="w", padx=12)

        self.colors_card = ttk.Frame(card, style="Card.TFrame")
        self.colors_card.grid(row=2, column=0, sticky="ew", padx=12, pady=10)

        options = ttk.Frame(card, style="Card.TFrame")
        options.grid(row=3, column=0, sticky="ew", padx=12, pady=(4, 10))
        self.profile_var = tk.StringVar()
        self.names_var = tk.BooleanVar(value=True)
        self.missing_var = tk.BooleanVar(value=False)
        self.badges_var = tk.BooleanVar(value=True)
        self.mark_off_var = tk.BooleanVar(value=False)
        self.remove_marks_var = tk.BooleanVar(value=True)
        self.skip_var = tk.BooleanVar(value=True)
        self.remove_hide_var = tk.BooleanVar(value=True)
        self.combat_hide_var = tk.BooleanVar(value=True)
        self.outline_var = tk.IntVar(value=5)
        self.label_var = tk.IntVar(value=30)
        self.fps_var = tk.DoubleVar(value=1.5)

        row = ttk.Frame(options, style="Card.TFrame")
        row.pack(fill="x", pady=3)
        ttk.Label(row, text="Calibrated zones", style="Card.TLabel", width=15).pack(side="left")
        names = [p.get("name") for p in (self.cfg.get("detect.profiles", []) or []) if p.get("name")]
        no_profile = "none (OCR only)"
        self.profile_menu = ttk.OptionMenu(row, self.profile_var, no_profile, *([no_profile] + names))
        self.profile_menu.configure(width=18)
        self.profile_menu.pack(side="left")
        self.profile_var.trace_add("write", lambda *_a: self.apply_settings())

        for text, var in (("Show card names", self.names_var),
                          ("Show badges on epiphanies", self.badges_var),
                          ("Remove card menu: red \"To remove\" marks", self.remove_marks_var),
                          ("Elsewhere: \"Off build\" frame on cards that are not in the build", self.mark_off_var),
                          ("Hide overlay during combat (and during a discard)", self.combat_hide_var),
                          ("Hide on \"Remove card\" (shop)", self.remove_hide_var),
                          ("Show missing cards", self.missing_var),
                          ("Skip OCR when the screen is unchanged", self.skip_var)):
            check_row = ttk.Frame(options, style="Card.TFrame")
            check_row.pack(fill="x", pady=3)
            tk.Checkbutton(check_row, text=text, variable=var, command=self.apply_settings, bg=BG_PANEL,
                           fg=FG, activebackground=BG_PANEL, activeforeground=FG, selectcolor="#141824",
                           font=(FAMILY, 10), highlightthickness=0, bd=0).pack(side="left")

        for label, var, key, step in (
            ("Frame thickness", self.outline_var, "overlay.outline_width", 1),
            ("Label size", self.label_var, "overlay.label_height", 2),
            ("Scans per second", self.fps_var, "detect.scan_fps", 0.5),
        ):
            row = ttk.Frame(options, style="Card.TFrame")
            row.pack(fill="x", pady=3)
            ttk.Label(row, text=label, style="Card.TLabel").pack(side="left")
            spin = ttk.Spinbox(row, from_=0.5, to=80, increment=step, textvariable=var, width=7,
                               command=self.apply_settings)
            spin.pack(side="right")

        self.load_settings()

    def _build_runner_panel(self, parent) -> None:
        runner = ttk.Frame(parent, style="Card.TFrame")
        runner.pack(fill="both", padx=18, pady=(0, 16))
        runner.columnconfigure(1, weight=1)
        runner.rowconfigure(1, weight=1)

        controls = ttk.Frame(runner, style="Card.TFrame")
        controls.grid(row=0, column=0, columnspan=2, sticky="ew", padx=12, pady=(12, 4))
        self.start_button = self._button(controls, "Start overlay", self.start_overlay, 20, primary=True)
        self.start_button.pack(side="left", padx=(0, 6))
        self.stop_button = self._button(controls, "Stop overlay", self.stop_overlay, 10)
        self.stop_button.pack(side="left", padx=(0, 6))
        self.stop_button.configure(state="disabled")
        self._button(controls, "Test on a screenshot", self.test_capture, 20).pack(side="left", padx=(0, 6))
        self.status_label = ttk.Label(controls, text="overlay stopped", style="Muted.TLabel")
        self.status_label.pack(side="right")

        self.log_view = tk.Text(runner, bg="#0f1218", fg="#c8d0de", font=("Consolas", 9), height=9,
                                state="disabled", wrap="none", highlightthickness=0, bd=0)
        self.log_view.grid(row=1, column=1, sticky="nsew", padx=(0, 12), pady=(0, 12))
        scroll = ttk.Scrollbar(runner, orient="vertical", command=self.log_view.yview)
        scroll.grid(row=1, column=2, sticky="ns", padx=(0, 12), pady=(0, 12))
        self.log_view.configure(yscrollcommand=scroll.set)

        ttk.Label(runner, text="F12 quit | F8 show/hide | F9 force rescan | F11 reload build | F10 cycle zone profile",
                  style="Muted.TLabel").grid(row=2, column=1, sticky="w", padx=(0, 12), pady=(0, 10))

    # -- decks ---------------------------------------------------------------
    def _list_build_files(self) -> list[Path]:
        if not self.builds_dir.exists():
            return []
        files = sorted(self.builds_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True)
        return files

    def refresh_builds(self) -> None:
        active = self.cfg.get("build_file", "builds/current.json")
        active_path = self.cfg.resolve(active)
        self.build_list.delete(0, "end")
        self._build_paths: list[Path] = []
        for path in self._list_build_files():
            try:
                deck = load_deck(path)
            except Exception as exc:  # fichier abime : on l'ignore
                log.warning("build ignore %s : %s", path, exc)
                continue
            code = deck.meta.get("code") or path.stem
            title = deck.meta.get("title") or path.stem
            label = f"{title}   -   {len(deck.entries)} cards   -   {code}"
            if path == active_path:
                label = "*  " + label
            self.build_list.insert("end", label)
            self._build_paths.append(path)
        self.deck_hint.configure(text=f"folder: {self.builds_dir}")
        if self._build_paths:
            try:
                index = self._build_paths.index(active_path)
            except ValueError:
                index = 0
            self.build_list.selection_clear(0, "end")
            self.build_list.selection_set(index)
            self.show_deck_details()

    def selected_path(self) -> Path | None:
        selection = self.build_list.curselection()
        if not selection:
            return None
        return self._build_paths[selection[0]]

    def show_deck_details(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        try:
            self.deck = load_deck(path)
        except Exception as exc:
            messagebox.showerror("Deck", f"This file cannot be read:\n{exc}")
            return
        self.deck_path = path
        self._color_buttons.clear()
        for child in self.colors_card.winfo_children():
            child.destroy()
        counts = self.deck.counts_by_character()
        if not self.deck.characters:
            ttk.Label(self.colors_card, text="no character in this deck",
                      style="Muted.TLabel").grid(row=0, column=0, sticky="w")
        for index, chr_ in enumerate(self.deck.characters):
            row = ttk.Frame(self.colors_card, style="Card.TFrame")
            row.grid(row=index, column=0, sticky="ew", pady=3)
            swatch = tk.Button(row, width=3, bg="#%02x%02x%02x" % tuple(int(c) for c in chr_.color),
                               activebackground="#%02x%02x%02x" % tuple(int(c) for c in chr_.color),
                               relief="flat", bd=1, cursor="hand2")
            swatch.pack(side="left", padx=(0, 8))
            swatch.configure(command=lambda c=chr_.name: self.pick_color(c))
            self._color_buttons[chr_.name] = swatch
            ttk.Label(row, text=f"{chr_.slot}. {chr_.name}", style="Card.TLabel", width=22
                      ).pack(side="left")
            dup = sum(int(getattr(e, "duplicate", 0) or 0) for e in self.deck.entries
                      if e.character == chr_.name and e.type != "relic")
            extra = f"  ·  {dup} to duplicate" if dup else ""
            ttk.Label(row, text=f"{counts.get(chr_.name, 0)} cards{extra}", style="Muted.TLabel").pack(side="left")

    def pick_color(self, character_name: str) -> None:
        if self.deck is None:
            return
        chr_ = self.deck.character(character_name)
        if chr_ is None:
            return
        initial = "#%02x%02x%02x" % tuple(int(c) for c in chr_.color)
        picked = colorchooser.askcolor(initialcolor=initial, title=f"Color for {chr_.name}", parent=self.root)
        if not picked or not picked[0]:
            return
        rgb = hex_to_rgb(picked[1])
        if tuple(rgb) == KEY_RGB:  # la couleur de transparence ne doit jamais etre dessinee
            rgb = (254, 0, 254)
        chr_.color = rgb
        button = self._color_buttons.get(chr_.name)
        if button:
            hex_value = "#%02x%02x%02x" % tuple(rgb)
            button.configure(bg=hex_value, activebackground=hex_value)
        if self.deck_path:
            save_deck(self.deck, self.deck_path)
        if self.app is not None:
            self.app.reload_build()
        self.write_log(f"color {chr_.name} -> {rgb_to_hex(rgb)}")

    def _config_build_key(self, path: Path) -> str:
        """Chemin du build tel qu'il est garde dans config.json (relatif si possible)."""
        try:
            return str(path.relative_to(self.cfg.resolve("")))
        except ValueError:
            return str(path)

    def use_selected_build(self) -> None:
        path = self.selected_path()
        if path is None:
            return
        self.cfg.set("build_file", self._config_build_key(path))
        self.cfg.save()
        self.deck, self.deck_path = load_deck(path), path
        self.show_deck_details()
        if self.app is not None:
            self.app.build_path = str(path)
            self.app.reload_build()
        self.write_log(f"active deck: {path.name}")
        self.refresh_builds()

    def open_builds_folder(self) -> None:
        import os
        os.startfile(str(self.builds_dir))  # windows

    def delete_build(self) -> None:
        """Retirer un deck de la liste et de disque (le fichier JSON est supprime)."""
        path = self.selected_path()
        if path is None:
            messagebox.showinfo("Delete", "Select a deck in the list first.")
            return
        active_path = self.cfg.resolve(self.cfg.get("build_file", "builds/current.json"))
        if path == active_path:
            messagebox.showwarning(
                "Delete",
                "This is the active deck.\nDouble-click another deck first to make it the active deck, "
                "then delete this one.",
            )
            return
        if not messagebox.askyesno("Delete",
                                   f"Delete deck \"{path.name}\" ?\nThe file will be erased from disk."):
            return
        try:
            path.unlink()
        except OSError as exc:
            self.write_log(f"delete failed: {exc}")
            messagebox.showerror("Delete", f"Delete failed:\n{exc}")
            return
        self.write_log(f"deck deleted: {path.name}")
        if self.app is not None and str(self.app.build_path) == str(path):
            self.app.stop()  # l'overlay surveillait ce fichier : on l'arrete proprement
        self.refresh_builds()

    def _clear_import_hint(self, _event) -> None:
        if self.import_entry.get() == self.import_hint:
            self.import_entry.delete(0, "end")
            self.import_entry.configure(fg=FG)

    def _restore_import_hint(self, _event) -> None:
        if not self.import_entry.get().strip():
            self.import_entry.insert(0, self.import_hint)
            self.import_entry.configure(fg="#8b93a6")

    def import_deck(self) -> None:
        source = self.import_entry.get().strip()
        if not source or source == self.import_hint:
            messagebox.showinfo("Import", "Paste the build link, a shared team link "
                                          "(/team/...), or the 6-character share code.")
            return
        self.import_entry.delete(0, "end")
        self.write_log(f"import running: {source}")
        thread = threading.Thread(target=self._import_worker, args=(source,), daemon=True)
        thread.start()

    def _import_worker(self, source: str) -> None:
        try:
            deck = import_from_source(source, refresh=True, cache_dir=self.cfg.get("cache_dir", "cache"))
        except Exception as exc:
            self.write_log(f"import failed: {exc}")
            self._messages.put(
                lambda exc=exc: messagebox.showerror("Import", f"Could not read this deck:\n{exc}"))
            return
        code = deck.meta.get("code") or "deck"
        target = self.builds_dir / f"{code}.json"
        if target.exists():
            try:
                restore_colors(deck, load_deck(target))  # un re-import ne doit pas changer tes couleurs
            except Exception:
                pass
        problems = validate_deck(deck)
        path = save_deck(deck, target)
        counts = deck.counts_by_character()
        self.write_log(f"imported: {deck.meta.get('title')} - {len(deck.entries)} cards, "
                       + ", ".join(f"{name} {count}" for name, count in counts.items() if name != "shared"))
        if problems:
            for problem in problems:
                self.write_log(f"warning: {problem}")
        self._messages.put(lambda: self._after_import(path))

    def _after_import(self, path: Path) -> None:
        self.cfg.set("build_file", self._config_build_key(path))
        self.cfg.save()
        self.refresh_builds()
        for index, candidate in enumerate(self._build_paths):
            if candidate == path:
                self.build_list.selection_clear(0, "end")
                self.build_list.selection_set(index)
                break
        self.show_deck_details()
        if self.app is not None:
            self.app.build_path = str(path)
            self.app.reload_build()

    # -- reglages ------------------------------------------------------------
    def load_settings(self) -> None:
        profile = self.cfg.get("detect.active_profile")
        self.profile_var.set(profile or "none (OCR only)")
        self.names_var.set(bool(self.cfg.get("overlay.show_names", True)))
        self.missing_var.set(bool(self.cfg.get("overlay.show_missing", False)))
        self.badges_var.set(bool(self.cfg.get("overlay.show_badges", True)))
        self.mark_off_var.set(bool(self.cfg.get("overlay.mark_off_build", False)))
        self.remove_marks_var.set(bool(self.cfg.get("overlay.remove_card_marks", True)))
        self.skip_var.set(bool(self.cfg.get("detect.skip_unchanged_frames", True)))
        self.remove_hide_var.set(bool(self.cfg.get("overlay.hide_on_remove_card", True)))
        self.combat_hide_var.set(bool(self.cfg.get("overlay.hide_in_combat", True)))
        self.outline_var.set(int(self.cfg.get("overlay.outline_width", 5)))
        self.label_var.set(int(self.cfg.get("overlay.label_height", 30)))
        self.fps_var.set(float(self.cfg.get("detect.scan_fps", 1.5)))

    def apply_settings(self) -> None:
        profile = self.profile_var.get()
        self.cfg.set("detect.active_profile", None if (not profile or profile.startswith("none")) else profile)
        self.cfg.set("overlay.show_names", bool(self.names_var.get()))
        self.cfg.set("overlay.show_missing", bool(self.missing_var.get()))
        self.cfg.set("overlay.show_badges", bool(self.badges_var.get()))
        self.cfg.set("overlay.mark_off_build", bool(self.mark_off_var.get()))
        self.cfg.set("overlay.remove_card_marks", bool(self.remove_marks_var.get()))
        self.cfg.set("detect.skip_unchanged_frames", bool(self.skip_var.get()))
        self.cfg.set("overlay.hide_on_remove_card", bool(self.remove_hide_var.get()))
        self.cfg.set("overlay.hide_in_combat", bool(self.combat_hide_var.get()))
        self.cfg.set("overlay.outline_width", max(1, int(self.outline_var.get())))
        self.cfg.set("overlay.label_height", max(14, int(self.label_var.get())))
        self.cfg.set("detect.scan_fps", max(0.5, float(self.fps_var.get())))
        try:
            self.cfg.save()
        except OSError as exc:
            self.write_log(f"settings not saved: {exc}")
        if self.app is not None:
            self.app.profile = self.cfg.get("detect.active_profile")
            self.app.reload_build()
            self.write_log("settings applied to the overlay")

    # -- overlay -------------------------------------------------------------
    def write_log(self, text: str) -> None:
        """Message pour le journal, depuis n'importe quel fil. Tk n'est jamais touche ici."""
        self._messages.put(str(text))

    def _pump_messages(self) -> None:
        """Vide la file des fils dans la boucle Tk, et previent quand l'overlay s'est arrete.

        La file porte soit du texte (journal), soit une fonction a executer dans le fil de
        l'interface — c'est le seul fil autorise a toucher Tk.
        """
        pending: list = []
        while True:
            try:
                pending.append(self._messages.get_nowait())
            except queue.Empty:
                break
        lines = [item for item in pending if isinstance(item, str)]
        if lines and hasattr(self, "log_view"):
            self.log_view.configure(state="normal")
            for line in lines:
                self.log_view.insert("end", f"{time.strftime('%H:%M:%S')}  {line}\n")
            self.log_view.see("end")
            self.log_view.configure(state="disabled")
        for item in pending:
            if callable(item):
                item()
        if self._overlay_finished:
            self._overlay_finished = False
            self._overlay_stopped()
        try:
            self.root.after(150, self._pump_messages)
        except tk.TclError:
            pass

    def start_overlay(self) -> None:
        if self.app is not None:
            return
        path = self.selected_path() or self.cfg.resolve(self.cfg.get("build_file", "builds/current.json"))
        try:
            app = OverlayApp(self.cfg, str(path), report=self.write_log)
        except Exception as exc:
            messagebox.showerror("Overlay", f"Could not start:\n{exc}")
            return
        self.app = app
        self._overlay_finished = False
        self.thread = threading.Thread(target=self._run_app, args=(app,), daemon=True)
        self.thread.start()
        self.start_button.configure(state="disabled")
        self.stop_button.configure(state="normal")
        self.status_label.configure(text="overlay active")

    def _run_app(self, app: OverlayApp) -> None:
        try:
            setup_logging(self.cfg)
            app.run()
        except Exception as exc:  # ne doit jamais fermer l'interface
            self.write_log(f"overlay error: {exc}")
            log.exception("overlay")
        finally:
            # Le fil principal sera prévenu par la file, quand il sera dans sa boucle :
            # rien n'est appele sur Tk depuis ici, et rien n'attend un join().
            self._overlay_finished = True

    def _overlay_stopped(self) -> None:
        self.app = None
        self.thread = None
        self.start_button.configure(state="normal")
        self.stop_button.configure(state="disabled")
        self.status_label.configure(text="overlay stopped")

    def stop_overlay(self) -> None:
        """Arrete l'overlay sans jamais bloquer l'interface.

        L'ancien « app.stop() puis thread.join() » gelait Tk pendant que le fil de l'overlay
        cherchait a ecrire son dernier message : l'overlay plantait au lieu de s'eteindre.
        """
        if self.app is None:
            return
        self.app.stop()
        self.stop_button.configure(state="disabled")
        self.status_label.configure(text="stopping...")
        self.write_log("stop requested")

    def test_capture(self) -> None:
        """Une capture du jeu, une passe de detection, une image annotee."""
        path = self.selected_path() or self.cfg.resolve(self.cfg.get("build_file", "builds/current.json"))
        self.write_log(f"testing on a screenshot with {Path(path).name}")
        thread = threading.Thread(target=self._test_worker, args=(path,), daemon=True)
        thread.start()

    def _test_worker(self, path) -> None:
        try:
            from .capture import ScreenGrabber, find_game_window
            from .match import Matcher
            from .ocr import create_engine

            window = find_game_window(self.cfg.get("game_window.title_match", "Chaos Zero Nightmare"),
                                      self.cfg.get("game_window.process_names", []) or [])
            if window is None:
                self.write_log("test unavailable: game window not found (the game must run in windowed mode)")
                return
            grabber = ScreenGrabber()
            frame = grabber.grab((window.left, window.top, window.width, window.height))
            engine = create_engine(self.cfg)
            blocks = engine.read(frame, min_score=float(self.cfg.get("detect.min_confidence", 0.55)))
            slots = profile_slots(self.cfg, self.cfg.get("detect.active_profile"), window.width, window.height)
            deck = load_deck(path)
            matcher = Matcher(
                deck,
                float(self.cfg.get("detect.match_threshold", 78)),
                name_threshold=float(self.cfg.get("detect.name_threshold", 92)),
                epiphany_min_score=float(self.cfg.get("detect.epiphany_min_score", 60)),
                epiphany_lead=float(self.cfg.get("detect.epiphany_lead", 6)),
            )
            hits = matcher.find(blocks, window.width, slots, window.height)
            offers = list(matcher.last_offers)
            remove_shop = bool(matcher.last_remove_screen)
            kind = matcher.last_screen_kind
            # mêmes mots que dans la boucle : le rouge ne promet « a detruire » que la ou le
            # jeu detruit vraiment une carte
            word = "to remove" if remove_shop else "off build"
            marks = offers if (remove_shop and bool(self.cfg.get("overlay.remove_card_marks", True))) \
                else (offers if bool(self.cfg.get("overlay.mark_off_build", False)) else [])
            for hit in hits:
                hit.color = deck.color_for(hit.entry)
            self.write_log(f"test: screen {kind}{' (remove card)' if remove_shop else ''} | "
                           f"{len(hits)} build card(s) recognized out of {len(blocks)} block(s) read"
                           + (f" | {len(marks)} card(s) {word}" if marks else ""))
            for hit in hits:
                epiphanie = ""
                if getattr(hit.entry, "epiphany_options", None):
                    epiphanie = f" - epiphany {hit.epiphany_state or 'unknown'}"
                self.write_log(f"  {hit.label()} - {hit.entry.character} - score {hit.score}{epiphanie}")
            annotated = annotate(frame, [hit.region for hit in hits],
                                 [hit.label() for hit in hits], width=4)
            debug_dir = self.cfg.resolve(self.cfg.get("debug_dir", "debug"))
            debug_dir.mkdir(parents=True, exist_ok=True)
            out = debug_dir / "test_capture.png"
            import cv2
            cv2.imwrite(str(out), annotated)
            self.write_log(f"annotated image: {out}")
            self._messages.put(lambda: self.show_preview(out, window.width, window.height))
            grabber.close()
        except Exception as exc:
            self.write_log(f"test failed: {exc}")
            log.exception("test capture")

    def show_preview(self, path: Path, width: int, height: int) -> None:
        try:
            image = tk.PhotoImage(file=str(path))
        except tk.TclError as exc:
            self.write_log(f"preview unavailable: {exc}")
            return
        factor = max(1, -(-max(width, height) // 900))
        if factor > 1:
            image = image.subsample(factor, factor)
        top = tk.Toplevel(self.root)
        top.title("Detection preview")
        top.configure(bg=BG)
        ttk.Label(top, text=f"{width} x {height} - reduced x{factor}", style="Muted.TLabel").pack(anchor="w", padx=8)
        tk.Label(top, image=image, bg=BG).pack(padx=8, pady=(0, 8))
        top.image_ref = image

    def on_close(self) -> None:
        if self.app is not None:
            self.app.stop()
        if self.thread is not None:
            # court : le fil de l'overlay ne touche plus Tk, il peut donc s'eteindre seul
            # (fermeture propre de sa fenetre et de ses bits GDI) sans geler l'interface.
            self.thread.join(timeout=2.0)
        self.root.destroy()

    def run(self) -> int:
        self.root.mainloop()
        return 0


def run_gui(args) -> int:
    return DeckGui(getattr(args, "config", None)).run()
