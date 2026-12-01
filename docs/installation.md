# Installation

This add-on targets Blender 4.5 LTS and 5.2 LTS.

## What you need

- Blender 4.5 LTS or 5.2 LTS
- this repository as a zip package or local add-on folder
- Monster Hunter World assets outside the repository

Required for the main armature import/edit/export workflow:

- `Blender MHW Model Editor` enabled in the same Blender install

The add-on can still inspect LMT files without `Blender MHW Model Editor`, but
the main supported LMT import/edit/export path depends on MHW-style armatures
imported through that toolchain.

For `v1.2.0`, Blender 4.5 LTS and 5.2 LTS are supported, tested on 4.5.10 and
5.2.2. Other versions may work, but they are not the current compatibility
promise. `Blender MHW Model Editor` must be installed for the same Blender
version.

The add-on and native pose helper run on the CPU with Blender's bundled Python.
No NVIDIA GPU, CUDA, PyTorch or research-tool installation is required.

## Install from zip

Use [the v1.2.0 packaged release](https://github.com/wowo-dot/mhw-anim-tools/releases/tag/v1.2.0),
`mhw_anim_tools-v1.2.0.zip`.
Do not use GitHub's auto-generated `Source code (zip)` download for Blender
installation, because that archive unwraps to a hyphenated folder name that
Blender may treat as an invalid addon module name.

1. In Blender, open `Edit > Preferences > Add-ons`
2. Click `Install from Disk...`
3. Choose the `mhw_anim_tools` zip
4. Enable the `MHW Anim Tools` add-on
5. Open the 3D View sidebar and confirm the `MHW Anim Tools` panel appears

## Update an existing installation

1. Open `Edit > Preferences > Add-ons > MHW Anim Tools`.
2. Click **Check for Updates**. The available version should be `v1.2.0`.
3. Click **Install Update**, then restart Blender or use **Reload Scripts**.

Automatic checking follows the configured interval (one day by default); it
does not install a release without the install action. A manual check refreshes
the result immediately. If this version was ignored, clear the ignored update.

The existing updater reads GitHub's latest published release and downloads its
tagged source archive. It locates the add-on root and copies its contents into
the existing valid module folder, so the manual-install folder-name restriction
above does not apply to this updater path. It makes a backup before replacing
the installed folder and refuses to overwrite a git checkout.

Updating the add-on does not integrate the separate production baking caller.
See [baking throughput](bake-throughput.md) and
[native helper integration](duplicate-track-baking-integration.md).

## Install from a local folder

1. Copy the `mhw_anim_tools` folder into Blender's add-ons directory
2. Start Blender
3. Open `Edit > Preferences > Add-ons`
4. Enable `MHW Anim Tools`

Typical Windows add-on location:

- `%APPDATA%\\Blender Foundation\\Blender\\4.5\\scripts\\addons`
- `%APPDATA%\\Blender Foundation\\Blender\\5.2\\scripts\\addons`

## First-run check

After enabling the add-on:

1. Open the `MHW Anim Tools` sidebar panel
2. Confirm `Inspect LMT` is visible
3. If you also use `Blender MHW Model Editor`, import a known `.mod3` target and make
   sure the target armature picker sees it

## Read next

After install, these are the best next docs:

- [Quickstart](quickstart.md)
- [Feature Map](feature-map.md)
- [Basic LMT Workflow](workflow-lmt.md)
- [TIML In LMT Workflow](workflow-timl-in-lmt.md)

## Known setup expectations

- `Inspect LMT` works without a target armature
- importing actions into Blender requires a target armature
- exporting edited LMT actions is most trustworthy when the action came from a
  source LMT import and still has source metadata
- standalone TIML inspect/import/export is supported for existing source
  entries
- creating brand-new standalone TIML entries from empty source slots is not a
  v1 workflow
- updater controls live in `Edit > Preferences > Add-ons > MHW Anim Tools`
