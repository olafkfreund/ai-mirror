---
status: draft
issue: 146
author: olafkfreund
---

# Intent: Review hardening for privacy, the helper protocol and a11y targeting

## Problem

On 2026-12-17, Fable, Codex and agy each reviewed the code independently. None found a way around the ownership gate. They did find defects that leak private content, send input to the wrong place, or let the agent and helper fall out of step:

- **Privacy.** The private-window check runs on titles already cut to 240 characters, so a marker past that point is lost. `windows` returns private titles in full. `screencastv2` events and `windowtitlev2` events for windows of unknown class pass through unredacted. A private window that opens during a capture is not caught, because the check runs only before `grim`.
- **Wrong target.** `ocr(window=…)` reads the window's screen rectangle, so an overlapping panel can supply the text. Inherited `WAYLAND_DISPLAY` is never checked against the selected Hyprland instance, so queries can inspect one session while capture and input reach another. a11y bounds are reported in toolkit coordinates that can be window-relative, so they cannot anchor a click. `a11y_act` does not notice when a node id now points at a different element.
- **Helper protocol.** After an ack timeout the next command reads the late ack as its own, so an `ERR` can be reported as `OK`. Every Unicode `type` leaks a serialized keymap in the C helper. Closed layers are tracked by namespace, so unplugging a monitor refuses all typing for the rest of the grant.
- **Cost and stalls.** Each typed line starts about three `hyprctl` processes. An a11y walk has no deadline, so one hung app blocks the serial server, including a queued `control off`.
- **Agent friction.** Explicit float requests read the state and then toggle it, so a concurrent change inverts the result. The dedicated browser starts without renderer accessibility. Agents poll `status` while the human answers the dialog. A multi-line `type` hits the 64-line cap. A drag is one jump. A batch cannot pause. A small region cannot be zoomed past 1×. A clipboard read accepts any MIME type, and a failed read looks the same as an empty one.

## Proposed outcome

- **O1.** No content of a private window reaches the agent through `windows`, `events`, `screenshot` or `ocr`. This holds when the marker is past character 240, and when the window opens during a capture.
- **O2.** Capture, OCR and input refuse to run when `WAYLAND_DISPLAY` does not belong to the selected Hyprland instance.
- **O3.** `ocr(window=…)` returns only text drawn by that window, even when another surface overlaps it.
- **O4.** After a helper ack timeout, no later command reports another command's result. Repeated Unicode typing does not grow the helper's memory. Closing one output's layers does not refuse typing on the others.
- **O5.** The checks on every input line start no `hyprctl` process.
- **O6.** a11y bounds are global desktop coordinates that `input` accepts. `a11y_act` refuses a node whose role or name changed since it was returned. An a11y walk ends within its deadline and can be cancelled.
- **O7.** These agent-facing fixes each work as described:
  - `window float` with `enabled` set lands in that state;
  - the dedicated browser exposes its document to a11y;
  - `wait` can block until the owner changes;
  - `launch` reports the windows it opened;
  - `input` supports a bounded `pause`, multi-line text up to the byte limit, a stepped drag, and a zoom above 1× on small regions;
  - a clipboard read returns text only, within the size bound, and reports a failed read as an error.
- **O8.** The existing tests, `nix flake check` and the isolated compositor check pass, and every invariant in AGENTS.md still holds.

## Affected users and systems

- Agents using the MCP server and the CLI.
- The person at the desktop, whose private windows and input are at stake.
- Modules: `host.py`, `events.py`, `control.py`, `api.py`, `mcp.py`, `ocr.py`, `a11y.py`, `input.py`, `wait.py`, `browser.py`, and `ai_mirror_input.c`.
- No hosts are deployed. Rollout follows the next release.

## Constraints

- AGENTS.md invariants hold unchanged:
  - tests cannot reach the desktop;
  - owner, holder, generation and instance gate every mutation;
  - `run_batch` rechecks before every helper line;
  - revocation is published before signalling;
  - no free-form string reaches `hyprctl dispatch`;
  - nothing inherits MCP stdout.
- Use the standard library only, with no new dependencies. A new tool or tool field follows the repo recipe: `api.run`, `mcp.TOOLS`, CLI and a test. `audit` stays CLI-only.
- Each behaviour fix comes with a regression test in `tests/` that failed before the fix.
- One PR, as the owner asked. Tier 2 and 3 items from the review get their own issues: event-driven `wait`, click hit-test, set-of-marks screenshots, target highlight, masking instead of refusing, and scoped consent.

## Open questions

1. **`launch`:** #54 already intended `launch` to report its window, but the review says the MCP path returns before the window exists. The spec confirms which behaviour is current and narrows this item to the gap.
2. **Socket reads:** reading the socket directly changes how a compositor restart in the middle of a batch is detected. The spec keeps the existing restart and stale-signature handling (#81). Confirm that this item belongs in this PR rather than its own.
