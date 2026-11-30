---
status: approved
issue: 119
intent: intent/2026-11-30-119-pointer-geometry.md
---

# Current pointer targets on signed desktop layouts

## Design

Keep screenshot and OCR coordinates in Hyprland logical space. Accept signed integer global coordinates in `input.py`. Validate all supplied point and drag positions against the current output rectangles, then translate them to nonnegative helper coordinates just before sending. Bound helper values before they reach its C parser. Preserve partial-batch reporting and key/button release on failure.

Record the relevant output layout, compositor instance, and window identity and geometry alongside MCP frames. Reject stale layout or a moved, hidden, or ambiguous target before pointer input. A window-only image lacks overlays. Require an unambiguous live target at the point, or tell the caller to take a full-output frame. Apply the existing conservative coverage rule where a compositor query cannot establish a click target. Preserve frame-coordinate bounds. Restart the helper on an extent change only after canceling held input. Check for changes during a batch at points where further input would use the old mapping.

## Alternatives rejected

Clamping negative or off-screen points to an edge risks clicking a different control. A time-to-live alone cannot catch an immediate window move or dock event.

## Risks

Checking live topology at every point can add IPC latency. Keep queries proportional to the batch and measure representative drags. Window and layer state can still change between validation and compositor dispatch.

## Verification

Test signed origins, gaps, right and bottom bounds, scaled images, rotated and mixed-scale outputs, moved windows, layer overlays, and topology change during an input batch. Verify the mapping and refusal paths on the compositor fixture. Update the coordinate invariant in AGENTS.md and document stable coordinate semantics.
