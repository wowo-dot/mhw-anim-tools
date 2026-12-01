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

## Lerp quantization band

The quantized codecs (vectors 4 and 5; quaternions 7 and 11–15) store each
component as an unsigned field that the game decodes as
`(raw - 8) / (2**bits - 16)`, scaled by the track's lerp basis. The
subtraction is unsigned, so a field below 8 wraps to a huge value. A rotation
then normalizes to identity, and a translation is thrown far away. All ~1.29
billion quantized fields in shipped files lie in `8 .. 2**bits - 8`.

**Failure mode:** the encoder and the import decoder used
`raw / (2**bits - 1)`. A value at the bottom of a track's range encoded to
raw 0–7, so re-encoded bones snapped or flew off in game. Imports were also
slightly off from what the game plays, by up to ~3% of the range for 8-bit
vector fields and more for the 7-bit quaternion codec. Both now use the game's
formula, and encoding clamps to the band. The game's own sampler confirmed
the bad values and the fix (see "Checking exports with the game's own code").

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

## Root motion

All three skeletal binding routines (`0x14224C200`, `0x14237C980`,
`0x142642A30`) read the action header the same way:

- end time = `frame_count - 1`;
- loop time = the loop frame, or 0.0 with a "non-looping" flag when the loop
  frame is negative;
- the flags dword at `+0x40`: flags bits 0 and 1, and `flags2 & 0x10`, which
  marks a mirrored entry.

The per-loop root delta is the root translation track at the end time minus
its value at the loop time. The rotation delta is `R(end) · R(loop)⁻¹`. The
header vectors at `+0x20` (translation) and `+0x30` (rotation) are only a
fallback for a negative loop time, which none of the routines produces, so
skeletal playback never uses them. In shipped files they usually hold the
root at the end or that same delta, and something else in about 3% of clips.

So root motion in game depends on the root tracks (checked by the native
sampler run), on `frame_count`, and on the loop frame. Unedited headers are
preserved byte for byte. Edited clips write the importer's tail value there,
which the game ignores.

**Failure mode:** the importer used to give every root track a "tail" key at
frame N holding the header vector, even a static one. On a static root (for
example cutscene clips in `event/evc0034/pl000_00`), Blender interpolated that
key across the whole clip. The root slid in Blender, and an untouched export
re-encoded the slide as real motion, which the game would play. Only root
tracks that have keys now get a tail; static roots stay static, and the header
value is preserved.

## Playback clock and looping

The layer update (`sub_14224D530`) keeps each clip's time as a float and
advances it by `dt × speed` every frame. The binding sets end = `frame_count −
1` and loop = the loop frame.

- **Non-looping** (loop frame −1): time clamps at the end frame, and the
  clip's end callback fires. Playing backwards, it clamps at 0.
- **Looping**: when time passes the end frame, the end callback and a
  "looped" event fire, and **`time −= (end − loop)`**. The root position gains
  the per-loop root delta on every wrap (see [Root motion](#root-motion)).
  Playing backwards, it wraps the other way. If `end − loop` is 0 (17 shipped
  clips loop on their last frame), no distance is wrapped or accumulated.

So the last frame and the loop frame are the same instant in a loop. 8,876
shipped looping clips have bone tracks to compare: 56% end exactly on their
loop-frame pose, and another 23% match on at least 90% of their bone tracks.
For a seamless loop, make the last frame's pose equal the loop frame's pose.
Most looping clips loop to frame 0 (8,805; 696 loop mid-clip).

## Action flag bits 0 and 1

The byte at action `+0x40` is 0 on 40,119 actions, 1 on 63,680 (61%, every
family), and 2 on 1,241 (705 weapons, 259 cutscenes). No action has both
bits. The binding routines copy them into the layer state as `0x4000` and
`0x100000`, but no code in the animation system reads those state bits (a
whole-binary scan for loads of the state flags followed by those tests found
none). They are probably engine options MHW does not use. The writer keeps
them byte for byte, and new entries take the source's or 0.

The three null fields in the action header are zero in every shipped action.

## Mirrored entries

`flags2 & 0x10` marks a mirrored entry. Binding turns it into a state flag
(`|= 0x100`). The data is bound exactly as for any other entry; mirroring
happens when the pose is evaluated:

- **Bones** (layer evaluator `sub_142249050`, with matching routines for the
  other binding paths): for each joint whose mirror partner (joint byte
  `+165`) is not 255, the game samples the **partner's** bound tracks. If the
  partner has no translation track, it uses the partner's rest position. The
  pose goes through `sub_14257DAC0`, which uses the rest matrices of the
  joint, its parent, the partner and the partner's parent to reflect it
  across the model's YZ plane. The result is written to this joint. Joints
  without a partner keep their own tracks.
- **Root** (`sub_14224B2C0` and the binding routines): `sub_14257E6B0`
  reflects root translation `(x, y, z) → (−x, y, z)` and root rotation
  `(x, y, z, w) → (x, −y, −z, w)`, every frame and for the per-loop delta.

The partner index comes from the MOD3 skeleton: each bone's `boneSymmetry`
byte (255 means none). MHW Model Editor imports it onto every Blender bone as
`Mod3_Bone_Symmetry` (the partner's name), so a Model Editor armature already
carries everything the game uses.

Mirroring is almost entirely a monster feature: 11,867 mirrored actions in
monster files, and fewer than 140 elsewhere. 11,149 of them (94%) share their
track table with an earlier non-mirrored entry. They are another clip's data
played as its left/right twin. Only 711 have their own data.

**Current add-on behaviour:** the flag is preserved, so the game mirrors
whatever we write. Import does not apply the mirror yet, so Blender shows a
mirrored entry's data unmirrored (the "other side"). Editing such an entry
edits the data the game will mirror. A mirrored preview and mirrored
authoring are possible features: the mirror math is a self-contained
function that could be reimplemented or emulated, and the partner names are
already on the armature.

## Alignment

Shipped files keep action headers and TIML payloads 16-byte aligned, and every
lerp basis is 16-byte aligned too. Track buffers are only 4-byte aligned. The
writers now align lerp bases to 16 bytes.

## Untouched exports

When nothing changed, `Write Full LMT` returns the source file's bytes
unchanged, instead of rebuilding an equivalent file.

## Checking exports with the game's own code

`tools/verify_export_native.py EXPORTED.lmt [--source SOURCE.lmt]` runs
saved, unmodified MHW 421810 code on a file in the Unicorn emulator. It is a
local research tool: it needs the analysis image and vendored Unicorn from the
native-binding evidence folder, and neither is distributed.

- **Loader:** the real `sub_1422AC170` reads the file (stream and allocator
  stubbed), checks the header, relocates pointers and verifies TIML types. The
  tool then walks the result like game code and reports every pointer left as
  a raw offset or relocated twice.
- **Sampler:** the real sampler at `0x142234010` plays every animated track
  (with `--source`, only changed tracks) at whole and half frames, including
  the last half frame. A guard page after each key buffer catches over-reads.
  Results are compared with `pose_evaluation`.

It caught every bug on this page that it covers. Lyra's broken export has
2,163 key buffer pointers left unrelocated. The missing terminator shows up
as a read past the buffer, and quantized values below 8 decode to identity.
Shipped files, and exports from the fixed writer, pass. A file takes a few
seconds. Run one file per process: reusing one emulator across many files
has crashed Unicorn itself.

## Reproducing the evidence

- Decompile the loader from a clean, named database (for example a copy of
  the `dlssupdate` session's `mhw.i64`), at the function that compares the
  first dword with `0x544D4C`.
- `validate_lmt` over the extracted `chunk` tree reports no `lmt.loader_flags`
  errors for any shipped file.
- `tests/test_lmt_loader_layout.py` covers the flag rule, table sharing, lerp
  alignment and key termination; it fails against the earlier writer.
