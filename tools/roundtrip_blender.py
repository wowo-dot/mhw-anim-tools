"""Inside Blender: import an LMT, optionally edit it, and Write Full LMT.

Usage:
  blender --background --factory-startup --python tools/roundtrip_blender.py -- \
      --lmt SOURCE.lmt --mod3 MODEL.mod3 --out OUT.lmt --report REPORT.json [--edits none|auto|SPEC]

SPEC is a comma list of ENTRY:KIND, with KIND one of rot, loc, scale, root,
raw or extend. "auto" edits up to four animated actions, trying a different
kind on each and skipping kinds the file does not have (raw-only files get raw
channel edits). tools/roundtrip_check.py drives this script and judges the
output.
"""
from __future__ import annotations

import json
from pathlib import Path
import sys
import traceback

import bpy

sys.path.insert(0, str(Path(__file__).resolve().parent))
import blender_harness as harness  # noqa: E402

KINDS = ("rot", "loc", "extend", "root", "raw", "scale")


def _candidates(fcurves, kind):
    def bone(fc, suffix, index):
        return "MhBone" in fc.data_path and fc.data_path.endswith(suffix) and fc.array_index == index

    rules = {
        "rot": lambda fc: bone(fc, "rotation_quaternion", 1),
        "extend": lambda fc: bone(fc, "rotation_quaternion", 2),
        "loc": lambda fc: bone(fc, ".location", 0),
        "scale": lambda fc: bone(fc, ".scale", 0),
        "root": lambda fc: "MhBone" not in fc.data_path and "location" in fc.data_path and fc.array_index == 1,
        "raw": lambda fc: fc.data_path.startswith('["lmt_raw_'),
    }
    return [fc for fc in fcurves if rules[kind](fc) and len(fc.keyframe_points)]


def _apply(fcurve, kind):
    if kind == "extend":
        last = fcurve.keyframe_points[-1]
        fcurve.keyframe_points.insert(last.co[0] + 15, last.co[1] + 0.1)
    else:
        amount = {"rot": 0.15, "loc": 0.05, "root": 0.5, "raw": 0.05}.get(kind)
        for point in fcurve.keyframe_points:
            for attr in ("co", "handle_left", "handle_right"):
                value = getattr(point, attr)
                value[1] = value[1] * 1.2 if kind == "scale" else value[1] + amount
    fcurve.update()


def _imported_actions():
    actions = [a for a in bpy.data.actions if a.get("mhw_anim_tools_import_kind") == "lmt_action"]
    return sorted(actions, key=lambda a: int(a.get("mhw_anim_tools_entry_id", 0)))


def apply_edits(spec: str) -> list[dict]:
    from mhw_anim_tools.blender_adapter.fcurves import action_fcurves

    by_entry = {int(a.get("mhw_anim_tools_entry_id", 0)): a for a in _imported_actions()}
    plan: list[tuple[object, tuple[str, ...]]] = []
    if spec == "auto":
        animated = [a for a in by_entry.values() if action_fcurves(a)]
        for index, action in enumerate(animated[:4]):
            plan.append((action, KINDS[index % 5:] + KINDS[:index % 5]))
    elif spec and spec != "none":
        for item in spec.split(","):
            entry, kind = item.split(":")
            plan.append((by_entry[int(entry)], (kind,)))
    edited = []
    for action, kinds in plan:
        for kind in kinds:
            fcurves = _candidates(action_fcurves(action), kind)
            if fcurves:
                fcurve = fcurves[min(len(fcurves) - 1, 5)]
                _apply(fcurve, kind)
                edited.append({"entry": int(action.get("mhw_anim_tools_entry_id", 0)), "kind": kind,
                               "fcurve": fcurve.data_path, "index": fcurve.array_index})
                break
    return edited


def main():
    args = harness.script_args()
    report: dict[str, object] = {"blender": bpy.app.version_string}
    addon = harness.register_addon_from_checkout()
    try:
        harness.reset_scene()
        armature = harness.import_mod3_armature(Path(args["mod3"]))
        props = bpy.context.scene.mhw_anim_tools
        props.target_armature = armature
        report["inspect"] = harness.operator_status(bpy.ops.mhw_anim_tools.inspect_lmt("EXEC_DEFAULT", filepath=args["lmt"]))
        report["import"] = harness.operator_status(bpy.ops.mhw_anim_tools.import_all_lmt_actions("EXEC_DEFAULT"))
        report["import_status"] = props.last_status
        report["edited"] = apply_edits(args.get("edits", "none"))
        report["export"] = harness.operator_status(
            bpy.ops.mhw_anim_tools.export_source_lmt("EXEC_DEFAULT", filepath=args["out"])
        )
        report["export_status"] = props.last_status
        report["diagnostics"] = [
            {"level": d.level, "source": d.source, "message": d.message}
            for d in props.diagnostics if d.level in {"WARNING", "ERROR"}
        ][:100]
    except BaseException as exc:  # noqa: BLE001 - reported to the driver
        report["exception"] = "".join(traceback.format_exception(exc))
    finally:
        Path(args["report"]).write_text(json.dumps(report, indent=2, default=str), encoding="utf-8")
        try:
            addon.unregister()
        except Exception:  # noqa: BLE001
            pass


main()
