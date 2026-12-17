---
status: approved
issue: 149
intent: intent/2026-12-17-149-targeting-wait-privacy.md
---

# Spec: Agent targeting, event-driven wait and privacy masking

Two PRs under one intent (settled at intent approval):

- **PR A:** O1, O2, O3, O4, O6, O7, O9 and O10.
- **PR B:** O5 and O8, the security-sensitive pair. B starts only after A
  merges.

## Design

### Shared: `src/ai_mirror/image.py` (new, stdlib only)

O4, O5 and O9 need pixels.

- **Capture format.** grim writes binary PPM with `-t ppm`. The module
  parses it (`P6`, width, height, 255, RGB bytes).
- **Operations:**
  - fill a rectangle black;
  - outline a rectangle;
  - draw a short label from a built-in 3×5 digit and letter bitmap, scaled
    ×3 (characters `e0-9` only);
  - the changed bounding box between two images of the same size, on an
    8 px block grid;
  - encode PNG: an IHDR chunk, one IDAT compressed with `zlib`, filter 0 on
    every row, and CRCs from `zlib.crc32`.
- **Used by:** `control.screenshot` (when it masks or marks) and
  `mcp.compare_capture`. Plain captures keep grim's PNG and pay nothing.
- **Size bound:** the largest output, 3840×2160×3, is 24 MiB of RGB. That
  is acceptable for one call. A capture bigger than that is refused with
  `invalid`.

### O1: hit-test clicks; click then type into an unfocused window

*Revised after codex r1 F2 and F3.*

- **`host.windows()` rows gain `pinned`.** A pinned floating window counts
  as floating on every workspace of its monitor.
- **`host.window_at(x, y, windows, layers)`** returns `(address | None,
  reason)` over visible workspaces. Each rule fails closed:
  1. **Any layer containing the point** gives `covered`. Layers report no
     input region, so one that contains the point is assumed to take the
     click. The baseline is no exemption: a bar is a baseline surface that
     takes clicks.
     - The only exemption is ai-mirror's own frame
       (`omarchy-ai-mirror-frame`), whose input region is empty by
       construction.
     - Background and Bottom layers sit under windows and are ignored.
  2. **A window with missing or zero geometry** on that monitor gives
     `ambiguous`.
  3. **A fullscreen window on that monitor** wins only when no floating or
     pinned window contains the point. Otherwise `ambiguous`.
  4. **Else exactly one floating or pinned window** containing the point
     wins. Two or more give `ambiguous`.
  5. **Else the tiled window** containing the point. None gives
     `no_window`.
- **Private hits are always refused** (`sensitive`), with or without
  `--window`, as the intent says.
- **Which point is checked:**
  - an `M` line is checked at its own coordinates;
  - a `B` or `S` line is checked at the cursor's actual position, read just
    before the line (`cursorpos` over the IPC socket). The human may have
    moved the pointer.
- **Targeted batches (`--window W`, W a window address):**
  - a pointer line is admitted when the hit is W, even if W is unfocused;
  - any other hit gives `wrong_target`, carrying the reason.
- **Layer-address targets** (#146 step 4) keep today's rules unchanged.
- **Untargeted batches:** a private hit refuses. Any other result is
  returned as `hit` and the click proceeds, so existing untargeted use keeps
  working under the owner gate.
- **Focus wait.** Before the first keyboard line after a click, focus is
  polled every 25 ms for up to 500 ms to reach W, else `wrong_target`.
- **Full recheck after any pause.** After the focus wait, and after O3's
  pause, the whole per-line check runs again before the line is sent:
  - cancellation;
  - `_require_target`;
  - the layout and frame check;
  - the hit-test, for pointer lines;
  - `require_agent`, last.
  Any failure sends `C`, as today.

### O2: event-driven `wait`

*Revised after codex r1 F5.*

- **`events.Recorder`** gains a `threading.Condition` over its lock.
  - `add`, `gap` and `clear` call `notify_all`.
  - `clear` increments an `epoch` counter.
  - New `snapshot() -> (seq, epoch)` and `wait_for(snapshot, timeout) ->
    bool`. It returns as soon as `seq` or `epoch` differs from the snapshot,
    or when the timeout passes.
- **`wait.until`, for `window_class`, `window_title`, `workspace`,
  `monitor`, `layout` and `layer`:**
  1. Take `snapshot()` *before* checking the prerequisite. An event during
     the check is therefore never lost.
  2. Check the prerequisite, outside the lock. If it holds, return
     confirmed. A prerequisite that already holds produces no event.
  3. If this server's agent holds control, `events.RUNNING` is true and
     `caught_up(min(0.25, remaining))` is true: block in `wait_for` for
     `min(0.5, remaining)`. Otherwise sleep `INTERVAL`, as the poll does
     today.
  4. After waking, check cancellation, then eligibility again (grant held,
     reader running). Then go back to step 1.
- **`owner`** always polls. It changes in the state file, not in Hyprland.
- **Result:** the reply carries `via: events` when any wait in it blocked on
  the recorder, `poll` otherwise.

### O3: target highlight on the frame

- **Writer.** Before the first pointer line of each new target (more than
  8 px from the last), `run_batch` atomically writes
  `$XDG_RUNTIME_DIR/ai-mirror/target.json`:
  `{"generation", "box": [x,y,w,h], "until": <epoch + 0.6>}`.
  - The box is global: the hit window's rect, or a 24 px square centred on
    a bare point.
- **Pause.** Then 120 ms passes, and the full per-line recheck from O1 runs
  before the line is sent.
- **Reader.** `AgentOverlay.qml` adds a `FileView` on `target.json`. Each
  per-screen frame `PanelWindow` draws one more `Rectangle`:
  - at `box` minus the screen's `x`, `y`;
  - visible while `root.agent`, the generation matches `controlState`, and
    `Date.now()/1000 < until`;
  - hidden by a `Timer` at `until`.
  - No new surface, and the mask is unchanged (`Region {}`), which keeps
    #78 intact.
- **Turning it off.** The observation policy key `highlight` (default on)
  turns off both the write and the pause.

### O4: numbered marks on screenshots

*Revised after codex r1 F6.*

- **Request.** `screenshot` takes `marks: true | "ocr"`.
- **a11y marks** come from a bounded, read-only `a11y.find` over the
  captured area:
  - roles: push button, button, toggle button, check box, radio button,
    link, entry, text, combo box, menu item, page tab, list item, slider,
    spin button;
  - only nodes with global bounds (no `bounds_space`), at least 50% inside
    the capture, in a window that is visible and not private;
  - numbered `e1…eN` in reading order (top, then left), at most 200.
  - Names are capped at 80 characters, and they are data.
- **`"ocr"`** adds OCR lines from windows that produced no a11y marks, under
  OCR's own privacy rules.
- **Image.** The capture is PPM, read into memory through a pipe. The marks
  are drawn through `image.py`, scaled by the capture's factor, and the
  result is encoded as PNG to `dest`.
- **Stored per mark** in `FRAMES[frame]['marks']`: `box` (global), the
  window `address`, `role` and `name`.
- **Input.** A mark is used through the existing top-level `frame` path:
  `input {frame: F, actions: [{"type": "click", "mark": "e7"}]}`.
  `from_frame` then applies its view-only, generation and layout checks.
  - A `frame` inside an action is rejected (`invalid`).
  - A batch mixing marks with pixel coordinates is allowed.
  - Mark centres are already global, so they are not scaled again.
- **A mark is refused** (`stale_frame`) when:
  - F is not this server's newest marked frame;
  - or its generation is not current;
  - or the hit-test at the mark's centre is not the mark's window. That
    covers a window that is covered, moved or gone.
  This applies with or without `--window`.

### O6: wait for an element, text, or a settled screen

*Revised after codex r1 F7.*

New `wait` predicates. Each is held to the observation policy and grant
rules of the tool it reuses, and each gets the remaining deadline.

- **`element: {role?, name?, app?}`.** At least one of `role` and `name` is
  required; `app` alone is `invalid`. It polls every 250 ms through
  `a11y.find(limit=1)`, under the same accessibility bus lifecycle as
  `a11y_find` (a bare read restores what it switched on).
- **`text: {query, region | window}`.** One OCR capture per poll, every
  500 ms.
- **`settled: {region | window, quiet_ms 200–3000}`.** PPM captures are
  compared through `image.changed_box`, and the wait is confirmed when
  nothing has changed for `quiet_ms`.
- **Errors.** `wait.poll` keeps turning unexpected exceptions into
  `unavailable`. A `MirrorError` whose code is `sensitive`, `not_owner`,
  `stale_generation` or `cancelled` is re-raised unchanged.
- **Bound.** `MAX_TIMEOUT` (30 s) bounds every wait.

### O7: faster a11y search, more metadata

- **Collection.** In `a11y.find`, for each application, try
  `Atspi.Collection.get_matches` with a `MatchRule` built from the role and
  states. Names are still matched in Python. Fall back to the walk when the
  app does not implement Collection (GTK4 does not), or when the rule
  cannot express the query.
- **Same guarantees.** The same deadline, `VISIT_CAP` and per-call
  `Atspi.set_timeout` apply.
- **Node metadata:**
  - `labelled_by`: the names of `LABELLED_BY` relation targets, at most 3;
  - `caret`: `Text.get_caret_offset` when the node has the Text interface;
  - the states already listed.
- **Measurement.** Median of 20 runs before and after, on gnome-text-editor
  and the dedicated Chromium, written to `measured.md`. There is no
  threshold. The win is reported, not gated.

### O9: `compare` says where, and how often nothing changed

*Revised after codex r1 F8.*

- **`control.comparison_capture`** reads grim's output as PPM over the
  existing stdout pipe. It keeps the byte cap, the timeout and the checks
  before and after capture, and it encodes PNG for the MCP response.
- **`COMPARISON`** keeps the previous PPM in memory, plus
  `unchanged_streak`.
- **Reply.** It adds `changed_box` (global: the frame's origin and scale
  are applied) and `unchanged_streak`. The streak resets whenever the
  baseline identity changes: target, geometry or grant.

### O10

Fix the `plugin/AgentOverlay.qml:108` comment: `baseline_surfaces`.

### O5 (PR B): mask private windows instead of refusing

*Revised after codex r1 F1.* Snapshots alone cannot prove where a window
was while grim sampled. Masking is therefore allowed only where the event
stream can rule out a change during the capture. Everywhere else the
screenshot is refused as today.

- **Proof needs an MCP grant.** Masking is offered only to an MCP server
  that holds control, with `events.RUNNING` and `caught_up()` true.
  CLI and ungranted captures refuse as today.
- **A window can be masked only if all of these hold:**
  - it is tiled;
  - it is not fullscreen;
  - it is not focused;
  - the cursor (`cursorpos`) is outside it;
  - its geometry is known.
  Tiled geometry changes only through layout events (open, close, move,
  float or fullscreen changes, workspace and monitor changes), which the
  recorder sees. A floating window can be dragged with no event, so a
  floating or pinned private window means refusal.
- **Capture sequence:**
  1. Check `maskable` and record the recorder snapshot.
  2. Run grim with `-t ppm -` into memory, through a pipe. The raw bytes
     never touch `dest` or any file.
  3. Check that the capture took at most 400 ms. Tooltips need a hover
     dwell longer than that.
  4. Check `maskable` again, then the events since the snapshot. Any of
     these during the capture means refusal (`sensitive`):
     `openwindow`, `closewindow`, `movewindow(v2)`, `changefloatingmode`,
     `fullscreen`, `activewindow(v2)`, `workspace(v2)`,
     `focusedmon(v2)`, `monitoradded(v2)`, `monitorremoved(v2)`, an
     `openlayer` over the area, or a gap.
  5. Fill each private rect black, padded 2 px. The rect is mapped through
     the capture's origin (including a negative one) and its scale factor.
  6. Encode PNG and write it to `dest`.
- **Reply.** It adds `masked: [{class: "<withheld>", box}]`, boxes only.
  Titles stay withheld (#146). The marks and OCR text in the same reply
  never come from a masked rect.
- **Residual risk:** an app that keeps a popup open after losing focus.
  Most toolkits dismiss popups when focus leaves. The risk is documented,
  and `mask_private: false` restores outright refusal.
- **Unchanged:** OCR, `compare` and `settled` keep refusing.

### O8 (PR B): hand off to the human and resume

*Revised after codex r1 F4.*

- **New `control` mode `handoff`.** Agent only, holding a grant, never for
  unattended grants (`invalid`).
  - `reason`: at most 120 characters, shown as plain text (QML
    `Text.PlainText`).
  - `limit`: 30–300 s, default 120.
- **Under the state lock:**
  - verify that the owner is `agent` for this holder and this instance;
  - write `owner: "handoff"`, `handoff: {id, reason, until}`, with a new
    random `id`;
  - keep the holder, the instance and `grant_id`, the identity the
    watchdog follows;
  - bump the generation.
  Then signal the PID-verified holders with live helpers for the old
  generation (SIGUSR1, then `C`), as revocation does: the generation is
  published before any signal.
- **`control resume --id <handoff id>`** is owner-only and CLI-only. It has
  no `mcp.SPECS` entry, and a test asserts the absence. Under the state
  lock it checks:
  - the owner is `handoff`, with the same `id`;
  - the holder is still alive (pid and birth time);
  - the same compositor instance;
  - `now < until`.
  Then it writes `owner: "agent"`, bumps the generation and refreshes the
  inactivity deadline.
  - A stale card answer (an old `id`), or a resume that races `off` or
    expiry, is refused with `stale_generation`.
- **Watchdog.** It follows the grant by `grant_id` rather than by
  generation, so it continues through `agent → handoff → agent`.
  - While the owner is `handoff`, the deadline is `handoff.until`.
  - After resume, the usual inactivity deadline applies.
  - Expiry, holder death or an instance change during the handoff revoke to
    `off` through the existing revocation path.
- **Competing requests.** `control agent` from another server while the
  owner is `handoff` is refused, as while `agent` holds it.
- **Dialog.** `AgentConfirmDialog.qml` shows a handoff card in a corner of
  each screen: "The agent asks you to: <reason>. Press A to give control
  back, Esc to end it."
  - It uses `ConfirmKeys.decide` unchanged.
  - The card takes keyboard focus only when clicked, so the human can type
    the 2FA code. It uses the urgent colour.
  - `A` runs `control resume --id`. Esc runs `control off`.
- **The agent** polls `status`, or waits with `owner: "handoff"`, until the
  owner is `agent` or `off`.

## Alternatives rejected

- **Pillow or another image library:** a new dependency, against the repo
  rule. PPM plus zlib covers every operation needed.
- **Masking floating windows using before and after snapshots:** Hyprland
  emits no event for a floating drag, so nothing proves the window held
  still (codex r1 F1).
- **Exempting baseline layers from the hit-test:** a bar is baseline and
  takes clicks (codex r1 F2).
- **Masking by capturing each non-private region separately:** several
  captures are several moments in time, with no single frame to check
  against events.
- **Hit-testing by moving the pointer and reading `activewindow`:** it
  moves the human's pointer, and it races focus-follows-mouse.
- **Guessing floating z-order from `focusHistoryID`:** wrong under
  `alterzorder` and pinned windows. Refusing `ambiguous` is honest.
- **A separate highlight surface:** a new surface at grant time breaks
  typing (#78). That is #143's territory, with its own design.
- **AT-SPI event push for `wait element`:** Tier 3 (#150). Polling at
  250 ms is enough here.
- **Handoff as `control off` then `control agent`:** a fresh consent
  request for every 2FA prompt. That is the problem this solves.
- **Keyboard-exclusive handoff card:** it would block typing the 2FA code.

## Risks

- **O1 ambiguity refusals.** Overlapping floating windows are refused even
  when the agent was right. Agents must raise or move a window first, and
  the error says so.
- **O3 slows pointer-heavy batches** by 120 ms per new target. The
  `highlight` policy turns it off.
- **O5 is narrow by design.** Floating private windows, CLI captures and
  any window event during the capture refuse. Residual risk: popups that
  survive losing focus.
- **O5 memory:** a full 4K capture as RGB is 24 MiB per call.
- **O8:** a handoff card the human never answers. The `limit` expiry ends
  the grant, and the agent sees `off`.
- **O8 dialog focus change.** A card that does not take focus could be
  missed. It uses the urgent colour and sits on every screen.
- **O7:** a Collection result could differ from the walk in order or
  coverage. Tests compare both on a fake tree, and live checks compare both
  on Chromium.
- **Hosts:** the owner's desktop and the compositor check VM. No deploy.

## Verification

Each outcome's unit tests stub the desktop seams. Live checks run under a
grant the owner answers.

- **O1:**
  - `window_at` cases: fullscreen; fullscreen with a floating window over
    it (`ambiguous`); one floating window; two floating (`ambiguous`);
    pinned; tiled; a bar layer over the point (`covered`, the bar in the
    baseline); the frame layer (ignored); missing geometry (`ambiguous`);
    a private hit (`sensitive`);
  - a `B` line hit-tests the actual cursor position;
  - `run_batch`: a click on an unfocused W, then typing, passes. A wrong
    hit sends nothing. A target that changes during the focus wait sends no
    further line and releases held input;
  - live: one `[click, type]` batch into Chromium while it sits unfocused
    behind the Text Editor.
- **O2:**
  - a fake recorder: an event between the snapshot and the probe still
    wakes the waiter;
  - `clear` wakes it, and eligibility is checked again;
  - cancellation and expiry;
  - `via: poll` without a grant or reader, and for `owner`;
  - confirmed within 100 ms of the event.
- **O3:**
  - `target.json` is written before the pointer line;
  - the policy key `highlight` turns off both the write and the pause;
  - a target changed during the pause sends nothing and releases input;
  - live: grim during the pause shows the outline.
- **O4:**
  - mark selection, ordering and the cap;
  - `image.py` round trip;
  - through the MCP input dispatcher: a newer marked frame, a generation
    change, an occluded mark, a nested `frame` (`invalid`), and a scaled
    frame on a negative-origin monitor;
  - live: `click e<n>` on the test page.
- **O5:**
  - `maskable` refuses each unsafe case: focused, cursor inside, floating,
    pinned, fullscreen, CLI or no reader, each listed event during the
    capture, a gap, a capture over 400 ms;
  - the pixels in the padded rect are zero, on a scaled capture with a
    negative origin;
  - `dest` never holds unmasked bytes: grim writes to a pipe, which the
    test asserts;
  - marks and OCR exclude masked rects;
  - live: a private Chromium window tiled beside the Text Editor gives a
    black rect and no title.
- **O6:**
  - `element` without role or name is `invalid`;
  - each predicate's confirmed, not_confirmed, unavailable, `sensitive`
    (re-raised), cancellation and expiry results;
  - the deadline reaches each call.
- **O7:**
  - Collection and walk parity on a fake app;
  - live: medians of 20 runs before and after on both apps, in
    `measured.md`;
  - `labelled_by` and `caret` on a Chromium entry.
- **O8:**
  - handoff, then resume, then input lands;
  - a stale `id` is refused, and resume racing `off` or expiry is refused;
  - holder exit during the handoff ends in `off`;
  - a second server's request is refused during the handoff;
  - inactivity expiry still works after resume;
  - unattended grants are refused;
  - no `mcp.SPECS` entry for `resume`;
  - the card uses `Text.PlainText`; `ConfirmKeys` tests unchanged;
  - compositor check VM: handoff, then `control resume --id`, then input
    lands;
  - live: card shown, A gives control back.
- **O9:** the changed box with scale and offset, and the streak resets on
  an identity change.
- **O10:** grep finds no `baseline_layers` in `plugin/`.
- **Both PRs:** `python3 -B -m unittest discover -s tests`,
  `nix flake check`, the three builds, and `nix run .#compositor-check`
  with a clean environment.
