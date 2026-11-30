---
status: draft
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
2. **Tie frames and helpers to the layout they used.** In control.py screenshot and comparison_capture (lines 981 and 1068) and mcp.py _frame_content/from_frame (lines 146 and 206), hold internal layout/instance identity and window stableId, rectangle and visibility with each frame. Compare pre/post capture snapshots and refuse unstable frames. Before coordinate input, compare the current layout and the captured target. For window-only frames, reject overlap or a layer where current facts cannot prove an unambiguous pointer target and refer to an output capture. Preserve view-only semantics and ordinary frame and OCR metadata. Use visible-workspace and privacy coverage logic already in control.py and privacy.py. Extend host.layers only if the compositor gives trustworthy geometry. Test that an old frame never becomes usable when an address is reused.
3. **Keep a running batch tied to valid geometry.** In control.py run_batch and Helper.start, compare cached layout with the current layout before creating or using the helper. Check layout or target changes during a drag or before a button edge so further input cannot use stale extent. Cancel and report partial progress rather than restarting mid-drag. A later valid call can restart a helper against the new extent after releasing holds. Measure IPC query count and drag timing in the fixture so checks stay proportional. Update tests/test_verified_input.py, tests/test_window_capture.py, AGENTS.md and docs/usage.md for signed global input, gaps and stale-frame recovery.

## Tests

Run the Python suite and nix flake check. Exercise #117's layout fixture with negative origins, a gapped multi-output layout, mixed/fractional scale, rotation, a moved window, an overlay and hotplug during a batch. Assert final pointer position and compare representative drag time before and after.

## Rollback

Stop any active input before reverting the frame and helper changes together. Reconnect the MCP client to discard cached frames.
