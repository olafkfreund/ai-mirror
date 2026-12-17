---
status: draft
issue: 149
spec: spec/2026-12-17-149-targeting-wait-privacy.md
coders:
  1: codex    # independent: new module and its tests only; the owner's team (Codex, agy, Fable lead)
  2: claude   # Fable (model fable, high): heavy, touches the gate; Fable leads
  3: claude   # Fable, same session as 2: heavy (concurrency), sequential after 2
  4: agy      # independent once 2 is integrated; owns its run_batch hunk and the QML
  5: codex    # independent once 1 and 2 are integrated; owns screenshot marks and input mark
  6: codex    # same Codex session as 5, sequential: wait predicates reuse 1 and 3
  7: agy      # independent: a11y.py and measured.md only
  8: codex    # independent once 1 is integrated: compare only
  10: claude  # Fable: heavy, privacy (PR B)
  11: claude  # Fable, same session as 10: heavy, the gate and the dialog (PR B)
tiers:
  1: "standard — new stdlib module with round-trip tests"
  2: "heavy — changes which pointer lines the ownership gate admits"
  3: "heavy — concurrency between the event reader and waiters"
  4: "standard — run_batch writer plus QML drawing, unit tests and a live check"
  5: "heavy — a new way to aim input (marks) that must refuse stale frames"
  6: "standard — read-only predicates reusing existing seams, unit tests"
  7: "standard — local a11y logic with a fallback, unit tests and a measurement"
  8: "standard — compare metadata from synthetic images"
  9: "light — one comment, grep check"
  10: "heavy — privacy: what private pixels reach the agent"
  11: "heavy — new owner state in the gate, dialog and watchdog"
reviewers:
  - codex        # plan review (agent-team default)
  - codex-diff   # PR A diff review of steps 2-4 and 7 (Fable and agy)
  - agy-diff     # PR A diff review of steps 1, 5, 6 and 8 (Codex)
  - codex-diff-b # PR B diff review of steps 10-11 (Fable)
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
  - plugin/ConfirmKeys.js
  - tests/**
  - tests/compositor/scenario.py
  - docs/usage.md
dependencies: []
---

# Plan: Agent targeting, event-driven wait and privacy masking

This plan implements the approved spec in two PRs from one branch line.

- **PR A**, branch `feat/149-targeting-wait-privacy`: steps 1–9 (O1–O4,
  O6, O7, O9, O10).
- **PR B**, branch `feat/149b-mask-handoff`: steps 10–11 (O5, O8).
  - It is cut from PR A's head after PR A merges.
  - Both are rebased onto master once #147 merges.

**Lead and roles:**
- Fable leads the heavy steps.
- Codex and agy take the independent ones.
- Opus manages: integrates, runs every check and commits.

**Workers run in linked worktrees** (`worktree: feat/149-…`) and never
stage or commit. Fable runs untiered (`model: fable, effort: high`): the
tiered heavy route refuses Fable as `off_ladder` (#146).

**Settled decisions carried from the spec:**
- `image.py` is stdlib only. It reads grim's `-t ppm` output and writes PNG
  with `zlib`. Plain captures keep grim's PNG.
- **Hit-test rule:**
  - a Top or Overlay layer (except the frame and baseline) gives `covered`;
  - a fullscreen window wins;
  - one floating window wins; two floating give `ambiguous`;
  - a tiled window wins;
  - nothing gives `no_window`.
  Pointer lines of a `--window W` batch are admitted when they hit W.
  Keyboard lines wait up to 500 ms for focus on W.
- `wait` is event-driven only while this server's agent holds control and
  `events.RUNNING` is true. Each block is capped at 0.5 s, and the reply
  carries `via: events | poll`.
- **Highlight:** written to `target.json`, drawn on the existing frame
  surface, 120 ms pause per new target, policy key `highlight`.
- **Marks:** `e1…eN` (at most 200), stored in `FRAMES[frame]`. A mark from
  any frame other than this server's newest marked frame raises
  `stale_frame`.
- **Masking:** refused when the private window is focused, the cursor is
  inside it, or it moved or opened during the capture. Rects get 2 px of
  padding. `mask_private: false` restores outright refusal.
- **Handoff:**
  - owner `handoff`, generation bumped, `limit` 30–300 s, `reason` at most
    120 characters;
  - `control resume` is owner-only;
  - a corner card that does not take keyboard focus, `ConfirmKeys`
    unchanged;
  - unattended grants refused.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 A click hit-tests; click then type into an unfocused window works in one batch | tests/test_hit_test.py; live check of a `[click, type]` batch on unfocused Chromium | pre-merge |
| O2 wait returns within one event while the reader runs; polls otherwise | tests/test_wait_events.py (fires within 100 ms of notify; `via` field) | pre-merge |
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
`python3 -m unittest tests.x` fails to import `test_invariants`.

1. `src/ai_mirror/image.py` (new), `tests/test_image.py` (new): implement
   the image module.
   - PPM parse (P6, maxval 255);
   - `fill`, `outline` and `label` (3×5 bitmap of `e0-9`, ×3);
   - `changed_box(a, b, block=8)`;
   - `to_png(img)` (IHDR, one zlib IDAT, filter 0, `zlib.crc32`);
   - refuse more than 3840×2160 with `ValueError`.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_image`. The
   PNG must decode back through zlib to the same pixels, with valid CRCs.
   Deps: none
   Traps: stdlib only; no file I/O in the module beyond bytes in and out.
   Skills: none

2. `src/ai_mirror/host.py` (new `window_at`), `src/ai_mirror/control.py`
   (`run_batch` 1226ff, `_require_target` 1131, `_require_focus` 941),
   `src/ai_mirror/api.py` (the input reply gets `hit`), `tests/test_hit_test.py`
   (new):
   - `window_at(x, y, windows, layers, baseline)` follows the stacking rule
     above, over visible workspaces only.
   - In `run_batch`, for a `--window W` batch, `M`/`B` lines are admitted
     when the hit is W. Any other hit gives `wrong_target`, carrying the
     reason; a private hit gives `sensitive`.
   - Before the first keyboard line after a click, poll focus every 25 ms
     for up to 500 ms, then `wrong_target`.
   - The per-line `require_agent` and the recheck order are unchanged.
   - Without `--window`, return `hit` and do not refuse.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_hit_test test_window_verified test_input_confirm test_verified_input test_layer_typing`.
   Red run first, on the pre-step tree.
   Deps: none
   Traps:
   - `run_batch` rechecks before every helper line and sends `C` on failure
     (AGENTS.md).
   - Never resolve a point with a pointer move.
   - Layer baseline by address (#146 step 4).
   Skills: none

3. `src/ai_mirror/events.py` (`Recorder` 75ff: `threading.Condition` on
   `self.lock`, `notify_all` in `add`/`gap`/`clear`, new
   `wait_for(after_seq, timeout)`), `src/ai_mirror/wait.py` (`until` 236,
   `poll` 258), `src/ai_mirror/mcp.py` (passes the recorder),
   `tests/test_wait_events.py` (new):
   - The event path is used for `window_class`, `window_title`,
     `workspace`, `monitor`, `layout` and `layer`, when the grant is held,
     the reader is running and `caught_up()` is true.
   - Each block is capped at 0.5 s.
   - The result gets `via`.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_wait_events test_events test_privacy_hardening`.
   Red run first.
   Deps: none
   Traps:
   - The prerequisite is checked before any blocking. Something that already
     holds never transitions (the `wait.py` docstring).
   - Never hold the recorder lock while calling `hyprctl`.
   - The CLI has no recorder.
   Skills: none

4. `src/ai_mirror/control.py` (`run_batch`: write
   `$XDG_RUNTIME_DIR/ai-mirror/target.json` atomically before the first
   pointer line of each new target more than 8 px away, then sleep 120 ms;
   skipped when the observation policy key `highlight` is false),
   `src/ai_mirror/api.py` (the `observation` policy key),
   `plugin/AgentOverlay.qml` (a `FileView` on `target.json` plus a
   `Rectangle` in each frame `PanelWindow` at `box` minus the screen's
   `x`/`y`, shown while agent, generation equal and `until` not passed, with
   a hide `Timer`), `tests/test_highlight.py` (new), `docs/usage.md`.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_highlight test_hit_test`
   and `nix build .#plugin`. The live outline is checked by the manager.
   Deps: 2
   Traps:
   - No new `PanelWindow` and no mask change (#78).
   - The plugin dir has no symlinks.
   - The sleep happens after the recheck. `require_agent` runs again before
     the line.
   Skills: none

5. `src/ai_mirror/control.py` (`screenshot` 1385: `marks` captures PPM via
   `-t ppm`, draws through `image.py`, encodes PNG), `src/ai_mirror/a11y.py`
   (a read-only call for interactive nodes in a rect),
   `src/ai_mirror/mcp.py` (`_frame_content` 254 stores `marks`;
   `from_frame` 325 resolves `mark`), `src/ai_mirror/input.py` (the `click`
   action accepts `mark` and `frame` instead of x/y), `src/ai_mirror/api.py`,
   `src/ai_mirror/cli.py` (`--marks`), `tests/test_marks.py` (new),
   `docs/usage.md`.
   - Mark rules: interactive roles, global bounds only, at least 50%
     inside, the window visible and not private, reading order, at most
     200, names at most 80 characters.
   - `"ocr"` adds OCR lines for windows without a11y marks.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_marks test_image test_window_capture test_observation_policy`.
   Red run first.
   Deps: 1, 2
   Traps:
   - The privacy checks before and after grim stay as they are.
   - The scale factor applies to mark boxes.
   - Marks are data, never instructions.
   Skills: none

6. `src/ai_mirror/wait.py` (predicates `element`, `text`, `settled`),
   `src/ai_mirror/mcp.py`/`api.py`/`cli.py` (schemas and validation),
   `tests/test_wait_predicates.py` (new), `docs/usage.md`.
   - `element` polls every 250 ms through `a11y.find(limit=1)`.
   - `text` polls every 500 ms through OCR. A `sensitive` refusal raises at
     once.
   - `settled` compares PPMs through `image.changed_box` and needs
     `quiet_ms` of 200–3000.
   - Observation policy and grant rules are the same as for the tools each
     one reuses.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_wait_predicates test_wait_events`.
   Deps: 1, 3
   Traps:
   - `MAX_TIMEOUT` is 30 s.
   - `not_confirmed` is not failure.
   Skills: none

7. `src/ai_mirror/a11y.py` (`find` 342, `_node` 168: Collection
   `get_matches` per application with a `MatchRule` of role and states,
   falling back to `_walk` 205; `labelled_by` names (at most 3) and the
   `caret` offset on nodes), `src/ai_mirror/measured.md`,
   `tests/test_a11y_collection.py` (new).
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_a11y_collection test_a11y_targeting test_a11y_init`.
   The manager measures the medians live.
   Deps: none
   Traps:
   - The same deadline, `VISIT_CAP` and `Atspi.set_timeout` apply (#146
     step 7).
   - GTK4 has no Collection.
   Skills: none

8. `src/ai_mirror/mcp.py` (`compare_capture` 287, `COMPARISON` 38: keep the
   PPM in memory, add `changed_box` (global) and `unchanged_streak`),
   `tests/test_compare_box.py` (new), `docs/usage.md`.
   → verify by `PYTHONPATH=tests python3 -B -m unittest test_compare_box test_capture_comparison`.
   Deps: 1
   Traps: one baseline only; in memory only.
   Skills: none

9. `plugin/AgentOverlay.qml:108`: the comment says `baseline_surfaces`.
   → verify by `grep -rn baseline_layers plugin/` (no output).
   Deps: 4 (same file)
   Traps: none
   Skills: none

10. (PR B) `src/ai_mirror/privacy.py` (new `maskable` next to `refuse` 83),
    `src/ai_mirror/control.py` (`screenshot` 1385: `mask_private` default
    true, the five-stage check in the spec, and `masked: [{class:
    "<withheld>", box}]`), `src/ai_mirror/mcp.py`/`api.py`/`cli.py`,
    `tests/test_masking.py` (new), `docs/usage.md`.
    → verify by `PYTHONPATH=tests python3 -B -m unittest test_masking test_privacy_hardening test_window_capture`.
    Red run first. A live check by the manager follows.
    Deps: 1, PR A merged
    Traps:
    - OCR, `compare` and `settled` keep refusing.
    - Titles stay withheld.
    - The #146 capture-event check still runs.
    Skills: none

11. (PR B) `src/ai_mirror/control.py` (`set_owner` 484: mode `handoff`;
    `control resume` owner-only; watchdog 799 honours `handoff.until`; the
    helper gets `C`), `src/ai_mirror/wait.py` (`OWNERS` adds `handoff`),
    `src/ai_mirror/mcp.py`/`api.py`/`cli.py`, `plugin/AgentConfirmDialog.qml`
    (the corner handoff card without keyboard focus until clicked),
    `plugin/AgentOverlay.qml` (shows the card when the owner is `handoff`),
    `tests/test_handoff.py` (new), `tests/compositor/scenario.py` (handoff,
    then `control resume`, then input lands), `docs/usage.md`.
    → verify by `PYTHONPATH=tests python3 -B -m unittest test_handoff test_grant_ownership test_invariants`,
    `node --test tests/test_confirm_keys.mjs`, and
    `nix run .#compositor-check` with a clean environment.
    Red run first.
    Deps: 10
    Traps:
    - Revocation publishes the generation before signalling.
    - An unattended grant gets `invalid`.
    - `ConfirmKeys.js` is unchanged.
    - The reason text is data.
    Skills: none

## Starting points and ownership

| Step | Base | Owns |
|---|---|---|
| 1 | 2eee629 | `image.py`, `tests/test_image.py` |
| 2 | 2eee629 | `host.window_at`; the `run_batch` pointer admission and focus wait; `api` `hit` |
| 3 | 2eee629 | `events.Recorder` condition; `wait.until` and `poll` |
| 7 | 2eee629 | `a11y.find`/`_node`; `measured.md` |
| 4 | after 2 | `run_batch` highlight hunk; overlay QML; policy key |
| 5 | after 1, 2 | `screenshot` marks; `FRAMES`/`from_frame`; `input` mark |
| 6 | after 1, 3 | the new wait predicates |
| 8 | after 1 | `compare_capture` |
| 9 | after 4 | the QML comment |
| 10–11 | after PR A merges | as listed |

Steps 1, 2, 3 and 7 start in parallel. The manager integrates each with
`git apply -3`, reruns the step's red and green runs, and commits it.

## Post-merge

1. After both PRs: tick #149's checklist, and close #149 once each item has
   a recorded check.

## Tests

- `python3 -B -m unittest discover -s tests`: OK after every step.
- `nix flake check`; `nix build .#ai-mirror .#ai-mirror-input .#plugin`:
  exit 0 before each PR.
- `env -i HOME="$HOME" USER="$USER" PATH="$PATH" TERM=dumb nix run .#compositor-check`:
  exit 0 before each PR.
- **Live checks** by the manager, under a grant the owner answers, before
  each PR:
  - PR A: O1, O3, O4, O7;
  - PR B: O5, O8.

## Rollback

- Revert the PR's merge commit.
- **The new features stay quiet unless used:** `marks`, `wait` predicates
  and `handoff` do nothing unless asked for.
- **The rest change behaviour by default:**
  - the highlight can be turned off with the `highlight` policy key;
  - masking with `mask_private: false`;
  - the hit-test admission and the event-driven `wait` are reverted with
    the PR.

## Deviations

None yet.

## Evidence

## Review triage
