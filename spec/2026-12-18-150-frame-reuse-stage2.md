---
status: approved
issue: 150
intent: intent/2026-12-18-150-frame-reuse.md
---

# Spec revision: frame reuse, stage 2

## What stage 1 measured

p620, Hyprland 0.57.0, 2560x1440 outputs, 2026-12-18 (`src/ai_mirror/measured.md`):

- Every call kind crossed the 0.30 gate: grim is 57-88% of each call.
- A full-output screenshot spends about 300 ms in grim and 40 ms elsewhere.

Breaking grim's time down on the same output (15 runs each, discarded to /dev/null):

| grim argv | median |
|---|---:|
| `-g <DP-1> -t ppm` (unscaled raw pixels) | 66 ms |
| `-g <DP-1> -l 0` (unscaled, PNG stored) | 63 ms |
| `-g <DP-1> -s 0.5 -t ppm` (scaled raw) | 257 ms |
| `-g <DP-1> -s 0.5` (what the server runs today, PNG level 6) | 715 ms under load, about 300 ms in the timed run |

So the grab itself is about 65 ms. grim's software scaling costs about 190 ms, and its PNG compression the rest. A capture helper (the approved stage-2 design) could only save part of the 65 ms.

## Design (proposed)

Replace the approved C capture helper with a change to how the server asks grim for pixels:

- Every capture asks grim for unscaled PPM: `-t ppm -`, with no `-s` and no `-l`.
- The server scales and encodes in `image.py`:
  - integer-factor downscaling by an exact box average (owner decision 2026-12-18): each output pixel is the rounded mean, `(sum + f²//2) // f²`, of its f×f block, in stdlib. Measured (p620, Python 3.14): 83 ms for 2560x1440 at factor 2 and 129 ms for 3840x2160 at factor 3, bit-exact against the reference on random pixels. The method sums quotient and remainder planes separately (`bytes.translate`, then big-int adds that cannot carry between bytes);
  - non-integer factors use the next integer factor up, which keeps the longest edge at or under `max_size`;
  - `to_png` uses zlib level 1.
- Masking, the before/after checks and the capture-event refusals keep their order. They already run on PPM in the masked path; this makes the unmasked path the same path.
- Expected cost: grab about 65 ms, scaling 83 ms, encoding and copies 20-80 ms, so about 170-230 ms against about 300 ms today. The 150 ms target of the first revision is not reachable with an exact mean in stdlib (owner decision 2026-12-19: keep the exact mean, change the target).
- Masks expand outward to whole f×f blocks before scaling, so every output pixel a mask touches stays exactly black. The repaint after marks stays.
- Raw reads get a cap sized from the requested area (width × height × 3 plus the header) instead of the fixed 8 MiB, and the raw side limit applies to the output, not the source.
- One transform maps image pixels to the layout for input, marks and comparison boxes: the captured region is cropped to whole blocks before scaling, so `extent = factor × image size` exactly and `scale = 1 / factor` is true.
- The `AI_MIRROR_TIMINGS` seam measures the whole interval from the start of grim to the encoded PNG (`capture_ms` keeps grim alone beside it), and `tests/measure_capture.py` proves the target: that interval for a full-output screenshot is at least 30% below today's equivalent interval on this host, on representative screen content.

## Alternatives rejected

- **The approved stage-2 C helper** (`ai-mirror-capture`, image-copy-capture sessions): a new binary with its own lifetime and privacy rules, to save at most about 50 ms of a 300 ms call. Kept as a later option if the grab itself ever dominates.
- **grim `-l 0` or `-l 1`**: `-l 1` still pays the scaling. `-l 0` with a scale pays the scaling and makes a 3.7 MB PNG.

## Risks

- **Image quality.** A box average is close to grim's filtered scaling for 2x, but the next integer factor up can make an image smaller than today's (a 1.5x reduction becomes 2x). Verification compares OCR on the same window before and after; a drop fails the change.
- **Region zoom (`-s` up to 4 for small regions) stays on grim.** Upscaling is not touched.
- **Memory.** An unscaled 2560x1440 PPM is 11 MB per capture, held only until it is encoded.

## Verification

- O2: re-measured table in `measured.md`: full-output capture-through-PNG at least 30% below today's, end to end, on the same scratch window.
- O3: masking suites unchanged; a new test that the unmasked path now goes through `read_ppm`, then mask, then scale, then encode.
- O5: replies keep their shape; `max_size` is still honoured (longest edge at or under it).
- OCR quality: tesseract on the actual before and after screenshot PNGs of a fixed scene, including a non-integer requested reduction, finds the same lines.

## Decisions

- Owner, 2026-12-18: the in-process path instead of the approved C capture helper.
- Owner, 2026-12-18: box average, not nearest-neighbour.
- Owner, 2026-12-19: exact mean; the target becomes at least 30% faster end to end, not 150 ms.

## Open questions

None.
