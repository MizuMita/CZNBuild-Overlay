"""Interface en ligne de commande de l'overlay CZN.

  python -m czn_overlay validate builds/current.json      verifier un build
  python -m czn_overlay import <url|code> -o builds/current.json
  python -m czn_overlay calibrate                         definir les zones de cartes a l'ecran
  python -m czn_overlay check image.png                   tester la detection sur une capture
  python -m czn_overlay run                               lancer l'overlay pendant le jeu
"""

from __future__ import annotations

import argparse
import sys


def _utf8_stdout() -> None:
    """Evite les caracteres accentues casses dans la console Windows."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
        except Exception:
            pass


def cmd_validate(args: argparse.Namespace) -> int:
    from .config import load_config
    from .schema import load_deck, validate_deck

    deck = load_deck(args.build)
    problems = validate_deck(deck)
    counts = deck.counts_by_character()
    print(f"deck: {args.build}")
    print(f"  cards/items   : {len(deck.entries)}")
    print(f"  characters    : {len(deck.characters)}")
    for name, count in counts.items():
        print(f"    - {name}: {count}")
    if args.config:
        cfg = load_config(args.config)
        print(f"  config        : {cfg.path or 'built-in defaults'}")
    if problems:
        print("  PROBLEMS:")
        for problem in problems:
            print(f"    ! {problem}")
        return 1
    print("  OK: deck consistent.")
    return 0


def cmd_import(args: argparse.Namespace) -> int:
    from .import_deck import import_from_source

    deck = import_from_source(args.source, lang=args.lang, refresh=getattr(args, "refresh", False))
    out = args.output or "builds/current.json"
    from .schema import load_deck, restore_colors, save_deck, validate_deck
    from pathlib import Path

    if Path(out).exists():  # re-import du meme deck : on garde les couleurs choisies
        try:
            restore_colors(deck, load_deck(out))
        except Exception:
            pass

    path = save_deck(deck, out)
    print(f"imported {len(deck.entries)} cards / {len(deck.characters)} characters -> {path}")
    for problem in validate_deck(deck):
        print(f"  ! {problem}")
    return 0


def cmd_catalog(args: argparse.Namespace) -> int:
    from .catalog import Catalog

    cache_dir = getattr(args, "cache_dir", None)
    from .config import load_config
    cfg = load_config(getattr(args, "config", None))
    cache_dir = cache_dir or cfg.get("cache_dir", "cache")
    catalog = Catalog(cache_dir=cache_dir, manifest_refresh=bool(getattr(args, "refresh", False)))
    info = catalog.summary()
    print(f"cznmetadecks catalog ({catalog.locale}):")
    print(f"  published        : {info['published_at']} (manifest downloaded {info['manifest_age_h']} h ago)")
    print(f"  characters       : {info['combatants']}")
    print(f"  cards            : {info['cards']} (incl. {info['epiphanies']} epiphany variants)")
    print(f"  bonuses (sparks) : {info['sparks']}")
    print(f"  latest           : {', '.join(info['last_characters'])}")
    if not args.refresh:
        print("  (rerun with --refresh to force re-downloading the manifest)")
    return 0


def cmd_calibrate(args: argparse.Namespace) -> int:
    from .calibrate import run_calibrate

    return run_calibrate(args)


def cmd_check(args: argparse.Namespace) -> int:
    from .check import run_check

    return run_check(args)


def cmd_windows(args: argparse.Namespace) -> int:
    from .capture import describe_windows

    print("visible windows (title, size, executable):")
    describe_windows()
    print("set the game executable in config.json -> game_window.process_names")
    return 0


def cmd_run(args: argparse.Namespace) -> int:
    from .app import run_overlay

    return run_overlay(args)


def cmd_gui(args: argparse.Namespace) -> int:
    from .gui import run_gui

    return run_gui(args)


CLI_DESCRIPTION = (
    "CZN overlay - screen reading helper for Chaos Zero Nightmare.\n\n"
    "  python -m czn_overlay validate builds/current.json   validate a deck file\n"
    "  python -m czn_overlay import <url|code> -o builds/current.json\n"
    "  python -m czn_overlay calibrate                       define the card zones on screen\n"
    "  python -m czn_overlay check image.png                 test the detection on a screenshot\n"
    "  python -m czn_overlay run                             run the overlay while playing"
)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="czn_overlay", description=CLI_DESCRIPTION,
                                     formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--config", help="path to config.json (default: the project file)")
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("validate", help="validate a deck file")
    p.add_argument("build")
    p.set_defaults(func=cmd_validate)

    p = sub.add_parser("import", help="import a deck from cznmetadecks.com")
    p.add_argument("source", help="deck URL, share code, or path to a .json/.txt file")
    p.add_argument("-o", "--output", help="output JSON file (default: builds/current.json)")
    p.add_argument("--lang", default="en", choices=["fr", "en"], help="language of the stored names (the game has no French interface)")
    p.add_argument("--refresh", action="store_true", help="re-download the page instead of using the local cache")
    p.set_defaults(func=cmd_import)

    p = sub.add_parser("catalog", help="status of the site's public catalog (characters, cards, sparks)")
    p.add_argument("--refresh", action="store_true", help="re-download the manifest and the catalog files")
    p.add_argument("--cache-dir", help="cache folder (default: cache/)")
    p.set_defaults(func=cmd_catalog)

    p = sub.add_parser("calibrate", help="define the card zones (screen or image)")
    p.add_argument("--image", help="calibrate on a PNG screenshot instead of the screen")
    p.add_argument("--profile", help="name of the screen profile (default: default)")
    p.add_argument("--roi", action="store_true", help="draw each card with the mouse")
    p.add_argument("--box", nargs="*", metavar="x,y,w,h", help="zones entered by hand")
    p.add_argument("--list", action="store_true", help="list the saved profiles")
    p.add_argument("--show", action="store_true", help="write an annotated image to debug/")
    p.add_argument("--save", action="store_true", help="save the profile in config.json without asking")
    p.set_defaults(func=cmd_calibrate)

    p = sub.add_parser("check", help="test the detection/OCR on a PNG screenshot")
    p.add_argument("image")
    p.add_argument("--build", help="deck to test (default: config.build_file)")
    p.add_argument("--profile", help="zone profile to use (default: active profile)")
    p.add_argument("--show", action="store_true", help="write the annotated image to debug/")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("windows", help="list visible windows and their executables")
    p.set_defaults(func=cmd_windows)

    p = sub.add_parser("run", help="run the overlay on the game")
    p.add_argument("--build", help="deck to watch (default: config.build_file)")
    p.add_argument("--profile", help="calibrated zone profile (default: active profile in the config)")
    p.add_argument("--once", action="store_true", help="single scan then exit (debug)")
    p.add_argument("--dump", action="store_true", help="write what the overlay draws to debug/")
    p.set_defaults(func=cmd_run)

    p = sub.add_parser("gui", help="window: import decks, tune the display, start the overlay")
    p.set_defaults(func=cmd_gui)

    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_stdout()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except FileNotFoundError as error:
        # un deck pas encore importe, une capture absente : une ligne claire, pas de trace
        print(f"missing file: {error}")
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
