# MHW Anim Tools

`mhw_anim_tools` is a Blender add-on for Monster Hunter World animation
workflows built around `.lmt` and `.timl` data in Blender.

**v1.2.0** fixes exported files that the game mis-loaded (invisible monsters)
or crashed on, and adds Blender 5.2 LTS support. Files exported with earlier
versions should be exported again from the original game file. See the
[release notes](docs/releases/v1.2.0.md) and the
[LMT rules the game enforces](docs/lmt-loader-rules.md).

Supported Blender versions are `4.5 LTS` and `5.2 LTS`, tested on 4.5.10 and
5.2.2. There is no NVIDIA, CUDA or PyTorch runtime dependency.

The repository carries its own core format logic and Blender tooling. Some
developer tools can optionally compare results against external reference
copies during validation work, but the add-on does not depend on those copies
for normal use.

For Blender installation, use the packaged release asset zip such as
`mhw_anim_tools-v1.2.0.zip`, not GitHub's auto-generated source-code archive.
Existing installations can use **Check for Updates** in add-on preferences.

## Start Here

If you are new to the add-on, use these first:

- [Installation](docs/installation.md)
- [Quickstart](docs/quickstart.md)
- [Feature Map](docs/feature-map.md)
- [Basic LMT Workflow](docs/workflow-lmt.md)
- [TIML In LMT Workflow](docs/workflow-timl-in-lmt.md)
- [Testing And Caveats](docs/testing-and-caveats.md)
- [Known Warnings](docs/known-warnings.md)
- [Credits And Acknowledgements](docs/credits-and-acknowledgements.md)

Main UI locations in Blender:

- `3D View > Sidebar > MHW Anim`: session, armature selection, LMT inspect,
  import, diagnostics, and export
- `Graph Editor > Sidebar > MHW Anim`: TIML Workspace
- `Object Properties > TIML Inspector (Fallback)`: controller fallback view,
  not the main editing surface

Common first tasks:

- inspect an `.lmt`: `LMT Inspector > Inspect LMT`
- import one action: `LMT Inspector > Import Selected`
- import all actions from one source file: `LMT Inspector > Import All`
- evaluate repeated-track motion: `LMT Inspector > Build Evaluated Helper`
- edit embedded TIML: `Import TIML`, then `Open TIML Workspace`
- inspect a standalone TIML: `TIML Inspector > Inspect TIML`
- save a standalone TIML session: `Export > Export TIML`
- export the edited source file: `Export > Write Full LMT`
- check for add-on updates: `Edit > Preferences > Add-ons > MHW Anim Tools`

## Validation Snapshot

How v1.2.0 was checked:

- **In game:** untouched and edited Zinogre exports play correctly, with no
  disappearing and no crash, from a build with the relocation and key
  terminator fixes. The later fixes were checked against the game's own code
  (below), not yet in game.
- **Against the game's own code:** the game's LMT loader and key sampler
  (MHW 421810) run on exported files in an emulator. They accept every export
  in the round-trip check and play every edited track inside its buffer, with
  the values Blender shows.
- **Round trip in both Blenders:** `tools/roundtrip_check.py` passes 40/40 on
  Blender 4.5.10 and 5.2.2. It covers monster, small monster, player, weapon,
  palico, NPC, stage and cutscene files. Untouched exports are
  byte-identical, and edited ones validate and pass the game-code checks.
- **Every shipped file:** the load checks (header tag, relocation flags, key
  terminators, TIML types) raise no error on any of the 5,774 LMT or 268
  TIML files in the game.
- **Unit tests:** 347 pass on Python 3.11 and 3.13 (the Pythons in Blender
  4.5 and 5.2).

Earlier evidence (repeated-track binding, corpus replay) is in
[testing and caveats](docs/testing-and-caveats.md).

## Credits

- Lukas Cone, [MT Framework tools](https://lukascone.wordpress.com/2017/06/18/mt-framework-tools/)
- Stracker, [MHW-LMT-Loader](https://github.com/Strackeror/MHW-LMT-Loader)
- Silvris, [TIMLJSON](https://github.com/Silvris/TIMLJSON)
- korone, [Blender MHW Model Editor](https://www.nexusmods.com/monsterhunterworld/mods/8390)
- MHW modding community ([Discord](https://discord.gg/gJwMdhK))
- [Monster Hunter World Modding Wiki](https://github.com/Ezekial711/MonsterHunterWorldModding/wiki)
- Daenius <3

More project notes and acknowledgements are collected in
[Credits And Acknowledgements](docs/credits-and-acknowledgements.md).

If you want to support ongoing maintenance of the project, there is also a
[Patreon](https://www.patreon.com/wowowiwa).

## Supported Today

Main supported workflows:

- inspect `.lmt` files, browse entries/tracks, and read diagnostics
- import one action or all actions from a source `.lmt` on armatures imported
  through `Blender MHW Model Editor`
- build a separate evaluated source helper using the confirmed native
  last-applicable-record rule, with an explicit rest or complete action base
- add or delete source-backed LMT entry slots, then materialize those
  structural changes through `Write Full LMT`
- add or remove raw LMT tracks inside imported actions without leaving Blender
- edit supported LMT motion channels and write the full source `.lmt` back on
  that same armature path
- import attached TIML into controller actions, edit it in the TIML Workspace,
  and write those edits back during source-backed LMT export
- resolve known TIML timeline and property hashes to namespaced labels while
  keeping their raw hashes visible and authoritative
- inspect standalone `.timl` files, import selected entries into the same TIML
  Workspace model, and export the edited `.timl` file
- check for add-on updates from Blender preferences

LMT import currently supports:

- supported decoded rotation / translation / scale tracks only
- MhBone / BoneFunction track binding plus root-track fallback
- object-level root-motion binding on MHW-style armatures that do not expose an explicit `Root` bone
- `Blender MHW Model Editor` pose-space adaptation for MOD3-imported `MhBone_*`
  armatures:
  local translation samples are converted from game-unit rest positions into
  Blender pose deltas, while root object motion is converted through the MOD3
  import basis
- Blender Action / FCurve creation with linear keys
- missing-bone import fallback that keeps otherwise supported tracks as raw
  editable channels instead of dropping them
- diagnostics for unsupported tracks plus unresolved/raw fallback cases
- selected-action binding preview against the chosen target armature
- synthetic and live MOD3 smoke coverage for the importer path

The main supported armature workflow depends on models imported through
`Blender MHW Model Editor`.

LMT export currently supports:

- selected Blender Action sampling for rotation / translation / scale tracks only
- root-track recovery from either an explicit `Root` pose bone or armature-object motion
- MhBone / BoneFunction local track recovery from supported action paths
- inverse `Blender MHW Model Editor` space adaptation for MOD3-imported `MhBone_*`
  armatures
- sparse reconstruction back into LMT-style basis / key / root-tail semantics
- conservative export planning that chooses candidate buffer families per track and reports unsupported shapes before binary writing
- duplicate track-slot/source-index validation plus value-dimension validation
  before writing
- blocking errors for incomplete raw duplicate-track channels and direct
  attempts to export evaluated helper actions over source records
- raw duplicate-track identity import/export through technical raw channels on
  the resolved pose bone when possible, with armature-level fallback when not
- binary writer coverage for basis vector/quaternion tracks, float vector key tracks, and q14 quaternion key tracks
- q14 writer safety that rejects frame deltas above 255 instead of wrapping them silently
- basis-only exports preserve a nonzero action duration when the reconstructed action range is explicit
- full-source Blender `.lmt` export from the sidebar
- slot-aware full-source export that can preserve holes, append added entries,
  and write deleted source entries back as holes
- source-aware merge export that preserves sibling actions inside the original container
- source identity guards for imported LMT actions:
  - imported actions cache source file size and SHA256 at import time
  - source-backed export blocks if the source file changed or can no longer be
    matched confidently
- raw TIML subtree preservation with absolute-offset rebasing during merged export
- blank attached TIML seeding for newly added LMT entry slots
- source-backed TIML controller writeback for:
  - unchanged payload preservation
  - value-only edits that preserve advanced source semantics
  - simple-source structural rebuilds from Blender CONSTANT/LINEAR keys
  - explicit blocking for unsafe advanced-source structural rebuilds
- normalized sampled-track diagnostics before any binary packing/compression work
- synthetic and live MOD3 symmetry smoke coverage against decoded LMT source samples and reconstructed sparse tracks
- synthetic and live MOD3 writer roundtrip smoke coverage against decoded LMT source samples
- standalone TIML reader / validator with typed data-entry, transform, and
  keyframe models
- standalone TIML semantics / summary helpers plus a real-corpus profiler for timeline/datatype usage
- LMT-side attached TIML subtree parsing and browser summaries for inspected actions
- imported attached TIML payloads as dedicated Blender controller actions with custom-property fcurves
- standalone TIML inspection/import into the same raw TIML workspace controller model
- standalone TIML file save from inspected controller sessions back to `.timl`
- reverse analysis of imported TIML controller actions back into typed TIML value space, with warnings for unsupported interpolation coverage, split-channel retiming, and quantization risk

Quaternion note:

- raw LMT quaternion tuples are interpreted as `XYZW`
- legacy decoded quaternions use normalized `WXYZ`
- the native helper sampler keeps endpoint lengths until interpolation, then
  normalizes animated results; its Blender conversion follows that separate
  [native rule](docs/repeated-track-support.md)

Current limits:

- game-specific tether/control playback
- creating brand-new standalone TIML entry payloads from empty source slots
- broad TIML structural rebuild coverage beyond the current conservative
  source-backed path
- EFX support

## Main Caveats

The current release caveats are mostly about representation and workflow
surface, not broad read/write correctness:

- the main supported export path is still `Write Full LMT` on source-backed
  imported actions
- importing onto some MHW-style armatures may create a non-deforming
  `MHW_RootMotion` helper bone so root motion has an explicit anchor in Blender
- duplicate raw source tracks with the same `bone_id + usage` identity import as
  technical raw custom-property FCurves:
  - on the resolved pose bone when possible
  - on the armature object when Blender cannot attach them to a real pose bone
- missing-bone-supported source tracks use that same raw technical fallback
  path instead of being silently skipped
- those duplicate/raw channels remain editable and exportable, but they do not
  behave like ordinary viewport pose controls
- `Build Evaluated Helper` provides a separate evaluated pose snapshot for
  preview and retargeting; raw edits require rebuilding it. Mirroring and
  complete cinematic layering/IK remain outside its supported scope
- Blender is the main editing shell, so the add-on aims to preserve motion
  intent and source semantics rather than recreate Capcom's internal authoring
  environment byte-for-byte for every edited case
- unsupported Blender rig logic, constraints, and procedural setups should be
  baked back into ordinary FCurves before export
- TIML writeback is strong for unchanged payloads, value edits, and the current
  conservative rebuild-friendly structural path, but advanced-source structural
  rebuilds are still intentionally blocked instead of guessed

See also:

- [Testing And Caveats](docs/testing-and-caveats.md)
- [Known Warnings](docs/known-warnings.md)

## Repo Layout

- `core/`: binary, diagnostics, and format logic
- `blender_adapter/`: Blender-facing translation layers
- `integration/`: Blender MHW Model Editor and MhBone discovery helpers
- `ui/`: Blender panels, operators, and scene properties
- `tests/`: core tests and fixtures
- `tools/`: internal smoke tests, corpus scans, and validation helpers
