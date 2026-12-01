# Roadmap

Where the project is heading, and why. Features are picked by what modders
actually need (the Resurgence team's feedback first). Research comes first
only when a feature depends on how the game behaves.

## Status

- **v1.2.0** (2026-12-01): exports follow every rule the game's LMT loader and
  key sampler enforce, verified against the game's own code. Blender 4.5 LTS
  and 5.2 LTS are supported. The stability soak is running, and export code
  stays frozen until it ends, unless a bug needs fixing.

## Feature ideas

| Idea | Why | Depends on |
| --- | --- | --- |
| **Bone mapping for custom rigs** | Porting meshes and animations from other rigs means renaming missing bones by hand. A mapping or retarget helper with saved presets per monster would remove that. | design only |
| **Mirrored preview and mirror authoring** | Most monster clips have a mirrored twin (94% of 11,867 reuse another entry's tracks). Import shows them unmirrored today. A preview would show them as the game plays them, and authoring would make the other side for free. | the [mirroring rules](lmt-loader-rules.md#mirrored-entries) (done); reimplement or emulate `sub_14257DAC0` |
| **Smoother new-animation authoring** | Adding brand-new entries works but is the least polished path. | — |
| **"Will it load?" preflight** | One click to check any LMT, including files from other tools, against the game's load rules. | the load checks (done) |
| **Correct TIML preview and authoring** | The [TIML playback rules](timl-playback-rules.md) show that Blender LINEAR is written as a hold and holds preview as ramps. Mapping modes by meaning makes Blender show what the game plays, and makes linear, eased and Hermite keys authorable. First change after the soak. | research done |

## Research queue

Read-only work that does not change exports, so it can run during the soak.

1. ✅ Loader, sampler, binding, root motion ([LMT loader rules](lmt-loader-rules.md))
2. ✅ Mirroring ([mirrored entries](lmt-loader-rules.md#mirrored-entries))
3. ✅ TIML playback ([TIML playback rules](timl-playback-rules.md))
4. ✅ Playback clock, looping and action flags ([LMT loader rules](lmt-loader-rules.md#playback-clock-and-looping))
5. ⬜ Community spec: LMT v95 and embedded TIML as the game reads them

Not planned unless a real bug points there: blending and layer weights, IK,
physics and procedural effects.
