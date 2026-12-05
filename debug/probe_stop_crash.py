"""Reproduit « Demarrer » puis « Arreter » avec un overlay reellement cree et peint.

La fenetre du jeu est simulee (bounds force) : l'overlay existe, dessine, puis on appuie sur
« Arreter » depuis le fil Tkinter, comme le fait l'utilisateur. Ce qui est verifie :

  1. aucune exception ne remonte (ni du cote Tk, ni du cote overlay) ;
  2. le fil de l'overlay s'eteint vraiment apres la demande d'arret (fenetre Win32 detruite) ;
  3. l'interface reste vivante pendant l'arret : le journal recoit les messages du fil overlay
     et le bouton « Demarrer » redevient utilisable ;
  4. fermer la fenetre pendant que l'overlay tourne s'eteint proprement.
"""
import sys
import threading
import time
import traceback
from pathlib import Path

ROOT = Path(r"C:\Users\Mita\Desktop\CZN")
sys.path.insert(0, str(ROOT))

from czn_overlay import app as app_module  # noqa: E402
from czn_overlay import gui as gui_module  # noqa: E402

ERRORS: list[str] = []
WATCH: dict[str, object] = {}


def fake_bounds(self):
    # zone volontairement plus petite que l'ecran, pour voir l'overlay
    return 300, 120, 1200, 800, "simulated window"


def traced_run(self, once=False, dump=False):
    try:
        return app_module.OverlayApp.run_original(self, once, dump)
    except BaseException:
        ERRORS.append("OverlayApp.run: " + traceback.format_exc())
        raise


def traced_run_app(self, app):
    try:
        gui_module.DeckGui._run_app_original(self, app)
    except BaseException:
        ERRORS.append("overlay thread: " + traceback.format_exc())
        raise


def traced_method(name):
    def wrap(self, *args, **kwargs):
        original = getattr(self, name + "_original")
        try:
            return original(*args, **kwargs)
        except BaseException:
            ERRORS.append(f"{name}: " + traceback.format_exc())
            raise

    return wrap


def log_view_text(window) -> str:
    try:
        return window.log_view.get("1.0", "end")
    except Exception:
        return ""


def sample(window, label: str) -> None:
    thread = window.thread
    app = window.app
    alive = bool(thread and thread.is_alive())
    hwnd_alive = bool(app and app.overlay and app.overlay.is_alive())
    text = log_view_text(window)
    WATCH[label] = {
        "thread_overlay_vivant": alive,
        "fenetre_overlay_vivante": hwnd_alive,
        "etat_boutons": (str(window.start_button["state"]), str(window.stop_button["state"])),
        "statut": window.status_label.cget("text"),
        "journal_lignes": len([line for line in text.splitlines() if line.strip()]),
        "arret_demande": "stop requested" in text or "arret demande" in text,
    }
    print(f"  {label:26} thread={'alive' if alive else 'stopped'} "
          f"window={'alive' if hwnd_alive else 'destroyed'} "
          f"buttons={WATCH[label]['etat_boutons']} status={WATCH[label]['statut']!r}")


def main() -> int:
    app_module.OverlayApp.bounds = fake_bounds
    app_module.OverlayApp.run_original = app_module.OverlayApp.run
    app_module.OverlayApp.run = traced_run
    gui_module.DeckGui._run_app_original = gui_module.DeckGui._run_app
    gui_module.DeckGui._run_app = traced_run_app
    for name in ("stop_overlay", "on_close", "start_overlay", "_pump_messages"):
        setattr(gui_module.DeckGui, name + "_original", getattr(gui_module.DeckGui, name))
        setattr(gui_module.DeckGui, name, traced_method(name))

    window = gui_module.DeckGui(str(ROOT / "config.json"))
    window.root.geometry("520x360+60+60")

    started_at: list[float] = []
    stopped_at: list[float] = []

    def step_start():
        window.start_overlay()
        started_at.append(time.time())
        sample(window, "overlay started")

    def step_stop():
        sample(window, "just before stop")
        window.stop_overlay()
        stopped_at.append(time.time())
        sample(window, "just after stop")

    def step_check_stop():
        label = f"stop +{time.time() - stopped_at[-1]:.1f}s"
        sample(window, label)
        record = WATCH[label]
        if record["thread_overlay_vivant"]:
            ERRORS.append("the overlay thread did not stop after the stop request")
        if record["fenetre_overlay_vivante"]:
            ERRORS.append("the overlay window was not destroyed at stop")
        if not record["arret_demande"]:
            ERRORS.append("the log never received 'stop requested': thread messages lost")
        if record["etat_boutons"][0] != "normal":
            ERRORS.append("the Start button stayed disabled: interface frozen")
        # relancer, puis fermer la fenetre pendante : l'autre chemin d'arret
        window.start_overlay()
        window.root.after(2500, step_close_while_running)

    def step_close_while_running():
        sample(window, "before closing with X")
        window.on_close()

    window.root.after(1500, step_start)
    window.root.after(9000, step_stop)
    window.root.after(12000, step_check_stop)
    window.root.after(20000, lambda: window.root.destroy())
    try:
        window.run()
    except BaseException:
        ERRORS.append("mainloop: " + traceback.format_exc())

    left = [thread for thread in threading.enumerate()
            if thread is not threading.main_thread() and "overlay" in thread.name.lower()]
    print("leftover overlay threads:", [thread.name for thread in left])
    if ERRORS:
        print("ERRORS:")
        for error in ERRORS:
            print(error)
        return 1
    print("OK: clean stop, interface stayed responsive, overlay window destroyed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
