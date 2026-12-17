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

- **`host.window_at(x, y, windows, layers)`** (new) returns
  `(address | None, reason)` from the rows `host.windows()` already
  produces, limited to visible workspaces. The stacking rule, which fails
  closed:
  1. A Top or Overlay layer containing the point, other than the frame
     (`omarchy-ai-mirror-frame`, empty input mask) and namespaces in the
     grant's baseline, gives `covered`.
  2. A fullscreen window on that monitor wins.
  3. Else floating windows containing the point. Exactly one wins. Two or
     more give `ambiguous`, because Hyprland's z-order among floating
     windows is not in IPC (`alterzorder`).
  4. Else the tiled window containing the point. Tiled windows do not
     overlap.
  5. None gives `no_window`.
- **`run_batch`.**
  - For a `--window W` batch, a pointer line (`M`, then `B`) whose point
    hit-tests to W is admitted even when W is unfocused. This replaces
    `_require_focus(W)` for pointer lines only.
  - Any other hit result raises `wrong_target`, with the reason, before the
    line is sent. A private window under the point raises `sensitive`.
  - The first keyboard line after a click then waits up to 500 ms (polled
    every 25 ms through the existing focus read) for focus to reach W, and
    raises `wrong_target` if it does not. The per-line recheck
    (`_require_target`) is unchanged for keyboard lines.
- **Without `--window`,** screen-coordinate clicks hit-test too. The result
  is returned as `hit: {address, class}`, or `hit: {reason}`, and the click
  is not refused. Refusing would break the existing un-targeted use, and the
  owner gate still applies.

### O2: event-driven `wait`

- **`events.Recorder` gains a `threading.Condition` on its lock.** `add()`
  and `gap()` call `notify_all()`.
- **`wait.until`** still checks the prerequisite first. A prerequisite that
  already holds produces no event, which is the reason the docstring gives
  for polling.
- **Then, for `window_class`, `window_title`, `workspace`, `monitor`,
  `layout` and `layer`,** when `events.RUNNING` is true and this server's
  agent holds control (the recorder records only then): block on
  `Recorder.wait_for(after_seq, timeout)` and re-check after each wake.
  - Each block is capped at 0.5 s, then re-checks anyway. This covers state
    that changes without an event of ours, and a recorder cleared by a grant
    change.
  - If the reader is not caught up (`events.caught_up`), it falls back to
    polling.
- **Otherwise** (CLI, no grant, `owner`): poll at `INTERVAL` as today.
- **Result:** the reply gains `"via": "events" | "poll"`.

### O3: target highlight on the frame

- **Writer.** Before the first pointer line of each target (each new point
  more than 8 px from the last), `run_batch` writes
  `$XDG_RUNTIME_DIR/ai-mirror/target.json`:
  `{"generation", "box": [x,y,w,h], "until": <epoch+0.6>}`. The box is
  global, either the hit window's rect or a 24 px square around a bare
  point. The write is atomic.
- **Pause.** Then 120 ms passes before the line is sent, so the human sees
  it. Only pointer targets pay this, at most once per target.
- **Reader.** `AgentOverlay.qml` adds a third `FileView` on `target.json`.
  Each per-screen `PanelWindow` (the always-mapped frame) draws one more
  `Rectangle`:
  - at `box` minus the screen's `x`, `y`;
  - visible while `root.agent`, the generation matches `controlState`, and
    `Date.now()/1000 < until`, with a `Timer` to hide it.
  - No new surface, mask unchanged (`Region {}`), so input passes through
    and #78 holds.
- **Turning it off.** Gated by the observation policy key `highlight`
  (default on). The 120 ms pause is skipped when it is off.

### O4: numbered marks on screenshots

- **Request.** `screenshot` takes `marks: true | "ocr"`.
- **a11y marks** come from one bounded `a11y.find` over the captured area:
  - interactive roles: push button, button, toggle button, check box, radio
    button, link, entry, text, combo box, menu item, page tab, list item,
    slider, spin button;
  - only nodes with global bounds (`bounds_space` absent), at least 50%
    inside the capture, whose window is visible and not private (O1's
    window rows);
  - capped at 200 marks, numbered `e1…eN` in reading order (top, then
    left).
- **`"ocr"`** adds OCR lines from windows that produced no a11y marks.
  `ocr.py` applies the same privacy rules.
- **Image.** Captured as PPM through `image.py`. Each mark gets an outline
  and its label, scaled with the capture's `-s` factor, then encoded as PNG.
- **Reply.** The frame result stores `marks: {id: {box, role, name,
  source}}` in `FRAMES[frame]`. The reply lists the marks, with names
  capped at 80 characters and treated as data.
- **Input.** `input` accepts `{"type": "click", "mark": "e7", "frame":
  F}`. It resolves to the centre of the mark's box when F is this server's
  newest marked frame and its generation is current. Otherwise it raises
  `stale_frame`. O1's hit-test then applies to the point.

### O6: wait for an element, text, or a settled screen

New `wait` predicates, each read-only and subject to the observation policy
and grant rules of the tool it reuses:

- `element: {role?, name?, app?}`: `a11y.find(limit=1)`, polled every
  250 ms.
- `text: {query, region? | window?}`: one OCR capture per poll, every
  500 ms. Refused areas raise `sensitive` immediately rather than
  `not_confirmed`.
- `settled: {region | window, quiet_ms 200–3000}`: PPM captures compared
  with `image.py`. It is confirmed when no block changed for `quiet_ms`.
  `MAX_TIMEOUT` (30 s) still bounds every wait.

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

- **Stored state.** `COMPARISON` keeps the PPM of the last frame, through
  `image.py`, in memory only, plus `unchanged_streak`.
- **Reply.** It adds `changed_box` (global, null when unchanged) and
  `unchanged_streak`.
- **Bound.** The baseline stays one window's capture.

### O10

Fix the `plugin/AgentOverlay.qml:108` comment: `baseline_surfaces`.

### O5 (PR B): mask private windows instead of refusing

- **Today** `privacy.refuse` returns a refusal whenever a private window
  intersects the area.
- **New `privacy.maskable(area, windows, workspaces, focus, cursor)`**
  returns the private rects to black out, or a refusal when masking is
  unsafe:
  - the private window is focused. Its menus and popups are not windows in
    IPC and can extend past its rect;
  - or the cursor is inside it. Tooltips appear on hover;
  - or a private window's rect is unknown.
- **`control.screenshot` with `mask_private` (default true):**
  1. before capture: `maskable`;
  2. capture PPM;
  3. after capture: the window list again. Any private window whose rect
     moved or appeared means refusal (`sensitive`, "a private window moved
     during capture");
  4. the #146 capture-event check (`check_opened`) as today. A private
     window opened during capture means refusal;
  5. fill each private rect, padded 2 px, black;
  6. encode PNG.
- **Reply.** Window titles in it stay withheld (#146). It adds
  `masked: [{class: "<withheld>", box}]`, with the box only.
- **Unchanged.** OCR, `compare` and `settled` refuse as today. Masking
  applies to screenshots only.

### O8 (PR B): hand off to the human and resume

- **New `control` mode `handoff`,** agent only, holding a grant, with
  `reason` (at most 120 characters, shown as data) and `limit` (30–300 s,
  default 120).
  - `set_owner` writes `owner: "handoff"`, keeps holder and instance, bumps
    the generation, and sets `handoff: {reason, until}`.
  - The helper gets `C` to release held input. `require_agent` already
    refuses any owner other than `agent`, so every in-flight batch fails
    with `stale_generation` or `not_owner`.
  - Accessibility settings and the frame stay as they are.
  - The watchdog treats `until` as the deadline. On expiry it moves to
    `off`, with the usual revocation.
- **Dialog.** `AgentConfirmDialog.qml` shows a handoff card: "The agent
  asks you to: <reason>. Press A to give control back, Esc to end it."
  - It uses `ConfirmKeys.decide` unchanged: keys in the first second deny,
    then `A` allows.
  - Allowing runs `ai-mirror control resume`. That command is owner-only
    (the dialog's executable, like `confirm`). It sets `owner: "agent"`,
    bumps the generation and refreshes the inactivity deadline.
  - Denying runs `control off`.
- **The dialog stays out of the human's way.** The card sits in a corner
  and takes keyboard focus only when clicked, so the human can type in the
  2FA field.
  - This differs from the consent dialog, which takes exclusive focus. The
    `A` key rule still applies, but only once the card is focused.
- **The agent** polls `status` until `owner` is `agent` (resumed) or `off`
  (ended). `wait` gains `owner: "handoff"`.
- **Unattended SSH grants cannot hand off** (`invalid`). No one may be at
  the desk.

## Alternatives rejected

- **Pillow or another image library:** a new dependency, against the repo
  rule. PPM plus zlib covers every operation needed.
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
- **O5 popup leakage** from an unfocused private window whose popup was
  not dismissed, such as a menu left open. Only the focus and cursor rules
  stand against it. Residual risk: an app that keeps a popup open while
  unfocused. It is documented, and `mask_private: false` restores outright
  refusal.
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

- **O1:**
  - unit tests of `host.window_at` for fullscreen, single floating, two
    floating (`ambiguous`), tiled, layer (`covered`) and empty;
  - `run_batch` tests: a click on an unfocused W, then typing, passes, and
    a click that hits another window is refused before anything is sent;
  - live pre-merge: Chromium unfocused behind the Text Editor, then one
    `input --window <chromium>` batch `[click, type]` lands the text.
- **O2:**
  - unit tests with a fake recorder: `wait` returns on `notify` with
    `via: events`, and falls back to `via: poll` without a grant or reader;
  - timing test: confirmed within 100 ms of the event, with a 3 s
    timeout.
- **O3:**
  - unit test: `target.json` is written before the pointer line, with the
    hit rect, and skipped when the policy is off;
  - `node --test`, if the QML logic is factored into a JS function;
  - live: the outline is visible on a recorded frame (`grim` during the
    120 ms window).
- **O4:**
  - unit tests: mark selection, ordering and capping on fake nodes;
  - `image.py` round trip: PPM to PNG decodes with `zlib`, CRCs valid,
    `file` says PNG;
  - `stale_frame` for an old mark;
  - live: `screenshot marks:true` then `click e<n>` on the Chromium test
    page changes its title.
- **O6:** unit tests for each predicate's confirmed, not_confirmed,
  sensitive and unavailable results, with the a11y, OCR and grim seams
  stubbed.
- **O7:**
  - unit tests: Collection path and fallback path return the same nodes on
    a fake app;
  - live: medians recorded in `measured.md`;
  - `labelled_by` and `caret` present on a Chromium entry.
- **O9:** unit tests of the change box and the streak count using
  synthetic PPMs.
- **O10:** grep finds no `baseline_layers` in `plugin/`.
- **O5:**
  - unit tests for `maskable`: focused gives refusal, cursor inside gives
    refusal, a private window that moved gives refusal, and a plain private
    window is masked;
  - the pixels inside the rect are all zero after masking;
  - live pre-merge: a private Chromium window beside the Text Editor gives
    a screenshot with a black rect and no title.
- **O8:**
  - unit tests: handoff bumps the generation and refuses input; resume
    bumps it again and admits input; expiry ends the grant; unattended
    grants are refused; `ConfirmKeys` is unchanged (`node --test`);
  - compositor check VM: handoff, then `control resume` through the owner
    CLI, then input lands;
  - live: handoff card shown, A gives control back.
- **Both PRs:** `python3 -B -m unittest discover -s tests`,
  `nix flake check`, the three builds, and `nix run .#compositor-check`
  with a clean environment.
