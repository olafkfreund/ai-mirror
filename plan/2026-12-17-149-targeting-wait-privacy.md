---
status: approved
issue: 149
spec: spec/2026-12-17-149-targeting-wait-privacy.md
coders:     # the owner asked for agy and Codex only, for speed (2026-12-17)
  1: codex    # independent: new module and its tests only
  2: codex    # independent: heavy, tricky gate logic (default route for small tricky logic)
  3: agy      # independent: events and wait only, its own worktree, parallel with 2
  4: agy      # independent once 2 is integrated; owns its run_batch hunk and the QML
  5: codex    # independent once 1, 2 and 7 are integrated; owns marks
  6: codex    # same Codex session as 5, after 5 is integrated: wait predicates
  7: agy      # independent: a11y.py and measured.md only
  8: agy      # independent once 1 is integrated: comparison capture and compare
  10: codex   # heavy, privacy (PR B)
  11: codex   # same Codex session as 10: heavy, the gate, watchdog and dialog (PR B)
tiers:
  1: "standard — new stdlib module with round-trip tests"
  2: "heavy — changes which pointer lines the ownership gate admits"
  3: "heavy — concurrency between the event reader and waiters"
  4: "standard — run_batch writer plus QML drawing, with a recheck test and a live check"
  5: "heavy — a new way to aim input (marks) that must refuse stale frames"
  6: "standard — read-only predicates reusing existing seams, unit tests"
  7: "standard — local a11y logic with a fallback, parity tests and a measurement"
  8: "standard — capture format change under existing guards, synthetic-image tests"
  9: "light — one comment, grep check"
  10: "heavy — privacy: what private pixels reach the agent"
  11: "heavy — new owner state in the gate, watchdog and dialog"
reviewers:
  - codex        # plan review (agent-team default)
  - codex-diff   # PR A diff review of steps 3, 4, 7 and 8 (agy)
  - agy-diff     # PR A diff review of steps 1, 2, 5 and 6 (Codex)
  - agy-diff-b   # PR B diff review of steps 10-11 (Codex)
files:
  - plan/2026-12-17-149-targeting-wait-privacy.md
  - src/ai_mirror/image.py
  - src/ai_mirror/host.py
  - src/ai_mirror/control.py
  - src/ai_mirror/events.py
  - src/ai_mirror/wait.py
  - src/ai_mirror/input.py
  - src/ai_mirror/api.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/cli.py
  - src/ai_mirror/a11y.py
  - src/ai_mirror/ocr.py
  - src/ai_mirror/privacy.py
  - src/ai_mirror/measured.md
  - plugin/AgentOverlay.qml
  - plugin/AgentConfirmDialog.qml
  - tests/**
  - docs/usage.md
dependencies: []
---

# Plan: Agent targeting, event-driven wait and privacy masking

This plan implements the approved spec (reopened for codex r1) in two PRs.

- **PR A**, branch `feat/149-targeting-wait-privacy`: steps 1–9 (O1–O4,
  O6, O7, O9, O10).
- **PR B**, branch `feat/149b-mask-handoff`: steps 10–11 (O5, O8).
  - It is cut after PR A merges.
  - Both are rebased onto master once #147 merges.

**Roles:**
- Codex and agy implement every step. The owner dropped Fable for speed at
  plan approval.
- Opus manages: integrates, runs every check, writes `docs/usage.md` and
  commits.
- **Workers:**
  - run in linked worktrees and never stage or commit;
  - do not edit `docs/usage.md`. Each reports the user-facing change, and
    the manager writes the docs at integration, so no two steps share that
    file;

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A click hit-tests; click then type into an unfocused window works in one batch | tests/test_hit_test.py; live `[click, type]` batch on unfocused Chromium | pre-merge |
| O2 wait returns within one event while the reader runs; polls otherwise and for owner | tests/test_wait_events.py | pre-merge |
| O3 The frame outlines the target before each pointer action, no new surface | tests/test_highlight.py; live grim of the outline | pre-merge |
| O4 Screenshots return marks; input accepts a current mark, refuses a stale one | tests/test_marks.py; live `click e<n>` on the test page | pre-merge |
| O5 A private window is blacked out instead of refusing; unsafe cases refuse | tests/test_masking.py; live private Chromium screenshot | pre-merge |
| O6 wait for element, text, or a settled screen | tests/test_wait_predicates.py | pre-merge |
| O7 a11y_find faster where Collection exists; labelled_by and caret | tests/test_a11y_collection.py; medians in measured.md | pre-merge |
| O8 Hand off to the human and resume without new consent | tests/test_handoff.py; compositor check handoff; live card check | pre-merge |
| O9 compare returns the changed box and the unchanged streak | tests/test_compare_box.py | pre-merge |
| O10 Overlay comment names baseline_surfaces | `grep -rn baseline_layers plugin/` prints nothing | pre-merge |

## Steps

Test commands run as `PYTHONPATH=tests python3 -B -m unittest <modules>`.
`python3 -m unittest tests.x` fails to import `test_invariants`. Every
heavy step gets a red run first, on the pre-step tree.

1. **`src/ai_mirror/image.py` (new), `tests/test_image.py` (new).**
   - **Functions:**
     - `read_ppm(bytes)`: P6, maxval 255, header comments allowed;
     - `fill(img, rect)`;
     - `outline(img, rect, width=2)`;
     - `label(img, x, y, text)`: a 3×5 bitmap of `e0-9`, scaled ×3,
       white on black;
     - `changed_box(a, b, block=8) -> rect | None`;
     - `to_png(img)`: IHDR, one zlib IDAT, filter 0 per row, CRCs from
       `zlib.crc32`.
   - **Bounds:** rects are clipped to the image. An image larger than
     3840×2160 raises `ValueError`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_image`. The
   PNG must decompress back to the same pixels, with valid CRCs and
   correct box maths.
   Deps: none
   Traps: stdlib only; bytes in, bytes out, no file I/O.
   Skills: none

2. **`src/ai_mirror/host.py`, `src/ai_mirror/control.py`,
   `src/ai_mirror/api.py`, `tests/test_hit_test.py` (new).**
   - **`host.windows()` rows** (`host.py:303` keys) gain `pinned`.
   - **New `host.window_at(x, y, windows, layers)`** returns `(address |
     None, reason)` over visible workspaces, with pinned floating windows
     counted on their monitor:
     1. any Top or Overlay layer containing the point gives `covered`. Only
        `omarchy-ai-mirror-frame` is exempt; the baseline is not;
     2. a window with missing or zero geometry on that monitor gives
        `ambiguous`;
     3. a fullscreen window wins only when no floating or pinned window
        contains the point, otherwise `ambiguous`;
     4. else exactly one floating or pinned window wins; two or more give
        `ambiguous`;
     5. else the tiled window; none gives `no_window`.
   - **Private hits always raise `sensitive`.**
   - **The point checked:** an `M` line at its coordinates; a `B` or `S`
     line at the cursor read just before it (`cursorpos` through
     `host.ctl`).
   - **`run_batch` (`control.py:1226`) with `--window W`** (W a window
     address):
     - pointer lines are admitted when the hit is W, even if W is
       unfocused. This replaces `_require_focus` (`:941`) for pointer lines
       only;
     - any other hit gives `wrong_target`, carrying the reason;
     - before the first keyboard line after a click, focus is polled every
       25 ms for up to 500 ms, else `wrong_target`.
   - **Layer-address targets** (`_require_target` `:1131`) are unchanged.
   - **Without `--window`,** the reply gets `hit` and the click proceeds,
     except on a private hit.
   - **New helper `_recheck_line(...)`,** used after any pause. It runs, in
     this order: cancellation, `_require_target`, the layout and frame
     check, the hit-test for pointer lines, then `require_agent`. Any
     failure sends `C`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_hit_test test_window_verified test_input_confirm test_verified_input test_layer_typing`.
   Tests:
   - every `window_at` case in the spec;
   - a `B` line hit-tested at the cursor;
   - a click on an unfocused W, then typing, passes;
   - a wrong hit sends nothing;
   - a target changed during the focus wait sends no further line and
     releases input.
   Deps: none
   Traps:
   - The recheck before every helper line stays, and `C` is sent on
     failure (AGENTS.md).
   - Never resolve a point by moving the pointer.
   - The `host.ctl` dispatch guard rules apply.
   Skills: none

3. **`src/ai_mirror/events.py`, `src/ai_mirror/wait.py`,
   `src/ai_mirror/mcp.py`, `tests/test_wait_events.py` (new).**
   - **`Recorder` (`events.py:75`):**
     - a `threading.Condition` on `self.lock`;
     - `notify_all` in `add`, `gap` and `clear`, and `clear` increments
       `epoch`;
     - `snapshot() -> (seq, epoch)`;
     - `wait_for(snap, timeout) -> bool`.
   - **`wait.until` (`wait.py:236`) and `poll` (`:258`),** for
     `window_class`, `window_title`, `workspace`, `monitor`, `layout` and
     `layer`:
     1. take `snapshot()` first;
     2. check the prerequisite outside the lock, and return if it holds;
     3. if this server's agent holds control, `events.RUNNING` is true and
        `caught_up(min(0.25, remaining))` is true, then
        `wait_for(snap, min(0.5, remaining))`. Otherwise sleep `INTERVAL`;
     4. after waking, check cancellation and eligibility again, then go
        back to step 1.
   - **`owner`** always polls.
   - **The reply** gets `via: events | poll`.
   - **`mcp.py`** passes the recorder.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_wait_events test_events test_privacy_hardening`.
   Tests:
   - an event between the snapshot and the probe still wakes the waiter;
   - `clear` wakes it;
   - cancellation and expiry;
   - `poll` without a grant or reader, and for `owner`;
   - confirmed within 100 ms of the notify.
   Deps: none
   Traps:
   - Never hold the lock while calling `hyprctl`.
   - The CLI has no recorder.
   - A prerequisite that already holds never transitions.
   Skills: none

4. **`src/ai_mirror/control.py`, `src/ai_mirror/api.py`,
   `plugin/AgentOverlay.qml`, `tests/test_highlight.py` (new).**
   - **`run_batch`:** before the first pointer line of each new target
     (more than 8 px from the last), atomically write
     `$XDG_RUNTIME_DIR/ai-mirror/target.json`:
     `{"generation", "box": [x,y,w,h], "until": now + 0.6}`.
     - The box is global: the hit window's rect, or a 24 px square centred
       on a bare point.
     - Then sleep 120 ms, then run `_recheck_line` from step 2.
   - **The observation policy key `highlight`** (default on), handled in
     `api.py` next to the other keys, turns off both the write and the
     sleep.
   - **QML:**
     - a `FileView` on `target.json`, like `audioFile`;
     - in each frame `PanelWindow` (`AgentOverlay.qml:113`), one
       `Rectangle` at `box` minus `modelData.x`/`modelData.y`;
     - visible while `root.agent`, the generation equals
       `controlState.generation`, and `Date.now()/1000 < until`;
     - a `Timer` hides it at `until`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_highlight test_hit_test`
   and `nix build .#plugin`.
   Tests:
   - the file is written before the pointer line;
   - the policy off skips the write and the sleep;
   - a target changed during the sleep sends nothing and releases input.
   Deps: 2
   Traps:
   - No new `PanelWindow` and no mask change (#78).
   - The plugin dir has no symlinks.
   Skills: none

5. **`src/ai_mirror/control.py`, `src/ai_mirror/a11y.py`,
   `src/ai_mirror/mcp.py`, `src/ai_mirror/input.py`,
   `src/ai_mirror/api.py`, `src/ai_mirror/cli.py`, `tests/test_marks.py`
   (new).**
   - **`screenshot` (`control.py:1385`) with `marks: true | "ocr"`:**
     - grim runs with `-t ppm -` into memory through a pipe;
     - the privacy checks before and after stay;
     - a11y marks come from a new read-only `a11y.interactive_in(rect,
       deadline)`;
     - roles: push button, button, toggle button, check box, radio button,
       link, entry, text, combo box, menu item, page tab, list item,
       slider, spin button;
     - only nodes with global bounds, at least 50% inside, in a visible,
       non-private window;
     - reading order, at most 200, `e1…eN`, names at most 80 characters;
     - `"ocr"` adds OCR lines for windows without a11y marks;
     - outlines and labels are drawn scaled through `image.py`, then the
       PNG goes to `dest`.
   - **`_frame_content` (`mcp.py:254`)** stores `marks: {id: {box (global),
     address, role, name}}`.
   - **`from_frame` (`mcp.py:325`)** resolves `{"type": "click", "mark":
     "e7"}`:
     - mark centres are global and are not scaled again;
     - a mark is refused (`stale_frame`) when F is not this server's newest
       marked frame, the generation is not current, or `window_at` at the
       centre is not the mark's `address`;
     - a `frame` inside an action gives `invalid` (`input.py`
       validation).
   - **`cli.py`** gets `--marks`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_marks test_image test_window_capture test_observation_policy`.
   Tests go through the MCP input dispatcher (`mcp.py:476`): a newer marked
   frame, a generation change, an occluded mark, a nested `frame`, and a
   scaled frame on a negative-origin monitor.
   Deps: 1, 2, 7
   Traps:
   - Marks are data.
   - View-only frames are still refused by `from_frame`.
   Skills: none

6. **`src/ai_mirror/wait.py`, `src/ai_mirror/mcp.py`,
   `src/ai_mirror/api.py`, `src/ai_mirror/cli.py`,
   `tests/test_wait_predicates.py` (new).**
   - **`element: {role?, name?, app?}`:** at least one of role and name,
     polled every 250 ms through `a11y.find(limit=1)`. The bus lifecycle is
     the same as `a11y_find`.
   - **`text: {query, region | window}`:** one OCR capture every 500 ms.
   - **`settled: {region | window, quiet_ms 200–3000}`:** PPM captures
     compared through `image.changed_box`.
   - **`poll`** re-raises a `MirrorError` coded `sensitive`, `not_owner`,
     `stale_generation` or `cancelled`. Other exceptions stay
     `unavailable`.
   - Each call gets the remaining deadline, and `MAX_TIMEOUT` stays 30 s.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_wait_predicates test_wait_events`.
   Tests cover each predicate's confirmed, not_confirmed, unavailable,
   sensitive, cancellation and expiry results, plus `element` with only
   `app` giving `invalid`.
   Deps: 1, 3, 5 (the same entry-point hunks are integrated first)
   Traps: `not_confirmed` is not failure.
   Skills: none

7. **`src/ai_mirror/a11y.py`, `src/ai_mirror/measured.md`,
   `tests/test_a11y_collection.py` (new).**
   - **`find` (`a11y.py:342`):** per application, try
     `Atspi.Collection.get_matches` with a `MatchRule` of role and states,
     and match names in Python.
     - Fall back to `_walk` (`:205`) when the app lacks Collection (GTK4)
       or the rule cannot express the query.
     - The same deadline, `VISIT_CAP` and `Atspi.set_timeout` apply.
   - **`_node` (`:168`)** adds `labelled_by` (at most 3 names) and `caret`
     (from the Text interface).

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_a11y_collection test_a11y_targeting test_a11y_init`.
   - **Parity test:** the Collection path and the walk return the same
     nodes on a fake app.
   - **Measured live by the manager:** the median of 20 `a11y_find` runs
     before and after, on gnome-text-editor and the dedicated Chromium,
     written to `measured.md`.
   Deps: none
   Traps: none beyond those named above.
   Skills: none

8. **`src/ai_mirror/control.py`, `src/ai_mirror/mcp.py`,
   `tests/test_compare_box.py` (new).**
   - **`control.comparison_capture`** reads PPM over its existing stdout
     pipe. It keeps the byte cap, the timeout, the privacy checks and the
     post-capture checks, and encodes PNG for the response.
   - **`compare_capture` (`mcp.py:287`) and `COMPARISON` (`:38`)** keep the
     previous PPM and `unchanged_streak`, and add `changed_box`. The box is
     global, with origin and scale applied.
   - **The streak resets** when the target, geometry or grant changes.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_compare_box test_capture_comparison`.
   Deps: 1
   Traps: one baseline only; in memory only.
   Skills: none

9. **`plugin/AgentOverlay.qml:108`:** the comment names
   `baseline_surfaces`.
   → verify by `grep -rn baseline_layers plugin/` (no output).
   Deps: 4 (same file)
   Traps: none
   Skills: none

10. **(PR B) `src/ai_mirror/privacy.py`, `src/ai_mirror/control.py`,
    `src/ai_mirror/mcp.py`, `src/ai_mirror/api.py`, `src/ai_mirror/cli.py`,
    `tests/test_masking.py` (new).**
    - **`privacy.maskable(area, windows, focus, cursor)`,** next to `refuse`
      (`privacy.py:83`), returns the rects to mask or a refusal.
      - A window can be masked only when it is tiled, not fullscreen, not
        focused, has the cursor outside it, and has known geometry.
      - Floating or pinned private windows refuse.
    - **`screenshot` with `mask_private` (default true)** masks only for an
      MCP server that holds control, with `events.RUNNING` and
      `caught_up()` true. Otherwise it refuses as today. The sequence:
      1. check `maskable` and take the recorder snapshot;
      2. run grim with `-t ppm -` into memory, so raw bytes never touch
         `dest`;
      3. refuse if the capture took more than 400 ms;
      4. check `maskable` again, then the events since the snapshot. Any of
         `openwindow`, `closewindow`, `movewindow(v2)`,
         `changefloatingmode`, `fullscreen`, `activewindow(v2)`,
         `workspace(v2)`, `focusedmon(v2)`, `monitoradded(v2)`,
         `monitorremoved(v2)`, an `openlayer` over the area, or a gap,
         gives `sensitive`;
      5. fill each rect black, padded 2 px, mapped through the capture's
         origin (including a negative one) and its scale;
      6. encode the PNG and write it to `dest`.
    - **The reply** adds `masked: [{class: "<withheld>", box}]`. Marks and
      OCR exclude masked rects. OCR, `compare` and `settled` keep refusing.

    → verify by `PYTHONPATH=tests python3 -B -m unittest test_masking test_privacy_hardening test_window_capture`.
    Tests cover every refusal case above, zero pixels in the padded rect on
    a scaled capture with a negative origin, `dest` never written before
    masking, and marks and OCR excluding masked rects. The manager runs a
    live check.
    Deps: 1, PR A merged
    Traps:
    - Titles stay withheld.
    - The #146 capture-event check still runs.
    Skills: none

11. **(PR B) `src/ai_mirror/control.py`, `src/ai_mirror/wait.py`,
    `src/ai_mirror/mcp.py`, `src/ai_mirror/api.py`, `src/ai_mirror/cli.py`,
    `plugin/AgentConfirmDialog.qml`, `plugin/AgentOverlay.qml`,
    `tests/test_handoff.py` (new), `tests/compositor/scenario.py`.**
    - **`set_owner` (`control.py:484`) gains mode `handoff`:**
      - agent only, holding a grant; unattended grants get `invalid`;
      - `reason` at most 120 characters, `limit` 30–300 s, default 120.
    - **Under the state lock:**
      - verify the owner is `agent` for this holder and this instance;
      - write `owner: "handoff"`, `handoff: {id, reason, until}`, with a
        new random `id`;
      - keep the holder, the instance and `grant_id`;
      - bump the generation.
      Then publish, and only after that signal the PID-verified holders
      with live helpers for the old generation (SIGUSR1, `C`), as
      revocation does (`control.py:364`).
    - **`control resume --id`** is owner-only and CLI-only, with no
      `mcp.SPECS` entry. Under the state lock it checks:
      - the owner is `handoff` with the same `id`;
      - the holder is alive (pid and birth time);
      - the same instance;
      - `now < until`.
      Then it writes `owner: "agent"`, bumps the generation and refreshes
      the inactivity deadline. Any mismatch gives `stale_generation`.
    - **The watchdog (`:799`)** follows the grant by `grant_id` through
      `agent → handoff → agent`. While handing off, its deadline is
      `handoff.until`. Expiry, holder death or an instance change revoke to
      `off` through the existing path.
    - **Competing requests:** `control agent` from another server is refused
      during a handoff, as during `agent`.
    - **`wait` `OWNERS`** adds `handoff`.
    - **QML:** a corner handoff card on every screen.
      - It reads "The agent asks you to: <reason>. Press A to give control
        back, Esc to end it", with the reason as `Text.PlainText`.
      - Keyboard focus only when clicked; urgent colour.
      - `ConfirmKeys.decide` unchanged: `A` runs `control resume --id`,
        Esc runs `control off`.
      - Shown by `AgentOverlay.qml` when the owner is `handoff`.
    - **Compositor scenario:** handoff, then `control resume --id`, then
      input lands.

    → verify by `PYTHONPATH=tests python3 -B -m unittest test_handoff test_grant_ownership test_invariants`,
    `node --test tests/test_confirm_keys.mjs`, and `nix run .#compositor-check`
    with a clean environment.
    Tests:
    - handoff, then resume, then input;
    - a stale `id`, and resume racing `off` or expiry;
    - holder exit during the handoff;
    - a competing request;
    - inactivity expiry after resume;
    - unattended grants refused;
    - no MCP `resume`;
    - plain-text card.
    Deps: 10
    Traps:
    - Revocation publishes before signalling.
    - The reason text is data.
    Skills: none

## Starting points and ownership

| Step | Starts after | Owns |
|---|---|---|
| 1 | spec and plan approval | `image.py`, `test_image.py` |
| 2 | approval | `host.windows` `pinned`, `host.window_at`; `run_batch` pointer admission, focus wait, `_recheck_line`; `api` `hit` |
| 3 | approval | `events.Recorder` condition and snapshot; `wait.until`/`poll` event path |
| 7 | approval | `a11y.find`/`_node`; `measured.md` |
| 4 | 2 integrated | `run_batch` highlight hunk; the `highlight` policy key; overlay QML |
| 8 | 1 integrated | `control.comparison_capture`; `mcp.compare_capture` |
| 5 | 1, 2, 7 integrated | `screenshot` marks; `a11y.interactive_in`; `FRAMES`/`from_frame`; `input` mark; `--marks` |
| 6 | 1, 3, 5 integrated | wait predicates and their entry points |
| 9 | 4 integrated | the QML comment |
| 10–11 | PR A merged | as listed |

Steps 1, 2, 3 and 7 run in parallel, each in its own worktree. The manager integrates with `git apply -3`, reruns
each step's red and green runs, writes the step's docs, and commits.

## Post-merge

1. After both PRs: tick #149's checklist, and close #149 once each item has
   a recorded check.

## Tests

- `python3 -B -m unittest discover -s tests`: OK after every step.
- `nix flake check`; `nix build .#ai-mirror .#ai-mirror-input .#plugin`:
  exit 0 before each PR.
- `env -i HOME="$HOME" USER="$USER" PATH="$PATH" TERM=dumb nix run .#compositor-check`:
  exit 0 before each PR.
- **Live checks** by the manager, under a grant the owner answers:
  - PR A: O1, O3, O4, O7;
  - PR B: O5, O8.

## Rollback

- Revert the PR's merge commit.
- **The new features stay quiet unless used:** `marks`, the `wait`
  predicates and `handoff` do nothing unless asked for.
- **The rest change behaviour by default:**
  - the `highlight` policy key turns off the highlight;
  - `mask_private: false` restores outright refusal;
  - the hit-test admission and the event-driven `wait` are reverted with
    the PR.

## Deviations

- Step 1 (Codex): an image is `bytes` with an 8-byte big-endian width and height header followed by RGB, and each operation returns a new copy. The manager added the `sys.path` line that the other test modules use to `tests/test_image.py`; without it the plan's `PYTHONPATH=tests` command failed to import `ai_mirror`.

- Step 2 (Codex): `_require_target` takes the pointer's layer snapshot and skips the focus check for pointer lines. The release rescue for held keys keeps its rule (a release of a pressed key or button whose target closed). `tests/test_invariants.py` and `tests/test_verified_input.py` gained fake window and layer rows for the new pointer reads.
- Step 3 (agy): the recorder reaches `wait.until` as the internal `_recorder` argument, set by `mcp.py` the same way as `_capture_watch`, with no `api.py` edit. agy's harness refused every test command, so its report has no test results; the manager's red and green runs are the evidence.
- Step 7 (agy): Collection is queried per application, or per frame when a sibling frame is withheld as private, with the `SHOWING` state plus an optional role. Names are matched in Python, and an unmappable role falls back to the walk.
- Step 8 (agy): `_read_png` became `_read_ppm`. It keeps the 8 MiB cap, which fits the comparison limit of 1280 px (at most about 4.9 MB as PPM). The digest was replaced by an in-memory image comparison, and `tests/test_observation_policy.py` fakes moved from PNG to PPM.
- Step 4 (agy): the `highlight` key lives in `control.read_observation_policy`/`set_observation_policy`, where the other observation keys are validated. The sleep honours `cancel`. The overlay re-reads `target.json` every 250 ms while the agent holds control and no target has been read, like `audio.json`. `tests/test_verified_input.py` expects the extra recheck.
- Step 5 (Codex): the hit-test window of each marked click is checked again on every recheck (`run_batch(mark_targets=…)`, passed to `_recheck_line`). `marks` together with `compare=true` gives `invalid`. When integrating on top of step 4, the manager merged the two `_recheck_line` call sites and passed `mark_address` to both the first check and the post-highlight check.
- Manager: `ai-mirror observation --highlight on|off` in `cli.py`, with a test in `tests/test_highlight.py`. Step 4 added the policy key to `api.run`, but the CLI had no way to set it, so the owner could not turn the highlight off.
- Manager: `docs/usage.md` for steps 2–5, 7 and 8 (Where a click lands, marks, `via`, compare fields, a11y fields, the highlight switch).
- Step 6 (Codex): it also touched `control.py`, `host.py` and `ocr.py`, to pass the remaining deadline through the shared capture path (`check_display(timeout)`, `visible_workspaces(timeout)`), and `a11y.py`. Because `wait.poll` now re-raises `sensitive` and the other gate codes, `a11y_act` readbacks go through `_poll_readback`, which keeps a refused readback after a landed action as a delivery warning. All four files are in `files:`. The CLI takes `--element`, `--text` and `--settled` as JSON; the manager wrote the docs.
- Live checks: the installed Nixarchy shell still runs the old overlay, so O3 used this branch's `ai-mirror-overlay` package for the session. Started from a shell, it needed `QT_QUICK_BACKEND=software` (no EGL). The first O1 attempt aimed at Chromium's address bar and was refused with `wrong_target: covered`, because the `nixi-companion` layer sits over that point. That is a correct refusal; the check then used the page's own field.
- PR B: the owner asked on 2026-12-18 to start the next wave before PR A merges. `feat/149b-mask-handoff` is therefore cut from `feat/149-targeting-wait-privacy` (PR #151), and the PR is stacked on it. Steps 10 and 11 stay with Codex as `coders:` lists; agy does the `agy-diff-b` review.
- Step 10 (Codex): every `openlayer` during a masked capture refuses, not only one over the area. The event carries only a namespace, so a transient layer's bounds cannot be checked. The CLI flag is `--no-mask-private`.
- Step 11 (Codex): `tests/test_mcp_stdio.py` was also changed, because its discovery test pins the exact MCP `control` schema, which now has `handoff`, `reason` and `limit`. The grant records `grant_id` and `grant_generation`, so revocation cleanup finds the grant's accessibility record after a handoff has bumped the generation.
- GitHub Codex review, after the PRs opened: on #151, an unobservable accessibility tree confirmed `wait element absent` → fixed in 25e8aad (agy). On #153, layer-departure history did not survive a handoff → fixed in 64f72c4 (Codex). Each had a failing regression test first.
- GitHub review fix (2026-12-18): a matched button release whose target window closed after button-down takes the existing `closed` path, instead of failing the pointer hit test (Codex GitHub review on #151). Red: the new `test_hit_test` case failed with `wrong_target` after 2 of 3 lines. Green, and the full suite passes.
- GitHub review fix (2026-12-18, PR B): the image helpers accept up to 3840 px on either side, capped at 3840² pixels, so a masked screenshot of a portrait output (1440x2560) works. Before, any height over 2160 was rejected. An oversized PPM header is still rejected before its pixels are copied (Codex GitHub review on #153). Red: the new 1440x2560 masking test raised `ValueError: invalid image dimensions`. Green, and the full suite passes.

## Evidence

- 1 red: `PYTHONPATH=tests python3 -B -m unittest test_image` on c38ad41 → FAILED (errors=1: no module image)
- 1: `PYTHONPATH=tests python3 -B -m unittest test_image` → OK; `python3 -B -m unittest discover -s tests` → OK
- 2 red: `PYTHONPATH=tests python3 -B -m unittest test_hit_test test_window_verified test_input_confirm test_verified_input test_layer_typing` on 8dc3820 with the new tests → FAILED (failures=3, errors=18)
- 2: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O1: tests/test_hit_test.py
- 3 red: `PYTHONPATH=tests python3 -B -m unittest test_wait_events test_events test_privacy_hardening` on 3c5cbf4 with the new tests → FAILED (errors=18)
- 3: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O2: tests/test_wait_events.py
- 7 red: `PYTHONPATH=tests python3 -B -m unittest test_a11y_collection test_a11y_targeting test_a11y_init` on 47c671d with the new tests → FAILED (failures=11, errors=5)
- 7: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O7: tests/test_a11y_collection.py
- 8 red: `PYTHONPATH=tests python3 -B -m unittest test_compare_box test_capture_comparison` on 8390596 with the new tests → FAILED (failures=1, errors=15)
- 8: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O9: tests/test_compare_box.py
- 4 red: `PYTHONPATH=tests python3 -B -m unittest test_highlight test_hit_test` on 9bb63bb with the new tests → FAILED (failures=5, errors=1)
- 4: same command → OK; `python3 -B -m unittest discover -s tests` → OK; `nix build .#plugin --no-link` → exit 0
- O3: tests/test_highlight.py
- 9: `grep -rn baseline_layers plugin/` → no output (exit 1)
- O10: `grep -rn baseline_layers plugin/` → no output
- 5 red: `PYTHONPATH=tests python3 -B -m unittest test_marks test_image test_window_capture test_observation_policy` on 83848d7 with the new tests → FAILED (failures=4, errors=3)
- 5: same command plus `test_highlight test_hit_test` → OK; `python3 -B -m unittest discover -s tests` → OK
- O4: tests/test_marks.py
- 4: `PYTHONPATH=tests python3 -B -m unittest test_highlight` (with the CLI flag test) → OK
- 6 red: `PYTHONPATH=tests python3 -B -m unittest test_wait_predicates test_wait_events` on 6820d7a with the new tests → FAILED (failures=2, errors=14)
- 6: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O6: tests/test_wait_predicates.py
- review fixes red: each fix set's tests on the tree before it → image/wait FAILED (failures=8, errors=3); a11y FAILED (failures=3); control FAILED (failures=7, errors=4)
- review fixes: each set's targeted tests → OK; `python3 -B -m unittest discover -s tests` → OK after each (220f848, 9d08575, and the control fix commit)
- PR A full checks on b51cfb6: `nix flake check` → exit 0; `nix build .#ai-mirror .#ai-mirror-input .#plugin` → exit 0; `nix run .#compositor-check` (clean env) → exit 0
- O1: live, 2026-12-17: the Text Editor focused, one MCP `input` batch `[click, type "hi149"]` with `window` = the unfocused Chromium → `ok: true, acked: 4`; the title became `typed:hi149 - Chromium`
- O3: live, 2026-12-17, this branch's standalone overlay (`QT_QUICK_BACKEND=software`): grim of the window corner every ~33 ms during a mark click; the red outline is on screen at 64-98 ms while the title is still the old one, and the title reads `clicked` by 330 ms (the click landed after the outline)
- O4: live, 2026-12-17: `screenshot window=<chromium> marks=true` → 18 marks with `frame f1`; `input frame=f1 [click mark=<Press me>]` → `ok: true`, `hit.reason: window`; the title became `clicked - Chromium`
- O7: src/ai_mirror/measured.md (in-process medians: Chromium 18.1 → 15.1 ms, gnome-text-editor 65.3 → 56.5 ms with an unchanged walk; CLI wall time unchanged)
- 10 red: `PYTHONPATH=tests python3 -B -m unittest test_masking test_privacy_hardening test_window_capture` with the new tests on 443ea1e → FAILED (failures=23, errors=2)
- 10: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- O5: tests/test_masking.py
- 11 red: `PYTHONPATH=tests python3 -B -m unittest test_handoff test_grant_ownership test_invariants` with the new tests on f7bfb24 → FAILED (failures=1, errors=10)
- 11: same command → OK; `node --test tests/test_confirm_keys.mjs` → pass; `python3 -B -m unittest discover -s tests` → OK
- O8: tests/test_handoff.py
- review fix red: `PYTHONPATH=tests python3 -B -m unittest test_handoff test_masking test_events test_wait_events test_grant_ownership` with the new tests on 02cf5aa → FAILED (failures=1, errors=1)
- review fix: same command → OK; `python3 -B -m unittest discover -s tests` → OK
- PR B checks on 211f2a8: `nix flake check` → exit 0; `nix build .#ai-mirror .#ai-mirror-input .#plugin .#ai-mirror-overlay` → exit 0; `nix run .#compositor-check` (clean env) → exit 0, with the scenario's handoff → card → `control resume --id` → typed input
- O8: tests/compositor/scenario.py
- O5: live, 2026-12-18, owner-approved: a scratch Chromium and a tiled Chromium window titled "o5 private browsing check" (magenta page), with the scratch window focused and the pointer inside it. An MCP `screenshot` of both → `masked: [{class: "<withheld>", box: [1315, 41, 1225, 1384]}]`; every pixel sampled in the box is `000000`, no magenta appears anywhere in the image, and the public window is intact
- O8: live, 2026-12-18, this branch's standalone overlay: `control mode=handoff reason="live check"` → `owner: handoff`; layer `omarchy-ai-mirror-handoff` mapped; `input` during the handoff → `not_owner`; `ai-mirror control resume --id <id>` → owner agent, card unmapped; `[click, type "B"]` → `ok`, title `typed:B - Chromium`
- O7 before: `a11y-find --role button --limit 5`, median of 20 on c38ad41's package → Chromium 262 ms, gnome-text-editor 300 ms

## Review triage

- codex r1: 9 findings
- codex r1 F1 [blocker] O5 masking cannot prove where a private window was during capture; raw PPM must never reach dest => fixed (spec ed509b6: masking needs an MCP grant and event proof, tiled windows only, pipe capture; step 10)
- codex r1 F2 [blocker] O1 baseline layers can take clicks, pinned missing, private-hit rule unsettled, B/S lines carry no point => fixed (spec ed509b6; step 2: no baseline exemption, pinned rows, private always refused, cursorpos for B/S)
- codex r1 F3 [blocker] O3 pause rechecks only require_agent => fixed (step 2 `_recheck_line` after any pause, used by steps 2 and 4; tests)
- codex r1 F4 [blocker] O8 watchdog, competing grants and stale answers unspecified => fixed (spec ed509b6; step 11: resume bound to handoff id, grant_id watchdog, competing refusal, tests)
- codex r1 F5 O2 lost wakeups, clear() epoch, caught_up budget, owner wording => fixed (step 3 snapshot before probe, epoch, budgets; intent O2 says owner polls)
- codex r1 F6 O4 nested frame bypasses from_frame; occluded marks => fixed (step 5: top-level frame only, stored address, hit-test refusal, dispatcher tests)
- codex r1 F7 O6 poll swallows sensitive; element needs name or role => fixed (step 6)
- codex r1 F8 O9 needs the comparison capture change => fixed (step 8 owns control.comparison_capture)
- codex r1 F9 shared docs and entry points, step 5 vs 7 order, omitted spec details => fixed (manager owns docs; 5 after 7, 6 after 5; details carried into steps)
- codex-diff r1: 7 findings
- codex-diff r1 C1 [blocker] Collection results matched to vetted frames by index; a reordered private frame could leak => fixed (9d08575: identity check on the top ancestor)
- codex-diff r1 C2 [blocker] labelled_by read label names from withheld frames => fixed (9d08575)
- codex-diff r1 C3 [blocker] an untargeted click could land on a window other than the highlighted one => fixed (control fix: refuse when the hit or point changed during the highlight)
- codex-diff r1 C4 layer-target button and scroll lines skipped the highlight => fixed (control fix: the cursor is resolved for B/S)
- codex-diff r1 C5 Collection resolved every match before the first => fixed (9d08575: incremental)
- codex-diff r1 C6 changed_box kept per-pixel coordinate lists => fixed (220f848: extents only)
- codex-diff r1 C7 the live O3 and O7 evidence was missing => fixed (live checks recorded under Evidence before the PR)
- agy-diff r1: 9 findings
- agy-diff r1 A1 [blocker] an ambiguous untargeted hit over a private window was sent => fixed (control fix: any private window containing the point refuses)
- agy-diff r1 A2 label drew no black background => fixed (220f848)
- agy-diff r1 A3 marks a11y and OCR ran before the post-capture privacy checks => fixed (control fix)
- agy-diff r1 A4 deadline or cancel inside a read predicate reported as unavailable => fixed (220f848)
- agy-diff r1 A5 changed_box too slow for settled => fixed (220f848: identical fast path, row comparison, timing test)
- agy-diff r1 A6 a fullscreen window counted for points outside its rect => fixed (control fix)
- agy-diff r1 A7 IPC errors in the recheck escaped without delivered counts => fixed (control fix: wrapped as unavailable)
- agy-diff r1 A8 image bounds raised struct.error => fixed (220f848)
- agy-diff r1 A9 marks with compare raised ValueError, not invalid => fixed (control fix)
- agy-diff-b r1: 5 findings
- agy-diff-b r1 F1 [blocker] PR B's live, compositor and Nix evidence was not recorded => fixed (recorded under Evidence before the PR)
- agy-diff-b r1 F2 [blocker] the reviewer could not run the tests or git (no shell) => fixed (the manager's red, green and full runs are under Evidence)
- agy-diff-b r1 F3 handoff signalled its own process under the state lock and cancelled its own reply => fixed (review fix commit: signal after the lock, never self; the caller's helper gets C directly)
- agy-diff-b r1 F4 a masked screenshot on a quiet desktop refused until an event arrived => fixed (review fix commit: socket continuity and recorder epoch instead of the event-set generation)
- agy-diff-b r1 F5 the doc summaries omitted handoff and --no-mask-private => fixed (02cf5aa)
