# AGENTS.md

How to work in this repository, for coding agents and people alike. When a rule
here turns out to be wrong, fix this file in the same change.

## What this is

`mhw_anim_tools` is a Blender add-on for Monster Hunter: World (PC, build
421810) animation files: `.lmt` motion lists and `.timl` timelines, which also
appear embedded in LMT entries. Users import game animations onto armatures
made by korone's Blender MHW Model Editor, edit them, and write the full `.lmt`
back for the game.

Supported Blender versions: **4.5 LTS** (Python 3.11) and **5.2 LTS**
(Python 3.13). Both are first-class: check every Blender-facing change on both.

The game is the only real proof that an exported file works. Our own reader
accepting a file proves very little: that gap once shipped exports that made
monsters invisible and crashed the game (see `docs/lmt-loader-rules.md`).

## Layout

- `__init__.py`: add-on entry (`bl_info`, register order). The checkout folder
  must be named `mhw_anim_tools`.
- `core/`: pure-Python format logic; never imports `bpy`.
  `core/formats/lmt` holds the reader, decoder, encoders, export planning,
  writers and validation; `core/formats/timl` holds the TIML equivalents.
- `blender_adapter/`: translation between Blender and `core` (import,
  sampling for export, TIML controllers, evaluated pose helpers).
- `ui/`: panels, operators, scene properties.
- `integration/`: Model Editor and MhBone discovery.
- `tests/`: `unittest` suite; runs without Blender (`bpy` is mocked).
- `tools/`: developer scripts (headless Blender smokes, corpus scans,
  release build/verification, research). Not shipped, except the two
  integration examples `build_release.py` lists.
- `docs/`: user docs plus research evidence. Read
  `docs/lmt-loader-rules.md` before touching any writer.

## Commands

- Unit tests, from the repo root: `python -m unittest discover -s tests`.
  They must pass on Python 3.11 and 3.13.
- CI compile check: `python -m compileall -q .`
- Headless Blender:
  `<blender> --background --factory-startup --python-exit-code 1 --python tools/<script>.py -- <args>`.
  Tools register the add-on from this checkout, not from the installed copy.
- Packaging and release verification: `docs/releasing.md`.

Machine-specific paths (game extract, Blender builds, IDA, game install) live
in `AGENTS.local.md`, which is gitignored. Read it when it exists.

## Rules every exported file must follow

Every write goes through `core/formats/lmt/merge_writer.py` or
`core/formats/lmt/writer.py`. Keep all of these true; the evidence is in
`docs/lmt-loader-rules.md`.

1. An untouched export returns the source bytes exactly.
2. The header has version 95 and the tag `0x18020800` at offset 8
   (`GAME_HEADER_TAG`). The loader refuses anything else.
3. Every TIML type is a registered class carrying its check value
   (`timl_type_check_value`: 9 for `PlMotionInput`, 11 for `PlMotionCommon`,
   0 for the rest). A wrong value fails the whole file.
4. `flags2` bit 0 (track table shared with an earlier entry) and bit 3 (TIML
   shared with an earlier entry) are computed from the written layout, never
   copied. The game relocates pointers in place and uses them to skip work.
5. Every animated key stream starts at frame 0 and ends with exactly one
   zero-delta record, on `frame_count - 1`. Gaps longer than a codec's delta
   field are split by keys on the interpolated line.
6. `frame_count` is at least 1. A source-backed clip without keys keeps its
   source length.
7. Lerp bases are 16-byte aligned. Translation reference vectors have `w = 1`;
   scale references have `w = 0`. Quantized lerp fields use the game's
   `(raw - 8) / (2**bits - 16)` and stay in `8 .. 2**bits - 8`; below 8 the
   game wraps.
8. Validation reports no errors on any shipped LMT or TIML, and the writer
   refuses output that breaks rules 2 to 5. Never relax a check to make a
   test pass: fix the writer or the fixture.

A new layout rule comes from the game (decompiled loader or sampler) and is
confirmed across the whole extracted corpus before code relies on it.

## Preserve, don't guess

- Source records are immutable; edits replace explicit slots. Data we do not
  understand is preserved raw, or blocked with a clear diagnostic. Never
  approximate it.
- Advanced-source TIML structural rebuilds stay blocked until their rules are
  verified.
- Repeated track identities (same bone and usage) are separate raw slots. The
  game uses the last applicable record (`docs/repeated-track-support.md`).

## Blender API rules

- Never use `Action.fcurves` or `Action.groups` (removed in Blender 5.0), and
  never `getattr(action, "fcurves", ())`, which is silently empty on 5.x. Use
  `blender_adapter/fcurves.py`: `action_fcurves`, `new_action_fcurve`,
  `remove_action_fcurve`, `action_channelbag`.
- Assign actions with `assign_action` so their slot gets bound.
- Session entry rows (`lmt_entries`, `selected_entry_index`) are LMT slots,
  holes included: a row number is an action id, not a position in
  `lmt.actions`.
- Bone selection lives on `PoseBone` in Blender 5.x.

## Code conventions

- Python 3.11 syntax at most (Blender 4.5); `from __future__ import annotations`.
- No new runtime dependencies (no NumPy and so on); Blender's bundled Python
  only.
- User-facing failures raise `ValidationError` or add a diagnostic with a
  stable code (`lmt.*`, `timl.*`). Messages say what the user should do.
- Comments explain why. When a rule is not obvious, cite its evidence (corpus
  counts, native function address).
- LF line endings (`.gitattributes`). A script that rewrites source files
  writes bytes or uses `newline="\n"`.
- Every writer rule has a unit test that fails against the old behaviour.
  Fixtures must have valid game shapes, for example key streams with
  terminators.

## Before calling a change done

1. Unit tests pass.
2. For import, export or writer changes, run `tools/roundtrip_check.py` with
   both Blenders (paths in `AGENTS.local.md`). It round-trips monster, player,
   weapon, palico, NPC, stage and cutscene files, untouched and edited.
   Untouched exports must be byte-identical. Edited ones must validate, end
   every key stream correctly, and pass the game's own loader and sampler
   (`tools/verify_export_native.py`; local only, see
   `docs/lmt-loader-rules.md`).
3. For format-rule changes: corpus-wide validation.
4. Before a release that changes written bytes: an in-game check by a tester.

Report what was verified and what was not.

## Releases and outward actions

- `bl_info`, README, `docs/installation.md`, `docs/quickstart.md` and
  `docs/releases/vX.Y.Z.md` change together.
- The built-in updater installs whatever GitHub marks as the Latest release,
  so publishing a release ships it to every user. Only publish with the
  maintainer's explicit go-ahead, and never move a published tag.
- Commit or push only when asked.

## Never commit or distribute

Capcom game files or extracts, decoded executables, IDA databases, crash
dumps, `corpus_scans/` output, or other mods' binaries. Machine paths go in
`AGENTS.local.md`.

## Reverse engineering

Questions about what the game accepts are answered from the game binary with
IDA, working on a private copy of a database, and then confirmed on the
corpus. Record each finding (address, rule, corpus counts) in `docs/`.
