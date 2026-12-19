---
status: draft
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
- **Timing.** The seam reports `through_png_ms`, from grim's start to the encoded PNG, next to `capture_ms`, which stays grim alone. The target is that interval for a full output at least 30% below today's equivalent.
  - Today's equivalent is master's `capture_ms` for an unbuffered full-output screenshot, where grim itself writes the PNG.
- **Unchanged:** upscaling (region zoom up to 4, OCR's `SCALE = 2`) stays on grim. No C helper, no held session.

Decided in this plan:
- **Pixel density.** The in-process path runs only when every output the area touches has `scale` 1 (`host.monitors()`), so raw pixels equal layout pixels. Otherwise the capture keeps today's `grim -s` path. Both p620 outputs are at scale 1.
- **Box-mean method.** Measured before planning (p620, Python 3.14.10, random pixels): 83 ms for 2560x1440 at factor 2 and 129 ms for 3840x2160 at factor 3, 0 mismatches against the reference in 3000 samples.
  - Translate each block plane to quotient and remainder bytes, then add the planes as big ints. That cannot carry, because the quotient sum is at most 252 per byte and the remainder sum at most f²(f²-1).
  - The remainder sum is mapped through a rounding table and added back.
- **Estimated cost:** grab about 65 ms, scaling 83 ms, encoding and copies 20-80 ms, so about 170-230 ms against about 300 ms today. A miss at step 3 goes back to the owner.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 measured.md records capture versus the rest for screenshot, compare and wait settled | step 3: the table re-measured with tests/measure_capture.py, capture_ms and through_png_ms per kind | pre-merge |
| O2 full-output capture-through-PNG at least 30% below today's on this host | step 3: through_png_ms after against master's capture_ms for the same unbuffered full-output screenshot, 30 calls each, same scratch window | pre-merge |
| O3 masking unchanged on every capture | step 2: every pixel a mask touches is exactly 0 in the decoded final PNG (screenshot and comparison, off-grid one-pixel box, a mark label crossing a mask edge); masking suites unchanged | pre-merge |
| O4 no capture session exists after this change | tests/test_capture_seam.py: grim runs once per call and nothing is held | pre-merge |
| O5 replies keep their shape and max_size is honoured | step 2: reply keys unchanged, longest edge at or under max_size, input, marks and comparison boxes map through one transform; step 3: tesseract finds the same lines on the before and after PNGs | pre-merge |

## Steps

1. **`src/ai_mirror/image.py`: exact `downscale`, level-1 PNG, bounded raw reads (Codex).**
   - `downscale(img, factor)`:
     - Takes the module's image form (8-byte `>II` header, then RGB) and an int `factor` ≥ 1, and returns `w // factor` × `h // factor`.
     - The caller crops to whole blocks first; a remainder here is dropped.
     - Factor 1 returns the input. Factors 2-8 use the quotient/remainder plane method above; anything larger is `ValueError`.
   - `to_png(img, level=1)`: the zlib level is a parameter, default 1.
   - `read_ppm(data, max_side=_MAX_SIDE)`: the side limit becomes a parameter. The caller of a raw capture passes the area's side and caps bytes separately.
   - Tests in `tests/test_image.py`:
     - Every output byte equals the reference `(sum + f²//2) // f²` for factors 1-4, on random 37x23 and 64x48 images and on mixed edge values (0, 1, 254, 255).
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
     - When `scale < 1` and every output in the area has `scale` 1:
       - set `factor = ceil(1 / scale)` (at most 8, else today's path);
       - crop `width` and `height` down to multiples of `factor`, keeping `x` and `y`;
       - capture with `-g` on the cropped rect and `-t ppm -`, with no `-s`.
     - Read with a byte cap of `w × h × 3 + 64` and `max_side` of the cropped area, not `_read_ppm`'s 8 MiB.
     - Order, all on the same cropped `area`:
       1. `paint_ppm(..., block=factor)` on the full-resolution pixels;
       2. `image.downscale`;
       3. `_marked_capture` on the scaled image;
       4. the existing repaint `paint_ppm(..., block=1)`;
       5. `image.to_png(..., level=1)`.
     - The reply's `scale` is `1 / factor`, and its region is the cropped area. The frame stored for input uses that region, so `mcp.py:378`'s `round(value * extent / pixels)` is exact.
     - Otherwise (`scale ≥ 1`, or an output at another scale) the argv and path are unchanged.
   - `control.comparison_capture`, around `control.py:2005-2030`: the same crop, raw capture, block-expanded mask and downscale. `scale` is `1 / factor` and the region is cropped. `mcp._global_box` (`mcp.py:297`) maps through it.
   - **Timings.** `screenshot` and `comparison_capture` append to a new `control.THROUGH_PNG_TIMINGS` ContextVar: the interval from just before grim starts to the encoded PNG bytes. `mcp.call_tool` adds `through_png_ms` beside `capture_ms` when `AI_MIRROR_TIMINGS=1`, and nothing otherwise.
   - Tests:
     - `test_masking`: `block` rounding outward, including a one-pixel box off the block grid.
     - `test_capture_password`: decode the final PNG and assert every output pixel a mask intersects is exactly 0, for screenshot and comparison. Include a one-pixel off-grid box, and a mark label drawn across a mask edge (`test_marks`).
     - `test_capture_seam`: the downscaled argv has `-t ppm -` and no `-s`, one grim per call; replies are byte-identical with `AI_MIRROR_TIMINGS` unset; `through_png_ms` appears only with it set.
     - `test_window_capture` and `test_capture_comparison`:
       - for 2560, 3840 and 1921 wide sources, the longest edge is at or under `max_size`, `scale == 1/factor`, and the region is cropped;
       - an input at image x maps to region x + factor·x, checked at an odd extent and a nonzero origin;
       - a thin region whose short side is below the factor still returns at least one pixel or is refused cleanly;
       - an output at scale 2 keeps today's argv.
   - Verify by `PYTHONPATH=tests python3 -B -m unittest test_masking test_capture_password test_marks test_capture_seam test_window_capture test_capture_comparison`, then `python3 -B -m unittest discover -s tests`.
   - Red: before the change, the final-PNG exact-black test with a one-pixel off-grid box and the argv test fail.
   Deps: 1
   Traps:
   - Masks are computed in global layout coordinates. Paint them on the cropped area, never on the uncropped one.
   - Guard: tests cannot reach the desktop; stub `_capture_timed`.
   - Nothing may inherit MCP stdout.
   Skills: none

3. **Live re-measurement, OCR on the real PNGs, docs (manager; owner-approved grant).**
   - **Baseline** (master's build): `tests/measure_capture.py --window <scratch> --server <master ai-mirror>`, 30 unbuffered full-output screenshots, recording `capture_ms`.
   - **After** (this branch): the same script and window, recording `capture_ms` and `through_png_ms` for every kind.
   - `measure_capture.py` gains a `--baseline <file>` comparison and the 30% gate. Its self-test covers the gate and refuses a decision with missing samples, as stage 1 does.
   - **OCR.** Save one before and one after screenshot PNG of the same fixed scratch scene, full output and a 1.5x requested reduction. Run tesseract on each and record that the after lines contain the before lines. Record both paths.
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
