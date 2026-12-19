---
status: draft
issue: 150
spec: spec/2026-12-18-150-frame-reuse-stage2.md
coders:
  1: codex   # independent: one pure function in image.py with its own tests; small tricky logic goes to Codex
  2: agy     # another provider named: the owner asked for agy and Codex on #150; runs after step 1
tiers:
  1: "standard — new pixel arithmetic with an exact-error regression test"
  2: "heavy — moves masking onto a new path for every capture; privacy-critical"
  3: "standard — live re-measurement under an owner grant; the check is the recorded table and OCR comparison"
reviewers:
  - codex      # plan review (agent-team default)
  - codex-diff # diff review of the agy step 2
  - agy-diff   # diff review of the Codex step 1
files:
  - plan/2026-12-18-150-frame-reuse-stage2.md
  - src/ai_mirror/image.py
  - src/ai_mirror/control.py
  - src/ai_mirror/measured.md
  - tests/test_image.py
  - tests/test_capture_seam.py
  - tests/test_capture_password.py
  - tests/test_masking.py
  - tests/test_capture_comparison.py
  - tests/test_marks.py
  - tests/test_window_capture.py
  - tests/measure_capture.py
  - docs/usage.md
dependencies: []
---

# Plan: frame reuse stage 2, scale and encode in-process

Approved decisions, carried from `spec/2026-12-18-150-frame-reuse-stage2.md`:

- Downscaling captures ask grim for unscaled PPM (`-t ppm -`, no `-s`, no `-l`). grim's grab is about 65 ms on DP-1; its scaling and PNG level 6 are the rest of today's 300 ms.
- The server scales by an integer box average and encodes PNG with zlib level 1, in stdlib only.
- A non-integer reduction uses the next integer factor up, so the longest edge stays at or under `max_size`.
- Upscaling (region zoom, `-s` above 1, and OCR's `SCALE = 2`) stays on grim, unchanged.
- Order on every downscaled capture: read PPM, mask (password and private boxes), scale, then marks, then encode. Masking runs on full-resolution pixels; marks are drawn after scaling so their labels keep today's size.
- The reply's `scale` is the scale actually applied (for example 1/3 for a 3840-wide output at `max_size` 1280), because `mcp` maps the agent's frame coordinates with it.
- No C capture helper and no held capture session.

Measured before planning (p620, Python 3.14.10, 2560x1440 random pixels, 5 runs):

- A per-plane 16-bit big-int box average: 106 ms, exact.
- A carry-free sum of quarter bytes (`bytes.translate` then four big-int adds): 42 ms, at most 3 levels below the exact mean, 1.5 on average. With a bias of 1 per byte the error stays within ±2. This is the approach step 1 takes.
- zlib level 1 on 1280x720 random pixels: 81 ms. That is the worst case: screen content compresses much faster, which step 3 measures.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 measured.md records capture versus the rest for screenshot, compare and wait settled | step 3: the table re-measured with tests/measure_capture.py after the change | pre-merge |
| O2 full-output screenshot capture_ms at or under 150 ms on this host | step 3: the re-measured table in measured.md | pre-merge |
| O3 masking unchanged on every capture | step 2: masking suites unchanged and a test that the downscaled path masks before it scales | pre-merge |
| O4 no capture session exists after this change | tests/test_capture_seam.py: grim runs once per call and nothing is held | pre-merge |
| O5 replies keep their shape and max_size is honoured | step 2: tests on reply keys, longest edge at or under max_size, scale equals the factor applied; step 3: OCR finds the same lines before and after | pre-merge |

## Steps

1. **`src/ai_mirror/image.py`: `downscale(img, factor)` (Codex).**
   - Takes the module's image form (8-byte `>II` header, then RGB) and an int `factor` ≥ 1.
   - Returns `w // factor` by `h // factor`. The cropped remainder columns and rows are dropped.
   - Factor 1 returns the input unchanged.
   - Even factors halve repeatedly. Odd factors above 1 use one f×f carry-free sum: translate each byte to `v // f²` and add f² big-int planes, plus a bias of `(f² - 1) // 2` per byte, never past 255.
   - `to_png(img, level=1)`: the zlib level becomes a parameter, default 1.
   - Tests in `tests/test_image.py`:
     - dimensions for factors 1, 2, 3 and 4 on odd sizes;
     - every output byte within ±2 of the exact mean for factor 2, and within f²/2 for factor 3, against a naive reference on a 37x23 random image;
     - flat colour stays exact for every factor;
     - one timing assertion is not added (CI hosts vary).
   - Verify by `PYTHONPATH=tests python3 -B -m unittest test_image`.
   Deps: none
   Traps: stdlib only; no numpy or PIL. The 42 ms prototype is in this plan's notes; a naive per-pixel loop is about 100 times slower.
   Skills: none

2. **`src/ai_mirror/control.py`: downscaled captures go through `downscale` (agy).**
   - `screenshot` (lines around 1817-1891):
     - When `scale < 1`, compute `factor = ceil(1 / scale)` and drop `-s` from grim's argv.
     - Always buffer as PPM (`-t ppm -`).
     - Mask with `mask.paint_ppm` on the unscaled pixels, then `image.downscale`, then `_marked_capture` on the scaled image, then `image.to_png`.
     - Report `scale = 1 / factor`.
     - When `scale ≥ 1`, keep today's argv and path.
   - `comparison_capture` (around 1941-1966):
     - Capture unscaled and mask, then downscale by `ceil(1 / scale)`.
     - Report that scale.
     - The `max_size` check after scaling stays.
   - `ocr.py` is untouched: its `-s 2` is an upscale.
   - Tests:
     - `test_capture_seam`: the downscaled argv has no `-s` and is still one `grim` per call; with `AI_MIRROR_TIMINGS` unset, the serialized reply keys are unchanged.
     - `test_capture_password` and `test_masking`: a password box painted at full resolution is still black after scaling, including a box narrower than the factor. Assert the order mask → scale with a recording stub.
     - `test_marks`: labels are drawn on the scaled image at scaled coordinates.
     - `test_window_capture` and `test_capture_comparison`: the longest edge is at or under `max_size` for 2560, 3840 and 1920 wide sources, and `scale` equals 1 / factor.
   - Verify by `PYTHONPATH=tests python3 -B -m unittest test_capture_seam test_capture_password test_masking test_marks test_window_capture test_capture_comparison` then `python3 -B -m unittest discover -s tests`.
   - Red: before the change, the new order test and the argv test fail.
   Deps: 1
   Traps:
   - Masking must never run on a scaled image whose boxes were computed for the unscaled one.
   - A box narrower than the factor still has to blacken its output pixels: paint before scaling, and assert the mean stays dark. A box that averages into grey is a leak, so the test asserts each covered output pixel is at most 64 per channel. If not, widen the painted box outward to the factor grid before scaling.
   - Guard: tests cannot reach the desktop; stub `_capture_timed`.
   Skills: none

3. **Live re-measurement, OCR comparison and docs (manager; owner-approved grant).**
   - Rerun `tests/measure_capture.py --window <scratch> --server <built ai-mirror>` with the same 30 calls per kind against the same scratch window.
   - Replace the stage-1 table in `measured.md` with before and after columns.
   - OCR comparison:
     - `ocr` on the same scratch window, before (master's build) and after.
     - The after set of lines must contain every before line; record both counts.
     - Also look at one downscaled screenshot by eye and record the path.
   - `docs/usage.md`: one sentence on `scale` being 1/n for downscaled captures.
   - Verify by the table showing full-output capture_ms at or under 150 ms, the OCR comparison recorded, and `nix flake check`, the builds and `nix run .#compositor-check` passing.
   - If the table misses 150 ms, stop and report to the owner with the numbers; do not tune past the plan.
   Deps: 2
   Traps: the window move switches the owner's view; refocus workspace 1 on DP-1; turn control off afterwards; scratch window only.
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

None yet.

## Evidence

## Review triage
- codex r1: 6 findings
- codex r1 F1 [blocker] masking then averaging turns a masked pixel's neighbours grey, and the 64 threshold accepts non-black => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F2 [blocker] the quarter-byte approximation cannot pass the flat-colour test or give the approved mean => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F3 [blocker] the 8 MiB read cap and the 3840 side limit reject unscaled captures => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F4 [blocker] reporting 1/factor while keeping the uncropped region makes input, marks and comparison transforms disagree => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F5 capture_ms would time grim alone while scaling and encoding moved outside it => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
- codex r1 F6 the OCR comparison ran ocr's own upscaled capture, not the changed screenshots => fixed (spec/2026-12-18-150-frame-reuse-stage2.md)
