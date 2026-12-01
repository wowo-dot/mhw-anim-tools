"""Run the game's own LMT loader and key sampler on an exported file.

Research-only, local: it executes saved, unmodified MHW 421810 x64 code in
Unicorn and needs the local evidence folder that verify_native_track_binding.py
uses (analysis image plus vendored Unicorn). Neither is distributed.

Loader check (sub_1422AC170): the real routine reads the file, checks the
header, relocates pointers in place and verifies TIML types. The harness then
walks the relocated buffer the way game code would and reports every pointer
that was left unrelocated or relocated twice.

Sampler check (0x142234010): every animated track is sampled by the real
sampler at the frames the game plays. A guard page after each key buffer
catches reads past its end (a missing terminator), and results are compared
with core.formats.lmt.pose_evaluation.

Usage:
  python tools/verify_export_native.py EXPORTED.lmt [--source SOURCE.lmt] [--all-tracks] [--json OUT.json]
With --source, only tracks that differ from the source are sampled.
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import struct
import sys

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))
sys.path.insert(0, str(REPO / "tools"))

from verify_native_track_binding import BindingReplay, IMAGE  # noqa: E402  (loads Unicorn + image)
from verify_native_pose_sampling import SamplingReplay  # noqa: E402
from verify_native_track_binding import (  # noqa: E402
    UC_HOOK_CODE, UC_X86_REG_RAX, UC_X86_REG_RCX, UC_X86_REG_RDX, UC_X86_REG_R8,
    UC_X86_REG_RSP, UC_X86_REG_RIP, UC_X86_REG_EFLAGS, UC_PROT_READ, UC_PROT_EXEC,
)
from unicorn import UC_PROT_ALL, UC_HOOK_MEM_READ  # noqa: E402

from core.formats.lmt.content_signature import track_content_signature  # noqa: E402
from core.formats.lmt.pose_evaluation import compile_pose_curve  # noqa: E402
from core.formats.lmt.reader import read_lmt_bytes  # noqa: E402
from core.formats.timl.semantics import TIML_TYPE_CHECK_VALUES  # noqa: E402

LOADER = 0x1422AC170
GET_ALLOCATOR = 0x14216F3F0
G_PARAM_TYPES = 0x1451C5C20
G_PARAM_TYPE_COUNT = 0x1451C5C28
IMAGE_SIZE = 0x5600000

ARENA = 0x30000000  # separate from BindingReplay's MEM region
STUBS = ARENA
THIS = ARENA + 0x1000
STREAM = ARENA + 0x1100
ALLOCATOR = ARENA + 0x1200
VTABLES = ARENA + 0x2000
TYPE_TABLE = ARENA + 0x10000
DTIS = ARENA + 0x20000
STACK_TOP = ARENA + 0x7F000
BUFFER = ARENA + 0x100000
NO_LERP_CODECS = {0, 1, 2, 3, 6, 8, 9}


class LoaderReplay(BindingReplay):
    """The real LMT loader with stubbed stream, allocator and owner object."""

    def __init__(self):
        super().__init__()
        uc = self.uc
        # .data must be writable for the TIML type registry globals.
        uc.mem_protect(IMAGE, IMAGE_SIZE, UC_PROT_ALL)
        self.arena_size = 0x100000 + 0x4000000
        uc.mem_map(ARENA, self.arena_size)
        uc.mem_write(STUBS, b"\xC3" * 0x100)  # each stub is a bare `ret`
        self.stub = {"nop": STUBS, "size": STUBS + 0x10, "read": STUBS + 0x20, "alloc": STUBS + 0x30, "stop": STUBS + 0x40}
        self._write_vtable(THIS, VTABLES, {14: self.stub["nop"]})
        self._write_vtable(STREAM, VTABLES + 0x400, {11: self.stub["size"], 8: self.stub["read"]})
        self._write_vtable(ALLOCATOR, VTABLES + 0x800, {9: self.stub["alloc"]})
        # Registered TIML types: entry = (DTI*, property count, check value).
        for index, (type_hash, check_value) in enumerate(sorted(TIML_TYPE_CHECK_VALUES.items())):
            dti = DTIS + 64 * index
            self.write(dti + 52, "<I", type_hash)
            self.write(TYPE_TABLE + 16 * index, "<QIi", dti, 1, check_value)
        self.write(G_PARAM_TYPES, "<Q", TYPE_TABLE)
        self.write(G_PARAM_TYPE_COUNT, "<I", len(TIML_TYPE_CHECK_VALUES))
        uc.hook_add(UC_HOOK_CODE, self._on_stub, begin=STUBS, end=STUBS + 0x3F)
        uc.hook_add(UC_HOOK_CODE, self._on_get_allocator, begin=GET_ALLOCATOR, end=GET_ALLOCATOR)
        self.data = b""

    def _write_vtable(self, obj, table, slots):
        self.write(obj, "<Q", table)
        for slot in range(16):
            self.write(table + 8 * slot, "<Q", slots.get(slot, self.stub["nop"]))

    def _on_get_allocator(self, uc, address, size, user):
        uc.reg_write(UC_X86_REG_RAX, ALLOCATOR)
        rsp = uc.reg_read(UC_X86_REG_RSP)
        uc.reg_write(UC_X86_REG_RIP, struct.unpack("<Q", uc.mem_read(rsp, 8))[0])
        uc.reg_write(UC_X86_REG_RSP, rsp + 8)

    def _on_stub(self, uc, address, size, user):
        if address == self.stub["size"]:
            uc.reg_write(UC_X86_REG_RAX, len(self.data))
        elif address == self.stub["alloc"]:
            uc.reg_write(UC_X86_REG_RAX, BUFFER)
        elif address == self.stub["read"]:
            uc.mem_write(uc.reg_read(UC_X86_REG_RDX), self.data)
            uc.reg_write(UC_X86_REG_RAX, len(self.data))
        elif address == self.stub["nop"]:
            uc.reg_write(UC_X86_REG_RAX, 0)

    def load(self, data: bytes) -> tuple[bool, bytes]:
        if len(data) > self.arena_size - 0x200000:
            raise ValueError("Exported file is larger than the harness buffer")
        self.data = bytes(data)
        uc = self.uc
        uc.mem_write(BUFFER, bytes(len(data) + 64))
        uc.mem_write(THIS + 8, bytes(0xF0))
        self.write(STACK_TOP, "<Q", self.stub["stop"])
        uc.reg_write(UC_X86_REG_RSP, STACK_TOP)
        uc.reg_write(UC_X86_REG_RCX, THIS)
        uc.reg_write(UC_X86_REG_RDX, STREAM)
        uc.reg_write(UC_X86_REG_EFLAGS, 2)
        uc.emu_start(LOADER, self.stub["stop"], count=50_000_000)
        accepted = bool(uc.reg_read(UC_X86_REG_RAX) & 0xFF)
        return accepted, bytes(uc.mem_read(BUFFER, len(data)))


def relocation_problems(relocated: bytes, lmt) -> list[str]:
    """Walk the loader's output like game code and flag pointers outside the file."""
    size = len(relocated)
    low, high = BUFFER, BUFFER + size

    def ok(pointer):
        return low <= pointer < high

    def q(pointer):
        return struct.unpack_from("<Q", relocated, pointer - BUFFER)[0]

    problems: list[str] = []
    entry_count = struct.unpack_from("<h", relocated, 6)[0]
    for entry in range(entry_count):
        action = struct.unpack_from("<Q", relocated, 16 + 8 * entry)[0]
        if not action:
            continue
        if not ok(action):
            problems.append(f"entry {entry}: action pointer {action:#x} not relocated")
            continue
        table, count = struct.unpack_from("<QI", relocated, action - BUFFER)
        if count and not ok(table):
            problems.append(f"entry {entry}: track table pointer {table:#x} not relocated")
            continue
        for index in range(count):
            record = table + 48 * index
            codec = relocated[record - BUFFER]
            buffer_pointer = q(record + 16)
            if buffer_pointer and not ok(buffer_pointer):
                problems.append(f"entry {entry} track {index}: key buffer pointer {buffer_pointer:#x} left as a raw offset")
            lerp_pointer = q(record + 40)
            if codec not in NO_LERP_CODECS and lerp_pointer and not ok(lerp_pointer):
                problems.append(f"entry {entry} track {index}: lerp pointer {lerp_pointer:#x} left as a raw offset")
        timl = q(action + 88)
        if timl:
            if not ok(timl):
                problems.append(f"entry {entry}: TIML pointer {timl:#x} not relocated")
                continue
            types, type_count = struct.unpack_from("<QQ", relocated, timl - BUFFER)
            if type_count and not ok(types):
                problems.append(f"entry {entry}: TIML type table {types:#x} not relocated")
                continue
            for t in range(type_count):
                transforms, transform_count = struct.unpack_from("<QQ", relocated, types + 24 * t - BUFFER)
                if transform_count and not ok(transforms):
                    problems.append(f"entry {entry}: TIML type {t} transforms {transforms:#x} not relocated")
                    continue
                for k in range(transform_count):
                    keys, key_count = struct.unpack_from("<QQ", relocated, transforms + 24 * k - BUFFER)
                    if key_count and not ok(keys):
                        problems.append(f"entry {entry}: TIML type {t} transform {k} keys {keys:#x} not relocated")
    return problems


class GuardedSampler(SamplingReplay):
    """The real sampler, with a guard page after the key buffer."""

    GUARD = 0x1000

    def __init__(self):
        super().__init__()
        self.over_read = False
        from verify_native_track_binding import MEM
        self.payload = MEM + 0x100000
        self.uc.hook_add(UC_HOOK_MEM_READ, self._on_read, begin=self.payload, end=self.payload + 0xFFFFF)
        self.limit = self.payload

    def _on_read(self, uc, access, address, size, value, user):
        if address + size > self.limit:
            self.over_read = True

    def set_track(self, track):
        super().set_track(track)
        self.limit = self.payload + len(track.raw_buffer)
        # Non-zero filler: an over-read sees non-zero deltas and keeps walking.
        self.uc.mem_write(self.limit, b"\x5A" * self.GUARD)


def sample_problems(lmt, source=None, all_tracks=False, sampler=None):
    sampler = sampler or GuardedSampler()
    source_tracks = {}
    if source is not None:
        for action in source.actions:
            source_tracks[action.id] = [track_content_signature(t) for t in action.tracks]
    problems, sampled = [], 0
    for action in lmt.actions:
        frame_count = action.header.frame_count
        old = source_tracks.get(action.id)
        for index, track in enumerate(action.tracks):
            if track.header.usage not in (0, 1, 2, 3, 4) or track.header.buffer_type in (1, 2):
                continue
            if not all_tracks and old is not None and index < len(old) and old[index] == track_content_signature(track):
                continue
            label = f"entry {action.id} track {index} (codec {track.header.buffer_type})"
            try:
                curve = compile_pose_curve(track)
            except ValueError as exc:
                problems.append(f"{label}: {exc}")
                curve = None
            sampler.set_track(track)
            sampler.over_read = False
            last = float(max(frame_count - 1, 0))
            whole = [float(f) for f in range(0, frame_count, max(1, frame_count // 16))]
            # The game samples fractional times (30 fps clips at 60 fps), including
            # the last half frame, where a missing terminator makes it read on.
            frames = sorted(set([0.0, last, last + 0.5] + whole + [f + 0.5 for f in whole if f + 0.5 < last]))
            for frame in frames:
                raw = sampler.sample(frame)
                if curve is not None:
                    native = (raw[3], *raw[:3]) if curve.quaternion else raw[:3]
                    expected = curve.sample(frame)
                    error = max(abs(a - b) for a, b in zip(native, expected))
                    tolerance = 1e-6 if curve.quaternion else max(2e-5, max(abs(x) for x in native) * 3e-7)
                    if error > tolerance:
                        problems.append(f"{label}: native sample at frame {frame} differs by {error:.3g}")
                        break
            if sampler.over_read:
                problems.append(f"{label}: the game's sampler reads past the end of the key buffer")
            sampled += 1
    return problems, sampled


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("exported", type=Path)
    parser.add_argument("--source", type=Path)
    parser.add_argument("--all-tracks", action="store_true")
    parser.add_argument("--json", type=Path)
    args = parser.parse_args()

    data = args.exported.read_bytes()
    lmt = read_lmt_bytes(data, source_name=str(args.exported))
    source = read_lmt_bytes(args.source.read_bytes(), source_name=str(args.source)) if args.source else None

    accepted, relocated = LoaderReplay().load(data)
    loader = relocation_problems(relocated, lmt) if accepted else ["the game's loader rejected the file"]
    sampler, sampled = sample_problems(lmt, source, args.all_tracks)
    report = {
        "file": str(args.exported),
        "loader_accepted": accepted,
        "loader_problems": loader,
        "tracks_sampled": sampled,
        "sampler_problems": sampler,
        "ok": accepted and not loader and not sampler,
    }
    print(json.dumps({k: (v[:20] if isinstance(v, list) else v) for k, v in report.items()}, indent=2))
    if args.json:
        args.json.write_text(json.dumps(report, indent=2), encoding="utf-8")
    sys.exit(0 if report["ok"] else 1)


if __name__ == "__main__":
    main()
