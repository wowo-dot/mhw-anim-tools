"""One command for export confidence: round-trip real files and judge them.

For each case in the case file and each Blender given, this runs
tools/roundtrip_blender.py twice: untouched, and with edits. Then it checks:

- untouched: Write Full LMT returns the source bytes exactly;
- edited: the export finishes and applies its edits; validate_lmt and the
  embedded TIML type check report no errors; every animated key stream
  starts at frame 0 and ends with one zero-delta record on frame_count - 1;
  and, when the local native evidence is present, the game's own loader and
  sampler accept the file (tools/verify_export_native.py).

Usage:
  python tools/roundtrip_check.py --blender PATH [--blender PATH ...]
      [--extract-root DIR] [--cases tools/roundtrip_cases.json] [--only NAME ...]
      [--out DIR] [--jobs N] [--no-native]

The extract root defaults to the MHW_EXTRACT_ROOT environment variable. Case
paths are relative to it. Exit status is 1 if any check fails.
"""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
import json
import os
from pathlib import Path
import subprocess
import sys

REPO = Path(__file__).resolve().parents[1]
TOOLS = REPO / "tools"
sys.path.insert(0, str(REPO))

from core.formats.lmt.decoder import decode_action_tracks  # noqa: E402
from core.formats.lmt.reader import read_lmt_bytes  # noqa: E402
from core.formats.lmt.validation import embedded_timl_type_problems, validate_lmt  # noqa: E402

NATIVE_EVIDENCE = Path(os.environ.get(
    "MHW_NATIVE_BINDING_EVIDENCE",
    REPO / "corpus_scans/duplicate_rules/native_evaluator_20260915",
))


def run_blender(blender: Path, case: dict, root: Path, out_dir: Path, mode: str) -> dict:
    stem = f"{case['name']}_{mode}"
    output, report = out_dir / f"{stem}.lmt", out_dir / f"{stem}.json"
    edits = "none" if mode == "untouched" else case.get("edits", "auto")
    command = [
        str(blender), "--background", "--factory-startup", "--python", str(TOOLS / "roundtrip_blender.py"), "--",
        "--lmt", str(root / case["lmt"]), "--mod3", str(root / case["mod3"]),
        "--out", str(output), "--report", str(report), "--edits", edits,
    ]
    try:
        subprocess.run(command, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=3600)
        result = json.loads(report.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        result = {"exception": f"driver: {exc!r}"}
    result["output"] = str(output)
    return result


def key_stream_problems(lmt) -> list[str]:
    problems = []
    for action in lmt.actions:
        last = action.header.frame_count - 1
        for index, track in enumerate(decode_action_tracks(action, strict=False).tracks):
            keys = track.keyframes
            if track.decode_error or not keys:
                continue
            zeros = [i for i, key in enumerate(keys) if key.delta_to_next == 0]
            if keys[0].frame != 0:
                problems.append(f"entry {action.id} track {index}: first key on frame {keys[0].frame}")
            if not zeros:
                problems.append(f"entry {action.id} track {index}: no terminator")
            elif zeros[0] != len(keys) - 1 or keys[-1].frame != last:
                problems.append(f"entry {action.id} track {index}: terminator not alone on frame {last}")
    return problems


def judge_untouched(result: dict, source: Path) -> list[str]:
    if result.get("exception"):
        return [result["exception"].strip().splitlines()[-1]]
    output = Path(result["output"])
    if not output.exists():
        return ["no output written: " + str(result.get("export_status"))]
    return [] if output.read_bytes() == source.read_bytes() else ["untouched export is not byte-identical"]


def judge_edited(result: dict, source: Path, native: bool) -> list[str]:
    if result.get("exception"):
        return [result["exception"].strip().splitlines()[-1]]
    if not result.get("edited"):
        return ["no edit could be applied"]
    output = Path(result["output"])
    if "FINISHED" not in str(result.get("export")) or not output.exists():
        return ["export failed: " + str(result.get("export_status"))]
    data = output.read_bytes()
    lmt = read_lmt_bytes(data, source_name=str(output))
    problems = [d.message for d in validate_lmt(lmt).diagnostics if d.level == "error"]
    problems += [message for _code, message in embedded_timl_type_problems(lmt, data)]
    problems += key_stream_problems(lmt)
    if native:
        completed = subprocess.run(
            [sys.executable, str(TOOLS / "verify_export_native.py"), str(output), "--source", str(source)],
            capture_output=True, text=True, timeout=3600,
        )
        try:
            text = completed.stdout
            native_report = json.loads(text[text.index("{"):])
            problems += [f"game loader: {p}" for p in native_report["loader_problems"]]
            problems += [f"game sampler: {p}" for p in native_report["sampler_problems"]]
        except Exception:  # noqa: BLE001
            problems.append("native check crashed: " + (completed.stderr.strip().splitlines() or ["?"])[-1])
    return problems


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--blender", type=Path, action="append", required=True)
    parser.add_argument("--extract-root", type=Path, default=os.environ.get("MHW_EXTRACT_ROOT"))
    parser.add_argument("--cases", type=Path, default=TOOLS / "roundtrip_cases.json")
    parser.add_argument("--only", nargs="*")
    parser.add_argument("--out", type=Path)
    parser.add_argument("--jobs", type=int, default=4)
    parser.add_argument("--no-native", action="store_true")
    args = parser.parse_args()
    if not args.extract_root:
        parser.error("set --extract-root or MHW_EXTRACT_ROOT to the extracted game 'chunk' folder")

    cases = json.loads(args.cases.read_text(encoding="utf-8"))["cases"]
    if args.only:
        cases = [case for case in cases if case["name"] in args.only]
    native = not args.no_native and (NATIVE_EVIDENCE / "MonsterHunterWorld_loaded_analysis.exe").exists()
    out_dir = args.out or REPO / "corpus_scans/roundtrip" / datetime.now().strftime("%Y%m%d-%H%M%S")
    out_dir.mkdir(parents=True, exist_ok=True)

    jobs = []
    for blender in args.blender:
        version_dir = out_dir / blender.parent.name
        version_dir.mkdir(exist_ok=True)
        for case in cases:
            for mode in ("untouched", "edited"):
                jobs.append((blender, case, mode, version_dir))
    with ThreadPoolExecutor(max_workers=max(1, args.jobs)) as pool:
        results = list(pool.map(lambda job: (job, run_blender(job[0], job[1], args.extract_root, job[3], job[2])), jobs))

    rows, failures = [], 0
    for (blender, case, mode, _dir), result in results:
        source = args.extract_root / case["lmt"]
        problems = judge_untouched(result, source) if mode == "untouched" else judge_edited(result, source, native)
        failures += bool(problems)
        rows.append({"blender": result.get("blender", blender.parent.name), "case": case["name"], "mode": mode,
                     "ok": not problems, "problems": problems[:10], "edited": result.get("edited", [])})
        mark = "ok  " if not problems else "FAIL"
        print(f"{mark} {rows[-1]['blender']:<11} {case['name']:<18} {mode:<9} {'; '.join(problems[:2])}")
    (out_dir / "summary.json").write_text(json.dumps({"native_checks": native, "rows": rows}, indent=2), encoding="utf-8")
    print(f"\n{len(rows) - failures}/{len(rows)} passed; native checks {'on' if native else 'off'}; details in {out_dir}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
