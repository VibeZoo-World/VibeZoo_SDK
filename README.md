# VibeZoo Python SDK

Download 3D assets from the [VibeZoo Gallery](https://vibezoo.world/gallery) and run reproducible experiments in a browser, MuJoCo or a running UnrealZoo world.

[Gallery and MCP guide](https://vibezoo.world/guide?lang=en) · [Python API example](#python) · [Upload](#upload-a-project) · [UE5 packaging](#package-a-gallery-scene-for-ue5)

## Install

The [PyPI package](https://pypi.org/project/vibezoo/) requires Python 3.10+ and includes the CLI, Unreal client and [VibeZoo Skill](https://github.com/VibeZoo-World/VibeZoo_SDK/blob/main/vibezoo/templates/vibezoo/SKILL.md). Optional extras include `web` (Playwright), `physics` (MuJoCo), `arena` (MuJoCo tasks) and `video` (FFmpeg).

~~~console
pip install --upgrade vibezoo
vibezoo --help
~~~

## Download original assets

`vibezoo source <asset_id>` shows attribution and download links. Add `--output` to save a file.

~~~console
vibezoo source a-emergent-stem-hello-robot --output robot.stl
~~~

For models with external buffers or textures, `--with-dependencies` saves the verified files in a ZIP with their original paths.

~~~python
import vibezoo as vz

model = vz.source("a-astra-gogh-cassatt-head", with_dependencies=True, output="portrait.zip")
print(model["saved_entry"])
~~~

Extract the ZIP and open `saved_entry`. When `model_entry_url` is present, the default download is the entire project. For source code alone, use `--source-archive --output code.zip` or `source_archive=True`.

| `download_kind` or `original_status` | SDK behavior |
| --- | --- |
| `repository_file` | Requires the original extension. For HTML releases, the SDK checks the GitHub project, filename, size and SHA-256 without opening the page. |
| `verified_parts` / `verified_recipe` | Restores a `.blend` from parts or a file from deduplicated chunks, then checks the final SHA-256. |
| `project_bundle` | Saves a ZIP. For pinned GitHub archives, the SDK checks the revision and each declared `verified_entry`. |
| `licensed_bundle` | A ZIP served by the site with license notices. `saved_sha256` covers the ZIP and `original_verified` stays false. |
| `unverified_bundle` | The archive may lack the requested model. |
| `project_source` / `generator_only` / `scripts_only` | Only code is available. |
| `different_release` | `full_project_url` points to another version. |

`download_transport` is `proxy`, `upstream` or `none`. The SDK uses the site proxy when `proxy_download="allowed"` and `decision=true`. An upstream link can remain available independently.

For missing files, check `download_unavailable_reason` or `source_page_status`. See [asset lookup and dependencies](https://vibezoo.world/guide?lang=en#scenes).

## Navigate a Gallery floor

This example compares greedy navigation with A* on the same static floor. The [walk guide](https://vibezoo.world/guide?lang=en#walk) covers the standalone CLI and custom policies.

```python
from vibezoo import walk

grid = walk.load("a-le-pli")
task = grid.task("avenue", "cafe")
print("A* steps", len(task.reference()))
print(task.run(walk.greedy, stop_on_repeat=True))
task.save("trial.json")
```

- Pin a revision with `walk.load(asset_id, sha256=digest)`. For offline runs, use `grid.save("floor.json")` and `walk.from_file("a-le-pli", "floor.json")`.
- `task.run` passes each observation to the policy. A blocked move costs one step. Reaching the goal earns 1. Episodes end after at most 4096 steps.
- `task.link("greedy")` shares the revision, endpoints and policy. `trial.json` contains the actions for **Load trace** in the viewer.

From a checkout, benchmark both policies across all ordered stop pairs. Each run saves maps, replay-checked traces and CSV/JSON summaries.

~~~console
python examples/walk_benchmark.py --scene a-le-pli --out trial
python examples/walk_benchmark.py --offline trial/maps --out rerun
~~~

## Generate an offline navigation lab

```shell
vibezoo navlab court --seed 42 --seed 1 --zip
```

Open `court/index.html` to compare A* and Greedy offline. Each Academy seed creates a GLB, a 10 cm grid and six stops, giving 60 episodes per layout. See `README.txt` for custom policies.

The static grid uses a 27 cm body radius plus a half-cell buffer. The GLB uses metres and Y up. The collision boxes use centimetres and Z up. To reproduce the metrics with the standard library, run `python walk_benchmark.py --offline benchmark/maps --out rerun` inside `court`.

## Run or replay small-world MuJoCo tasks

From a checkout, install the `arena` extra and pass an Arena JSON file or an extracted experiment kit.

```sh
python -m pip install ".[arena]"
vibezoo arena ./kit --list
vibezoo arena ./kit --task crate_to_the_dock --policy both
vibezoo arena ./kit --task crate_to_the_dock --seed 7 --save ./trial-7
vibezoo arena ./kit --replay ./trial-7/0001-crate_to_the_dock.planner.json
```

Gallery task links pin the recording, task and controller. The [Arena guide](https://vibezoo.world/guide?lang=en#arena) shows how to find one. `--verify` checks the recording size and revision, then replays the reference actions. This recording requires MuJoCo 3.10.0. The last two commands run offline.

```sh
vibezoo arena "https://vibezoo.world/gallery?scope=scenes&interactive=1&lang=en#a-kimi-microduck-a-frozen-lake-ice-fishing-village-where/arena/1/33e67d04ffa69be09b3da94e0f57b09173c897978547f77e1f17f819618b99f2/crate_to_the_dock/planner" --verify --save ./dock
vibezoo arena ./dock --replay ./dock/reference.json
vibezoo arena ./dock --task crate_to_the_dock --policy both --seed 42
```

- `--list` reads task names without importing MuJoCo.
- `--save` creates a new directory. For Gallery links, `scene.arena.json` includes credits and license.
- Without `--verify`, a link runs the controller again with the selected `--policy` and `--seed`.

Replay checks the scene fingerprint, frames, contacts and result. Match the simulator and platform for six-decimal pose comparisons. A verified failure means the replay reproduced a failed task.

```python
from vibezoo.arena import Arena
from vibezoo.arena_schema import load

env = Arena(load("kit/worlds/chocolate.arena.json"))
obs = env.reset("roll_the_truffle")
while obs["result"] is None:
    obs = env.step([0.28, 0.0])
print(obs["result"], env.events)
```

The planar proxy takes world-frame XY velocities in m/s at 25 Hz, with Z up. MuJoCo simulates force control and prop contacts. Goals and hazards use horizontal centre distances. Pushes require contact, gates require a switch and tours require ordered visits. Both controllers use world coordinates, so scores measure neither vision nor biped locomotion.

## Run a browser experiment

The Web adapter runs in Chromium without an Unreal session.

~~~console
pip install "playwright>=1.40"
python -m playwright install chromium
vibezoo init campus
vibezoo check campus
vibezoo eval campus --policy oracle --seed 42 --out reference
vibezoo eval campus --task visual_navigation --out navigation
vibezoo pack campus scene.zip
~~~

The template includes editable geometry, glTF, a fixed-step bridge, two distractors and a pedestrian target. The first run caches the pinned Three.js files and license under `~/.cache/vibezoo/three`. Set `VIBEZOO_CACHE` to change the cache root. Later runs can use the SHA-256-verified cache offline. The adapter runs project code in a separate browser context with local resource interception.

## Generate Ginkgo Court

The `academy` template generates a red-brick quadrangle with a clock tower, vaulted arcades, ginkgo trees and two crossing pedestrians.

~~~console
vibezoo init ginkgo --variant academy --seed 42 --preview ginkgo.html
vibezoo check ginkgo
vibezoo eval ginkgo --engine web --task person_following --policy appearance --seed 42 --out follow
vibezoo eval ginkgo --engine web --task visual_navigation --seed 42 --out nav
vibezoo eval ginkgo --engine mujoco --task push_object --seed 42 --out push
vibezoo pack ginkgo ginkgo.zip
~~~

Open `ginkgo.html` directly in a WebGL browser. The standalone preview stays outside the ZIP. Drag to look, walk with WASD or the touch pad, select views with 1–4, scroll to zoom and press R to reset. The project entry `ginkgo/index.html` needs HTTP or the SDK Web adapter, which takes over the camera at reset for 512 × 288 observations.

- `init --seed` sets the unsigned 32-bit layout seed (42 for autumn, 1 for summer). `eval --seed` varies episodes. Web varies lighting and `--randomize` adds heading and target-speed variation.
- `level.glb` uses metres, Y up. Convert GLB `(x,y,z)` to SDK centimetres with `(-100*z,100*x,100*y)`. MuJoCo uses simplified collision boxes and moving bodies.
- `--policy appearance` tracks a multiscale colour template from the initial box and RGB frames. It can withhold a lock during occlusion. Compare with `vision` as a separate baseline.
- After editing inputs, update their SHA-256 values in `vibezoo.json` before packing. The author chooses the project license.

## Generate Tide Market

Tide Market uses the same Web and physics extras as Ginkgo Court.

~~~shell
vibezoo init tide --variant market --seed 42 --preview tide.html
vibezoo check tide
vibezoo pack tide tide.zip
vibezoo navlab aisles --variant market --seed 42 --seed 7 --zip
vibezoo eval tide --engine web --task person_following --scenario crossing --policy pace --seed 42 --out web-pace
vibezoo eval tide --engine mujoco --task person_following --scenario crossing --policy appearance --seed 42 --out physics-fixed
~~~

Open `tide.html` directly in a browser. Each stall has its own mesh in the GLB. The layout seed controls eight traders, counters, trolleys and finishes. Pin the generator and dependencies for byte-level comparisons.

- `tide/vibezoo.json` gives customer and delivery positions in GLB metres `(x, z)`. Yaw turns right from −Z. Each counter lists three prices from the customer's left to right in hundredths of a credit. Physics uses SDK centimetres.
- `aisles/index.html` compares A* and Greedy across 12 stops, 132 ordered pairs and 264 episodes per layout. Geometry changes require a new grid and reference paths.
- Two pedestrians cross by default. `--scenario quiet` removes them and `--scenario crossing` starts the second crossing earlier. Python accepts `env.reset(seed=42, scenario="crossing")`.
- Compare `appearance` and `pace` with the same engine, layout, scenario and seed. Both start from one target box. `appearance` uses fixed speed. `pace` adjusts speed from apparent target height and slows after prolonged loss. Occlusion can distort that estimate.
- From a checkout, `python examples/market_trials.py tide --engine mujoco --repeats 3 --out trials.jsonl` runs 12 paired episodes with varied headings and speeds. It checks matching reset options, cues and RGB bytes, then logs hashes, errors and collisions. Repeat with `--engine web` for the detailed GLB.

## Python

~~~python
import vibezoo as vz

with vz.make("campus", task="person_following", agent="wheeled_robot", engine="web") as env:
    obs, info = env.reset(seed=42)
    action = {"speed": 80, "turn": 0, "lock": [0.5, 0.5]}
    obs, reward, terminated, truncated, info = env.step(action)
~~~

`speed` is in cm/s, `turn` in degrees/s and `lock` is a normalized image point. Policies receive RGB, odometry and either an initial target box or a relative navigation goal. Scoring uses separate ground truth. Following rewards a distance near 250 cm. Navigation rewards progress in metres. Success adds 2 and failure subtracts 2. Episodes end on a violation, goal or horizon.

## Unreal acceptance

The SDK connects to a running world. Follow the [UE5 setup instructions](#package-a-gallery-scene-for-ue5) to install the matching Core and launch the scene. Legacy manifests without `platform` target Windows. The Linux launcher accepts `--offscreen` and `--verify`.

Use an exclusive UnrealCV session. The SDK reads the launch receipt and Track JSON from the deployment directory via `manifest.json`. To override either path, use `--receipt` or `--config`.

~~~console
vibezoo eval . --receipt receipt.json --config VZ108974.json --policy vision --task person_following --out following
vibezoo eval . --receipt receipt.json --config VZ108974.json --task visual_navigation --horizon 25 --out navigation
vibezoo eval . --receipt receipt.json --config social.json --clock ticks --ticks 5 --policy vision --out crowd
vibezoo eval . --receipt receipt.json --config social.json --clock ticks --ticks 5 --policy wrong_person --out wrong
vibezoo replay wrong/world-00-trial-000 --gif wrong.gif
~~~

`--clock ticks` fixes the frame count per action. Physical duration can vary. Real-time trials include sensor and policy latency. The default UE character has no collision counter, so unknown values remain null. Wheeled actors require a compatible `wheeled_blueprint`.

On Digital BNU G, the vision policy locked onto the target in all seven five-frame steps. The `wrong_person` control failed as expected.

## UnrealZoo tracking targets

Run from the Tracking package's manifest directory in a fresh session. `--target-actor` changes the moving target's appearance while keeping the tracker, crowd and installed files fixed.

~~~console
vibezoo eval . --engine unreal --task person_following --target-actor uz-animal-03 --policy vision --clock ticks --ticks 5 --seed 42 --out follow-animal-03
vibezoo replay follow-animal-03/world-00-trial-000 --rerun follow-animal-03-repeat
~~~

Python supports `vz.make(".", engine="unreal", task="person_following", target_actor="uz-animal-03", clock="ticks")`.

For a third-person clip, see the `vibezoo record` example in the [packaging guide](https://vibezoo.world/package.en.md). Recording requires SDK 0.5.0+ and FFmpeg. It checks both instance masks and produces a silent 1280×720 video without a tracking score.

The default 60 samples at 15 fps yield 4 seconds. `--frames` sets the sample count, `--ticks` the engine frames per sample and `--fps` the playback rate.

With the additional MetaHuman Blueprint, `"metahuman_apps": [1, 2]` in Track JSON selects the player and target slots. The base Core uses civilian slots 12 and 3. An explicit `target_actor` overrides the target slot.

| [UnrealZoo](https://unrealzoo.site/) Gallery IDs | Tracking appearance |
| --- | --- |
| `uz-human-01` through `uz-human-19` | Human |
| `uz-animal-00` through `uz-animal-27` | Animal |

These appearances ship inside the UE application. The SDK checks the Windows Core host `3e9f647167eab6d8` and pinned archive digest before connecting. The installer verifies the files. Go1 joint control requires separate runtime support.

Evaluations record the actor ID. Live reruns restore it and verify the manifest and Track file digests. Offline scoring needs only the saved episode.

## UE drone navigation

~~~console
vibezoo eval . --receipt receipt.json --config flight.json --agent drone --task visual_navigation --policy autopilot --clock ticks --ticks 5 --seed 42 --seed 42 --out flight
~~~

Set an airborne `safe_start[0]`, `navigation.goal` and `navigation.tolerance_cm` in the Track JSON. The goal defaults to `safe_start[2]`. Check altitude and route clearance separately.

`autopilot` uses UnrealZoo's privileged `BP_Drone_customized` planner. In Python, call `env.step({"navigate": True})` each cycle. Manual commands cancel autopilot and apply normalized accelerations scaled by the `speed`, `turn` and `climb` limits. Success requires both engine state `Succeeded` and a measured 3D distance within tolerance. Two runs of the same snow campus route each took 15 five-frame steps and finished within 1.20 cm of the goal.

## Reproduction

Pass multiple world directories to `eval` and use `--seed 1 --seed 2 --randomize` to vary yaw and target speed. Results group by clock, task and agent. Each trial saves `experiment.json`, `trace.json`, RGB frames and `result.json`.

`vibezoo replay <trial> --rerun <new-directory>` reapplies commands in a live session. After a UE restart, supply a fresh `--receipt`. Exit code 1 indicates a failed trial, including an expected negative control.

## Cross-world training

~~~console
vibezoo init courtyard --variant courtyard
vibezoo train campus courtyard --seed 1 --seed 2 --out training
vibezoo eval campus courtyard --task visual_navigation --weights training/policy.json --randomize --seed 123 --out test
pip install "mujoco>=3.2"
vibezoo eval courtyard --engine mujoco --policy oracle --out physics
~~~

The train example updates a shared Q table from the point-goal sensor and reward, writing training.json and policy.json. Use held-out seeds for evaluation. MuJoCo builds a velocity-controlled body with simulated contacts and segmentations from the template boxes. Mass, friction and movement are approximations. It supports experiments on a planar base or a flying body proxy. It does not model calibrated wheels, rotors or grasping.

## Upload a project

With SDK 1.0, pair this device once. Run `vibezoo login`, open the displayed link on a trusted device, check the code and approve within ten minutes. The CLI waits for approval and stores the credential in your user profile. Subsequent uploads need no browser.

~~~console
vibezoo login
vibezoo upload scene.zip --name Campus --sharing binary --cover campus.png --role scene --label campus
vibezoo status JOB_ID
~~~

By default the device can submit local ZIPs with private originals. Pass `--sharing binary` to both `pack` and `upload` for those projects. The listing, photos and compiled output remain public. Only choose `--sharing source` when authorized to publish the verified original on ModelScope. Public link imports require source sharing.

For a device that also needs public submissions and project management, request those permissions together with submission access.

~~~console
vibezoo login --scope submission --scope public --scope projects
~~~

| Scope | Allows |
| --- | --- |
| `submission` | Submit local ZIPs and track or resume those jobs |
| `public` | With `submission`, publish originals and import public repositories |
| `projects` | List your projects, edit presentations and retry eligible jobs |
| `build` | Request scene packages |
| `community` | Post feedback and report runs |

For unattended use, provide the agent token through `VIBEZOO_TOKEN` in a secret store. Keep it out of manifests, logs and source control. Existing `phrase=` and `VIBEZOO_PHRASE` still select the single-task workflow. Unset the old variable before running batches. Explicit `token=` overrides environment variables. `vibezoo logout` revokes the selected credential. A grant lasts 90 days. Successful submissions or builds renew an active grant with under 30 days remaining for another 90 days. Expired and revoked credentials require fresh authorization.

### Connect an MCP host

Once paired, the SDK can connect a local MCP host to the same account. For Codex, register the stdio command with the following line.

~~~console
codex mcp add vibezoo -- vibezoo mcp
~~~

The adapter reads the device login or `VIBEZOO_TOKEN` and forwards JSON-RPC only to `https://vibezoo.world/mcp`. Keep credentials out of tool arguments. For a new submission, send a distinct 32-character lowercase hexadecimal `request_id`. Keep that ID unchanged when retrying. Use the receipt's `id` for status and file transfer.

### Submit the ZIP and presentation together

~~~python
import vibezoo as vz

client = vz.Client()
receipt = client.upload(
    "scene.zip", name="Campus", sharing="binary", kind="blend",
    cover="campus.png", photos=["entrance.jpg"], role="scene", labels=["campus"],
    metadata={"title_en": "Campus", "license_note": "Original model by Studio"},
)
print(receipt["id"], receipt["state"])
~~~

`vz.upload(...)` accepts the same options. `kind` describes the source format (`model`, `blend`, `ue`). Gallery roles include `scene`, `animal`, `human`, `robot`, `subject`, `object` and `other`. Scene labels are `campus` and `indoor`. Scene scopes are `real`, `realistic` and `stylized`. A real location has `name`, `region`, `lat` and `lon`. For additional fields use `metadata={...}` or `--metadata-file details.json`.

A local `cover` becomes the first project photo. To select from an existing list instead, pass `photos=[{"path":"hall.jpg","kind":"project","caption":"Hall"}, ...]` and a zero-based `cover_index`. A reference photo cannot be the cover. CLI equivalents are repeatable `--photo` and `--cover-index`. Use up to six still JPEG, PNG or WebP photos, each at most 5 MiB and 24 megapixels, up to 8 MiB total. Raw HTTP metadata can carry Base64 image data in `photos`.

The SDK registers metadata and the ZIP digest first, then streams up to 8 MiB per chunk. The local ZIP limit is 2,000,000,000 bytes. Track the receipt's `id` in [Projects](https://vibezoo.world/projects?lang=en). A queued project is awaiting review. The asset enters the Gallery at `listed`. The [submission guide](https://vibezoo.world/submit.en.md) covers GitHub, ModelScope and Hugging Face imports and job states.

### Submit a batch

Save the following as `projects.json`. Paths in the file resolve relative to the manifest. Provide an explicit sharing choice per item.

~~~json
[
  {"archive":"campus.zip","name":"Campus","sharing":"binary","cover":"campus.png","role":"scene","labels":["campus"]},
  {"archive":"robot.zip","name":"Robot","sharing":"binary","cover":"robot.jpg","role":"robot"}
]
~~~

~~~console
vibezoo upload-batch projects.json --workers 3
~~~

~~~python
import vibezoo as vz

for row in vz.upload_batch("projects.json", concurrency=3, resume=True, skip_submitted=True):
    print(row["index"], row.get("id"), row.get("state"), row.get("error"))
~~~

Results stay in manifest order. A bad item does not cancel the others. The CLI exits with code 1 if an item failed. Re-run the same command after an interruption. The SDK derives a stable request ID from the submission content, including photos, and asks the server for each existing receipt. Completed jobs skip file transfer. Partial jobs resume at the confirmed byte offset. Changing the ZIP or details produces a new request ID. For intentional duplicates set a distinct `request_id` per item (32 lowercase hexadecimal characters). Reusing an explicit ID for different content is rejected.

### Check and manage projects

Use `client.task_status(job_id)` for a submitted job. With project access, `client.list_projects()` lists account projects. For an editable item, get the current `edit_version` with `client.get_asset(gallery_id)`, then call `client.edit_asset(gallery_id, {"description":"Updated description"}, edit_version=version)`. Re-read any conflicting fields before retrying. Supplying photos replaces the photo list, so retain any desired `preview_url` entries. Use `client.retry_task(job_id)` only for a retryable failed job.

Public lookups include `client.search_assets(q="campus")`, `get_source_url`, `list_platforms`, `list_versions`, `get_feedback` and `usage_stats`. The community scope enables `post_feedback`, `get_rating`, `rate_asset` and `report_run`. For raw HTTP-compatible registrations, use `client.submit_batch(items)` with up to 20 entries and a 12 MiB JSON body. This returns per-item receipts. Supply the remaining ZIP bytes using `client.upload_chunk(job_id, offset, data)`, or use `upload_batch` for automatic streaming and validation.

The SDK checks paths, digests and container signatures during packing and ZIP upload. Public source archives exclude Core, character packages, cooked Pak and IoStore files. Reference installed actors by ID or path. Unpack RAR, 7z and tar backups before review. Embedded ZIPs (including USDZ) allow one level, up to 128 MiB stored and 512 MiB expanded. `--source-url` credits an existing project. Local checks cover the URL only.

### Submit an improved version

For a complete replacement, set `CURRENT_ID` to the asset's `current_asset_id` when `can_improve=true`.

~~~console
vibezoo upload vehicle.zip --name Vehicle --sharing source --parent-asset-id CURRENT_ID --description "Separate tire rubber and body paint, round the wheel rims"
~~~

Python accepts `parent_asset_id=current_id` and `description=...` in `vz.upload` for ZIPs and public links. GitHub imports also accept `revision` to pin a commit.

The Gallery keeps one entry with version history. Verified updates from the original contributor become current immediately. Other updates enter `pending_approval`. Verified ZIPs are public during review.

## Package a Gallery scene for UE5

Include `--scope build` during device login or use a [task phrase](https://vibezoo.world/upload?lang=en#agent) in `VIBEZOO_PHRASE`. Choose `windows` or `linux` and `Tracking` or `Navigation`.

```console
vibezoo package-ue5 a-pat-astra-fallingwater --platform linux --task Tracking
```

In Python, call `vz.package_ue5("a-pat-astra-fallingwater", platform="linux", task="Tracking")`. At `ready`, the job provides the manifest, scene ZIP and matching Core. See the [packaging guide](https://vibezoo.world/package.en.md) for installation and launch.

## Replay video and pushing

~~~console
vibezoo replay crowd/world-00-trial-000 --video crowd.mp4
vibezoo eval campus --task push_object --engine mujoco --policy oracle --out push
~~~

Video export requires FFmpeg on PATH or the `video` extra. It checks saved frame hashes and uses measured sample times, or five samples per second for tick-based trials. Scoring uses the original frames.

The MuJoCo push task requires contact, at least 25 cm of box displacement and a final centre position within tolerance. The box moves on planar sliders with estimated mass, damping and friction.

## Reproducible pilot accounting

~~~console
vibezoo split candidates.json --test-count 12 --seed 42 --out split.json
vibezoo pilot freeze plan.json --out protocol.json
vibezoo pilot summary protocol.json results.json --out pilot.json
~~~

Each candidate needs a unique `id`, a shared `origin` for all variants and an explicit `used_for_debug` flag. A missing flag or any development use excludes the entire origin from testing.

This plan shows one assignment. A full pilot needs the complete cohort and agreed test conditions.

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

**Result fields**

* `plan_sha256` is the digest from the frozen protocol. `development` records initial development hours and costs separately.
* `adaptations` contains a row for every world and arm. Include `world`, `arm` (manual or vibezoo), `human_h`, `remedy_h`, `fees` with numeric `compute`, `hosting`, `model`, booleans `passed` and `independent_check`, an `evidence` reference and a failure `reason` when relevant. All failed and remediation hours remain in the numerator. Missing costs cannot establish a time saving.
* `reruns` contains the assignment fields plus `at` (ISO timestamp with zone), `success`, `isolated`, `wrong_identity_rejected`, `evidence`, `author_interventions`, `author_s`, `duration_s` and `metric_delta`. Missing, assisted, mismatched, timed-out or failed assignments remain in the denominator.
* `followups` records optional subsequent independent runs with `kind: "reuse"` and the same measured fields. A reusable contribution may instead supply `kind` (patch or task), `team`, `world`, `at`, `evidence` and `reusable:true`.

Monthly UTC counts deduplicate the world, version, task and rule combination across teams. Return usage requires a different world or a reusable contribution within 30 days of a team's first successful trial. Pilot thresholds are hypotheses, never inferred from SDK tests.

## Development tests

From a checkout, run `python -m pip install -e .` and `python -B -m unittest discover -s tests`. Contact and training tests use the `physics` extra. Browser tests require `VZ_SDK_WEB=1`, the `web` extra and Chromium.

## Releasing the SDK

Update `pyproject.toml` and `vibezoo/__init__.py` together. After the [main workflow](https://github.com/VibeZoo-World/VibeZoo_SDK/actions/workflows/publish.yml) passes, tag the tested commit `vX.Y.Z`. GitHub Actions checks package metadata and tests the installed wheel on Python 3.10 and 3.14. Trusted publishing uploads the tested artifacts to PyPI when the tag matches the version.
