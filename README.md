# VibeZoo Python SDK

Use [VibeZoo](https://vibezoo.world) to find a world, connect Python to a running UnrealZoo session, or build a small browser environment for repeatable experiments.

## Install

Use Python 3.10 or later. To install version 0.6.0 from GitHub with pip and Git, run the following commands in a virtual environment.

~~~console
python -m pip install git+https://github.com/VibeZoo-World/VibeZoo_SDK.git@v0.6.0
vibezoo --help
~~~

Without Git, install the wheel from [GitHub Releases](https://github.com/VibeZoo-World/VibeZoo_SDK/releases). The base install includes the CLI and Unreal client. The optional extras are `web` for Chromium, `physics` for MuJoCo and `video` for FFmpeg.

## Run a browser experiment

The following commands install the SDK with the web extra, start a new project and run two evaluations. They do not require a running Unreal Engine session.

~~~console
python -m pip install "vibezoo[web] @ git+https://github.com/VibeZoo-World/VibeZoo_SDK.git@v0.6.0"
python -m playwright install chromium
vibezoo init campus
vibezoo check campus
vibezoo eval campus --policy oracle --seed 42 --out reference
vibezoo eval campus --task visual_navigation --out navigation
vibezoo pack campus scene.zip
~~~

The template includes a fixed Three.js revision, its license, editable geometry, a portable glTF, a fixed-step bridge, two moving distractors and a pedestrian target. The first creation downloads the pinned files and caches them under `~/.cache/vibezoo/three`. Set `VIBEZOO_CACHE` to change the cache root. Later creations can work offline. Each read checks SHA-256 and a mismatch triggers a fresh download. Run trusted projects only. The Web adapter uses a separate browser context and local resource interception.

## Python

~~~python
import vibezoo as vz

with vz.make("campus", task="person_following", agent="wheeled_robot", engine="web") as env:
    obs, info = env.reset(seed=42)
    action = {"speed": 80, "turn": 0, "lock": [0.5, 0.5]}
    obs, reward, terminated, truncated, info = env.step(action)
~~~

Control forward speed in centimetres per second and yaw in degrees per second. The lock is a normalized point on the current image. The first frame supplies the target box. Policies receive RGB and odometry, plus the relative point goal for navigation. The baseline navigator uses that goal. Scoring truth is recorded separately. Following rewards staying near 250 cm. Navigation rewards progress in metres. Success adds two points and failure subtracts two. Episodes stop on violations, reaching the goal or the configured horizon.

## Unreal acceptance

Install the manifest and run its launcher. Select the platform in the world manifest: a missing `platform` means Windows for older releases. A Linux release requires its own verified Linux Core and Linux scene Pak; a Windows Core cannot be used for it. Follow the exact manifest paths: run `python -B <manifest.installer> manifest.json --base <matching-core.zip>`, then run `<manifest.launch>` on Windows or `sh <manifest.launch> --offscreen` on Linux. The Linux launcher invokes `VibeZoo/<chunk>/Launch.py`, uses `UnrealZoo/Binaries/Linux/UnrealZoo`, and mounts `pakchunk<chunk>-Linux.pak`. It also accepts `--verify`. The SDK connects to an already running world; it does not install or launch one itself.

Use the fresh receipt and an exclusive UnrealCV session. The SDK can load both files from a deployment directory containing manifest.json. For an explicit receipt and Track JSON use these commands.

~~~console
vibezoo eval . --receipt receipt.json --config VZ108974.json --policy vision --task person_following --out following
vibezoo eval . --receipt receipt.json --config VZ108974.json --task visual_navigation --horizon 25 --out navigation
vibezoo eval . --receipt receipt.json --config social.json --clock ticks --ticks 5 --policy vision --out crowd
vibezoo eval . --receipt receipt.json --config social.json --clock ticks --ticks 5 --policy wrong_person --out wrong
vibezoo replay wrong/world-00-trial-000 --gif wrong.gif
~~~

On Digital BNU G the independent SDK run used the measured route and a goal at safe_start[1] with tolerance 40 cm. Two distractors began 155 cm either side of that point, moving inward at 65 cm/s. Seven actions of five engine frames each yielded seven correct target locks. A counterexample locked the wrong pedestrian and failed. The scene-specific capture used LDR and histogram exposure with bias −2. Retune these settings from real images for each project. Ticks fix frame count, not physical duration. Real-time trials include sensor and policy latencies. The default UE character has no collision counter. Unknown measurements stay null. A wheeled UE actor requires a compatible wheeled_blueprint.

## UnrealZoo tracking targets

Use a published Tracking world with the matching packaged Core. Start its launcher in a fresh session. Run the SDK from the folder containing `manifest.json`. A Gallery ID fixes the appearance of the moving target. The tracker, crowd and installed world files stay unchanged.

~~~console
vibezoo eval . --engine unreal --task person_following --target-actor uz-animal-03 --policy vision --clock ticks --ticks 5 --seed 42 --out follow-animal-03
vibezoo replay follow-animal-03/world-00-trial-000 --rerun follow-animal-03-repeat
~~~

Python callers can use `vz.make(".", engine="unreal", task="person_following", target_actor="uz-animal-03", clock="ticks")`. Where the launcher already has a running controller, finish it and start a fresh session first.

For a short third-person clip of a pedestrian and robot dog, use a matching Tracking release, SDK 0.5.0 or later and FFmpeg. After a fresh launch, run `vibezoo record . --target-actor uz-dog-20 --side right --video campus.mp4` in the manifest directory. Use a new filename each time. Try `--side left` if the camera is obstructed. Check both actors visually. Report the platform and file path. This captures character animation without quadruped dynamics and provides no tracking score.

The camera follows the pair at 1280×720. Each sample checks both instance masks. The default 60 samples at 15 fps yield 4 seconds of silent playback. Adjust `--frames`, `--ticks` per captured frame and `--fps` separately. Playback speed is independent of simulated time.

Worlds that provide the additional MetaHuman Blueprint can declare `"metahuman_apps": [1, 2]` in their Track JSON. The SDK uses these slots for the pedestrian player and default target respectively. The current base Core alone does not include this Blueprint. With no such declaration, the SDK selects civilian pedestrian slots 12 and 3. An explicit `target_actor` chooses a Core appearance for the target in either case.

| [UnrealZoo](https://unrealzoo.site/) Gallery IDs | Tracking appearance |
| --- | --- |
| `uz-human-01` through `uz-human-19` | Human |
| `uz-animal-00` through `uz-animal-27` | Animal |
| `uz-dog-20` through `uz-dog-33` | Robot dog with the character movement controller |

For these appearance IDs the SDK currently checks the Windows world manifest against Core host `3e9f647167eab6d8` and its pinned archive digest before connecting. The installer verifies the actual files. These IDs select appearances already present in the packaged UE application. They provide no standalone model or source download. Go1 MuJoCo joint control and MetaHuman require separate runtime support. The SDK's `--engine mujoco` operates on simplified native projects.

Each evaluation records the selected ID in its experiment, results and summary group. A live rerun restores the ID and checks that the world manifest and Track file still match the recorded digests. Supply a new launcher receipt with `--receipt` after a restart. Offline scoring only needs the saved episode. Inspect the frames, target mask and tracking metrics for each new combination. A published world's original verification covers its original run.

## UE drone navigation

~~~console
vibezoo eval . --receipt receipt.json --config flight.json --agent drone --task visual_navigation --policy autopilot --clock ticks --ticks 5 --seed 42 --seed 42 --out flight
~~~

Use a copy of the Track JSON with airborne safe_start[0], navigation.goal and navigation.tolerance_cm. Verify altitude, start clearance and the route separately from ground navigation. Navigation reads the explicit goal from the JSON. If omitted it uses the third safe_start point. The autopilot uses UnrealZoo's native BP_Drone_customized planner. It is privileged and does not measure a vision-only controller. In Python use `env.step({"navigate": True})` every cycle. A manual command releases autonomous navigation and applies normalized acceleration inputs. For the drone, speed, turn and climb values are scaled by their command limits and do not prescribe actual velocities.

Acceptance requires the engine's Succeeded state and measured 3D distance within tolerance. On one snow campus route seeded twice, each run required 15 decisions at five frames per step and arrived within 1.20 cm after 267.94 cm of 3D displacement. No other UE flight routes have been certified.

## Reproduction

Use `--seed 1 --seed 2 --randomize` for seeded yaw and target-speed variations. Pass multiple installed world directories to eval. The output separates incompatible clocks, tasks and agents. Each trial contains experiment.json, trace.json, RGB frames and result.json. Use `vibezoo replay <trial> --rerun <new-directory>` to apply the recorded commands in a live session. A new UE process needs a fresh `--receipt`. Replay returns 1 for a failed trial, including a correctly rejected negative control.

## Cross-world training

~~~console
vibezoo init courtyard --variant courtyard
vibezoo train campus courtyard --seed 1 --seed 2 --out training
vibezoo eval campus courtyard --task visual_navigation --weights training/policy.json --randomize --seed 123 --out test
python -m pip install "vibezoo[physics] @ git+https://github.com/VibeZoo-World/VibeZoo_SDK.git@v0.6.0"
vibezoo eval courtyard --engine mujoco --policy oracle --out physics
~~~

The train example updates a shared Q table from the point-goal sensor and reward, writing training.json and policy.json. Use held-out seeds for evaluation. MuJoCo builds a velocity-controlled body with simulated contacts and segmentations from the template boxes. Mass, friction and movement are approximations. It supports experiments on a planar base or a flying body proxy. It does not model calibrated wheels, rotors or grasping.

## Publish

With SDK 0.6.0 you can submit a public repository or ZIP link. Set VIBEZOO_PHRASE and run `vibezoo publish "https://huggingface.co/datasets/OWNER/REPO/resolve/main/urban.zip" --sharing source --no-sim-ready`. The same command accepts a ModelScope model or dataset URL, or a public GitHub repository root. Compute downloads the files directly. For ModelScope or Hugging Face, a repository URL selects the root scene.zip or a single ZIP. Supply a specific file link for other archives. Check the returned task with MCP task_status.

Local ZIPs can be up to 2 GB (2,000,000,000 bytes). Expanded projects must be under 30 GiB. Only use public hosting with permission to disclose the source. A local upload never switches to a public provider automatically.

 Keep the editable scene in its own directory. Leave Core, installed worlds, actor packages and UnrealZoo character assets in the separate runtime. Scene configuration can refer to an installed actor by ID or path. The SDK checks source paths, selected content digests and container signatures before packing and again before uploading an existing ZIP. Cooked Pak and IoStore containers are excluded from source submissions. Unpack RAR, 7z and tar backups for review. An embedded ZIP, including ZIP-based formats such as USDZ, can be one level deep and up to 128 MiB stored or 512 MiB expanded. The SDK checks explicit source URLs locally and does not inspect the contents behind a link. Review the inventory and origin even after these checks pass.

Review the archive inventory, confirm redistribution rights and set VIBEZOO_PHRASE in your session. Run `vibezoo publish scene.zip --name Campus --sharing binary --sim-ready --task Tracking --platform windows` to submit to Gate. Use `--platform linux` or `--platform macos` for the other targets. macOS requests queue pending native Core and worker acceptance. The default remains Windows for compatibility; CLI help suggests the current host. Choose `--no-sim-ready` for intake only. For a public source include `--sharing source --source-url <https-link>`. A retry with the same ZIP and phrase resumes at the Gate offset. Monitor the returned task through MCP task_status.

## Replay video and pushing

~~~console
vibezoo replay crowd/world-00-trial-000 --video crowd.mp4
vibezoo eval campus --task push_object --engine mujoco --policy oracle --out push
~~~

Install FFmpeg on PATH or install the video extra. Video generation reads saved frames, verifies their hashes and uses the measured sample times. Engine ticks have no physical duration guaranteed, so their videos play at five samples per second. The evaluator never uses the encoded frames for scoring.

The push example requires a physical contact between the velocity-controlled base and a MuJoCo box on planar sliders. The agent must move the box at least 25 cm and bring its centre within the target tolerance. The box has estimated mass, damping and friction. The simulator resolves each contact and integrates the box trajectory. This is a constrained pushing experiment. No grasping or physical robot transfer has been validated.

## Reproducible pilot accounting

~~~console
vibezoo split candidates.json --test-count 12 --seed 42 --out split.json
vibezoo pilot freeze plan.json --out protocol.json
vibezoo pilot summary protocol.json results.json --out pilot.json
~~~

Use a JSON array of candidates with a unique `id`, an `origin` identifying the original project across variants, and explicit `used_for_debug`. The splitter withholds complete origins. If any variant was used for development or lacks the flag, the entire origin stays out of the test set.

Prepare a project-specific plan before testing. The compact schema below illustrates one assignment. Replace the identifiers, licensing, runtime and tolerances with the agreed test conditions and add the full cohort. A single assignment cannot meet the pilot criteria.

~~~json
{
  "task":"person_following", "rules":"follow-v1", "runtime":"ue-build-id",
  "currency":"CNY", "author_team":"creator", "human_cap_h":8,
  "timeout_s":600, "tolerance":0.02,
  "candidates":[
    {"id":"w1","origin":"upstream-project-id","source":"web","version":"immutable-build",
     "include":true,"used_for_debug":false,"license":"authorization-reference",
     "manual_engineer":"A","vibezoo_engineer":"B","experience_band":"senior"}
  ],
  "assignments":[
    {"id":"r1","team":"lab1","world":"w1","version":"immutable-build",
     "runtime":"ue-build-id","rules":"follow-v1","task":"person_following"}
  ]
}
~~~

Use `web` and `export` for the 12 paired worlds, rotate engineers across arms, and assign every world to each of at least three independent teams. `custom` worlds are reported separately. Retain excluded candidates with `include:false` and `exclude_reason`. Share the protocol digest with evaluators before collecting measurements. The digest detects mismatched files. It does not authenticate who conducted an experiment.

The results file has these fields.

* `plan_sha256` is the digest from the frozen protocol. `development` records one-time time and costs separately.
* `adaptations` contains a row for every world and arm. Include `world`, `arm` (manual or vibezoo), `human_h`, `remedy_h`, `fees` with numeric `compute`, `hosting`, `model`, booleans `passed` and `independent_check`, an `evidence` reference and a failure `reason` when relevant. All failed and remediation hours remain in the numerator. Missing costs cannot establish a time saving.
* `reruns` contains the assignment fields plus `at` (ISO timestamp with zone), `success`, `isolated`, `wrong_identity_rejected`, `evidence`, `author_interventions`, `author_s`, `duration_s` and `metric_delta`. Missing, assisted, mismatched, timed-out or failed assignments remain in the denominator.
* `followups` records optional subsequent independent runs with `kind: "reuse"` and the same measured fields. A reusable contribution may instead supply `kind` (patch or task), `team`, `world`, `at`, `evidence` and `reusable:true`.

Monthly UTC counts deduplicate the world, version, task and rule combination across teams. Return usage requires a different world or a reusable contribution within 30 days of a team's first successful trial. Pilot thresholds are hypotheses, never inferred from SDK tests.

## Development tests

From a clone of this repository, run `python -m pip install -e .` and `python -B -m unittest discover -s tests`. Install the physics extra for contact and training tests. Set `VZ_SDK_WEB=1` with the web extra and Chromium installed to include the browser template, pinned dependency download, crossing pedestrians, failure replay and navigation.
