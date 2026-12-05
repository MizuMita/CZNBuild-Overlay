# CZN Overlay - a build assistant for Chaos Zero Nightmare

An overlay that **reads your screen only**. It sits on top of the game window and highlights the
cards and items of **your build** (imported from cznmetadecks.com), with **one color per
character**.

> A simple overlay for following your characters' build in game, and choosing the right card & item.

---

## The shortest path (double-click these files)

1. **`1 - Install.bat`** - once (installs the Python packages).
2. **`CZN Decks Interface.bat`** - the main window: paste the link (or the 6-character code) of
   your cznmetadecks.com deck, click **`Import deck`**, then **`Start overlay`**.
3. Alternative with no interface: `python -m czn_overlay import <your deck code>`, then
   double-click **`Start CZN Overlay.bat`** (the game must run **in windowed mode**).

---

## The interface (`CZN Decks Interface.bat` or `python -m czn_overlay gui`)

Window title: **Chaos Zero Nightmare overlay - decks and settings**. Three panels:

- **Decks** - every deck you have imported (`builds/*.json`). The `*` marks the active deck.
  Double-click a deck, or use `Set active deck`, to make it the active one. `Delete deck` removes
  the selected file (the active deck is protected: pick another active deck first). `Refresh`
  rescans the folder, `Open folder` opens `builds/`. At the bottom: paste the **deck link** or its
  **share code**, then `Import deck` (the page and the catalog are downloaded again on each import;
  the colors you chose are kept).
- **Settings** - one chip per character: click it to open the color picker, saved in the deck file
  and applied at once. Then the calibrated zones dropdown (a zone profile, or `none (OCR only)`),
  the checkboxes `Show card names`, `Show badges on epiphanies`,
  `Remove card menu: red "Remove" marks`,
  `Elsewhere: "Off build" frame on cards that are not in the build`,
  `Hide overlay during combat (and during a discard)`, `Hide on "Remove card" (shop)`,
  `Show missing cards`, `Skip OCR when the screen is unchanged`, and the three spin boxes: frame
  thickness, label size, scans per second.
- **Overlay** - `Start overlay` / `Stop overlay`, a log of what happens, and `Test on a
  screenshot`: one game screenshot, one detection pass, the recognized cards listed in the log and
  the annotated image written to `debug/test_capture.png`.

Settings are written to `config.json`, colors to the deck file: the command-line commands use those
same values.

---

## What the overlay does / what it does not do

**It does:**
- it reads the pixels already shown on the screen (like a screenshot);
- it reads the card text with OCR;
- it compares that text with your build;
- it draws a colored frame plus the card name over the game window;
- it recognizes the **epiphany** carried by a card (see below);
- on the shop's **"Remove card"** menu (the only screen where a card really gets destroyed): a
  **red "To remove"** frame on the deck cards that are not in the build, and a color frame with
  the label **"In build"** on the ones that are;
- elsewhere, if you turn the option on, an **"Off build"** frame on offered cards that are not in
  the build: to keep them out of your pick, not to destroy them;
- it clears itself **during combat** and during a forced discard ("Select a card to Discard"):
  framing your hand there is pointless.

**It does not do (on purpose):**
- it does not read the game's memory, touch any game file, or patch anything;
- it sends no click and no keyboard shortcut to the game (it has no hook);
- it decides nothing for you: it only draws on its own window, kept above the game and
  **transparent to clicks** (`WS_EX_TRANSPARENT`).

It is a visual reminder, the same kind of help as a build sheet lying next to your screen. Nothing
is read from the game, so nothing can influence the game.

---

## Epiphanies (upgraded cards)

Your build records which epiphany variant is planned for each card. On screen the overlay:

- keeps the **solid frame in the character's color** when the card is played with the planned
  epiphany (or when no epiphany is planned for it);
- switches to a **thin gray frame** when the card played carries a **different** variant than the
  one in the build;
- adds the epiphany name the game displays to the label (`Flametouch  [Vytor]`) as soon as it is
  readable, and `var.X` when another variant was identified.

Badges painted on the frame (`overlay.show_badges`): `✓` the epiphany your build plans, `✗` another
epiphany, `★` a card the build wants to take, `◆` an equipped relic/item.

An epiphany is recognized only by its **effect text**: the card name does not change. If two
variants differ only by a number the game computes itself (150% / 250% damage depending on
Defense), the overlay **does not guess** and keeps the normal highlight: it never points at a
variant at random. Tunable in `config.json`: `detect.epiphany_min_score` (60) and
`detect.epiphany_lead` (6).

---

## 1. Install (once)

```powershell
cd "C:\path\to\CZN"        # the folder where you unpacked this project
powershell -ExecutionPolicy Bypass -File installer.ps1
```

Installs: `mss`, `numpy`, `opencv-python`, `pillow`, `requests`, `rapidfuzz`,
`rapidocr-onnxruntime` (the OCR engine: no external software to install).

## 2. Import your deck from cznmetadecks.com

On the site, open your deck and use the **Export Code** button: you get a link
`https://cznmetadecks.com/decks/<deck name>/<code>`, or just the code (6 characters).

```powershell
python -m czn_overlay import <your deck code>        # the 6-character share code of YOUR deck
python -m czn_overlay import "https://cznmetadecks.com/decks/<deck name>/<code>"
python -m czn_overlay import <your deck code> --refresh     # force a re-download
```

The deck is written to `builds/current.json` (the page is cached in `cache/` to be easy on the
site). The interface, on its side, saves each deck under its own name in `builds/` and remembers
the active deck in `config.json` (key `build_file`). An import brings in:
- the 3 characters and their 3 colors;
- the cards (name, type, cost, effect text, copies `x3`);
- the relics/items equipped by each character.

When the deck file is missing, every command answers:

```
deck <path> not found: import one first (python -m czn_overlay import <deck code>, or the "CZN Decks Interface.bat" shortcut)
```

### The game catalog updates itself (new characters)

Names, effect texts and epiphany bonuses come from the site's **public catalog**
(`cdn.czndecksmeta.com`). When a character is released - **Dahlia** shipped on 2 December 2026 -
re-importing your deck is enough: the import re-downloads the catalog automatically (the manifest
refreshes at most once every 24 h, on every import, and immediately with `--refresh`). Decks
already imported keep their colors.

```powershell
python -m czn_overlay catalog            # state of the local catalog (age, contents)
python -m czn_overlay catalog --refresh  # force a re-download
```

A character or a card still shown under its raw id (`c_30138_uni1`) means the catalog is not fresh
yet: run the import again, or `catalog --refresh`.

Check what was imported:

```powershell
python -m czn_overlay validate builds\<your deck>.json
```

## 3. Run the overlay

**The game must run in windowed mode** (otherwise Windows hides the overlay): in the game folder,
`bin\appdata\cznlive\win32_opt.ini`, set `screen_user.full:0` (the windowed game can then be
resized on the fly).

```powershell
python -m czn_overlay run
# or, once the shortcut is installed:
powershell -ExecutionPolicy Bypass -File start_overlay.ps1
```

The overlay lands exactly on the game window, follows its moves, and gets in the way of neither the
mouse nor the keyboard.

| Key | Action |
|---|---|
| `F12` | quit the overlay |
| `F8` | show / hide the highlights |
| `F9` | force a new scan |
| `F11` | reload the deck (after editing it) |
| `F7` | change the color order of the 3 characters |
| `F10` | switch zone profile (OCR only / calibrated zones) |

What the game sees: nothing. The game is not activated, not queried.

Screen kinds the overlay recognizes: `combat`, `choice`, `shop`.

When no game window is found, `run` prints:

```
game window not found: the overlay shows nothing. Run the game in windowed mode (not fullscreen).
```

### Troubleshooting: when the overlay stops showing

- **After an Alt+Tab**: the game itself is "always on top", so it passes in front of the overlay.
  The overlay puts itself back on the next cycle (in under a second); if its window was destroyed
  from the outside, it is re-created and the log says so.
- **The game is minimized or not found**: the `F8`/`F12` keys are still read in that case (they
  used to stop answering until the game was found again).
- **`Stop overlay` button**: the stop is requested, the button greys out, and the interface stays
  usable while the running cycle finishes (up to ~3 s, the time the running OCR needs to end); the
  log shows "overlay stopped" and `Start overlay` becomes clickable again.

## 4. Calibrated zones (optional but recommended)

By default the overlay works **without calibration**: it highlights the area of the recognized text
(correct, a bit wide). For a frame that fits the card exactly, calibrate once the zones of the
screen you use most:

```powershell
python -m czn_overlay calibrate --profile grille-6 --roi --save   # draw each card with the mouse
python -m czn_overlay calibrate --profile selection-3 --box 300,150,356,562 --box 728,150,356,562 --save
python -m czn_overlay calibrate --list
```

Zone profiles are stored in `config.json` (`detect.profiles`) and the overlay rescales them
automatically when the game window changes size. `F10` switches profile while you play.

## 5. Test without the game

`check` runs the same detection chain on a PNG screenshot (the game saves its own screenshots in
`bin\appdata\cznlive\capture_*.png`):

```powershell
python -m czn_overlay check samples\capture_20261012_213349.png --build builds\<your deck>.json --show
# the image is required; --build is optional (without it, the active deck from config.json is used)
```

Example output:

```
image 1920x1080 | engine rapidocr | 47 OCR blocks | 0 zone(s) | screen: shop (remove card) | screen epiphany: -
5 off-build card(s) found, marked "To remove":
```

`--show` writes the result to `debug\overlay_<image>.png`: you see the frames and the colors you
chose. `debug\probe_overlay_draw.py` does the same thing and also produces the overlay image alone
(`debug\overlay_draw_*.png`) and the overlay composited with the screenshot
(`debug\overlay_composite_*.png`).

The game stores its own screenshots in its `bin\appdata\cznlive\` folder: copy the ones you want to
test into `samples\`, and they stay on your machine (`samples\`, and everything the program writes
in `debug\`, are ignored by git). `python debug\regression.py` runs your screenshots one by one and
reports abnormal frames (overlaps, frames that are too large).

If no game window is found:

```powershell
python -m czn_overlay windows
```

Then declare the game executable in `config.json` -> `game_window.process_names` (this keeps the
overlay from landing on a browser open on the game's site).

---

## Settings (`config.json`)

| Key | Effect |
|---|---|
| `characters.colors` | the 3 colors, one per character slot |
| `detect.match_threshold` | strictness of the matching (78 by default; lowering it = more tolerant) |
| `detect.min_confidence` | lowest OCR score accepted |
| `detect.scan_fps` | scans per second (OCR is capped by the CPU, about 1 s per image) |
| `detect.skip_unchanged_frames` | `true` (default): no OCR when the game screen is identical to the previous scan; F9 forces an OCR |
| `detect.active_profile` | zone profile used at startup (`null` = OCR only) |
| `overlay.outline_width`, `overlay.label_height` | frame thickness, name size |
| `overlay.show_names` | `true` by default: paint the card name (or the mark label) under the frame |
| `overlay.show_badges` | `true` by default: the `✓` / `✗` / `★` / `◆` symbol placed on the frame |
| `overlay.show_missing` | also show the list of build cards not seen |
| `overlay.remove_card_marks` | shop "Remove card" menu: red "To remove" frame on deck cards that are not in the build (red means "destroy" only here); `false` = the overlay clears itself on this screen |
| `overlay.mark_off_build` | `false` by default: elsewhere, an "Off build" frame on offered cards that are not in the build (to keep them out of the picking, not to destroy them) |
| `overlay.hide_in_combat` | the overlay clears itself during combat and during a forced discard (`false` = draw anyway) |
| `overlay.hide_on_remove_card` | old behavior: clears itself on "Remove card" (only useful when `remove_card_marks` is `false`) |
| `overlay.cover_screen_when_game_missing` | `false` by default: `true` covers the whole screen when the game window cannot be found |
| `capture.mode` | `window` (default: the game window's own content), `auto` or `screen` |
| `build_file` | deck used by `run` and `check`; the interface updates it when you pick a deck |
| `hotkeys` | keyboard shortcuts |

Labels the overlay paints: **"To remove"** (red, on the shop "Remove card" menu), **"In build"** (a
build card on that same menu), **"Off build"** (everywhere else, when the option is on).

**In a fresh clone**: the `build_file` in `config.json` points at the deck of the machine that
published the repository, so it does not exist on yours. Import your own deck
(`python -m czn_overlay import <your deck code> -o builds\current.json`) or pick one once in the
interface: the interface rewrites `build_file` with the active deck and the overlay starts again.

A deck can also be edited by hand in `builds\<your deck>.json`: each entry accepts `name`,
`character`, `type`, `cost`, `text` (the effect lines, used as a fallback when the card title is
unreadable), `name_alt` (spelling variants), `notes`.

---

## Known limits (assumed)

- **Language**: the game and cznmetadecks.com are English-only, so recognition runs on the game's
  **English** texts. If you play in Korean or Japanese, fill `name_alt` and `text` in the deck.
- **Stylized card titles** (gradients, outlines): OCR reads them badly sometimes. The overlay then
  falls back on the card's **effect text**, which works well (e.g. `94% Damage x 2`,
  `Create 1 Effulgent Blade`).
- **One scan is about 1 s**: OCR is the expensive step. The reaction to a card appearing is on the
  order of a second, not instant. If the screen stays unchanged, OCR is skipped (the previous scan
  result is reused, nearly instant); `F9` forces an OCR even on an unchanged screen.
- **Windowed mode is required**: in exclusive fullscreen, no window can be shown on top.
- **Relics/items** are in the deck and get highlighted as soon as their name appears on screen; the
  item choice screens have not been calibrated on real screenshots yet.
- **Epiphanies**: the comparison uses the effect texts published by cznmetadecks.com, which are
  sometimes shorter than what the game displays (a "For 1 turn, gain 2 Resolve" line missing from
  the catalog). The site does not link variants to god names: `Epiphany: Vytor` is therefore shown
  as-is on the label, with no "planned / not planned" verdict based on the god. When in doubt, the
  overlay highlights normally instead of claiming an error.
- **No translucent veil**: frames and labels are opaque strokes. On this machine Windows ignores
  per-pixel alpha on overlaid windows (measured in `debug/probe_alpha_lab.py`), so the overlay's
  background is a color key, purely transparent, and only the drawing shows. No black screen, no
  panel.
- **The overlay covers only the game window.** If that window cannot be found, it shows nothing and
  waits (you can force full-screen coverage with `overlay.cover_screen_when_game_missing: true`,
  but that is not the default).

## Project layout

```
czn_overlay/   app.py overlay loop | overlay.py Windows window | capture.py screen reading
               ocr.py OCR engine | match.py matching against the build | regions.py calibrated zones
               import_deck.py cznmetadecks import | catalog.py game catalog | calibrate.py zones
               check.py screenshot check | gui.py deck import window
               config.py settings | schema.py deck | hotkeys.py shortcuts | __main__.py commands
debug/         18 check tools (python, in the repository): regression.py (test bench over your
               screenshots, reports overlaps), probe_blocks.py (OCR text and positions),
               probe_overlay_draw.py (rendering), probe_screen_kind.py (combat / choice / shop),
               probe_offers.py and probe_mark_compare.py (cards marked in red), probe_alttab.py and
               probe_topmost_strategies.py (window order), probe_stop_crash.py (clean stop from the
               interface), probe_live_scan.py (real screen scan)
builds/        your imported decks              samples/  your game screenshots
cache/         game catalog + site pages (re-downloaded on its own)   logs/run.log   test images
```

`builds/`, `samples/`, `cache/`, `logs/` and the images produced in `debug/` are ignored by git:
they belong to your machine. A clone starts from scratch - `python -m czn_overlay catalog --refresh`
and an import put everything back in place; the test screenshots stay on your machine because they
show your screen and your decks.

Available commands: `gui`, `import`, `catalog`, `validate`, `calibrate`, `check`, `windows`, `run`
(`python -m czn_overlay <command> --help`).

---

## License

MIT (see `LICENSE`). The project only reads the screen: it grants no right over Chaos Zero
Nightmare, and the deck data comes from the public pages of cznmetadecks.com.

