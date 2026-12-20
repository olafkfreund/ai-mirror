---
status: approved
issue: 150
spec: spec/2026-12-18-150-frame-reuse-stage2.md
coders:
  1: codex   # independent: pure functions in image.py with their own tests; small tricky logic goes to Codex
  2: agy     # another provider named: the owner asked for agy and Codex on #150; runs after step 1
tiers:
  1: "standard — exact pixel arithmetic and a bounded reader, checked bit for bit against a reference"
  2: "heavy — moves masking and the frame transform onto a new path for every downscaled capture; privacy-critical"
  3: "standard — live re-measurement under an owner grant; the checks are the recorded table and OCR on the real PNGs"
reviewers:
  - codex      # plan review (agent-team default)
  - codex-diff # diff review of the agy step 2
  - agy-diff   # diff review of the Codex step 1
files:
  - plan/2026-12-18-150-frame-reuse-stage2.md
  - src/ai_mirror/image.py
  - src/ai_mirror/mask.py
  - src/ai_mirror/control.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/measured.md
  - tests/test_image.py
  - tests/test_masking.py
  - tests/test_capture_seam.py
  - tests/test_capture_password.py
  - tests/test_capture_comparison.py
  - tests/test_marks.py
  - tests/test_window_capture.py
  - tests/measure_capture.py
  - docs/usage.md
dependencies: []
---

# Plan: frame reuse stage 2, scale and encode in-process

Approved decisions, from `spec/2026-12-18-150-frame-reuse-stage2.md` (approved 2026-12-19):

- **Capture.** A downscaling capture asks grim for unscaled PPM: `-t ppm -`, no `-s`, no `-l`.
- **Scale and encode in-process, stdlib only.**
  - Scaling is an exact integer box mean: each output byte is `(sum + f²//2) // f²` of its f×f block.
  - Encoding is PNG at zlib level 1.
  - A non-integer reduction uses the next integer factor up, so the longest edge stays at or under `max_size`.
- **Masks expand outward to whole f×f blocks before scaling.** Every output pixel a mask touches is then exactly black. The repaint after marks stays.
- **Raw reads.** The cap is sized from the requested area instead of the fixed 8 MiB, and the side limit applies to the output.
- **One transform.** The captured region is cropped to whole blocks, so `extent = factor × image size` exactly and `scale = 1 / factor` is true for input, marks and comparison boxes.
- **Timing.** The seam reports `through_png_ms`, from grim's start to the encoded PNG, next to `capture_ms`, which stays grim alone. Settled probes produce no PNG, so `through_png_ms` does not apply to them; they keep `capture_ms` and `probe_ms`.
- **The O2 gate is end to end, as the spec says.** Compare the whole MCP call (`total_ms`) for a full-output screenshot, with the median after at most 0.70 × the median before (unrounded).
  - "Before" is `origin/master` at the moment step 3 runs, with its SHA recorded in the evidence, measured on the same scratch window.
  - Under a grant, master masks the preview footprint on every full-output screenshot, so its capture is the buffered path: grim scales, then Python encodes at level 6. `capture_ms` there ends before encoding, so only `total_ms` covers the same work on both sides.
- **Unchanged:** upscaling (region zoom up to 4, OCR's `SCALE = 2`) stays on grim. No C helper, no held session.

Decided in this plan:
- **Pixel density.** grim's default output scale is the greatest of all outputs (`grim -h`). So the in-process path runs only when every output on the host has `scale` 1 (`host.monitors()`), and then only when the PPM grim returns has exactly the expected width and height.
  - Any other case keeps today's `grim -s` path.
  - A dimension mismatch discards the raw pixels and captures once more through today's path.
  - Both p620 outputs are at scale 1.
- **Window captures keep `-T <stable_id>`.** A window may be covered or on a hidden workspace, and a rectangle capture would return whatever is on screen there.
  - The raw PPM must match the window's size exactly.
  - It is then cropped in memory to whole blocks at its right and bottom edges, and the frame's region is cropped to match.
- **Read limits survive.** The raw read keeps the existing deadlines: 0.4 s where the masked path enforces it today, 5 s otherwise.
  - Its byte cap is `w × h × 3 + 64` for the expected size.
  - The 3840 side limit applies to the output image. The raw source may be up to the sum of the outputs' widths, for example 5120 for two 2560 outputs.
- **Box-mean method.** Measured before planning (p620, Python 3.14.10, random pixels): 83 ms for 2560x1440 at factor 2 and 129 ms for 3840x2160 at factor 3, 0 mismatches against the reference in 3000 samples.
  - Translate each block plane to quotient and remainder bytes, then add the planes as big ints.
  - That cannot carry only while both sums fit a byte: the quotient sum is at most f²·(255 // f²) ≤ 255, and the remainder sum at most f²(f²-1), which is 240 at f = 4 and 600 at f = 5. **So the in-process path supports factors 2, 3 and 4 only.** A larger factor (an output reduced more than 4 times, for example `max_size` 320 on 2560) keeps today's `grim -s` path.
  - The remainder sum is mapped through a rounding table and added back.
- **Estimated cost:** grab about 65 ms, scaling 83 ms, encoding and copies 20-80 ms, so about 170-230 ms against about 300 ms today. A miss at step 3 goes back to the owner.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 measured.md records capture versus the rest for screenshot, compare and wait settled | step 3: the table re-measured with tests/measure_capture.py: capture_ms and total_ms per kind, through_png_ms for screenshot and compare, probe_ms for settled | pre-merge |
| O2 full-output capture-through-PNG at least 30% below today's on this host | step 3: median total_ms of 30 full-output screenshots after is at most 0.70 × master's (pinned commit), same scratch window and grant; through_png_ms recorded beside it | pre-merge |
| O3 masking unchanged on every capture | step 2: every pixel a mask touches is exactly 0 in the decoded final PNG (screenshot and comparison, off-grid one-pixel box, a mark label crossing a mask edge); masking suites unchanged | pre-merge |
| O4 no capture session exists after this change | tests/test_capture_seam.py: grim runs once per call and nothing is held | pre-merge |
| O5 replies keep their shape and max_size is honoured | step 2: reply keys unchanged, longest edge at or under max_size, input, marks and comparison boxes map through one transform; step 3: tesseract finds the same lines on the before and after PNGs | pre-merge |

## Steps

1. **`src/ai_mirror/image.py`: exact `downscale`, level-1 PNG, bounded raw reads (Codex).**
   - `downscale(img, factor)`:
     - Takes the module's image form (8-byte `>II` header, then RGB) and an int `factor` ≥ 1, and returns `w // factor` × `h // factor`.
     - The caller crops to whole blocks first; a remainder here is dropped.
     - Factor 1 returns the input. Factors 2, 3 and 4 use the quotient/remainder plane method above; any other factor is `ValueError` (the caller keeps grim's path).
   - `to_png(img, level=1)`: the zlib level is a parameter, default 1.
   - `read_ppm(data, max_side=_MAX_SIDE)` and `_size(img, max_side=_MAX_SIDE)`: the side limit becomes a parameter in both, since `_size` enforces it again. `downscale` accepts a source up to 16384 a side; its output must be within `_MAX_SIDE`.
   - Tests in `tests/test_image.py`:
     - Every output byte equals the reference `(sum + f²//2) // f²` for factors 1-4, on random 37x23 and 64x48 images, on mixed edge values (0, 1, 254, 255), and on adjacent blocks of different flat colours (a carry would show there).
     - Factor 5 is `ValueError`.
     - A 5120x1440 source downscaled by 4 is accepted.
     - A flat colour stays exact, and an all-zero block stays 0.
     - Output dimensions are right on odd sizes.
     - `to_png` round-trips through zlib at level 1.
     - `read_ppm` honours `max_side`.
   - Verify by `PYTHONPATH=tests python3 -B -m unittest test_image`.
   Deps: none
   Traps: stdlib only. A per-pixel Python loop is about 100 times slower; use the plane method.
   Skills: none

2. **`mask.py`, `control.py`, `mcp.py`: the downscaled path (agy).**
   - `mask.paint_ppm(data, boxes, rect, block=1)`: each box's pixel rectangle is rounded outward to multiples of `block` before painting. `block=1` is today's behaviour.
   - `control.screenshot`, around `control.py:1869-1960`:
     - When the area's longest side is exactly 2, 3 or 4 times `max_size` (`factor = longest // max_size`, with no remainder), and every output on the host has `scale` 1:
       - (Owner decision 2026-12-19, after the step 3 OCR check: rounding a 1.5x request up to 2x returned 612x692 instead of 815x922 and OCR misread words. Every other reduction keeps grim's own scaling at the requested size.)
       - for an output or region: crop `width` and `height` down to multiples of `factor`, keeping `x` and `y`, and capture with `-g` on the cropped rect and `-t ppm -`, with no `-s`;
       - for a window: keep `-T <stable_id>` with `-t ppm -`, require the PPM to be exactly the window's size, then crop the pixels in memory to whole blocks and crop the frame region to match.
     - Read with a byte cap of `w × h × 3 + 64` for the expected size, keeping today's deadline (0.4 s on the masked path, 5 s otherwise).
     - A PPM whose width or height differs from the expected size is discarded, and the capture is taken again through today's `grim -s` path.
     - Order, all on the same cropped `area`:
       1. `paint_ppm(..., block=factor)` on the full-resolution pixels;
       2. `image.downscale`;
       3. `_marked_capture` on the scaled image;
       4. the existing repaint `paint_ppm(..., block=1)`;
       5. `image.to_png(..., level=1)`.
     - The reply's `scale` is `1 / factor`, and its region is the cropped area. The frame stored for input uses that region, so `mcp.py:378`'s `round(value * extent / pixels)` is exact.
     - Otherwise (`scale ≥ 1`, or an output at another scale) the argv and path are unchanged.
   - `control.comparison_capture`, around `control.py:2005-2030`: a window capture, so `-T` with the same exact-size check, in-memory crop, block-expanded mask and downscale. `scale` is `1 / factor` and the region is cropped. `mcp._global_box` (`mcp.py:297`) maps through it.
   - **Timings.** `screenshot` and `comparison_capture` append to a new `control.THROUGH_PNG_TIMINGS` ContextVar: the interval from just before grim starts to the encoded PNG bytes. `mcp.call_tool` adds `through_png_ms` beside `capture_ms` when `AI_MIRROR_TIMINGS=1`, and nothing otherwise.
   - Tests:
     - `test_masking`: `block` rounding outward, including a one-pixel box off the block grid.
     - `test_capture_password`: decode the final PNG and assert every output pixel a mask intersects is exactly 0, for screenshot and comparison. Include a one-pixel off-grid box, and a mark label drawn across a mask edge (`test_marks`).
     - `test_capture_seam`: the downscaled argv has `-t ppm -` and no `-s`, one grim per call; replies are byte-identical with `AI_MIRROR_TIMINGS` unset; `through_png_ms` appears only with it set.
     - `test_window_capture` and `test_capture_comparison`:
       - for 2560, 3840 and 1921 wide sources, the longest edge is at or under `max_size`, `scale == 1/factor`, and the region is cropped;
       - an input at image x maps to region x + factor·x, checked at an odd extent and a nonzero origin;
       - a thin region whose short side is below the factor still returns at least one pixel or is refused cleanly;
       - an output at scale 2 anywhere on the host keeps today's argv, even when the target output is at scale 1;
       - an unexpected PPM size falls back to today's path once;
       - a 1.5x requested reduction keeps today's argv and output size;
       - a covered window, captured through the downscaled path, returns the target window's pixels (`-T`), for screenshot and comparison;
       - the masked path still times out at 0.4 s.
   - Verify by `PYTHONPATH=tests python3 -B -m unittest test_masking test_capture_password test_marks test_capture_seam test_window_capture test_capture_comparison`, then `python3 -B -m unittest discover -s tests`.
   - Red: before the change, the final-PNG exact-black test with a one-pixel off-grid box and the argv test fail.
   Deps: 1
   Traps:
   - Masks are computed in global layout coordinates. Paint them on the cropped area, never on the uncropped one.
   - Guard: tests cannot reach the desktop; stub `_capture_timed`.
   - Nothing may inherit MCP stdout.
   Skills: none

3. **Live re-measurement, OCR on the real PNGs, docs (manager; owner-approved grant).**
   - **Baseline:** master's build at the pinned commit, through `tests/measure_capture.py --window <scratch> --server <master ai-mirror>`, recording `total_ms` and `capture_ms` for every kind.
   - **After:** this branch, with the same script, window and grant, recording `total_ms`, `capture_ms`, `through_png_ms` (screenshot and compare) and `probe_ms` (settled).
   - `measure_capture.py` gains `--baseline <file>`:
     - it compares unrounded medians of full-output screenshot `total_ms` with `after ≤ 0.70 × before`;
     - it refuses a decision when either side lacks 30 screenshot samples;
     - it never requires `through_png_ms` of settled probes.
   - Its self-test covers each of these.
   - **OCR.** Save one before and one after screenshot PNG of the same fixed scratch scene, at an exact 2x reduction (the new path) and at a 1.5x requested reduction (which must now keep grim's path and its size). Run tesseract on each and record that the after lines contain the before lines. Record both paths.
   - `measured.md`: the table with before and after.
   - `docs/usage.md`: one sentence that downscaled captures report `scale` as 1/n and a region cropped to whole blocks.
   - Verify by the table meeting O2, the OCR comparison recorded, and `nix flake check`, the builds and `nix run .#compositor-check` passing.
   - If O2 is missed, stop and report to the owner with the numbers.
   Deps: 2
   Traps: the window move switches the owner's view, so refocus workspace 1 on DP-1; scratch window only; turn control off afterwards; keep GC roots for live builds in the scratchpad.
   Skills: none

## Post-merge

1. None: nothing to deploy beyond the package.

## Tests

- `python3 -B -m unittest discover -s tests` → OK
- `node --test tests/test_confirm_keys.mjs tests/test_preview_rule.mjs` → 0 failures
- `nix flake check`, `nix build .#ai-mirror .#ai-mirror-input .#plugin .#ai-mirror-overlay`, `nix run .#compositor-check` → exit 0

## Rollback

Revert the merge commit: grim gets `-s` again and replies return to grim's PNG. Nothing persistent changes.

## Deviations

- Step 2, after the codex-diff review:
  - `_capture_unscaled_ppm` carries its own spawn guard (`control._capture_unscaled_ppm`), since it starts grim without `_grim_stdout`.
  - Tests that stub `_capture_timed` for the raw path use `raw_capture` in `tests/test_image.py`. It lets only that seam through.
  - The comparison identity also includes the uncropped window region (`_target`).
  - One 0.4 s masked budget covers the raw attempt and any fallback.
  - The comparison `through_png_ms` starts after the display check.
- Step 2, after step 3's OCR check (plan re-approval): the in-process path runs only for an exact factor 2, 3 or 4 (`longest == factor * max_size`), not `ceil(1 / scale)`. Step 2 gains a test that a 1.5x request keeps today's argv and size, and step 3 repeats the OCR check at an exact 2x request as well as the 1.5x one.
- Step 3's OCR check ("the after lines contain the before lines") is not met at an exact 2x: the box mean is softer than grim's scaling. The owner accepted the softer image on 2026-12-19 (the `ocr` tool is unaffected) and chose to ship.

## Evidence
- 1: `PYTHONPATH=tests python3 -B -m unittest test_image` → OK (14 tests); manager's independent check on 97x61 images with edge values, factors 2-4 → 0 mismatches against (sum + f²//2) // f²; 2560x1440 at factor 2 → 66 ms median
- 2 red: `PYTHONPATH=tests python3 -B -m unittest test_capture_password.CapturePasswordTests.test_downscaled_final_png_off_grid_box_is_exact_black test_capture_seam.CaptureSeam.test_downscaled_argv_uses_unscaled_ppm_and_through_png_timings` on ed058f2 with step 2's tests → FAILED (failures=1, errors=1)
- 2: `PYTHONPATH=tests python3 -B -m unittest test_masking test_capture_password test_marks test_capture_seam test_window_capture test_capture_comparison` → OK; `python3 -B -m unittest discover -s tests` → Ran 1049 tests, OK
- 2 red (review fixes): the four new tests (`test_masked_budget_covers_raw_attempt_and_fallback`, `test_resize_within_one_block_rebaselines`, `Reader.test_spawn_guard`, `test_downscale_dimensions` with a bool factor) on 6d16ba0 → FAILED (failures=3, errors=1)
- 2 (review fixes): `python3 -B -m unittest discover -s tests` → Ran 1051 tests, OK; `nix flake check` → exit 0
- 3: `python3 -B tests/measure_capture.py --self-test` → OK
- O2: `tests/measure_capture.py --window <scratch> --server <master ebdaa67 build> --save before.json`, then `--server <branch build> --baseline before.json` → full-output screenshot total_ms median 366.0 → 236.4 ms (0.646 of before; pass at ≤ 0.70): pass
- 3 OCR: `tesseract` on a 1223x1384 scratch window at max_size 922 (1.5x requested) → before (grim -s, 815x922): 4 of 4 lines readable; after (factor 2, 612x692): misreads ("Domscaled", "Passueord", "inage"). Rounding the factor up loses resolution at non-integer reductions; returned to the owner
- 2 red (exact factors): `PYTHONPATH=tests python3 -B -m unittest test_window_capture.WindowCapture.test_non_integer_reduction_keeps_grim_scaling_and_size` on 2dfc52f → FAILED (errors=1)
- 2 (exact factors): `python3 -B -m unittest discover -s tests` → Ran 1052 tests, OK
- O2 (exact factors, 836e504): `tests/measure_capture.py --server <master ebdaa67> --save before.json`, then `--server <branch> --baseline before.json` → 362.5 → 233.3 ms (0.644 of before; pass at ≤ 0.70): pass
- 3 OCR (window captures, 1225x1384 fixed-text scratch window): 1.5x (max_size 922) → both builds 816x922, identical tesseract text; exact 2x (max_size 692) → both 612x692, after misreads more than before (before: "Domscaled", "inage"; after adds "si-mirror", "Passueord ficlds", "Lazy"). The box mean is softer than grim's own scaling; the `ocr` tool is unaffected (its own grim capture at -s 2). Returned to the owner
- 3: src/ai_mirror/measured.md
- 3: `python3 -B -m unittest discover -s tests` → Ran 1052 tests, OK; `nix flake check` → exit 0; `nix build .#ai-mirror .#ai-mirror-input .#plugin .#ai-mirror-overlay` → exit 0; `nix run .#compositor-check` → exit 0
- O1: src/ai_mirror/measured.md
- O3: `PYTHONPATH=tests python3 -B -m unittest test_capture_password test_marks test_masking` → OK (final-PNG exact-black, mark label over a mask edge, shared 0.4 s budget)
- O4: `PYTHONPATH=tests python3 -B -m unittest test_capture_seam` → OK
- O5: `PYTHONPATH=tests python3 -B -m unittest test_window_capture test_capture_comparison` → OK (crop, scale 1/n, input mapping, 1.5x keeps size)

## Review triage

- codex r1: 6 findings
- codex r1 F1 [blocker] masking then averaging turns a masked pixel's neighbours grey, and the 64 threshold accepts non-black => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F2 [blocker] the quarter-byte approximation cannot pass the flat-colour test or give the approved mean => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F3 [blocker] the 8 MiB read cap and the 3840 side limit reject unscaled captures => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F4 [blocker] reporting 1/factor while keeping the uncropped region makes input, marks and comparison transforms disagree => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F5 capture_ms would time grim alone while scaling and encoding moved outside it => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F6 the OCR comparison ran ocr's own upscaled capture, not the changed screenshots => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r2: 6 findings
- codex r2 F1 [blocker] cropping by rectangle (-g) would change what a window screenshot captures for a covered or hidden window => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex r2 F2 [blocker] the carry-free sum overflows for factors 5-8 (remainder sum 600 at f=5) => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex r2 F3 output scale alone does not prove the raw transform; grim uses the greatest output scale => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex r2 F4 master's capture_ms ends before Python encoding on the buffered path, so the gate compared unequal intervals => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex r2 F5 settled probes produce no PNG, so through_png_ms cannot be required for them => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex r2 F6 the bounded reader dropped the 0.4 s masked deadline and _size still enforced the 3840 limit => fixed (plan/2026-12-18-150-frame-reuse-stage2.md)
- codex-diff r1: 4 findings
- codex-diff r1 F1 [blocker] the masked fallback started a fresh 0.4 s budget, so two timely attempts could exceed it => fixed (src/ai_mirror/control.py)
- codex-diff r1 F2 the raw path spawned grim without the test spawn guard => fixed (src/ai_mirror/control.py)
- codex-diff r1 F3 a resize within one block kept the comparison identity, so it could report unchanged => fixed (src/ai_mirror/mcp.py)
- codex-diff r1 F4 comparison through_png_ms included the display check => fixed (src/ai_mirror/control.py)
- agy-diff r1: 1 findings
- agy-diff r1 F1 downscale accepted a bool factor => fixed (src/ai_mirror/image.py)
