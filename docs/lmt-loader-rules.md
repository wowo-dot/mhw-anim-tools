# LMT rules the game enforces at load and playback

Two writer bugs made exported LMTs break in game: untouched exports made
monsters invisible, and edited exports crashed. Both came from layout rules the
game depends on but the parser never needed. This page records those rules and
the evidence for them. `Write Full LMT` and the standalone writer follow them,
and `validate_lmt` reports a broken file.

## Header tag

Before it reads anything else, the loader checks for the `LMT\0` magic,
version 95, and the dword `0x18020800` at offset 8. If any of them is wrong,
it refuses the whole file. All 5,774 shipped LMTs carry exactly these values.
The standalone writer (exports without a source file) used to write zeros
there. It now writes the game's tag, and `validate_lmt` reports
`lmt.header_tag`.

## Pointer relocation and the `flags2` bits

The game's loader (MHW 421810, `sub_1422AC170`, the routine that checks the
`LMT\0` magic, version 95 and the header tag) turns file offsets into pointers
**in place**, walking the entry table in index order:

- each action's track-table offset is always relocated;
- unless `flags2 & 0x01`, every track's buffer offset is relocated, and so is
  its lerp-basis offset for buffer types other than 0, 1, 2, 3, 6, 8 and 9;
- unless `flags2 & 0x08`, the TIML payload's nested offsets are resolved and
  its parameter types are checked against the game's registered TIML types
  (an unknown type fails the whole file).

So `flags2` bit 0 means "an earlier entry already relocated this track table"
and bit 3 means "an earlier entry already resolved this TIML payload". Capcom
shares track tables between paired actions and sets bit 0 on the later one.

All 5,774 shipped LMTs (105,040 actions) follow this exactly: bit 0 is set
exactly when the table is shared with an earlier entry (19,006 actions), and
bit 3 exactly when the TIML payload is (5,536). No table partially overlaps
another.

**Failure mode:** an action that keeps bit 0 but gets its own copy of the table
is never relocated. The game then dereferences raw file offsets as pointers:
the result is garbage poses (the monster disappears) or a crash. Before this
fix, every relayout did that: an untouched `em057_00.lmt` export grew from
3.2 MB to 5.75 MB and left 46 actions unrelocated.

**Writer rule:** bits 0 and 3 describe the written layout, so the writer
recomputes them instead of copying them from the source. A table stays shared
where the source shared it and both entries still hold identical tracks. If one
partner is edited, each gets its own table and the old sharer's bit 0 clears.
Bit 4 (`0x10`, mirrored entries) and the other bits are preserved.

## TIML type check values

For every embedded TIML payload it resolves, the loader calls
`rTimeline::Track::verifyMetadata` (`0x14231F730`). Each TIML type record
(`<QQIi>`: transform table, count, type hash, value) must name a registered
`nTimeline` parameter class. Its last field must equal that class's check
value: the game stores the value of vtable slot 7 when it registers its types
(`rTimeline::populateTimlParamTypes`). Any mismatch fails the whole file.

All 215 catalogued TIML types were resolved from the game code.
`nTimelineParam::PlMotionInput` returns 9, `nTimelineParam::PlMotionCommon`
returns 11, and every other type returns 0. That matches all 123 types used in
shipped LMT and TIML files (325,091 embedded type records) with no
disagreement.

**Failure mode:** both TIML writers used to write 0 for every rebuilt type.
That would make any rebuilt player-motion TIML (`PlMotionInput`,
`PlMotionCommon`) fail the check, and the game would refuse the whole file.
Writers now use `timl_type_check_value`. Validation reports
`timl.type_unregistered` and `timl.type_check_value`; none are raised on any
shipped file. The LMT writer refuses output with either error.

## Key streams must terminate on the last frame

The native sampler walks a track's key records until the first record with a
zero frame delta. All 6,044,627 animated tracks in the shipped files:

- start with a key on frame 0;
- end with exactly one zero-delta record, which is the last record;
- place that record on frame `frame_count - 1`.

**Failure mode:** the writer used to give the last key a delta of
`frame_count - last_frame` (usually 1). With no terminator, the game reads past
the end of the buffer. That was the crash on edited exports.

**Writer rule:** `prepare_track_keyframes` ends every stream with a zero delta
on `frame_count - 1`, adds a hold key there if the curve ends earlier, and
rejects keys past the last frame or duplicate frames. `frame_count` always
covers the last key. When a clip changes length, its raw-preserved animated
tracks are re-encoded so they also end on the new last frame. Static records
(buffer types 1 and 2) are still preserved as-is.

### Long holds

Some codecs store the frame delta in few bits: q14 quaternion keys (codec 6)
use 8 bits, so 255 frames at most. A longer gap is split into keys placed on
the line between its endpoints. The game interpolates linearly (quaternions:
shortest hemisphere, then normalize), so those keys play back identically.
Previously such holds made the export fail.

## Clip length

No shipped clip has `frame_count` 0. 7,230 clips hold only static values:
3,132 of them one frame long, 4,098 longer (held poses). Blender has no keys to
take such a clip's length from, so a source-backed clip without keys keeps its
source `frame_count`. Every exported clip is at least one frame long.
Previously these clips were written with `frame_count` 0.

## Reference (basis) vectors

Translation references are stored as points: `w = 1.0` on 99.6% of the ~2.4
million translation and root-translation tracks. Scale references use
`w = 0.0`. Re-encoded tracks follow this; previously every vector reference
was written with `w = 0.0`.

## Alignment

Shipped files keep action headers and TIML payloads 16-byte aligned, and every
lerp basis is 16-byte aligned too. Track buffers are only 4-byte aligned. The
writers now align lerp bases to 16 bytes.

## Untouched exports

When nothing changed, `Write Full LMT` returns the source file's bytes
unchanged, instead of rebuilding an equivalent file.

## Reproducing the evidence

- Decompile the loader from a clean, named database (for example a copy of
  the `dlssupdate` session's `mhw.i64`), at the function that compares the
  first dword with `0x544D4C`.
- `validate_lmt` over the extracted `chunk` tree reports no `lmt.loader_flags`
  errors for any shipped file.
- `tests/test_lmt_loader_layout.py` covers the flag rule, table sharing, lerp
  alignment and key termination; it fails against the earlier writer.
