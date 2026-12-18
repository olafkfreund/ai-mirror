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
  - integer-factor downscaling by a box average (owner decision 2026-12-18), in stdlib: each output pixel is the mean of its factor x factor block. Nearest-neighbour slicing costs about 7 ms for 2560x1440 to 1280x720; the box average about 4 times that;
  - non-integer factors use the next integer factor up, which keeps the longest edge at or under `max_size`;
  - `to_png` uses zlib level 1.
- Masking, the before/after checks and the capture-event refusals keep their order. They already run on PPM in the masked path; this makes the unmasked path the same path.
- Expected cost: a full-output screenshot drops from about 300 ms to about 100-140 ms. `compare` and the settled probe already use PPM, so they gain only the dropped scaling.
- The `AI_MIRROR_TIMINGS` seam and `tests/measure_capture.py` prove it: the same table, re-measured, must show capture_ms for full outputs at or under 150 ms on this host.

## Alternatives rejected

- **The approved stage-2 C helper** (`ai-mirror-capture`, image-copy-capture sessions): a new binary with its own lifetime and privacy rules, to save at most about 50 ms of a 300 ms call. Kept as a later option if the grab itself ever dominates.
- **grim `-l 0` or `-l 1`**: `-l 1` still pays the scaling. `-l 0` with a scale pays the scaling and makes a 3.7 MB PNG.

## Risks

- **Image quality.** A box average is close to grim's filtered scaling for 2x, but the next integer factor up can make an image smaller than today's (a 1.5x reduction becomes 2x). Verification compares OCR on the same window before and after; a drop fails the change.
- **Region zoom (`-s` up to 4 for small regions) stays on grim.** Upscaling is not touched.
- **Memory.** An unscaled 2560x1440 PPM is 11 MB per capture, held only until it is encoded.

## Verification

- O2: re-measured table in `measured.md`, full-output capture_ms at or under 150 ms.
- O3: masking suites unchanged; a new test that the unmasked path now goes through `read_ppm`, then mask, then scale, then encode.
- O5: replies keep their shape; `max_size` is still honoured (longest edge at or under it).
- OCR quality: `ocr` on a fixed scratch window finds the same lines before and after.

## Decisions

- Owner, 2026-12-18: the in-process path instead of the approved C capture helper.
- Owner, 2026-12-18: box average, not nearest-neighbour.

## Open questions

None.
