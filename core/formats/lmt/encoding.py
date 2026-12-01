"""Shared export encoding helpers for the LMT writer."""

from __future__ import annotations

import struct
from dataclasses import dataclass

from ...animation.transforms import wxyz_to_xyzw
from ...diagnostics.errors import ValidationError
from .quantized import pack_quantized_fields


U16_VECTOR_KEY_STRUCT = struct.Struct("<4H")
U8_VECTOR_KEY_STRUCT = struct.Struct("<4B")
VECTOR_LERP_DEFAULT_TOLERANCE = 1e-4
QUATERNION_LERP_DEFAULT_TOLERANCE = 5e-4
_LERP_COMPONENT_EPSILON = 1e-12


@dataclass(frozen=True)
class QuaternionLerpSpec:
    buffer_type: int
    bits: int
    delta_limit: int
    packed_order: tuple[tuple[str, int], ...]
    stored_axes: tuple[str, ...]
    unit_bytes: int


# Supported quaternion union-lerp buffer families from MHW LMTs. Each entry
# captures how that family stores quaternion axes so export can preserve or
# promote source track layouts without changing the intended runtime encoding.
QUATERNION_LERP_SPECS = {
    7: QuaternionLerpSpec(7, 7, 15, (("w", 7), ("z", 7), ("y", 7), ("x", 7), ("frame", 4)), ("x", "y", "z", "w"), 4),
    11: QuaternionLerpSpec(11, 14, 15, (("x", 14), ("y", 0), ("z", 0), ("w", 14), ("frame", 4)), ("x", "w"), 4),
    12: QuaternionLerpSpec(12, 14, 15, (("x", 0), ("y", 14), ("z", 0), ("w", 14), ("frame", 4)), ("y", "w"), 4),
    13: QuaternionLerpSpec(13, 14, 15, (("x", 0), ("y", 0), ("z", 14), ("w", 14), ("frame", 4)), ("z", "w"), 4),
    14: QuaternionLerpSpec(14, 11, 15, (("x", 11), ("y", 11), ("z", 11), ("w", 11), ("frame", 4)), ("x", "y", "z", "w"), 2),
    15: QuaternionLerpSpec(15, 9, 15, (("x", 9), ("y", 9), ("z", 9), ("w", 9), ("frame", 4)), ("x", "y", "z", "w"), 1),
}


def _split_long_gaps(keyframes, max_delta: int, *, quaternion: bool):
    """Insert keys so no gap exceeds max_delta, without changing playback.

    The game interpolates linearly between keys (quaternions: shortest
    hemisphere, then normalize), so keys placed on that line reproduce the
    original segment exactly.
    """
    split = [keyframes[0]]
    for (start_frame, start_value), (end_frame, end_value) in zip(keyframes, keyframes[1:]):
        target = end_value
        if quaternion and sum(a * b for a, b in zip(start_value, end_value)) < 0:
            target = tuple(-component for component in end_value)
        frame = start_frame
        while end_frame - frame > max_delta:
            frame += max_delta
            factor = (frame - start_frame) / (end_frame - start_frame)
            split.append((frame, tuple(a + (b - a) * factor for a, b in zip(start_value, target))))
        split.append((end_frame, end_value))
    return split


def prepare_track_keyframes(track, terminal_frame: int, *, max_delta: int | None = None):
    """Return (frame, value, delta) records in the layout the game samples.

    The native sampler walks records until the first zero delta, and every
    shipped animated track (6,044,627 checked) starts at frame 0 and ends with
    exactly one zero-delta record at frame ``frame_count - 1``. A missing
    terminator makes the game read past the buffer. ``terminal_frame`` is the
    action's frame count. With ``max_delta`` (the codec's delta field limit),
    longer gaps are split by keys on the interpolated line.
    """
    keyframes = [(int(key.frame), tuple(float(component) for component in key.value)) for key in track.keyframes]
    if not keyframes:
        return []
    if keyframes[0][0] > 0:
        keyframes.insert(0, (0, tuple(float(component) for component in track.basis_value)))

    for index in range(len(keyframes) - 1):
        if keyframes[index + 1][0] <= keyframes[index][0]:
            raise ValidationError(
                f"Track keyframes are not strictly increasing for bone_id={track.bone_id}, usage={track.usage}."
            )
    last_frame = max(int(terminal_frame) - 1, 0)
    if keyframes[-1][0] > last_frame:
        raise ValidationError(
            f"Track key at frame {keyframes[-1][0]} lies past the action's last frame {last_frame} "
            f"(bone_id={track.bone_id}, usage={track.usage})."
        )
    if keyframes[-1][0] < last_frame:
        # The game holds the last value after the terminator; shipped files
        # always spell that hold out as a final key on the last frame.
        keyframes.append((last_frame, keyframes[-1][1]))
    if max_delta is not None and int(max_delta) > 0:
        from .semantics import get_usage_semantics

        keyframes = _split_long_gaps(
            keyframes,
            int(max_delta),
            quaternion=bool(get_usage_semantics(int(track.usage)).is_quaternion),
        )

    prepared = []
    for index, (frame, value) in enumerate(keyframes):
        delta = keyframes[index + 1][0] - frame if index + 1 < len(keyframes) else 0
        prepared.append((frame, value, int(delta)))
    return prepared


def coerce_lerp_basis(values) -> tuple[float, float, float, float] | None:
    if not isinstance(values, (tuple, list)) or len(values) != 4:
        return None
    try:
        return tuple(float(component) for component in values)
    except (TypeError, ValueError):
        return None


def normalized_unsigned(raw_value: int, bits: int) -> float:
    """The game's decode of a lerp-quantized field: (raw - 8) / (2**bits - 16)."""
    return (int(raw_value) - 8) / ((1 << bits) - 16)


def encode_normalized_unsigned(value: float, bits: int) -> int:
    """Inverse of normalized_unsigned, kept in the band 8 .. 2**bits - 8.

    All ~1.29 billion lerp-quantized fields in shipped files lie in that band.
    Below 8 the game's unsigned arithmetic wraps, turning a rotation into
    identity or throwing a translation far away.
    """
    raw = round(float(value) * ((1 << bits) - 16)) + 8
    return min(max(raw, 8), (1 << bits) - 8)


def _buffer_delta_limit(buffer_type: int) -> int:
    if buffer_type == 4:
        return 65535
    if buffer_type == 5:
        return 255
    raise ValidationError(f"Unsupported vector lerp buffer type {buffer_type}.")


def quaternion_lerp_promotion_candidates(buffer_type: int) -> tuple[int, ...]:
    match int(buffer_type):
        case 7:
            return (7, 15, 14)
        case 15:
            return (15, 14)
        case 14:
            return (14,)
        case 11 | 12 | 13:
            return (int(buffer_type), 14)
        case _:
            raise ValidationError(f"Unsupported quaternion lerp buffer type {buffer_type}.")


def _quantize_vector_component(
    value: float,
    *,
    mult: float,
    add: float,
    bits: int,
    tolerance: float,
) -> tuple[int, float]:
    if abs(mult) <= _LERP_COMPONENT_EPSILON:
        if abs(float(value) - float(add)) > tolerance:
            raise ValidationError("Vector lerp component falls outside a zero-span source lerp basis.")
        normalized = 0.0
    else:
        normalized = (float(value) - float(add)) / float(mult)
        normalized_tolerance = float(tolerance) / max(abs(float(mult)), _LERP_COMPONENT_EPSILON)
        min_normalized = normalized_unsigned(8, bits)
        max_normalized = normalized_unsigned((1 << bits) - 8, bits)
        if normalized < min_normalized - normalized_tolerance or normalized > max_normalized + normalized_tolerance:
            raise ValidationError("Vector lerp component falls outside the source lerp basis range.")
        normalized = min(max_normalized, max(min_normalized, normalized))

    encoded = encode_normalized_unsigned(normalized, bits)
    decoded = normalized_unsigned(encoded, bits) * float(mult) + float(add)
    return encoded, abs(decoded - float(value))


def _quantize_quaternion_component(
    value: float,
    *,
    mult: float,
    add: float,
    bits: int,
    tolerance: float,
) -> tuple[int, float]:
    if abs(mult) <= _LERP_COMPONENT_EPSILON:
        if abs(float(value) - float(add)) > tolerance:
            raise ValidationError("Quaternion lerp component falls outside a zero-span source lerp basis.")
        normalized = 0.0
    else:
        normalized = (float(value) - float(add)) / float(mult)
        normalized_tolerance = float(tolerance) / max(abs(float(mult)), _LERP_COMPONENT_EPSILON)
        min_normalized = normalized_unsigned(8, bits)
        max_normalized = normalized_unsigned((1 << bits) - 8, bits)
        if normalized < min_normalized - normalized_tolerance or normalized > max_normalized + normalized_tolerance:
            raise ValidationError("Quaternion lerp component falls outside the source lerp basis range.")
        normalized = min(max_normalized, max(min_normalized, normalized))

    encoded = encode_normalized_unsigned(normalized, bits)
    decoded = normalized_unsigned(encoded, bits) * float(mult) + float(add)
    return encoded, abs(decoded - float(value))


def _quat_axis_value_from_xyzw(
    values_xyzw: tuple[float, float, float, float],
    axis_name: str,
) -> float:
    mapping = {"x": 0, "y": 1, "z": 2, "w": 3}
    return float(values_xyzw[mapping[axis_name]])


def _quantize_quaternion_keyframe(
    value_wxyz: tuple[float, float, float, float],
    *,
    spec: QuaternionLerpSpec,
    lerp_mult: tuple[float, float, float, float],
    lerp_add: tuple[float, float, float, float],
    tolerance: float,
) -> tuple[dict[str, int], float]:
    value_xyzw = wxyz_to_xyzw(tuple(float(component) for component in value_wxyz))
    encoded_fields: dict[str, int] = {}
    max_error = 0.0
    axis_names = ("x", "y", "z", "w")
    for axis_index, axis_name in enumerate(axis_names):
        component = float(value_xyzw[axis_index])
        if axis_name in spec.stored_axes:
            encoded, error = _quantize_quaternion_component(
                component,
                mult=float(lerp_mult[axis_index]),
                add=float(lerp_add[axis_index]),
                bits=spec.bits,
                tolerance=tolerance,
            )
            encoded_fields[axis_name] = encoded
            max_error = max(max_error, error)
        else:
            fixed_value = float(lerp_add[axis_index])
            error = abs(component - fixed_value)
            if error > tolerance:
                raise ValidationError(
                    f"Quaternion axis {axis_name.upper()} no longer matches the fixed value of the source union lerp basis."
                )
            encoded_fields[axis_name] = 0
            max_error = max(max_error, error)
    return encoded_fields, max_error


def analyze_vector_lerp_track(
    track,
    *,
    buffer_type: int,
    lerp_mult: tuple[float, float, float, float],
    lerp_add: tuple[float, float, float, float],
    terminal_frame: int,
    tolerance: float = VECTOR_LERP_DEFAULT_TOLERANCE,
) -> tuple[bool, float | None, str | None]:
    bits = 16 if int(buffer_type) == 4 else 8
    max_delta = _buffer_delta_limit(buffer_type)
    max_error = 0.0
    try:
        prepared = prepare_track_keyframes(track, terminal_frame)
        for _frame, value, delta in prepared:
            if int(delta) > max_delta:
                return False, None, f"frame delta {delta} exceeds the {max_delta}-frame limit"
            for axis in range(3):
                _encoded, error = _quantize_vector_component(
                    float(value[axis]),
                    mult=float(lerp_mult[axis]),
                    add=float(lerp_add[axis]),
                    bits=bits,
                    tolerance=tolerance,
                )
                max_error = max(max_error, error)
                if error > tolerance:
                    return False, max_error, f"quantization error {error:.6g} exceeds tolerance"
    except ValidationError as exc:
        return False, None, str(exc)
    return True, max_error, None


def analyze_quaternion_lerp_track(
    track,
    *,
    buffer_type: int,
    lerp_mult: tuple[float, float, float, float],
    lerp_add: tuple[float, float, float, float],
    terminal_frame: int,
    tolerance: float = QUATERNION_LERP_DEFAULT_TOLERANCE,
) -> tuple[bool, float | None, str | None]:
    spec = QUATERNION_LERP_SPECS.get(int(buffer_type))
    if spec is None:
        return False, None, f"unsupported quaternion lerp buffer_type {buffer_type}"
    max_error = 0.0
    try:
        prepared = prepare_track_keyframes(track, terminal_frame)
        for _frame, value, delta in prepared:
            if int(delta) > spec.delta_limit:
                return False, None, f"frame delta {delta} exceeds the {spec.delta_limit}-frame limit"
            _encoded, error = _quantize_quaternion_keyframe(
                tuple(float(component) for component in value),
                spec=spec,
                lerp_mult=lerp_mult,
                lerp_add=lerp_add,
                tolerance=tolerance,
            )
            max_error = max(max_error, error)
            if error > tolerance:
                return False, max_error, f"quantization error {error:.6g} exceeds tolerance"
    except ValidationError as exc:
        return False, None, str(exc)
    return True, max_error, None


def encode_vector_lerp_keyframes(
    track,
    *,
    buffer_type: int,
    lerp_mult: tuple[float, float, float, float],
    lerp_add: tuple[float, float, float, float],
    terminal_frame: int,
    tolerance: float = VECTOR_LERP_DEFAULT_TOLERANCE,
) -> bytes:
    bits = 16 if int(buffer_type) == 4 else 8
    max_delta = _buffer_delta_limit(buffer_type)
    prepared = prepare_track_keyframes(track, terminal_frame)
    chunks = []
    for _frame, value, delta in prepared:
        if int(delta) > max_delta:
            raise ValidationError(
                f"Track delta {delta} exceeds the {max_delta}-frame limit for buffer_type {buffer_type} "
                f"(bone_id={track.bone_id}, usage={track.usage})."
            )
        encoded_components = []
        for axis in range(3):
            encoded, error = _quantize_vector_component(
                float(value[axis]),
                mult=float(lerp_mult[axis]),
                add=float(lerp_add[axis]),
                bits=bits,
                tolerance=tolerance,
            )
            if error > tolerance:
                raise ValidationError(
                    f"Vector lerp quantization error {error:.6g} exceeds tolerance for buffer_type {buffer_type} "
                    f"(bone_id={track.bone_id}, usage={track.usage})."
                )
            encoded_components.append(encoded)
        if int(buffer_type) == 4:
            chunks.append(U16_VECTOR_KEY_STRUCT.pack(*encoded_components, int(delta)))
        else:
            chunks.append(U8_VECTOR_KEY_STRUCT.pack(*encoded_components, int(delta)))
    return b"".join(chunks)


def encode_quaternion_lerp_keyframes(
    track,
    *,
    buffer_type: int,
    lerp_mult: tuple[float, float, float, float],
    lerp_add: tuple[float, float, float, float],
    terminal_frame: int,
    tolerance: float = QUATERNION_LERP_DEFAULT_TOLERANCE,
) -> bytes:
    spec = QUATERNION_LERP_SPECS.get(int(buffer_type))
    if spec is None:
        raise ValidationError(f"Unsupported quaternion lerp buffer type {buffer_type}.")
    prepared = prepare_track_keyframes(track, terminal_frame)
    chunks = []
    for _frame, value, delta in prepared:
        if int(delta) > spec.delta_limit:
            raise ValidationError(
                f"Track delta {delta} exceeds the {spec.delta_limit}-frame limit for buffer_type {buffer_type} "
                f"(bone_id={track.bone_id}, usage={track.usage})."
            )
        encoded_components, error = _quantize_quaternion_keyframe(
            tuple(float(component) for component in value),
            spec=spec,
            lerp_mult=lerp_mult,
            lerp_add=lerp_add,
            tolerance=tolerance,
        )
        if error > tolerance:
            raise ValidationError(
                f"Quaternion lerp quantization error {error:.6g} exceeds tolerance for buffer_type {buffer_type} "
                f"(bone_id={track.bone_id}, usage={track.usage})."
            )
        fields = [(encoded_components.get(name, 0), bit_count) for name, bit_count in spec.packed_order if name != "frame"]
        fields.append((int(delta), 4))
        chunks.append(pack_quantized_fields(fields, unit_bytes=spec.unit_bytes))
    return b"".join(chunks)
