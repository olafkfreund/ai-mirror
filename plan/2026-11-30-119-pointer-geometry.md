---
status: approved
issue: 119
spec: spec/2026-11-30-119-pointer-geometry.md
coders:
  1: "codex — validate signed coordinates once in the input path"
  2: "codex — tie frames and helpers to the layout they used"
  3: "codex — keep a running batch tied to valid geometry"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Validate pointer input against current layout and target

Keep signed Hyprland logical coordinates end to end for screenshots, OCR and direct input. Translate to bounded, nonnegative helper-relative coordinates only at delivery. Reject gaps, stale layouts, moved targets and ambiguous window-only frames. Preserve partial-batch reporting and held-input cleanup.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Validate signed coordinates once in the input path.** In input.py around point and encode (lines 41 and 81), validate signed integers for every coordinate while retaining frame bounds in mcp.py from_frame (line 206). In host.py around monitors/layout_box (lines 77–109), derive a deterministic snapshot including output IDs, rectangles, scale and transform. In control.py around Helper.start and run_batch (lines 581 and 874), validate points against actual output rectangles, rejecting gaps and right/bottom edges. Translate by the stored origin and bound coordinates and extent before the C command. In ai_mirror_input.c around absolute pointer parsing (line 236), enforce the helper's extent and integer bounds as well. Test all coordinate-bearing action types and raw helper rejection with synthetic values.
   Verify with `python3 -m unittest tests.test_invariants tests.test_verified_input`.
   Trap. Do not coerce booleans or floats to layout integers.
2. **Tie frames and helpers to the layout they used.** In control.py screenshot and comparison_capture (lines 981 and 1068) and mcp.py _frame_content/from_frame (lines 146 and 206), hold internal layout/instance identity and window stableId, rectangle and visibility with each frame. Compare pre/post capture snapshots and refuse unstable frames. Before coordinate input, compare the current layout and the captured target. For window-only frames, reject overlap or a layer where current facts cannot prove an unambiguous pointer target and refer to an output capture. Preserve view-only semantics and ordinary frame and OCR metadata. Use visible-workspace and privacy coverage logic already in control.py and privacy.py. Extend host.layers only if the compositor gives trustworthy geometry. Test that an old frame never becomes usable when an address is reused.
   Verify with `python3 -m unittest tests.test_window_capture tests.test_capture_comparison`.
   Trap. Maintain scope for covered, hidden and view-only captures.
3. **Keep a running batch tied to valid geometry.** In control.py run_batch and Helper.start, compare cached layout with the current layout before creating or using the helper. Check layout or target changes during a drag or before a button edge so further input cannot use stale extent. Cancel and report partial progress rather than restarting mid-drag. A later valid call can restart a helper against the new extent after releasing holds. Measure IPC query count and drag timing in the fixture so checks stay proportional. Update tests/test_verified_input.py, tests/test_window_capture.py, AGENTS.md and docs/usage.md for signed global input, gaps and stale-frame recovery.
   Verify with `nix run .#compositor-check`.
   Trap. Cancel held input before reporting partial delivery.

## Implementation boundaries

- Every action supplying absolute coordinates uses signed logical points, including a scroll anchor or optional move on a button action. Scroll deltas retain their existing relative meaning. Reject booleans, floats and out-of-range integers. Bounds are half-open in the rectangle and helper: `0 <= coordinate < extent`. Reject overflowing C input before converting it, and test negative, edge, gapped and overflow values at both boundaries.

- Check target geometry and ambiguity at admission and before button-down. After a drag starts, intentional target movement does not invalidate it. Check output generation or the layout snapshot before every button edge and before each subsequent motion, using the existing monitor event signal as an invalidation hint where reliable. Fall back to live revalidation if event state is absent. Release held buttons and modifiers immediately on cancellation. Verify unstable capture, occlusion guidance and release during hotplug in the fixture.

- At the seam shared with #120, check authority before sampling or reporting geometry, then refresh only after valid admission. Measure diagnostic query count and drag latency with and without the event path before release.

## Tests

The first implementation uses live layout validation because the existing
event recorder does not establish delivery of every scale, transform, and
position change. The helper's `make check` exercises its raw coordinate
parser in the Nix build without creating a Wayland device. Synthetic
Python regressions cover gaps, target replacement and held-button
cancellation. Real output placement and drag latency remain acceptance
checks for #117's isolated compositor.

Run the Python suite and nix flake check. Exercise #117's layout fixture with negative origins, a gapped multi-output layout, mixed/fractional scale, rotation, a moved window, an overlay and hotplug during a batch. Assert final pointer position and compare representative drag time before and after.

## Rollback

Stop any active input before reverting the frame and helper changes together. Reconnect the MCP client to discard cached frames.

## Deviations

Measure live layout validation with the isolated mixed-output fixture. The
first implementation took 2.34 seconds for a warmed 32-point drag versus
70 ms on the baseline. A paired test traced most of that cost to starting
`hyprctl` for each read. Step 3 now reads the selected instance's existing
socket with the fixed `j/monitors` query and a bounded response. It uses the
existing CLI resolver when the instance socket has disappeared. Layout
validation still runs before every pointer command.

Five warmed 32-point drags on the combined build with the direct read had
a median of 339 ms with zero `hyprctl` calls. The guest still rejected
gap coordinates, old frames after hotplug, moved windows and covering
layers. Real output removal during a drag stopped delivery at 4 of 35
lines and the fixture registered the held button's release.
