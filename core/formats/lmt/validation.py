"""Validation rules for parsed LMT data."""

from __future__ import annotations

import struct

from ...diagnostics.reports import Report
from .model import LmtFile
from .pose_evaluation import _PACKED as _PACKED_KEY_LAYOUTS
from .quantized import unpack_quantized_fields

# Unpacked key records: codec -> (record size, delta format, delta offset).
_FIXED_KEY_LAYOUTS = {3: (16, "<I", 12), 4: (8, "<H", 6), 5: (4, "<B", 3)}


def _last_key_delta(track) -> int | None:
    """Frame delta of a track's final key record, or None if it has no keys."""
    raw = track.raw_buffer
    codec = int(track.header.buffer_type)
    if not raw:
        return None
    if codec in _FIXED_KEY_LAYOUTS:
        stride, fmt, offset = _FIXED_KEY_LAYOUTS[codec]
        if len(raw) % stride:
            return None
        return int(struct.unpack_from(fmt, raw, len(raw) - stride + offset)[0])
    layout = _PACKED_KEY_LAYOUTS.get(codec)
    if layout is None:
        return None
    stride, unit_bytes, fields = layout
    if len(raw) % stride:
        return None
    return int(unpack_quantized_fields(raw[-stride:], unit_bytes=unit_bytes, fields=fields)["frame"])


def validate_lmt(lmt: LmtFile) -> Report:
    report = Report()

    if lmt.header.signature != b"LMT\x00":
        report.add_error("lmt.signature", "File signature is not LMT\\x00.")

    if len(lmt.entry_offsets) != lmt.header.entry_count:
        report.add_error("lmt.entry_count", "Entry offset table does not match header entry count.")

    for index, offset in enumerate(lmt.entry_offsets):
        if offset != 0 and offset >= lmt.file_size:
            report.add_error("lmt.action_offset", f"Action offset {index} points outside the file.")

    # The game relocates offsets in place in entry order. flags2 bit 0 / bit 3
    # must be set exactly when an earlier entry already relocated the same
    # track table / TIML payload; otherwise pointers are left as raw offsets
    # (invisible or crashing monsters) or relocated twice.
    relocated_tables: set[int] = set()
    resolved_timl: set[int] = set()
    for action in lmt.actions:
        header = action.header
        if header.fcurve_count and header.fcurve_offset:
            shared = header.fcurve_offset in relocated_tables
            if bool(header.flags2 & 0x01) != shared:
                report.add_error(
                    "lmt.loader_flags",
                    f"Action {action.id} flags2 bit 0 is {'set' if header.flags2 & 0x01 else 'clear'} but its track "
                    f"table is {'shared with' if shared else 'not shared with'} an earlier entry; the game would "
                    f"{'relocate it twice' if shared else 'leave its offsets unrelocated'}.",
                )
            relocated_tables.add(header.fcurve_offset)
        if header.timl_offset:
            shared = header.timl_offset in resolved_timl
            if bool(header.flags2 & 0x08) != shared:
                report.add_error(
                    "lmt.loader_flags",
                    f"Action {action.id} flags2 bit 3 is {'set' if header.flags2 & 0x08 else 'clear'} but its TIML "
                    f"payload is {'shared with' if shared else 'not shared with'} an earlier entry.",
                )
            resolved_timl.add(header.timl_offset)

    for action in lmt.actions:
        if action.header.fcurve_count != len(action.tracks):
            report.add_error(
                "lmt.track_count",
                f"Action {action.id} expected {action.header.fcurve_count} tracks but parsed {len(action.tracks)}.",
            )
        if action.header.fcurve_offset and action.header.fcurve_offset >= lmt.file_size:
            report.add_error(
                "lmt.fcurve_offset",
                f"Action {action.id} track table offset points outside the file.",
            )
        if action.header.timl_offset and action.header.timl_offset >= lmt.file_size:
            report.add_warning(
                "lmt.timl_offset",
                f"Action {action.id} TIML offset points outside the file; TIML parsing is not implemented yet.",
            )
        for track_index, track in enumerate(action.tracks):
            header = track.header
            if header.buffer_offset and header.buffer_offset >= lmt.file_size:
                report.add_error(
                    "lmt.buffer_offset",
                    f"Action {action.id} track {track_index} buffer offset points outside the file.",
                )
            if header.buffer_size != len(track.raw_buffer):
                report.add_error(
                    "lmt.buffer_size",
                    f"Action {action.id} track {track_index} buffer size mismatch.",
                )
            if header.lerp_offset and header.lerp_offset >= lmt.file_size:
                report.add_error(
                    "lmt.lerp_offset",
                    f"Action {action.id} track {track_index} lerp offset points outside the file.",
                )
            # The game walks key records until a zero frame delta; every
            # shipped track ends with exactly one, as its final record.
            last_delta = _last_key_delta(track)
            if last_delta:
                report.add_error(
                    "lmt.key_terminator",
                    f"Action {action.id} track {track_index} has no zero-duration final key; "
                    "the game would read past its key buffer.",
                )

    return report
