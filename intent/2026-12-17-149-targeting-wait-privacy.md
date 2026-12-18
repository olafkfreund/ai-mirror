---
status: approved
issue: 149
author: olafkfreund
---

# Intent: Agent targeting, event-driven wait and privacy masking

## Problem

Tier 1 (#146) made the gate and the readings trustworthy. Agents still
waste turns and fail in predictable ways:

- **Clicks are blind.** A screen-coordinate click does not know which window
  it lands on, so `[click, type]` into an unfocused window cannot run as one
  batch. The agent clicks, observes, then types.
- **Waiting is slow and narrow.** `wait` polls Hyprland every 50 ms
  (`wait.INTERVAL`), and it can wait only for windows, layers, workspaces
  and owner. It cannot wait for an accessibility element, some text, or the
  screen to settle.
- **Targets are pixels.** The agent turns a11y and OCR boxes into
  coordinates itself. Other tools number the elements on a screenshot and
  accept `click e7`.
- **Privacy is all-or-nothing.** One private window on screen refuses the
  whole screenshot, even when the agent needs a different window.
- **2FA and CAPTCHA end the session.** The only way to let the human act is
  `control off`, followed by a fresh request and consent.
- **Feedback is thin.** The human cannot see what the agent is about to
  click. `compare` says something changed, but not where, and not that
  nothing has changed for several clicks in a row.
- **a11y search is slow.** It walks the tree node by node, and it returns no
  label relations or caret position.

## Proposed outcome

- **O1.** A screen-coordinate click checks which window is under the point.
  It refuses a private window or a window other than the `--window` target.
  A batch of a click on an unfocused window followed by typing types into
  that window, with no observe step between.
- **O2.** While the event reader is connected, a window, layer, workspace,
  monitor or layout `wait` returns within one Hyprland event of the change.
  Without the reader it polls as today. `owner` is not a Hyprland event, so
  it keeps polling.
- **O3.** Before each pointer action, the always-mapped frame outlines the
  target for a moment the human can see. No new surface is mapped (#78).
- **O4.** A screenshot can return numbered marks (from a11y and OCR) with an
  annotated image. `input` accepts a mark from that frame, and refuses a
  mark from an older frame.
- **O5.** A screenshot with a private window visible returns the image with
  that window blacked out, and no private title. When masking cannot be
  proven safe, for example because a window moved during the capture, the
  screenshot is refused as today.
- **O6.** `wait` can wait for an accessibility element (role and name), for
  OCR text, or for the screen to settle, each with a deadline.
- **O7.** `a11y_find` is measurably faster on a reference app, and nodes
  carry `labelled_by`, the caret offset and their states.
- **O8.** An agent can hand control to the human for one step (2FA,
  CAPTCHA). Agent input is refused while the human acts. The human hands
  control back from the dialog, and the agent resumes without a new consent
  request, under a new generation.
- **O9.** `compare` returns the box that changed and how many comparisons in
  a row found no change.
- **O10.** The `plugin/AgentOverlay.qml` comment names `baseline_surfaces`,
  not `baseline_layers`.

## Affected users and systems

- **People:** the owner at the desk (sees highlights, answers handoffs), and
  agents using the MCP server or the CLI.
- **Code:**
  - `src/ai_mirror/{wait,events,control,input,api,mcp,a11y,ocr,privacy,host}.py`
  - `plugin/AgentOverlay.qml`, `plugin/AgentConfirmDialog.qml`,
    `plugin/ConfirmKeys.js`
  - `docs/usage.md` and tests
- **Hosts:** the owner's Hyprland desktop, and the compositor check VM.
- Related, out of scope here:
  - #143 (a display-only `point` tool in a second surface, cross-repo);
  - #145 (bounded watch through Nixi, cross-repo).

## Constraints

- **Gate invariants hold** (AGENTS.md): owner, holder, generation and
  instance gate every mutation, and `run_batch` rechecks before every line.
  A handoff must never let agent input through while the human holds the
  desktop.
- **No new surface at grant time** (#78). The highlight draws on the
  existing frame.
- **Masking fails closed.** Any doubt about where a private window was
  during the capture means refusal, not a partial mask.
- **Code:** stdlib Python plus PyGObject for a11y, with no new
  dependencies. Tests cannot reach the desktop.
- **Branching:** this branch is cut from `fix/146-review-hardening` (#147,
  not yet merged). It is rebased onto master after #147 merges.

## Open questions

Settled at approval (2026-12-17): the owner took every recommendation below.

1. **One PR or two?** Recommendation: two PRs under this one intent.
   - A: O1–O4, O6, O7, O9 and O10.
   - B: O5 and O8. These are the security-sensitive pair: they change what
     the gate and the privacy refusal allow.
2. **Handoff semantics (O8):** keep the grant paused (same holder,
   generation bumps on resume) or end it and require a fresh consent?
   Recommendation: paused grant with a hard time limit. The human resumes
   with the dialog's existing key rule, or ends the grant with
   `control off`.
3. **Masking method (O5):** black out by decoding grim's PNG with stdlib
   `zlib` and painting rectangles, or capture the screen minus the private
   windows region by region? Recommendation: decode and paint. It is one
   capture, so there is one consistent frame to check against events. The
   spec settles the details.
4. **O7 target:** what speed-up counts? Recommendation: the median of 20
   `a11y_find` runs on gnome-text-editor and the dedicated Chromium, before
   and after, recorded in `measured.md`, with no fixed threshold.
