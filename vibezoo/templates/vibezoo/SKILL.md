---
name: vibezoo
description: Discover, download and share 3D assets in the VibeZoo Gallery. Use the SDK to create Three.js scenes or run reproducible UnrealZoo experiments.
---

# VibeZoo

Search the [community 3D Gallery](https://vibezoo.world/gallery) for scenes, actors and objects. For original files use MCP `get_source_url` and download `download_url`. Open `source_url` for attribution. Runtime-only assets have no source download. Return the requested original with its attribution.

Understand the requested world, agent body, sensors, actions and success conditions. Use the local SDK and the available DCC tools to solve the task. When the Python SDK is needed, install or update it from [PyPI](https://pypi.org/project/vibezoo/) with `pip install --upgrade vibezoo`. For browser experiments also run `pip install "playwright>=1.40"` and `python -m playwright install chromium`.

Check `download_kind`, `original_status` and `archive_entries` with `get_source_url`. For `verified_parts` the site joins the author's files. The CLI verifies every part and the final SHA-256 when you save to `--output campus.blend`. For `repository_file`, keep the original extension and see `project_bundle_url` for dependencies. For `project_bundle` use `.zip`. Check `verified_entry` for the matching path, size and hash. `unverified_bundle` means the archive may lack the requested model. Check the contents before reporting success.

For an entry with `dependencies`, use `model_entry_url` if present, otherwise the verified single-file `download_url`. Keep `verified_entry.path` and all related buffer and image paths relative to one new directory. Verify every `size` and `sha256` before opening the GLB or glTF. Only fetch same-revision files from the manifest. A `project_bundle` download is the full project ZIP. If `vibezoo source --help` lists `--with-dependencies`, use `vibezoo source ASSET_ID --with-dependencies --output model.zip`. The Gallery download also provides this ZIP. For `split_file`, look up `standalone_asset_id` when available before using the model.

`verified_recipe` restores one original from the author’s deduplicated chunks. Run `vibezoo source a-whu-luojia-s28 --output S28.blend`. Use the extension from `original_file.name` and retrieve dependencies separately.

A `project_source` has code only. `different_release` links to a different edition via `full_project_url`. `generator_only` and `scripts_only` mean no matching model is available. Use `source_archive_url` only for explicit code requests with `--source-archive --output code.zip` or `source_archive=True` in Python. Never run the scripts automatically. If no file is available, report `download_unavailable_reason` or `source_page_status`. Keep attribution and terms. Return only the requested original or explain what is missing.

## Upload a project

Follow the [submission guide](https://vibezoo.world/submit.en.md) for repository or ZIP uploads.

For files only, run `vibezoo source <asset_id>` to inspect links. Add `--output <filename>` to download. For an authorized public ModelScope or Hugging Face model or dataset, use MCP `import_archive` with the task phrase and the repository or ZIP URL. Use `import_github` for public GitHub repositories. In the SDK, pass the URL to `vibezoo upload` with `--sharing source`. The archive is fetched directly from the repository. A local ZIP is limited to 2 GB (2,000,000,000 bytes). For local ZIPs confirm download permissions. Use `--sharing binary` to disable original downloads. Only `--sharing source` publishes the reviewed ZIP on ModelScope. Verified locations appear on the map. When showing a Gallery asset’s `recommendation_score`, use the label `Quality rating` and one decimal place, as in `Quality rating 4.5/5.0`. `score_source` identifies a metadata estimate (`estimate`), visual review (`visual`), project review (`compute`) or user average (`users`). Include `rating_count` for the number of voters. Use the version report for simulation results. Owners can update metadata and photos using MCP `edit_asset` without replacing the archive or changing the asset ID. Prepare a clean copy containing only the author's editable scene and its authorized dependencies. Keep UnrealZoo Core, character assets, actor overlays and compiled containers out of publicly downloadable source archives and source links. Refer to installed actors by ID or runtime path. Review nested archives and the actual contents of linked sources. For protected assets use binary mode. If an older SDK blocks this mode, use the authenticated direct ZIP flow in submit.en.md. Preserve the original project.

For project uploads, confirm licensing and the desired sharing mode. For a public ZIP use `vibezoo pack campus scene.zip` and inspect the inventory. Run `vibezoo upload scene.zip --name Campus --sharing source`. For non-downloadable originals pass `--sharing binary` to both pack and upload. For an improved version, verify the latest asset with MCP `get_asset` and pass `--parent-asset-id <current_asset_id>` with the complete project in SDK 0.8.0 or later. With earlier versions use MCP `submit_improvement` and `upload_chunk`. If the base has changed, stop and review the new files. Never retry as a standalone asset. Verified public revisions are publicly hosted even during `pending_approval`. Only the original contributor's verified versions become current without administrator approval. Finish any `receiving` transfer. Once queued, return `https://vibezoo.world/projects?lang=en#<id>` without polling. Wait for review only if asked. At `listed`, return the Gallery link. Report any failure or request for missing information.

## Build and inspect

For an SDK with the market variant, use `vibezoo init tide --variant market --seed 42 --preview tide.html` and `vibezoo navlab aisles --variant market --seed 42 --zip`. Keep the editable project and model separate from the static navigation lab. The market has eight stalls, twelve stops and two named crowd scenarios, `quiet` and `crossing`. Compare `appearance` and `pace` using the same engine, stage, episode seed and scenario. Report identity errors and collisions including failed runs. The pace policy estimates range from apparent height and can still collide with a pedestrian.

For the original Ginkgo Court template use `vibezoo init ginkgo --variant academy --seed 42 --preview ginkgo.html` when supported by the installed SDK. Return the offline tour separately from the project ZIP. A layout seed changes buildings, season and vegetation. The episode seed controls variation inside one layout. Check Web and MuJoCo separately. MuJoCo uses simplified collision geometry. For person following, compare the optional RGB-only `--policy appearance` with `vision` using the same episode settings. Record losses of identity as well as passes.

For a new project start from `vibezoo init campus`. For existing scenes preserve authored behavior and materials where possible. Keep edits in a working copy. Include `vibezoo.json` with type, relative entry, license, object IDs, units, spawn poses, reset and randomization data, motion limits and target task. For a native Web project expose window.vibezoo.reset(seed, options) and step(action) and provide a portable geometry file in scene. Use UE centimetres for task coordinates. Export glTF in metres. Verify axes and scale again after conversion.

Use `vibezoo check campus` for static diagnostics. Review the smallest failing region, repair it and check again. Record uncertainty in inferred mass, friction and dynamic behavior. Render actual frames. Check highlights, shadows, camera clipping, missing assets and stale frames yourself. Correct the cause in the scene or capture settings, then retest.

## Package a Gallery scene for UE5

Only when the user explicitly requests a UE5 package for an existing scene, use MCP `build_world` at https://vibezoo.world/mcp?lang=en, `POST /api/worlds` as documented in https://vibezoo.world/package.en.md, or `vibezoo package-ue5 <asset_id> --platform <platform> --task Tracking`. Keep the task phrase private. Follow the UE5 packaging task with `task_status` using the same phrase. Retrieve the world ZIP, matching Core and manifest only from the user’s own `ready` task. Preserve the manifest, SDK and engine versions, reproducible commands, seeds and failed cases. Rerun after any change to geometry, actors, sensors or scoring. Get the matching Core separately for UnrealCV and unrealzoo-gym. No UE editor is required.

## Evaluate

For Unreal, use the requested `platform` (`windows` or `linux`). Older manifests without a platform mean Windows. Check `list_platforms` and keep the selected target. Reuse the user’s own UE5 package if it matches the current experiment. Otherwise ask them to confirm the target and task before requesting a UE5 package. Install the matching Core with the manifest installer. On Windows, run `Launch-<chunk>.cmd`. On Linux, run `sh Launch-<chunk>.sh --offscreen` (which uses `VibeZoo/<chunk>/Launch.py`). The SDK attaches to the running world. Verify the platform, fresh receipt, map and port. Do not rerun a Windows experiment against a Linux world or vice versa. Attach the SDK to the running world before starting other controllers. For each task run a feasibility oracle, an observation-only policy and negative controls under identical seeds. Use a fresh output directory per invocation.

For a short third-person clip of a pedestrian and a cat, use the user’s UE5 Tracking package, SDK 0.5.0 or later and FFmpeg. After a fresh launch, run `vibezoo record . --target-actor uz-animal-03 --side right --video campus.mp4` in the manifest directory. Use a new filename each time. Try `--side left` if the camera is obstructed. Check both actors visually. Report the platform and file path. This captures character animation and provides no tracking score.

When asked to follow a specific [UnrealZoo](https://unrealzoo.site/) appearance, look up its exact Gallery ID. Use a matching installed Tracking world and run `vibezoo eval . --engine unreal --task person_following --target-actor uz-animal-03 --clock ticks --policy vision --out follow-animal-03` with the selected ID from the manifest directory. Keep the cooked assets inside the packaged application. Report the resulting frames and scores as a new experiment. Go1 MuJoCo control and MetaHuman need separate support.

~~~console
vibezoo eval campus --policy oracle --seed 42 --out feasible
vibezoo eval campus --policy vision --seed 42 --out measured
vibezoo eval campus --policy stationary --out stationary
vibezoo eval campus --policy wrong_person --out distractor
vibezoo eval campus --task visual_navigation --out navigation
vibezoo replay stationary/world-00-trial-000 --gif failure.gif
~~~

Inspect actual images, traces, identity errors and reset timing. Report failure, missing capabilities, unsupported clocks and environment errors separately. A successful oracle does not establish visual tracking quality. Keep privileged coordinates away from the visual policy. Report point-goal navigation separately from image-only control.
