---
name: vibezoo
description: Generate, adapt, evaluate and share VibeZoo simulation environments. Use for Three.js scenes, UnrealZoo deployment, person following, visual navigation and reproducible experiments.
---

# VibeZoo

Understand the requested world, agent body, sensors, actions and success conditions. Use the local SDK and the available DCC tools to solve the task. Install the [Python SDK](https://github.com/VibeZoo-World/VibeZoo_SDK) with `python -m pip install git+https://github.com/VibeZoo-World/VibeZoo_SDK.git@v0.6.0`. For Web projects install the web extra and run `python -m playwright install chromium`.

## Build and inspect

For a new project start from `vibezoo init campus`. For existing scenes preserve authored behavior and materials where possible. Keep edits in a working copy. Include `vibezoo.json` with type, relative entry, license, object IDs, units, spawn poses, reset and randomization data, motion limits and target task. For a native Web project expose window.vibezoo.reset(seed, options) and step(action) and provide a portable geometry file in scene. Use UE centimetres for task coordinates. Export glTF in metres. Verify axes and scale again after conversion.

Use `vibezoo check campus` for static diagnostics. Review the smallest failing region, repair it and check again. Record uncertainty in inferred mass, friction and dynamic behavior. Render actual frames. Check highlights, shadows, camera clipping, missing assets and stale frames yourself. Correct the cause in the scene or capture settings, then retest.

## Evaluate

For Unreal, choose the requested `platform` (`windows`, `linux` or `macos`). Older manifests without it mean Windows. Check `list_platforms` and filter `list_versions` by platform before offering replay. macOS builds can queue pending native Core and worker validation. When waiting, report the reason and preserve the target. Install the exact matching Core using the manifest installer, then run the manifest launcher: Windows `Launch-<chunk>.cmd`, Linux `sh Launch-<chunk>.sh --offscreen` (Linux launcher uses `VibeZoo/<chunk>/Launch.py`). The SDK attaches to the running world. Verify the platform, fresh receipt, map and port. Do not rerun a Windows experiment against a Linux world or vice versa. Attach the SDK to the running world before starting other controllers. For each task run a feasibility oracle, an observation-only policy and negative controls under identical seeds. Use a fresh output directory per invocation.

For a short third-person clip of a pedestrian and robot dog, use a matching Tracking release, SDK 0.5.0 or later and FFmpeg. After a fresh launch, run `vibezoo record . --target-actor uz-dog-20 --side right --video campus.mp4` in the manifest directory. Use a new filename each time. Try `--side left` if the camera is obstructed. Check both actors visually. Report the platform and file path. This captures character animation without quadruped dynamics and provides no tracking score.

When asked to follow a specific [UnrealZoo](https://unrealzoo.site/) appearance, look up its exact Gallery ID. Use a matching installed Tracking world and run `vibezoo eval . --engine unreal --task person_following --target-actor uz-animal-03 --clock ticks --policy vision --out follow-animal-03` with the selected ID from the manifest directory. Keep the cooked assets inside the packaged application. Report the resulting frames and scores as a new experiment. Robot dog appearances use character movement. Go1 MuJoCo control and MetaHuman need separate support.

~~~console
vibezoo eval campus --policy oracle --seed 42 --out feasible
vibezoo eval campus --policy vision --seed 42 --out measured
vibezoo eval campus --policy stationary --out stationary
vibezoo eval campus --policy wrong_person --out distractor
vibezoo eval campus --task visual_navigation --out navigation
vibezoo replay stationary/world-00-trial-000 --gif failure.gif
~~~

Inspect actual images, traces, identity errors and reset timing. Report failure, missing capabilities, unsupported clocks and environment errors separately. A successful oracle does not establish visual tracking quality. Keep privileged coordinates away from the visual policy. Report point-goal navigation separately from image-only control.

## Share

Use SDK 0.6.0 or later for source submissions. For an authorized public ModelScope or Hugging Face model or dataset, use MCP `import_archive` with the task phrase and the repository or ZIP URL. Use `import_github` for public GitHub repositories. In the SDK, pass the URL to `vibezoo publish` with `--sharing source`. Compute fetches the archive directly. A local ZIP is limited to 2 GB (2,000,000,000 bytes). If it is too large, ask for an authorized link or a smaller archive. Never make a private project public to meet a size limit. Prepare a clean copy containing only the author's editable scene and its authorized dependencies. Keep UnrealZoo Core, character assets, actor overlays and compiled containers out of source archives and source links. Refer to installed actors by ID or runtime path. Review nested archives and the actual contents of linked sources. If the SDK flags protected material, stop publication and identify the dependency for the user. Preserve the original project.

For public retrieval use MCP at https://vibezoo.world/mcp?lang=en or the HTTPS flows in https://vibezoo.world/submit.en.md. Reuse published worlds when they fit. Confirm licensing, source disclosure and whether the user requests a new simulation build before publication. Use `vibezoo pack campus scene.zip` and inspect the inventory. Submit with `vibezoo publish ... --platform windows`, `--platform linux` or `--platform macos`. The default is Windows for compatibility. Publish only authorized material. Keep the task phrase private. Preserve the immutable manifest, SDK and engine versions, reproducible commands, seeds and failed cases. Rerun after any change to geometry, actors, sensors or scoring.
