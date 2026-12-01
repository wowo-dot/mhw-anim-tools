# TIML playback rules

How the game (MHW 421810) evaluates TIML keyframes, from the decompiled player
and confirmed against every embedded TIML key in the shipped LMTs (1.37
million keys). [LMT loader rules](lmt-loader-rules.md) covers loading and type
checks. This page covers what happens to the values afterwards.

## Keyframe layout

Each keyframe is 20 bytes:

| Offset | Field | Meaning |
| --- | --- | --- |
| +0 | value | sint32, uint32, float, or RGBA8 colour |
| +4 | `c4` | out-tangent scale for mode 3, clear-mask for modes 5 and 6 |
| +8 | `c8` | in-tangent scale for mode 3 |
| +12 | frame | key time, float |
| +16 | **mode** | how the segment from this key to the next is played (below) |
| +18 | **value kind** | 0 sint32, 1 uint32, 2 float, 3 colour, 4 bool |

Our reader calls +4/+8 `control_left`/`control_right`, +16 `interpolation`
and +18 `easing`. The last name is wrong: +18 repeats the transform's value
type on every key (1 exception in 1.37 million keys).

## Evaluation

`LmtParamMember::move` finds the key segment for the current time: the last
key whose frame is ≤ time. `sub_1424A8580` evaluates that segment against the
next key, and the result is written to the parameter (`applyBool`, `applyU32`,
`applyFloat`, `applyColor`, chosen by the parameter's type).

| Mode | Behaviour | Shipped keys |
| --- | --- | ---: |
| 0 | **Trigger:** the value is applied once, when `int(time) == int(key.frame)` | 106,766 |
| 1 | **Hold:** the key's value is applied for the whole segment (a step) | 790,050 |
| 2 | **Linear:** `t = (time − f0) / (f1 − f0)`, then `v0 + (v1 − v0)·t` | 38,747 |
| 3 | **Hermite:** `h00·v0 + h01·v1 + (h10·c4 + h11·c8)·(v1 − v0)`, with `h00 = 2t³−3t²+1`, `h01 = 3t²−2t³`, `h10 = t³−2t²+t` and `h11 = t³−t²`, using the segment's first key's `c4` and `c8` | 585 |
| 4 | **Cosine ease-in-out:** `s = (1 − cos πt) / 2` from a 4096-entry sine table, then `v0 + (v1 − v0)·s` | 0 |
| 5 | **Flags:** `value \| (current & ~c4)` on every frame of the segment | 498,313 |
| 6 | **Flag trigger:** the same operation, applied once when `int(time) == int(key.frame)` | 469,689 |

Details:

- Integer kinds interpolate as floats and are truncated. Under mode 3, uint32
  results below 0 become 0. Colours interpolate per byte: modes 2 and 4 use
  1/256 fixed point, and mode 3 clamps to 0–255. Bools never interpolate.
- On the last key, modes 1–4 hold the key's value, mode 5 keeps applying its
  flags, and modes 0 and 6 only fire on their exact frame.
- With `c4 = c8 = 1`, mode 3 is exactly linear. With `c4 = c8 = 0` it is a
  smoothstep. Shipped mode-3 keys almost all use zeros.
- Shipped usage follows the value kinds: modes 5 and 6 appear only on uint32
  flag values, mode 2 is mostly float, and bools use 0 and 1.

## What the add-on does today

The add-on maps Blender **CONSTANT ↔ mode 0** and **LINEAR ↔ mode 1**, and
shows every mode ≥ 1 as LINEAR. Compared with the game:

- **Preview:** hold keys (mode 1, the most common) appear as linear ramps in
  Blender, while the game steps.
- **Authoring:** a key drawn LINEAR in Blender is written as mode 1, a hold,
  so a real ramp (mode 2) cannot be authored. A CONSTANT key becomes a
  one-shot trigger, not a hold.
- **Unaffected:** untouched payloads and value-only edits. They keep their
  source modes byte for byte, and the import → rebuild round trip is
  self-consistent (1 → LINEAR → 1).

The fix is to map modes by meaning:

- mode 1 ↔ CONSTANT;
- mode 2 ↔ LINEAR;
- mode 4 ↔ SINE with EASE_IN_OUT, which is exactly `(1 − cos πt) / 2`;
- mode 3 ↔ BEZIER, with handles converted from `c4`/`c8`;
- modes 0, 5 and 6 (triggers and flags) are kept from the source keys, and
  the UI labels them as triggers or flags.

This is a change to TIML authoring, so it lands after the v1.2.0 soak, with
round-trip and game-code checks.
