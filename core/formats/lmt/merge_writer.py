"""Source-container merge writer for reconstructed LMT actions.

This writer replaces one action inside a parsed source LMT while preserving:

- source container entry count and zero-entry holes
- sibling actions
- raw TIML payload bytes, including shared TIML offsets

It deliberately stays conservative:
- only the selected action is regenerated from reconstructed samples
- sibling actions are copied from parsed source data
- TIML subtrees are preserved raw unless a validated replacement payload is supplied
"""

from __future__ import annotations

from dataclasses import dataclass, replace
from pathlib import Path
import struct

from ...animation.transforms import wxyz_to_xyzw
from ...diagnostics.errors import ValidationError
from .export_context import extract_raw_timl_payload_layouts
from .export_plan import plan_reconstructed_action_export
from .export_plan import resolve_action_frame_count
from .reader import read_lmt_bytes
from .semantics import get_usage_semantics
from .writer import ACTION_STRUCT
from .writer import DEFAULT_VERSION
from .writer import ENTRY_OFFSET_STRUCT
from .writer import EXPECTED_SIGNATURE
from .writer import HEADER_STRUCT
from .writer import LERP_BASIS_STRUCT
from .writer import TRACK_STRUCT
from .writer import _align
from .writer import _basis_xyzw
from .writer import _encode_track_buffer
from .writer import _pad_to
from .writer import _track_write_metadata


UINT64_STRUCT = struct.Struct("<Q")

# The game's LMT loader (rMotionList load, MHW 421810 sub_1422AC170) turns file
# offsets into pointers in place, walking entries in index order. flags2 bit 0
# makes it skip an action whose track table an earlier entry already relocated;
# bit 3 does the same for a TIML payload an earlier entry already resolved.
# Every shipped LMT follows this exactly, so the bits describe the written
# layout: the writer recomputes them and never copies them from the source.
FLAGS2_TRACK_TABLE_RELOCATED = 0x01
FLAGS2_TIML_RELOCATED = 0x08
FLAGS2_LAYOUT_BITS = FLAGS2_TRACK_TABLE_RELOCATED | FLAGS2_TIML_RELOCATED
LERP_BASIS_ALIGNMENT = 16


@dataclass(frozen=True)
class _SerializedTrack:
    buffer_type: int
    usage: int
    joint_type: int
    unknown_tag: int
    bone_id: int
    weight: float
    basis_xyzw: tuple[float, float, float, float]
    raw_buffer: bytes
    lerp_bytes: bytes
    source_buffer_offset: int = 0
    source_lerp_offset: int = 0


@dataclass(frozen=True)
class _SerializedAction:
    action_id: int
    frame_count: int
    loop_frame: int
    null0: tuple[int, int, int]
    translation: tuple[float, float, float, float]
    rotation_lerp: tuple[float, float, float, float]
    flags: int
    null2: bytes
    flags2: int
    null3: tuple[int, int, int, int, int]
    timl_source_offset: int
    tracks: tuple[_SerializedTrack, ...]
    source_fcurve_offset: int = 0


def _action_by_id(lmt, action_id: int):
    for action in lmt.actions:
        if int(action.id) == int(action_id):
            return action
    raise ValidationError(f"Could not find source action id {action_id} in '{lmt.source_name}'.")


def _source_track_metadata_map(action) -> dict[tuple[int, int], dict[str, object]]:
    return {
        (int(track.header.bone_id), int(track.header.usage)): {
            "buffer_type": int(track.header.buffer_type),
            "joint_type": int(track.header.joint_type),
            "unknown_tag": int(track.header.unknown_tag),
            "weight": float(track.header.weight),
            "lerp_mult": track.lerp_basis.mult if track.lerp_basis is not None else None,
            "lerp_add": track.lerp_basis.add if track.lerp_basis is not None else None,
        }
        for track in action.tracks
    }


def _source_track_metadata_map_by_index(action) -> dict[int, dict[str, object]]:
    return {
        int(track_index): {
            "buffer_type": int(track.header.buffer_type),
            "joint_type": int(track.header.joint_type),
            "unknown_tag": int(track.header.unknown_tag),
            "weight": float(track.header.weight),
            "lerp_mult": track.lerp_basis.mult if track.lerp_basis is not None else None,
            "lerp_add": track.lerp_basis.add if track.lerp_basis is not None else None,
            "bone_id": int(track.header.bone_id),
            "usage": int(track.header.usage),
        }
        for track_index, track in enumerate(action.tracks)
    }


def _serialize_source_track(track) -> _SerializedTrack:
    lerp_bytes = b""
    if track.lerp_basis is not None:
        lerp_bytes = LERP_BASIS_STRUCT.pack(
            *tuple(float(value) for value in track.lerp_basis.mult),
            *tuple(float(value) for value in track.lerp_basis.add),
        )
    return _SerializedTrack(
        buffer_type=int(track.header.buffer_type),
        usage=int(track.header.usage),
        joint_type=int(track.header.joint_type),
        unknown_tag=int(track.header.unknown_tag),
        bone_id=int(track.header.bone_id),
        weight=float(track.header.weight),
        basis_xyzw=tuple(float(value) for value in track.header.basis),
        raw_buffer=bytes(track.raw_buffer),
        lerp_bytes=lerp_bytes,
        source_buffer_offset=int(track.header.buffer_offset),
        source_lerp_offset=int(track.header.lerp_offset),
    )


def _serialize_source_action(action) -> _SerializedAction:
    return _SerializedAction(
        action_id=int(action.id),
        frame_count=int(action.header.frame_count),
        loop_frame=int(action.header.loop_frame),
        null0=tuple(int(value) for value in action.header.null0),
        translation=tuple(float(value) for value in action.header.translation),
        rotation_lerp=tuple(float(value) for value in action.header.rotation_lerp),
        flags=int(action.header.flags),
        null2=bytes(action.header.null2),
        flags2=int(action.header.flags2),
        null3=tuple(int(value) for value in action.header.null3),
        timl_source_offset=int(action.header.timl_offset),
        tracks=tuple(_serialize_source_track(track) for track in action.tracks),
        source_fcurve_offset=int(action.header.fcurve_offset),
    )


def _resolved_action_header_vectors(
    reconstructed_action,
    source_action,
    *,
    preserve_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] = frozenset(),
) -> tuple[
    tuple[float, float, float, float],
    tuple[float, float, float, float],
]:
    translation = tuple(float(value) for value in source_action.header.translation)
    rotation_lerp = tuple(float(value) for value in source_action.header.rotation_lerp)
    for track in reconstructed_action.tracks:
        if (int(track.bone_id), int(track.usage)) in preserve_source_identities:
            continue
        usage_info = get_usage_semantics(track.usage)
        if usage_info.scope != "root" or track.tail_value is None:
            continue
        if usage_info.transform == "translation":
            translation = (
                float(track.tail_value[0]),
                float(track.tail_value[1]),
                float(track.tail_value[2]),
                0.0,
            )
        elif usage_info.transform == "rotation":
            rotation_lerp = wxyz_to_xyzw(tuple(float(component) for component in track.tail_value))
    return translation, rotation_lerp


def _reconstructed_action_header_vectors(
    reconstructed_action,
) -> tuple[
    tuple[float, float, float, float],
    tuple[float, float, float, float],
]:
    translation = (0.0, 0.0, 0.0, 0.0)
    rotation_lerp = (0.0, 0.0, 0.0, 1.0)
    for track in reconstructed_action.tracks:
        usage_info = get_usage_semantics(track.usage)
        if usage_info.scope != "root" or track.tail_value is None:
            continue
        if usage_info.transform == "translation":
            translation = (
                float(track.tail_value[0]),
                float(track.tail_value[1]),
                float(track.tail_value[2]),
                0.0,
            )
        elif usage_info.transform == "rotation":
            rotation_lerp = wxyz_to_xyzw(tuple(float(component) for component in track.tail_value))
    return translation, rotation_lerp


def _serialize_reconstructed_action(
    reconstructed_action,
    source_action,
    *,
    track_metadata_by_identity: dict[tuple[int, int], dict[str, object]] | None = None,
    track_metadata_by_index: dict[int, dict[str, object]] | None = None,
    preserve_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = None,
    raw_quaternion_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = None,
) -> _SerializedAction:
    metadata_map = track_metadata_by_identity or _source_track_metadata_map(source_action)
    metadata_map_by_index = track_metadata_by_index or _source_track_metadata_map_by_index(source_action)
    preserve_source_identities = frozenset(preserve_source_identities or ())
    if preserve_source_identities and resolve_action_frame_count(reconstructed_action) != int(source_action.header.frame_count):
        # Raw source key streams terminate on the source's last frame. A clip
        # that changed length re-encodes them so each ends on its new last
        # frame, as every shipped track does; static records stay preserved.
        animated_identities = {
            (int(track.header.bone_id), int(track.header.usage))
            for track in source_action.tracks
            if int(track.header.buffer_type) not in (1, 2)
        }
        preserve_source_identities = preserve_source_identities - animated_identities
    plan = plan_reconstructed_action_export(
        reconstructed_action,
        track_metadata_by_identity=metadata_map,
        track_metadata_by_index=metadata_map_by_index,
        preserve_source_identities=preserve_source_identities,
        raw_quaternion_source_identities=raw_quaternion_source_identities,
    )
    if plan.error_count:
        messages = "; ".join(diagnostic.message for diagnostic in plan.diagnostics if diagnostic.level == "ERROR")
        raise ValidationError(f"Cannot merge-export LMT action '{reconstructed_action.action_name}': {messages}")

    action_frame_count = resolve_action_frame_count(reconstructed_action)
    if not any(track.keyframes or track.tail_frame is not None for track in reconstructed_action.tracks):
        # Static values give Blender no clip length (7,230 shipped clips are
        # all-static, many longer than one frame); keep the source length.
        action_frame_count = int(source_action.header.frame_count)
    translation, rotation_lerp = _resolved_action_header_vectors(
        reconstructed_action,
        source_action,
        preserve_source_identities=preserve_source_identities,
    )
    source_tracks_by_identity = {
        (int(track.header.bone_id), int(track.header.usage)): track
        for track in source_action.tracks
    }
    source_tracks_by_index = {
        int(track_index): track
        for track_index, track in enumerate(source_action.tracks)
    }

    serialized_tracks: list[_SerializedTrack] = []
    for reconstructed_track, planned_track in zip(reconstructed_action.tracks, plan.tracks):
        identity = (int(reconstructed_track.bone_id), int(reconstructed_track.usage))
        source_track_index = getattr(reconstructed_track, "source_track_index", None)
        if planned_track.preserve_source_raw:
            source_track = (
                source_tracks_by_index.get(int(source_track_index))
                if source_track_index is not None
                else source_tracks_by_identity.get(identity)
            )
            if source_track is None:
                raise ValidationError(
                    f"Could not preserve raw source track for bone_id={reconstructed_track.bone_id}, usage={reconstructed_track.usage} because the source track was missing."
                )
            serialized_tracks.append(_serialize_source_track(source_track))
            continue
        metadata = _track_write_metadata(reconstructed_track, metadata_map, metadata_map_by_index)
        usage_info = get_usage_semantics(reconstructed_track.usage)
        raw_buffer = _encode_track_buffer(reconstructed_track, planned_track, action_frame_count)
        lerp_bytes = b""
        if planned_track.lerp_mult is not None and planned_track.lerp_add is not None:
            lerp_bytes = LERP_BASIS_STRUCT.pack(
                *tuple(float(value) for value in planned_track.lerp_mult),
                *tuple(float(value) for value in planned_track.lerp_add),
            )
        serialized_tracks.append(
            _SerializedTrack(
                buffer_type=int(planned_track.buffer_type),
                usage=int(reconstructed_track.usage),
                joint_type=int(metadata.joint_type),
                unknown_tag=int(metadata.unknown_tag),
                bone_id=int(reconstructed_track.bone_id),
                weight=float(metadata.weight),
                basis_xyzw=_basis_xyzw(reconstructed_track, usage_info),
                raw_buffer=raw_buffer,
                lerp_bytes=lerp_bytes,
                source_buffer_offset=0,
                source_lerp_offset=0,
            )
        )

    return _SerializedAction(
        action_id=int(source_action.id),
        frame_count=int(action_frame_count),
        loop_frame=int(source_action.header.loop_frame),
        null0=tuple(int(value) for value in source_action.header.null0),
        translation=translation,
        rotation_lerp=rotation_lerp,
        flags=int(source_action.header.flags),
        null2=bytes(source_action.header.null2),
        flags2=int(source_action.header.flags2),
        null3=tuple(int(value) for value in source_action.header.null3),
        timl_source_offset=int(source_action.header.timl_offset),
        tracks=tuple(serialized_tracks),
        source_fcurve_offset=int(source_action.header.fcurve_offset),
    )


def _serialize_new_reconstructed_action(
    reconstructed_action,
    *,
    action_id: int,
    loop_frame: int = -1,
    flags: int = 0,
    flags2: int = 0,
    timl_source_offset: int = 0,
    null0: tuple[int, int, int] = (0, 0, 0),
    null2: bytes = b"\x00\x00",
    null3: tuple[int, int, int, int, int] = (0, 0, 0, 0, 0),
    track_metadata_by_identity: dict[tuple[int, int], dict[str, object]] | None = None,
    track_metadata_by_index: dict[int, dict[str, object]] | None = None,
    raw_quaternion_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = None,
) -> _SerializedAction:
    metadata_map = track_metadata_by_identity or {}
    metadata_map_by_index = track_metadata_by_index or {}
    plan = plan_reconstructed_action_export(
        reconstructed_action,
        track_metadata_by_identity=metadata_map,
        track_metadata_by_index=metadata_map_by_index,
        raw_quaternion_source_identities=raw_quaternion_source_identities,
    )
    if plan.error_count:
        messages = "; ".join(diagnostic.message for diagnostic in plan.diagnostics if diagnostic.level == "ERROR")
        raise ValidationError(f"Cannot merge-export new LMT action '{reconstructed_action.action_name}': {messages}")

    action_frame_count = resolve_action_frame_count(reconstructed_action)
    translation, rotation_lerp = _reconstructed_action_header_vectors(reconstructed_action)

    serialized_tracks: list[_SerializedTrack] = []
    for reconstructed_track, planned_track in zip(reconstructed_action.tracks, plan.tracks):
        metadata = _track_write_metadata(reconstructed_track, metadata_map, metadata_map_by_index)
        usage_info = get_usage_semantics(reconstructed_track.usage)
        raw_buffer = _encode_track_buffer(reconstructed_track, planned_track, action_frame_count)
        lerp_bytes = b""
        if planned_track.lerp_mult is not None and planned_track.lerp_add is not None:
            lerp_bytes = LERP_BASIS_STRUCT.pack(
                *tuple(float(value) for value in planned_track.lerp_mult),
                *tuple(float(value) for value in planned_track.lerp_add),
            )
        serialized_tracks.append(
            _SerializedTrack(
                buffer_type=int(planned_track.buffer_type),
                usage=int(reconstructed_track.usage),
                joint_type=int(metadata.joint_type),
                unknown_tag=int(metadata.unknown_tag),
                bone_id=int(reconstructed_track.bone_id),
                weight=float(metadata.weight),
                basis_xyzw=_basis_xyzw(reconstructed_track, usage_info),
                raw_buffer=raw_buffer,
                lerp_bytes=lerp_bytes,
                source_buffer_offset=0,
                source_lerp_offset=0,
            )
        )

    return _SerializedAction(
        action_id=int(action_id),
        frame_count=int(action_frame_count),
        loop_frame=int(loop_frame),
        null0=tuple(int(value) for value in null0),
        translation=translation,
        rotation_lerp=rotation_lerp,
        flags=int(flags),
        null2=bytes(null2),
        flags2=int(flags2),
        null3=tuple(int(value) for value in null3),
        timl_source_offset=int(timl_source_offset),
        tracks=tuple(serialized_tracks),
    )


def _coerce_header_int(value, default: int) -> int:
    try:
        return int(value)
    except (TypeError, ValueError):
        return int(default)


def _layout_track_data(action: _SerializedAction) -> tuple[list[int], list[int], list[tuple[int, bytes]], int]:
    """Place one action's track buffers and lerp bases after its track table.

    Offsets are relative to the action header, which is always 16-byte aligned.
    Buffers keep 4-byte alignment like shipped files; lerp bases are 16-byte
    aligned, as they are in every shipped LMT.
    """
    cursor = _align(ACTION_STRUCT.size + (TRACK_STRUCT.size * len(action.tracks)), 4)
    chunk_records: list[dict[str, object]] = []
    fallback_order = 0
    for track_index, track in enumerate(action.tracks):
        if track.raw_buffer:
            chunk_records.append(
                {
                    "track_index": track_index,
                    "kind": "raw",
                    "data": track.raw_buffer,
                    "source_offset": int(track.source_buffer_offset) if int(track.source_buffer_offset) > 0 else None,
                    "fallback_order": fallback_order,
                }
            )
            fallback_order += 1
        if track.lerp_bytes:
            chunk_records.append(
                {
                    "track_index": track_index,
                    "kind": "lerp",
                    "data": track.lerp_bytes,
                    "source_offset": int(track.source_lerp_offset) if int(track.source_lerp_offset) > 0 else None,
                    "fallback_order": fallback_order,
                }
            )
            fallback_order += 1

    chunk_records.sort(
        key=lambda item: (
            item["source_offset"] is None,
            int(item["source_offset"]) if item["source_offset"] is not None else 0,
            int(item["fallback_order"]),
        )
    )

    buffer_offsets = [0] * len(action.tracks)
    lerp_offsets = [0] * len(action.tracks)
    chunks: list[tuple[int, bytes]] = []
    for item in chunk_records:
        data_chunk = bytes(item["data"])
        if item["kind"] == "lerp":
            cursor = _align(cursor, LERP_BASIS_ALIGNMENT)
            lerp_offsets[int(item["track_index"])] = cursor
        else:
            buffer_offsets[int(item["track_index"])] = cursor
        chunks.append((cursor, data_chunk))
        cursor = _align(cursor + len(data_chunk), 4)
    return buffer_offsets, lerp_offsets, chunks, cursor


def _serialized_action_size(action: _SerializedAction, *, owns_track_table: bool = True) -> int:
    if not owns_track_table:
        return ACTION_STRUCT.size
    return _layout_track_data(action)[3]


def _serialize_action_bytes(
    action_offset: int,
    action: _SerializedAction,
    *,
    timl_offset: int,
    flags2: int | None = None,
    shared_track_table_offset: int = 0,
) -> bytes:
    """Serialize one action; with a shared table, only its header is written."""
    resolved_flags2 = int(action.flags2 if flags2 is None else flags2)
    data = bytearray()
    if shared_track_table_offset:
        track_table_offset = int(shared_track_table_offset)
        track_headers: list[bytes] = []
        chunks: list[tuple[int, bytes]] = []
    else:
        track_table_offset = action_offset + ACTION_STRUCT.size if action.tracks else 0
        buffer_offsets, lerp_offsets, chunks, _end = _layout_track_data(action)
        track_headers = []
        for track_index, track in enumerate(action.tracks):
            buffer_offset = action_offset + buffer_offsets[track_index] if track.raw_buffer else 0
            lerp_offset = action_offset + lerp_offsets[track_index] if track.lerp_bytes else 0
            track_headers.append(
                TRACK_STRUCT.pack(
                    int(track.buffer_type),
                    int(track.usage),
                    int(track.joint_type),
                    int(track.unknown_tag),
                    int(track.bone_id),
                    float(track.weight),
                    len(track.raw_buffer),
                    int(buffer_offset),
                    *track.basis_xyzw,
                    int(lerp_offset),
                )
            )

    data.extend(
        ACTION_STRUCT.pack(
            int(track_table_offset),
            len(action.tracks),
            int(action.frame_count),
            int(action.loop_frame),
            *tuple(int(value) for value in action.null0),
            *tuple(float(value) for value in action.translation),
            *tuple(float(value) for value in action.rotation_lerp),
            int(action.flags),
            bytes(action.null2),
            resolved_flags2,
            *tuple(int(value) for value in action.null3),
            int(timl_offset),
        )
    )
    for packed_track in track_headers:
        data.extend(packed_track)
    for relative_offset, chunk in chunks:
        if len(data) < relative_offset:
            data.extend(b"\x00" * (relative_offset - len(data)))
        data.extend(chunk)
    _pad_to(data, 4)
    return bytes(data)


_GAME_LOAD_RULE_CODES = frozenset({"lmt.header_tag", "lmt.loader_flags", "lmt.key_terminator"})


def game_load_rule_errors(lmt, data: bytes | None = None) -> list[str]:
    """Messages for errors that make the game refuse, mis-load or crash on a file."""
    from .validation import embedded_timl_type_problems, validate_lmt

    problems = [d.message for d in validate_lmt(lmt).diagnostics if d.code in _GAME_LOAD_RULE_CODES]
    if data is not None:
        problems.extend(message for _code, message in embedded_timl_type_problems(lmt, data))
    return problems


def _source_is_unchanged(source_bytes: bytes, action_records_by_id: dict[int, _SerializedAction], entry_count: int) -> bool:
    """True when every written action is exactly the action stored in source_bytes.

    A source that itself breaks the game's load rules (for example a file an
    older exporter wrote) is never handed back as-is.
    """
    try:
        parsed = read_lmt_bytes(source_bytes, source_name="unchanged-source check")
    except Exception:
        return False
    if int(parsed.header.entry_count) != int(entry_count):
        return False
    if game_load_rule_errors(parsed, source_bytes):
        return False
    parsed_by_id = {int(action.id): action for action in parsed.actions}
    if set(parsed_by_id) != set(action_records_by_id):
        return False
    return all(
        action_records_by_id[action_id] == _serialize_source_action(parsed_action)
        for action_id, parsed_action in parsed_by_id.items()
    )


def _rebase_timl_payload(payload, *, source_offset: int, target_offset: int) -> bytes:
    if int(source_offset) == int(target_offset):
        return bytes(payload.payload)
    delta = int(target_offset) - int(source_offset)
    rebased = bytearray(payload.payload)
    for relative_offset in payload.rebase_offsets:
        if relative_offset < 0 or relative_offset + UINT64_STRUCT.size > len(rebased):
            raise ValidationError(
                f"TIML rebase metadata pointed outside the raw payload slice at relative offset {relative_offset}."
            )
        (absolute_offset,) = UINT64_STRUCT.unpack_from(rebased, relative_offset)
        if absolute_offset == 0:
            continue
        UINT64_STRUCT.pack_into(rebased, relative_offset, int(absolute_offset) + delta)
    return bytes(rebased)


def write_merged_lmt_bytes(
    source_lmt,
    source_bytes: bytes,
    reconstructed_action,
    *,
    action_id: int,
    version: int | None = None,
    header_unknown: bytes | None = None,
    track_metadata_by_identity: dict[tuple[int, int], dict[str, object]] | None = None,
    track_metadata_by_index: dict[int, dict[str, object]] | None = None,
    preserve_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = None,
    raw_quaternion_source_identities: frozenset[tuple[int, int]] | set[tuple[int, int]] | None = None,
    replacement_timl_payloads: dict[int, object] | None = None,
) -> bytes:
    return write_multi_merged_lmt_bytes(
        source_lmt,
        source_bytes,
        {int(action_id): reconstructed_action},
        version=version,
        header_unknown=header_unknown,
        track_metadata_by_action_id={int(action_id): track_metadata_by_identity} if track_metadata_by_identity is not None else None,
        track_metadata_by_index_by_action_id={int(action_id): track_metadata_by_index} if track_metadata_by_index is not None else None,
        preserve_source_identities_by_action_id={int(action_id): preserve_source_identities} if preserve_source_identities is not None else None,
        raw_quaternion_source_identities_by_action_id={int(action_id): raw_quaternion_source_identities} if raw_quaternion_source_identities is not None else None,
        replacement_timl_payloads=replacement_timl_payloads,
    )


def write_multi_merged_lmt_bytes(
    source_lmt,
    source_bytes: bytes,
    reconstructed_actions_by_id: dict[int, object],
    *,
    version: int | None = None,
    header_unknown: bytes | None = None,
    track_metadata_by_action_id: dict[int, dict[tuple[int, int], dict[str, object]] | None] | None = None,
    track_metadata_by_index_by_action_id: dict[int, dict[int, dict[str, object]] | None] | None = None,
    preserve_source_identities_by_action_id: dict[int, frozenset[tuple[int, int]] | set[tuple[int, int]] | None] | None = None,
    raw_quaternion_source_identities_by_action_id: dict[int, frozenset[tuple[int, int]] | set[tuple[int, int]] | None] | None = None,
    replacement_timl_payloads: dict[int, object] | None = None,
    target_entry_count: int | None = None,
    deleted_action_ids: set[int] | frozenset[int] | tuple[int, ...] | None = None,
    added_action_headers_by_id: dict[int, dict[str, object]] | None = None,
    _first_action_offset: int = 0,
) -> bytes:
    normalized_reconstructed_actions_by_id = {
        int(action_id): reconstructed_action
        for action_id, reconstructed_action in dict(reconstructed_actions_by_id).items()
    }
    track_metadata_by_action_id = {
        int(action_id): metadata
        for action_id, metadata in dict(track_metadata_by_action_id or {}).items()
    }
    track_metadata_by_index_by_action_id = {
        int(action_id): metadata
        for action_id, metadata in dict(track_metadata_by_index_by_action_id or {}).items()
    }
    preserve_source_identities_by_action_id = {
        int(action_id): identities
        for action_id, identities in dict(preserve_source_identities_by_action_id or {}).items()
    }
    raw_quaternion_source_identities_by_action_id = {
        int(action_id): identities
        for action_id, identities in dict(raw_quaternion_source_identities_by_action_id or {}).items()
    }
    normalized_deleted_action_ids = {
        int(action_id)
        for action_id in tuple(deleted_action_ids or ())
    }
    normalized_added_action_headers_by_id = {
        int(action_id): dict(metadata or {})
        for action_id, metadata in dict(added_action_headers_by_id or {}).items()
    }

    source_actions_by_id = {int(action.id): action for action in source_lmt.actions}
    allowed_added_ids = set(normalized_added_action_headers_by_id)
    missing_action_ids = sorted(
        action_id
        for action_id in normalized_reconstructed_actions_by_id
        if action_id not in source_actions_by_id and action_id not in allowed_added_ids
    )
    if missing_action_ids:
        labels = ", ".join(f"{action_id:03d}" for action_id in missing_action_ids)
        raise ValidationError(
            f"Could not find source action id(s) {labels} in '{source_lmt.source_name}'."
        )
    invalid_deleted_action_ids = sorted(
        action_id
        for action_id in normalized_deleted_action_ids
        if action_id < 0
    )
    if invalid_deleted_action_ids:
        labels = ", ".join(str(action_id) for action_id in invalid_deleted_action_ids)
        raise ValidationError(f"Invalid deleted LMT entry id(s): {labels}.")
    invalid_added_action_ids = sorted(
        action_id
        for action_id in normalized_added_action_headers_by_id
        if action_id < 0
    )
    if invalid_added_action_ids:
        labels = ", ".join(str(action_id) for action_id in invalid_added_action_ids)
        raise ValidationError(f"Invalid added LMT entry id(s): {labels}.")

    timl_payloads = dict(extract_raw_timl_payload_layouts(source_lmt, source_bytes))
    if replacement_timl_payloads:
        timl_payloads.update({int(offset): payload for offset, payload in replacement_timl_payloads.items()})

    action_records_by_id: dict[int, _SerializedAction] = {}
    resolved_target_entry_count = int(
        max(
            int(target_entry_count or 0),
            int(getattr(source_lmt.header, "entry_count", 0) or 0),
            (max(normalized_reconstructed_actions_by_id) + 1) if normalized_reconstructed_actions_by_id else 0,
            (max(normalized_added_action_headers_by_id) + 1) if normalized_added_action_headers_by_id else 0,
            (max(normalized_deleted_action_ids) + 1) if normalized_deleted_action_ids else 0,
        )
    )
    if resolved_target_entry_count <= 0:
        raise ValidationError("Merged LMT export requires at least one target entry slot.")

    for entry_id in range(resolved_target_entry_count):
        if entry_id in normalized_deleted_action_ids:
            continue

        source_entry_offset = int(source_lmt.entry_offsets[entry_id]) if entry_id < len(source_lmt.entry_offsets) else 0
        source_entry_action = source_actions_by_id.get(entry_id)
        if source_entry_offset and source_entry_action is None:
            raise ValidationError(
                f"Source LMT entry {entry_id} points to an action offset but no parsed action was available."
            )

        reconstructed_action = normalized_reconstructed_actions_by_id.get(entry_id)
        if reconstructed_action is not None and source_entry_action is not None:
            action_records_by_id[entry_id] = _serialize_reconstructed_action(
                reconstructed_action,
                source_entry_action,
                track_metadata_by_identity=track_metadata_by_action_id.get(entry_id),
                track_metadata_by_index=track_metadata_by_index_by_action_id.get(entry_id),
                preserve_source_identities=preserve_source_identities_by_action_id.get(entry_id),
                raw_quaternion_source_identities=raw_quaternion_source_identities_by_action_id.get(entry_id),
            )
            continue
        if reconstructed_action is not None:
            header_defaults = normalized_added_action_headers_by_id.get(entry_id, {})
            action_records_by_id[entry_id] = _serialize_new_reconstructed_action(
                reconstructed_action,
                action_id=entry_id,
                loop_frame=_coerce_header_int(header_defaults.get("loop_frame", -1), -1),
                flags=_coerce_header_int(header_defaults.get("flags", 0), 0),
                flags2=_coerce_header_int(header_defaults.get("flags2", 0), 0),
                timl_source_offset=_coerce_header_int(header_defaults.get("timl_source_offset", 0), 0),
                track_metadata_by_identity=track_metadata_by_action_id.get(entry_id),
                track_metadata_by_index=track_metadata_by_index_by_action_id.get(entry_id),
                raw_quaternion_source_identities=raw_quaternion_source_identities_by_action_id.get(entry_id),
            )
            continue
        if source_entry_action is not None:
            action_records_by_id[entry_id] = _serialize_source_action(source_entry_action)

    resolved_version = int(source_lmt.header.version if version is None else version)
    resolved_header_unknown = bytes(source_lmt.header.unknown if header_unknown is None else header_unknown)
    if len(resolved_header_unknown) != 8:
        raise ValidationError("LMT header unknown bytes must be exactly 8 bytes long.")

    if (
        not normalized_deleted_action_ids
        and not normalized_added_action_headers_by_id
        and not replacement_timl_payloads
        and not int(_first_action_offset)
        and resolved_version == int(source_lmt.header.version)
        and resolved_header_unknown == bytes(source_lmt.header.unknown)
        and _source_is_unchanged(source_bytes, action_records_by_id, resolved_target_entry_count)
    ):
        # Nothing changed: hand back the shipped file instead of a relayout.
        return bytes(source_bytes)

    # Keep a track table shared where the source shared it and both entries
    # still hold identical tracks; the later entry then points at the table.
    shared_table_owner: dict[int, int] = {}
    table_owner_by_key: dict[tuple[int, tuple[_SerializedTrack, ...]], int] = {}
    for entry_id in range(resolved_target_entry_count):
        action = action_records_by_id.get(entry_id)
        if action is None or not action.tracks or not int(action.source_fcurve_offset):
            continue
        owner = table_owner_by_key.setdefault((int(action.source_fcurve_offset), action.tracks), entry_id)
        if owner != entry_id:
            shared_table_owner[entry_id] = owner

    header_size = HEADER_STRUCT.size + (ENTRY_OFFSET_STRUCT.size * resolved_target_entry_count)
    entry_offsets = [0] * resolved_target_entry_count
    cursor = max(_align(header_size, 16), int(_first_action_offset))
    for entry_id in range(resolved_target_entry_count):
        action = action_records_by_id.get(entry_id)
        if action is None:
            continue
        cursor = _align(cursor, 16)
        entry_offsets[entry_id] = cursor
        cursor += _serialized_action_size(action, owns_track_table=entry_id not in shared_table_owner)

    timl_payload_order: list[int] = []
    for entry_id in range(resolved_target_entry_count):
        action = action_records_by_id.get(entry_id)
        if action is None:
            continue
        timl_source_offset = int(action.timl_source_offset)
        if timl_source_offset and timl_source_offset not in timl_payload_order:
            timl_payload_order.append(timl_source_offset)

    timl_offsets: dict[int, int] = {}
    cursor = _align(cursor, 16)
    for payload_index, timl_source_offset in enumerate(timl_payload_order):
        payload = timl_payloads.get(timl_source_offset)
        if payload is None:
            raise ValidationError(
                f"Could not preserve TIML payload at source offset {timl_source_offset} from '{source_lmt.source_name}'."
            )
        cursor = _align(cursor, 16)
        timl_offsets[timl_source_offset] = cursor
        cursor += len(payload.payload)
        if payload_index + 1 < len(timl_payload_order):
            cursor = _align(cursor, 16)

    data = bytearray()
    data.extend(
        HEADER_STRUCT.pack(
            EXPECTED_SIGNATURE,
            int(resolved_version),
            resolved_target_entry_count,
            resolved_header_unknown,
        )
    )
    for entry_offset in entry_offsets:
        data.extend(ENTRY_OFFSET_STRUCT.pack(int(entry_offset)))
    _pad_to(data, 16)

    resolved_timl_offsets: set[int] = set()
    for entry_id in range(resolved_target_entry_count):
        if entry_offsets[entry_id] == 0:
            continue
        action_offset = entry_offsets[entry_id]
        if len(data) < action_offset:
            data.extend(b"\x00" * (action_offset - len(data)))
        action = action_records_by_id[entry_id]
        timl_offset = timl_offsets.get(int(action.timl_source_offset), 0)
        owner_id = shared_table_owner.get(entry_id)
        flags2 = int(action.flags2) & ~FLAGS2_LAYOUT_BITS & 0xFF
        if owner_id is not None:
            flags2 |= FLAGS2_TRACK_TABLE_RELOCATED
        elif not action.tracks:
            # The loader relocates nothing for an empty table; keep the source bit.
            flags2 |= int(action.flags2) & FLAGS2_TRACK_TABLE_RELOCATED
        if timl_offset:
            if timl_offset in resolved_timl_offsets:
                flags2 |= FLAGS2_TIML_RELOCATED
            resolved_timl_offsets.add(timl_offset)
        data.extend(
            _serialize_action_bytes(
                action_offset,
                action,
                timl_offset=timl_offset,
                flags2=flags2,
                shared_track_table_offset=(
                    entry_offsets[owner_id] + ACTION_STRUCT.size if owner_id is not None else 0
                ),
            )
        )

    for payload_index, timl_source_offset in enumerate(timl_payload_order):
        payload = timl_payloads[timl_source_offset]
        payload_offset = timl_offsets[timl_source_offset]
        if len(data) < payload_offset:
            data.extend(b"\x00" * (payload_offset - len(data)))
        data.extend(
            _rebase_timl_payload(
                payload,
                source_offset=int(timl_source_offset),
                target_offset=int(payload_offset),
            )
        )
        if payload_index + 1 < len(timl_payload_order):
            _pad_to(data, 16)

    written = bytes(data)
    problems = game_load_rule_errors(read_lmt_bytes(written, source_name="merged export readback"), written)
    if problems:
        raise ValidationError(
            f"Refusing to write an LMT the game cannot load ({len(problems)} problem(s)). {problems[0]} "
            "If this session was inspected from a file written by an older exporter, "
            "re-import from the original game .lmt instead."
        )
    return bytes(data)


def write_merged_lmt_file(
    path: str | Path,
    source_lmt,
    source_bytes: bytes,
    reconstructed_action,
    **kwargs,
) -> Path:
    output_path = Path(path)
    output_path.write_bytes(
        write_merged_lmt_bytes(
            source_lmt,
            source_bytes,
            reconstructed_action,
            **kwargs,
        )
    )
    return output_path


def write_source_action_lmt_bytes(
    source_lmt,
    source_bytes: bytes,
    reconstructed_action,
    *,
    action_id: int,
    version: int | None = None,
    header_unknown: bytes | None = None,
    track_metadata_by_identity=None,
    track_metadata_by_index=None,
    preserve_source_identities=None,
    raw_quaternion_source_identities=None,
    replacement_timl_payloads=None,
) -> bytes:
    """Encode one source-backed action as an intermediate LMT artifact.

    Retains its original slot id, container header and attached TIML, rebasing
    every payload address through the normal merge writer. Other slots are
    holes. This is for callers that subsequently assemble their own full bank;
    it must not be used as a replacement for Write Full LMT.

    The selected action keeps the address it would have in a full merge. Zero
    padding replaces preceding actions so downstream assemblers that order raw
    chunks by their source addresses retain deterministic reference layout.
    Planning, encoding and validation are identical to a full merge. No encoded
    bytes, sampled animation or mutable export metadata are cached.
    """
    action_id = int(action_id)
    source_action = _action_by_id(source_lmt, action_id)
    cursor = _align(HEADER_STRUCT.size + ENTRY_OFFSET_STRUCT.size * source_lmt.header.entry_count, 16)
    for action in sorted(source_lmt.actions, key=lambda item: item.id):
        if action.id >= action_id:
            break
        # Sizes need only lengths, not serialized copies of every sibling track.
        size = _align(ACTION_STRUCT.size + TRACK_STRUCT.size * len(action.tracks), 4)
        for track in action.tracks:
            if track.raw_buffer:
                size = _align(size + len(track.raw_buffer), 4)
            if track.lerp_basis is not None:
                size = _align(size + LERP_BASIS_STRUCT.size, 4)
        cursor = _align(cursor, 16) + size
    isolated = replace(
        source_lmt,
        actions=(source_action,),
        entry_offsets=tuple(offset if index == action_id else 0
                            for index, offset in enumerate(source_lmt.entry_offsets)),
    )
    return write_multi_merged_lmt_bytes(
        isolated, source_bytes, {action_id: reconstructed_action},
        version=version, header_unknown=header_unknown,
        track_metadata_by_action_id={action_id: track_metadata_by_identity},
        track_metadata_by_index_by_action_id={action_id: track_metadata_by_index},
        preserve_source_identities_by_action_id={action_id: preserve_source_identities},
        raw_quaternion_source_identities_by_action_id={action_id: raw_quaternion_source_identities},
        replacement_timl_payloads=replacement_timl_payloads,
        _first_action_offset=_align(cursor, 16),
    )


def write_multi_merged_lmt_file(
    path: str | Path,
    source_lmt,
    source_bytes: bytes,
    reconstructed_actions_by_id: dict[int, object],
    **kwargs,
) -> Path:
    output_path = Path(path)
    output_path.write_bytes(
        write_multi_merged_lmt_bytes(
            source_lmt,
            source_bytes,
            reconstructed_actions_by_id,
            **kwargs,
        )
    )
    return output_path
