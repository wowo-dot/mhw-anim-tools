"""Layout rules the game's LMT loader and sampler depend on.

The loader (MHW 421810 sub_1422AC170) relocates offsets in place in entry
order. flags2 bit 0 skips a track table an earlier entry already relocated and
bit 3 skips an already resolved TIML payload. The sampler walks key records
until the first zero delta, and every shipped track ends with exactly one such
record on frame ``frame_count - 1``.
"""

from __future__ import annotations

import struct
import unittest

from core.diagnostics.errors import ValidationError
from core.formats.lmt.content_signature import track_content_signature
from core.formats.lmt.decoder import decode_action_tracks
from core.formats.lmt.encoding import prepare_track_keyframes
from core.formats.lmt.export_plan import resolve_action_frame_count
from core.formats.lmt.merge_writer import write_multi_merged_lmt_bytes
from core.formats.lmt.reader import read_lmt_bytes
from core.formats.lmt.reconstructed import LmtReconstructedAction
from core.formats.lmt.reconstructed import LmtReconstructedKeyframe
from core.formats.lmt.reconstructed import LmtReconstructedTrack
from core.formats.lmt.validation import validate_lmt
from core.formats.lmt.writer import write_lmt_bytes
from tests.test_lmt_merge_writer import _build_source_container_with_shared_timl


HEADER_STRUCT = struct.Struct("<4shh8s")
ENTRY_OFFSET_STRUCT = struct.Struct("<Q")
ACTION_STRUCT = struct.Struct("<QIIi3i4f4fB2sB5iQ")
TRACK_STRUCT = struct.Struct("<BBBBif iq4fq")
FLOAT_KEY = struct.Struct("<3fI")
U16_KEY = struct.Struct("<4H")
LERP = struct.Struct("<4f4f")


def _action(fcurve_offset: int, flags2: int) -> bytes:
    return ACTION_STRUCT.pack(
        fcurve_offset, 1, 5, 0, 0, 0, 0,
        0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 1.0,
        0, b"\x00\x00", flags2, 0, 0, 0, 0, 0, 0,
    )


def _build_shared_table_container(*, flags2=(0x00, 0x11, 0x00)) -> bytes:
    """Entries 0 and 1 share one track table, as Capcom pairs actions."""
    actions_at = (48, 144, 240)
    table0, table2 = 336, 384
    buffer0, buffer2, lerp2 = 432, 464, 496
    data = bytearray(528)
    HEADER_STRUCT.pack_into(data, 0, b"LMT\x00", 95, 3, b"\x00\x08\x02\x18\x00\x00\x00\x00")
    for index, offset in enumerate(actions_at):
        ENTRY_OFFSET_STRUCT.pack_into(data, 16 + 8 * index, offset)
    data[48:144] = _action(table0, flags2[0])
    data[144:240] = _action(table0, flags2[1])
    data[240:336] = _action(table2, flags2[2])
    data[table0:table0 + 48] = TRACK_STRUCT.pack(3, 1, 0, 205, 1, 1.0, 32, buffer0, 0.0, 0.0, 0.0, 0.0, 0)
    data[table2:table2 + 48] = TRACK_STRUCT.pack(4, 1, 0, 205, 2, 1.0, 24, buffer2, 0.0, 0.0, 0.0, 0.0, lerp2)
    data[buffer0:buffer0 + 32] = FLOAT_KEY.pack(1.0, 2.0, 3.0, 4) + FLOAT_KEY.pack(4.0, 5.0, 6.0, 0)
    # Three 8-byte keys: a 4-byte-aligned lerp after them would not be 16-aligned.
    data[buffer2:buffer2 + 24] = U16_KEY.pack(0, 0, 0, 2) + U16_KEY.pack(9, 9, 9, 2) + U16_KEY.pack(65535, 65535, 65535, 0)
    data[lerp2:lerp2 + 32] = LERP.pack(1.0, 1.0, 1.0, 0.0, 0.0, 0.0, 0.0, 0.0)
    return bytes(data)


def _loader_flag_errors(lmt) -> list[str]:
    return [d.message for d in validate_lmt(lmt).diagnostics if d.code == "lmt.loader_flags"]


def _vector_action(name: str, frame_end: int, keys) -> LmtReconstructedAction:
    return LmtReconstructedAction(
        action_name=name,
        frame_start=0,
        frame_end=frame_end,
        tracks=(
            LmtReconstructedTrack(
                bone_id=1,
                usage=1,
                basis_value=(0.0, 0.0, 0.0),
                keyframes=tuple(LmtReconstructedKeyframe(frame=f, value=v) for f, v in keys),
            ),
        ),
    )


class LoaderFlagValidationTests(unittest.TestCase):
    def test_shared_table_with_bit0_on_the_later_entry_is_valid(self):
        lmt = read_lmt_bytes(_build_shared_table_container())
        self.assertEqual(_loader_flag_errors(lmt), [])

    def test_shared_table_without_bit0_would_be_relocated_twice(self):
        lmt = read_lmt_bytes(_build_shared_table_container(flags2=(0x00, 0x10, 0x00)))
        errors = _loader_flag_errors(lmt)
        self.assertEqual(len(errors), 1)
        self.assertIn("relocate it twice", errors[0])

    def test_unshared_table_with_bit0_is_left_unrelocated(self):
        lmt = read_lmt_bytes(_build_shared_table_container(flags2=(0x00, 0x11, 0x01)))
        errors = _loader_flag_errors(lmt)
        self.assertEqual(len(errors), 1)
        self.assertIn("unrelocated", errors[0])


class MergeWriterLayoutTests(unittest.TestCase):
    def test_unchanged_export_returns_the_source_bytes(self):
        source = _build_shared_table_container()
        lmt = read_lmt_bytes(source)
        self.assertEqual(write_multi_merged_lmt_bytes(lmt, source, {}), source)

    def test_relayout_keeps_an_unchanged_shared_table_shared(self):
        source = _build_shared_table_container()
        lmt = read_lmt_bytes(source)
        written = write_multi_merged_lmt_bytes(lmt, source, {}, deleted_action_ids={2})
        out = read_lmt_bytes(written)
        a0, a1 = out.actions
        self.assertEqual(a0.header.fcurve_offset, a1.header.fcurve_offset)
        self.assertEqual(a0.header.flags2 & 0x01, 0)
        self.assertEqual(a1.header.flags2, 0x11)
        self.assertEqual(_loader_flag_errors(out), [])

    def test_editing_the_table_owner_hands_the_old_table_to_its_partner(self):
        source = _build_shared_table_container()
        lmt = read_lmt_bytes(source)
        edited = _vector_action("Edited0", 5, ((0, (9.0, 9.0, 9.0)), (4, (8.0, 8.0, 8.0))))
        out = read_lmt_bytes(write_multi_merged_lmt_bytes(lmt, source, {0: edited}))
        a0, a1, a2 = out.actions
        self.assertNotEqual(a0.header.fcurve_offset, a1.header.fcurve_offset)
        self.assertEqual(a0.header.flags2 & 0x01, 0)
        # Entry 1 now owns the table nobody else relocates; bit 0 must clear.
        self.assertEqual(a1.header.flags2, 0x10)
        self.assertEqual(
            track_content_signature(a1.tracks[0]),
            track_content_signature(lmt.actions[1].tracks[0]),
        )
        self.assertEqual(_loader_flag_errors(out), [])

    def test_lerp_bases_stay_16_byte_aligned(self):
        source = _build_shared_table_container()
        lmt = read_lmt_bytes(source)
        edited = _vector_action("Edited0", 5, ((0, (9.0, 9.0, 9.0)), (1, (1.0, 1.0, 1.0)), (4, (8.0, 8.0, 8.0))))
        out = read_lmt_bytes(write_multi_merged_lmt_bytes(lmt, source, {0: edited}))
        lerps = [t.header.lerp_offset for a in out.actions for t in a.tracks if t.header.lerp_offset]
        self.assertTrue(lerps)
        self.assertTrue(all(offset % 16 == 0 for offset in lerps), lerps)

    def test_later_entries_sharing_timl_get_bit3(self):
        source, _payload = _build_source_container_with_shared_timl()
        lmt = read_lmt_bytes(source)
        edited = _vector_action("Edited0", 6, ((0, (1.0, 2.0, 3.0)), (5, (4.0, 5.0, 6.0))))
        out = read_lmt_bytes(write_multi_merged_lmt_bytes(lmt, source, {0: edited}))
        a0, a1 = out.actions
        self.assertEqual(a0.header.timl_offset, a1.header.timl_offset)
        self.assertEqual(a0.header.flags2 & 0x08, 0)
        self.assertEqual(a1.header.flags2 & 0x08, 0x08)
        self.assertEqual(_loader_flag_errors(out), [])

    def test_standalone_writer_clears_relocation_bits(self):
        action = _vector_action("Solo", 5, ((0, (1.0, 2.0, 3.0)), (4, (4.0, 5.0, 6.0))))
        out = read_lmt_bytes(write_lmt_bytes(action, flags2=0x19))
        self.assertEqual(out.actions[0].header.flags2, 0x10)


class KeyTerminatorTests(unittest.TestCase):
    def _track(self, frames):
        return LmtReconstructedTrack(
            bone_id=1,
            usage=1,
            basis_value=(0.0, 0.0, 0.0),
            keyframes=tuple(LmtReconstructedKeyframe(frame=f, value=(float(f), 0.0, 0.0)) for f in frames),
        )

    def test_last_record_is_a_zero_delta_on_the_last_frame(self):
        prepared = prepare_track_keyframes(self._track((0, 3, 9)), 10)
        self.assertEqual([(frame, delta) for frame, _value, delta in prepared], [(0, 3), (3, 6), (9, 0)])

    def test_early_end_gets_a_hold_key_on_the_last_frame(self):
        prepared = prepare_track_keyframes(self._track((0, 3)), 10)
        self.assertEqual([(frame, delta) for frame, _value, delta in prepared], [(0, 3), (3, 6), (9, 0)])
        self.assertEqual(prepared[-1][1], prepared[-2][1])

    def test_key_past_the_last_frame_is_rejected(self):
        with self.assertRaises(ValidationError):
            prepare_track_keyframes(self._track((0, 10)), 10)

    def test_duplicate_frames_are_rejected(self):
        with self.assertRaises(ValidationError):
            prepare_track_keyframes(self._track((0, 4, 4, 9)), 10)

    def test_frame_count_covers_the_last_key(self):
        action = _vector_action("Keyed", 60, ((0, (0.0, 0.0, 0.0)), (60, (1.0, 1.0, 1.0))))
        self.assertEqual(resolve_action_frame_count(action), 61)

    def test_written_float_track_terminates_on_its_last_frame(self):
        source = _build_shared_table_container()
        lmt = read_lmt_bytes(source)
        edited = _vector_action("Edited0", 5, ((0, (9.0, 9.0, 9.0)), (2, (8.0, 8.0, 8.0))))
        out = read_lmt_bytes(write_multi_merged_lmt_bytes(lmt, source, {0: edited}))
        keys = decode_action_tracks(out.actions[0], strict=True).tracks[0].keyframes
        self.assertEqual([(k.frame, k.delta_to_next) for k in keys], [(0, 2), (2, 2), (4, 0)])
        self.assertEqual(out.actions[0].header.frame_count, 5)


if __name__ == "__main__":
    unittest.main()


class StaticClipLengthTests(unittest.TestCase):
    def test_all_static_source_clip_keeps_its_length(self):
        source = bytearray(_build_shared_table_container())
        # Make entry 2 an all-static, 7-frame held pose.
        struct.pack_into("<I", source, 240 + 12, 7)
        struct.pack_into("<B", source, 384, 1)  # buffer_type 1: static vector
        struct.pack_into("<i", source, 384 + 12, 0)
        struct.pack_into("<q", source, 384 + 16, 0)
        struct.pack_into("<q", source, 384 + 40, 0)
        source = bytes(source)
        lmt = read_lmt_bytes(source)
        held = LmtReconstructedAction(
            action_name="Held", frame_start=0, frame_end=0,
            tracks=(LmtReconstructedTrack(bone_id=2, usage=1, basis_value=(3.0, 3.0, 3.0)),),
        )
        out = read_lmt_bytes(write_multi_merged_lmt_bytes(lmt, source, {2: held}))
        self.assertEqual(out.actions[2].header.frame_count, 7)

    def test_a_clip_is_never_shorter_than_one_frame(self):
        empty = LmtReconstructedAction(
            action_name="Pose", frame_start=0, frame_end=0,
            tracks=(LmtReconstructedTrack(bone_id=2, usage=1, basis_value=(3.0, 3.0, 3.0)),),
        )
        self.assertEqual(resolve_action_frame_count(empty), 1)


class BasisConventionTests(unittest.TestCase):
    def test_translation_reference_is_a_point_and_scale_is_not(self):
        action = LmtReconstructedAction(
            action_name="Basis", frame_start=0, frame_end=0,
            tracks=(
                LmtReconstructedTrack(bone_id=1, usage=1, basis_value=(1.0, 2.0, 3.0)),
                LmtReconstructedTrack(bone_id=1, usage=2, basis_value=(1.0, 1.0, 1.0)),
            ),
        )
        tracks = read_lmt_bytes(write_lmt_bytes(action)).actions[0].tracks
        self.assertEqual(tracks[0].header.basis, (1.0, 2.0, 3.0, 1.0))
        self.assertEqual(tracks[1].header.basis, (1.0, 1.0, 1.0, 0.0))


class HeaderTagTests(unittest.TestCase):
    def test_standalone_writer_uses_the_game_header_tag(self):
        action = _vector_action("Solo", 5, ((0, (1.0, 2.0, 3.0)), (4, (4.0, 5.0, 6.0))))
        out = read_lmt_bytes(write_lmt_bytes(action))
        self.assertEqual(out.header.version, 95)
        self.assertEqual(out.header.unknown[:4], bytes.fromhex("00080218"))
        self.assertEqual([d.code for d in validate_lmt(out).diagnostics if d.level == "error"], [])

    def test_a_wrong_header_tag_is_a_load_error(self):
        source = bytearray(_build_shared_table_container())
        source[8:12] = b"\x00\x00\x00\x00"
        codes = [d.code for d in validate_lmt(read_lmt_bytes(bytes(source))).diagnostics]
        self.assertIn("lmt.header_tag", codes)


class LerpQuantizationBandTests(unittest.TestCase):
    """The game decodes lerp fields as (raw - 8) / (2**bits - 16); below 8 it wraps."""

    def test_encoder_stays_in_the_games_band(self):
        from core.formats.lmt.encoding import encode_normalized_unsigned, normalized_unsigned

        for bits in (7, 8, 9, 11, 14, 16):
            top = (1 << bits) - 8
            self.assertEqual(encode_normalized_unsigned(-1e-6, bits), 8)
            self.assertEqual(encode_normalized_unsigned(0.0, bits), 8)
            self.assertEqual(encode_normalized_unsigned(1.0, bits), top)
            self.assertEqual(encode_normalized_unsigned(1.0 + 1e-6, bits), top)
            self.assertAlmostEqual(normalized_unsigned(8, bits), 0.0)
            self.assertAlmostEqual(normalized_unsigned(top, bits), 1.0)

    def test_import_decoder_agrees_with_the_native_rule(self):
        import math
        from dataclasses import replace

        from core.formats.lmt.model import LmtAction
        from core.formats.lmt.pose_evaluation import compile_pose_curve
        from tests.pose_test_support import action, animated

        for codec in (4, 5, 7, 11, 12, 13, 14, 15):
            track = animated(codec)
            decoded = decode_action_tracks(action((track,)), strict=True).tracks[0]
            curve = compile_pose_curve(track)
            for key, (frame, native) in zip(decoded.keyframes, zip(curve.frames, curve.values)):
                self.assertEqual(key.frame, frame)
                legacy = tuple(key.value)
                if curve.quaternion:
                    norm = lambda q: tuple(x / math.sqrt(sum(y * y for y in q)) for x in q)
                    legacy, native = norm(legacy), norm(native)
                    if sum(a * b for a, b in zip(legacy, native)) < 0:
                        native = tuple(-x for x in native)
                for a, b in zip(legacy, native):
                    self.assertAlmostEqual(a, b, delta=1e-5, msg=f"codec {codec} frame {frame}")
