"""Shared helpers for headless Blender tools (run inside Blender).

Registers the add-on from this checkout, not from an installed copy, and
imports MOD3 armatures through korone's MHW Model Editor, which must be
installed for the Blender version in use.
"""
from __future__ import annotations

from pathlib import Path
import sys

import addon_utils
import bpy

REPO = Path(__file__).resolve().parents[1]
MODEL_EDITOR_MODULES = ("MHW_Model_Editor-main", "MHW_Model_Editor")


def register_addon_from_checkout():
    """Import and register mhw_anim_tools from this repository."""
    package_parent = str(REPO.parent)
    if package_parent not in sys.path:
        sys.path.insert(0, package_parent)
    import mhw_anim_tools

    mhw_anim_tools.register()
    return mhw_anim_tools


def reset_scene():
    bpy.ops.object.select_all(action="SELECT")
    bpy.ops.object.delete(use_global=False)
    for collection in (bpy.data.actions, bpy.data.armatures, bpy.data.meshes, bpy.data.materials, bpy.data.images):
        for datablock in list(collection):
            if datablock.users == 0:
                collection.remove(datablock)


def _enable_model_editor() -> None:
    for module in addon_utils.modules():
        if module.__name__ in MODEL_EDITOR_MODULES:
            addon_utils.enable(module.__name__, default_set=False, persistent=False)
            return
    raise RuntimeError("MHW Model Editor is not installed for this Blender version.")


def import_mod3_armature(mod3_path: Path):
    """Import only the armature of a MOD3 and return the best target for LMT work."""
    _enable_model_editor()
    importer = next(
        (module for name, module in sys.modules.items() if name.endswith(".modules.mod3.blender_mod3")),
        None,
    )
    if importer is None or not hasattr(importer, "importMHWMod3File"):
        raise RuntimeError("Could not locate MHW Model Editor's MOD3 importer.")
    ok = importer.importMHWMod3File(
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
    if not ok:
        raise RuntimeError(f"MHW Model Editor failed to import {mod3_path}.")
    from mhw_anim_tools.integration.model_editor import choose_best_armature

    armature = choose_best_armature(bpy.context)
    if armature is None:
        raise RuntimeError(f"No usable armature after importing {mod3_path}.")
    return armature


def operator_status(result) -> str:
    return ",".join(sorted(result)) if isinstance(result, set) else str(result)


def script_args() -> dict[str, str]:
    """Parse `-- --key value` pairs passed after Blender's own arguments."""
    raw = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parsed: dict[str, str] = {}
    tokens = iter(raw)
    for token in tokens:
        if token.startswith("--"):
            parsed[token[2:]] = next(tokens, "")
    return parsed
