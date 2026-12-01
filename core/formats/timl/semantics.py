"""Semantic helpers for parsed TIML data."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
import json
import zlib

from .model import timl_data_type_name

INTERPOLATION_LABELS = {
    0: "CONSTANT",
    1: "LINEAR",
    2: "QUAD",
    3: "CUBIC",
    4: "QUART",
    5: "EXPO",
    6: "SINE",
}


TIMELINE_PARAMETER_LABELS = {}
DATATYPE_HASH_LABELS = {}

# rTimeline::Track::verifyMetadata (MHW 421810, 0x14231F730) refuses a whole file
# unless each TIML type is a registered nTimeline parameter class and the type
# record's field at +20 equals that class's check value (vtable slot 7, stored
# by rTimeline::populateTimlParamTypes). Every catalog class was resolved from
# the game code: these two return nonzero and all others return 0, which
# matches all 123 types used in shipped LMT and TIML files.
_NONZERO_TYPE_CHECK_VALUES = {
    "nTimelineParam::PlMotionInput": 9,
    "nTimelineParam::PlMotionCommon": 11,
}
TIML_TYPE_CHECK_VALUES: dict[int, int] = {}


def timl_type_check_value(type_hash: int) -> int | None:
    """The +20 value the game requires for a TIML type, or None if unregistered."""
    return TIML_TYPE_CHECK_VALUES.get(int(type_hash))


def hash_type(type: str) -> int:
    return ~zlib.crc32(type.encode("utf-8")) & 0x7FFFFFFF


def hash_prop(prop: str) -> int:
    return ~zlib.crc32(prop.encode("utf-8")) & 0xFFFFFFFF


def _load_labels():
    _DATA_DIR = Path(__file__).resolve().parent / "data"

    with open(_DATA_DIR / "timl_labels.json", "r", encoding="utf-8") as f:
        data = json.load(f)
        for type in data["types"]:
            TIML_TYPE_CHECK_VALUES[hash_type(type)] = _NONZERO_TYPE_CHECK_VALUES.get(type, 0)
            TIMELINE_PARAMETER_LABELS[hash_type(type)] = type \
                .replace("nTimelineParam::", "") \
                .replace("MaterialAnimation::", "")

        for prop in data["props"]:
            DATATYPE_HASH_LABELS[hash_prop(prop)] = prop


_load_labels()


@dataclass(frozen=True)
class TimlDataTypeSemantics:
    code: int
    name: str
    value_kind: str
    value_dimension: int
    control_kind: str


DATA_TYPE_SEMANTICS = {
    0: TimlDataTypeSemantics(0, "sint32", "integer", 1, "integer"),
    1: TimlDataTypeSemantics(1, "uint32", "integer", 1, "integer"),
    2: TimlDataTypeSemantics(2, "float", "float", 1, "float"),
    3: TimlDataTypeSemantics(3, "color_rgba8", "color", 4, "float"),
    4: TimlDataTypeSemantics(4, "bool_uint32", "boolean", 1, "integer"),
}


def get_data_type_semantics(data_type: int) -> TimlDataTypeSemantics:
    code = int(data_type)
    if code in DATA_TYPE_SEMANTICS:
        return DATA_TYPE_SEMANTICS[code]
    return TimlDataTypeSemantics(code, timl_data_type_name(code), "unknown", 0, "unknown")


def get_interpolation_label(code: int) -> str:
    value = int(code)
    return INTERPOLATION_LABELS.get(value, f"INTERP_{value}")


def format_hash_label(hash_value: int, mapping: dict[int, str] | None = None) -> str:
    value = int(hash_value) & 0xFFFFFFFF
    if mapping and value in mapping:
        return mapping[value]
    return f"0x{value:08X}"


def format_timeline_parameter_label(hash_value: int, mapping: dict[int, str] | None = None) -> str:
    value = int(hash_value) & 0xFFFFFFFF
    if mapping and value in mapping:
        return mapping[value]
    if value in TIMELINE_PARAMETER_LABELS:
        return TIMELINE_PARAMETER_LABELS[value]
    return format_hash_label(value)


def format_datatype_hash_label(hash_value: int, mapping: dict[int, str] | None = None) -> str:
    value = int(hash_value) & 0xFFFFFFFF
    if mapping and value in mapping:
        return mapping[value]
    if value in DATATYPE_HASH_LABELS:
        return DATATYPE_HASH_LABELS[value]
    return format_hash_label(value)
