from __future__ import annotations

import addon_utils
import json
import sys
import tempfile
from pathlib import Path

import bpy


def _parse_cli_args() -> dict[str, str]:
    if "--" not in sys.argv:
        return {}
    raw_args = sys.argv[sys.argv.index("--") + 1 :]
    parsed: dict[str, str] = {}
    iterator = iter(raw_args)
    for token in iterator:
        if not token.startswith("--"):
            continue
        key = token[2:]
        try:
            parsed[key] = next(iterator)
        except StopIteration as exc:
            raise SystemExit(f"Missing value for argument {token}") from exc
    return parsed


def _register_addon(repo_root: Path):
    package_parent = repo_root.parent
    if str(package_parent) not in sys.path:
        sys.path.insert(0, str(package_parent))
    import mhw_anim_tools

    mhw_anim_tools.register()
    return mhw_anim_tools


def _enable_mhw_model_editor():
    module_name = ""
    for module in addon_utils.modules():
        if module.__name__ in {"MHW_Model_Editor-main", "MHW_Model_Editor"}:
            module_name = module.__name__
            break
    if not module_name:
        raise SystemExit("MHW_Model_Editor add-on is not installed for the live-scene smoke test.")
    addon_utils.enable(module_name, default_set=False, persistent=False)
    return module_name


def _find_loaded_module(module_suffix: str):
    for module_name, module in sys.modules.items():
        if module_name.endswith(module_suffix):
            return module
    return None


def _reset_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for collection in (
        bpy.data.actions,
        bpy.data.armatures,
        bpy.data.meshes,
        bpy.data.materials,
        bpy.data.images,
    ):
        for datablock in list(collection):
            if datablock.users == 0:
                collection.remove(datablock)


def _import_live_mod3_armature(mod3_path: Path):
    _enable_mhw_model_editor()
    blender_mod3_module = _find_loaded_module(".modules.mod3.blender_mod3")
    if blender_mod3_module is None or not hasattr(blender_mod3_module, "importMHWMod3File"):
        raise SystemExit("Could not locate MHW_Model_Editor's MOD3 import module.")
    success = blender_mod3_module.importMHWMod3File(
        str(mod3_path),
        {
            "clearScene": False,
            "loadMaterials": False,
            "loadMrl3Data": False,
            "loadUnusedTextures": False,
            "loadUnusedProps": False,
            "useBackfaceCulling": False,
            "reloadCachedTextures": False,
            "mrl3Path": "",
            "ArmatureDisplayType": "OCTAHEDRAL",
            "BonesDisplaySize": 5.0,
            "createCollections": True,
            "importArmatureOnly": True,
            "importAllLODs": False,
            "importBoundingBoxes": False,
            "loadPhysics": False,
            "addNestedCollections": True,
        },
    )
    if not success:
        raise SystemExit("MHW_Model_Editor failed to import the MOD3 smoke asset.")
    from mhw_anim_tools.integration.model_editor import choose_best_armature

    target_armature = choose_best_armature(bpy.context)
    if target_armature is None:
        raise SystemExit("Could not find a compatible armature after MOD3 import.")
    return target_armature


def _operator_status(result) -> str:
    if isinstance(result, set):
        return ",".join(sorted(result))
    return str(result)


def _timl_transform_snapshots(blob: bytes, *, timl_offset: int, entry_id: int):
    from mhw_anim_tools.core.formats.timl.reader import read_timl_data_bytes

    entry = read_timl_data_bytes(
        blob,
        data_offset=timl_offset,
        source_name="timl-smoke#timl",
        entry_id=entry_id,
    )
    snapshots = {}
    for type_index, type_entry in enumerate(entry.types):
        for transform_index, transform in enumerate(type_entry.transforms):
            snapshots[(int(type_index), int(transform_index))] = tuple(
                (
                    keyframe.value,
                    keyframe.control_left,
                    keyframe.control_right,
                    float(keyframe.frame_timing),
                    int(keyframe.interpolation),
                    int(keyframe.easing),
                )
                for keyframe in transform.keyframes
            )
    return snapshots


def main():
    args = _parse_cli_args()
    lmt_path = Path(args.get("lmt", ""))
    mod3_path = Path(args.get("mod3", ""))
    if not lmt_path.is_file():
        raise SystemExit("Provide --lmt <path-to-lmt> for the untouched TIML merge-export smoke test.")
    if not mod3_path.is_file():
        raise SystemExit("Provide --mod3 <path-to-mod3> for the untouched TIML merge-export smoke test.")

    repo_root = Path(__file__).resolve().parents[1]
    addon = _register_addon(repo_root)
    try:
        from mhw_anim_tools.core.formats.lmt.reader import read_lmt_bytes

        _reset_scene()
        target_armature = _import_live_mod3_armature(mod3_path)

        scene_props = bpy.context.scene.mhw_anim_tools
        scene_props.target_armature = target_armature
        inspect_result = bpy.ops.mhw_anim_tools.inspect_lmt("EXEC_DEFAULT", filepath=str(lmt_path))
        scene_props.selected_entry_index = int(args.get("entry-index", "0"))
        import_lmt_result = bpy.ops.mhw_anim_tools.import_selected_lmt_action("EXEC_DEFAULT")
        import_timl_result = bpy.ops.mhw_anim_tools.import_selected_attached_timl("EXEC_DEFAULT")

        lmt_action = bpy.data.actions.get(scene_props.last_imported_action_name)
        if lmt_action is None:
            raise SystemExit("LMT skeletal action was not imported.")
        scene_props.export_action = lmt_action

        with tempfile.NamedTemporaryFile(suffix=".lmt", delete=False) as handle:
            output_path = Path(handle.name)
        export_result = bpy.ops.mhw_anim_tools.export_source_lmt("EXEC_DEFAULT", filepath=str(output_path))

        source_bytes = lmt_path.read_bytes()
        output_bytes = output_path.read_bytes()
        source_lmt = read_lmt_bytes(source_bytes, source_name=str(lmt_path))
        output_lmt = read_lmt_bytes(output_bytes, source_name=str(output_path))
        selected_entry = int(scene_props.selected_entry_index)
        # Session rows are LMT slots, so the selected row is the action id.
        source_action = next(a for a in source_lmt.actions if int(a.id) == selected_entry)
        output_action = next(a for a in output_lmt.actions if int(a.id) == selected_entry)
        source_snapshots = _timl_transform_snapshots(
            source_bytes,
            timl_offset=int(source_action.header.timl_offset),
            entry_id=int(source_action.id),
        )
        output_snapshots = _timl_transform_snapshots(
            output_bytes,
            timl_offset=int(output_action.header.timl_offset),
            entry_id=int(output_action.id),
        )

        payload = {
            "inspect_result": _operator_status(inspect_result),
            "import_lmt_result": _operator_status(import_lmt_result),
            "import_timl_result": _operator_status(import_timl_result),
            "export_result": _operator_status(export_result),
            "status": scene_props.last_status,
            "diagnostics": [
                {
                    "level": item.level,
                    "source": item.source,
                    "message": item.message,
                }
                for item in scene_props.diagnostics
            ],
            "transform_snapshot_match": source_snapshots == output_snapshots,
            "written_file": str(output_path),
        }
        print(json.dumps(payload, indent=2))

        if "FINISHED" not in inspect_result or "FINISHED" not in import_lmt_result or "FINISHED" not in import_timl_result:
            raise SystemExit("Source import path did not finish successfully before untouched TIML merge export.")
        if "FINISHED" not in export_result:
            raise SystemExit("Merge export with untouched TIML controller did not finish successfully.")
        if int(source_action.header.timl_offset) == 0 or int(output_action.header.timl_offset) == 0:
            raise SystemExit("Expected both source and output actions to keep attached TIML payloads.")
        if source_snapshots != output_snapshots:
            raise SystemExit("Untouched TIML controller export changed the embedded TIML payload.")
    finally:
        addon.unregister()


if __name__ == "__main__":
    main()
