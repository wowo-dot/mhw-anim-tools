# Known Warnings

Last updated on `2026-09-15` for `v1.1.0`.

This page is the short version of the current "what should I actually worry
about?" story for `v1`.

## `lmt.loader_flags` errors on files exported before this fix

Files written by `Write Full LMT` up to `v1.1.0` could load wrongly in game:
untouched exports made monsters invisible, and edited exports could crash.
The writer copied `flags2` relocation bits that no longer matched its layout,
and it ended re-encoded key streams without the zero-delta terminator the
game's sampler needs. See [LMT loader rules](lmt-loader-rules.md).

Inspecting such a file now reports `lmt.loader_flags` errors. Do not ship it:
re-import from the original game `.lmt` and export again. Untouched exports are
now byte-identical to their source.

## Duplicate raw LMT track identities

Some source `.lmt` actions contain more than one raw source track with the same
`bone_id + usage` identity.

Corpus frequency in the full extracted game corpus:

- `114 / 5774` `.lmt` files
- `773 / 105040` actions

Current add-on behavior:

- these tracks are imported as clearly named raw custom-property FCurves on
  the resolved pose bone when Blender has a real bone target
- if Blender cannot attach them to a pose bone, they fall back to an
  armature-level raw channel
- they stay inside the same Blender action, so they are editable in the Graph
  Editor and preserved by source-backed export
- they do not drive direct armature pose preview, because Blender cannot map
  multiple source tracks onto one ordinary pose/object transform channel

Practical meaning:

- you can still edit and export them
- you should treat them as technical/raw channels, not as ordinary viewport
  motion controls

**Build Evaluated Helper** now supplies a separate preview/retarget source using
the native last-applicable-record rule. Identical copies and conflicts remain
distinct source records. Incomplete raw duplicate components block export, and
the writer refuses analyses containing errors. Evaluated helper actions also
cannot overwrite the original raw slots through normal LMT export.

The helper needs an explicit base for missing components. Mirrored contexts
(149 entries in the binding qualification), specialized control logic and full
cinematic layering/IK are not implemented. An Eorzea arm discrepancy of about
1.62–1.74 degrees RMS remains unresolved. See
[supported rules and limits](repeated-track-support.md).

## Writer-readiness scan status

The older read-only replay warning about `19` remaining quaternion-edge actions
was real at the time, but it is no longer current.

What we verified after the latest root-basis quaternion planning fix:

- targeted core replay rechecks now pass for:
  - `em037_09.lmt`
  - `em037_10.lmt`
  - `em100_05.lmt`
  - `evm067_00.lmt`
  - `otomo000_00.lmt`
  - `wp_one000.lmt`
- a fresh full whole-corpus writer-readiness rerun is now complete:
  - `5774 / 5774` files processed
  - `105040 / 105040` actions fully supported
  - `0` replay-planning failures
  - `0` decode-error actions

Practical meaning:

- the previously documented `em037` root-rotation blocker was a real planner
  bug in our code, and it is now fixed
- the current source replay path now covers the full extracted game corpus cleanly

## TIML corpus status

The TIML side remains clean in the same full extracted corpus:

- standalone TIML scan: `268 / 268` files parsed, `0` validation-error files
- embedded TIML scan: `5774 / 5774` LMT files parsed, `0` embedded TIML parse
  errors
- embedded supported-transform ratio: `1.0`

## Bottom line

For `v1`, the important warning is no longer "duplicate raw source tracks are a
hard blocker." The current warning is simpler:

- duplicate source tracks are now a technical Graph Editor path
- the current whole-corpus writer-readiness replay now lands cleanly, so the
  remaining release risk is not broad planner coverage but user-facing workflow
  confidence and documented fidelity limits

One useful recent sanity note:

- the baseline live sampled-export / writer-roundtrip path for `stm730_084_00`
  no longer hard-fails after import; the current behavior is a warning-backed
  fallback to `q14` quaternion keys on the affected visible Blender lanes
- the no-edit source-backed merge export path for `stm730_084_00` is now
  byte-identical again after preserving source chunk ordering inside the merge
  writer
