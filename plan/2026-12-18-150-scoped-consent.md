---
status: draft
issue: 150
spec: spec/2026-12-18-150-scoped-consent.md
coders:
  1: agy      # independent: host.py and its own test file only
  2: codex    # heavy and long: the keyboard gate; Codex has the #149 gate context
  3: codex    # same Codex session as 2, after 2 is integrated: same function family in control.py
  4: agy      # independent: tests only, no production change expected
  5: agy      # same agy session as 4: tests only
  6: codex    # independent once 2 and 3 are integrated: the compositor fixture Codex extended in #149
tiers:
  1: "standard — new parser around a fixed hyprctl repl snippet, with unit tests"
  2: "heavy — security: decides when a keystroke may be sent past a new surface (#29, #39)"
  3: "heavy — privacy: the refusal names the focused window, so private windows must stay withheld"
  4: "standard — regression tests for moved-window geometry and the hidden-workspace message"
  5: "standard — invariant tests on the revocation paths and on pending requests"
  6: "standard — compositor fixture and scenario; the check is the compositor run itself"
  7: "light — documentation and measured.md only, with an existing check"
reviewers:
  - codex      # plan review (agent-team default)
  - codex-diff # diff review of the agy steps 1, 4 and 5
  - agy-diff   # diff review of the Codex steps 2, 3 and 6
files:
  - src/ai_mirror/host.py
  - src/ai_mirror/control.py
  - src/ai_mirror/api.py          # passes the new refusal fields through
  - src/ai_mirror/mcp.py          # only if the error shape needs the new fields
  - src/ai_mirror/measured.md
  - docs/usage.md
  - tests/**
  - plan/2026-12-18-150-scoped-consent.md
dependencies:
  - tests/compositor/guest.nix    # adds zenity to the test VM only
---

# Plan: one grant covers the whole desktop, without mid-task stops

These are the approved spec's decisions, so this plan can be implemented on its own.

- **A grant covers everything.** One grant covers every output, window, pop-up, file chooser and layer. Nothing during a grant asks the human again.
- **Typing is refused only for surfaces that can take the keyboard.** The test is the layer's `keyboard_interactivity`, read with one fixed `hyprctl repl` Lua snippet (Hyprland 0.57 `hl.get_layers()`; 0 none, 1 exclusive, 2 on-demand).
  - Interactivity 0 never blocks.
  - 1, 2, or unmeasurable (0.56, an error, a missing field) refuses as today.
- **Refusals say how to continue.** They carry `blocking: [{namespace, address, interactivity}]` and the next step: `wait --layer <ns> --absent`, or `input --layer <ns>`.
- **A dialog or file chooser that takes focus is named, never followed.** `wrong_target` carries `focused: {address, class, workspace, same_pid, opened_since_grant}` for a non-private window, and withholds it for a private one. Typing never follows focus automatically (#29).
- **Moved windows are already reachable.** Geometry is re-read every line. This work adds proof.
- **End-to-end in the VM.** The compositor check gets a second headless output, zenity's file chooser and a keyboard-less toast layer, and runs one task under a single grant.
- **Measured.** `hyprctl repl` takes a median of 17 ms on this host (15 runs, 2026-12-18). It is queried only when the new-surface set is non-empty.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 One grant covers the whole desktop; nothing asks again; it ends only by the listed paths | tests/test_grant_scope.py; compositor scenario under one confirm | pre-merge |
| O2 Pop-ups, dialogs and file choosers are reachable with the same tools | tests/test_focus_refusal.py; compositor steps 1–2 | pre-merge |
| O3 A window moved to another output or workspace stays reachable | tests/test_moved_window.py; compositor step 4 | pre-merge |
| O4 A surface that cannot take the keyboard never blocks typing; others refuse with a way forward | tests/test_layer_keyboard.py; tests/test_new_surfaces.py; compositor step 3; live toast check on 0.57 | pre-merge |
| O5 A scripted task runs end to end in the compositor check under one grant | `nix run .#compositor-check` | pre-merge |

## Steps

0. **Branch.** After #147, #151 and #153 merge, rebase `feat/150-scoped-consent` onto `master`. If the owner asks to start earlier, cut the implementation from `feat/149b-mask-handoff` instead and record the deviation, as #149 PR B did.
   Deps: none (manager)

1. **`src/ai_mirror/host.py`: `layer_keyboard(timeout=1.0) -> dict[str, int] | None`.**
   - A module constant `LAYER_KEYBOARD_LUA`, with no interpolation:
     ```lua
     local o={} for _,l in ipairs(hl.get_layers()) do o[#o+1]=tostring(l.address).."="..tostring(l.keyboard_interactivity) end return table.concat(o," ")
     ```
   - Run it through the existing `ctl` helper as `hyprctl repl <constant>`, with `stdin=DEVNULL`.
   - Parse it into `{address: int}`.
   - Return `None` when:
     - the call fails or times out;
     - any token does not parse;
     - any value is `nil`, which is how 0.56.2 reports the missing field;
     - any value is outside 0–2.
   - Reads are not guarded.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_layer_keyboard` (new): 0/1/2 parse, `nil` gives `None`, garbage gives `None`, a timeout gives `None`, and the argv is exactly the constant.
   Deps: 0
   Traps: no free-form string reaches hyprctl; nothing inherits the MCP stdout.
   Skills: none

2. **`src/ai_mirror/control.py`: `_refuse_new_surfaces` (~1108) filters by interactivity.**
   - Keep the existing new-or-returned computation (`_furniture`, `KEYBOARD_LEVEL`, and the grant-keyed departure history from #153).
   - When `new` is non-empty, call `host.layer_keyboard()` once:
     - drop the surfaces whose measured value is 0;
     - refuse for 1, 2, a surface missing from the map, or a `None` result.
   - The refusal (`wrong_target`) gains `blocking: [{namespace, address, interactivity (int or null)}]` and the next-step text from the spec. `MirrorError` carries the extra fields through `api.py` and `mcp.py`, the way `delivered`/`of` already do.
   - The handoff path's "cannot verify mapped layers after handoff" refusal is unchanged.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_new_surfaces test_handoff test_layer_typing test_verified_input` (`test_new_surfaces` new): a toast with 0 lets typing through; 1, 2, missing or `None` refuse with `blocking`; a returned surface with 0 passes; the query runs only when `new` is non-empty.
   Deps: 1
   Traps: #29 and #39 must still refuse for surfaces that can take the keyboard; fail closed; tests cannot reach the desktop (stub `host.layer_keyboard`).
   Skills: none

3. **`src/ai_mirror/control.py`: the `_require_focus` (~1014) refusal names the focused window.**
   - On `focused != window`, read `host.windows()` once.
   - For a non-private focused row (`privacy.of` is falsy), add `focused: {address, class, workspace, same_pid (pid equal to the target's), opened_since_grant (address not in the grant's window baseline, or `null` if no baseline exists)}`.
   - A private row gives `focused: {withheld: true}` with no class or title.
   - The message: "focus moved to <class> (<address>); if it is a dialog of this app, address it with window=<address>". It names only the class, never the title.
   - Nothing is sent, as today.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_focus_refusal test_verified_input test_hit_test` (`test_focus_refusal` new): a same-pid dialog, another app, a private focused window (withheld), and a failed lookup (the refusal still has no `focused`).
   Deps: 2 (same session and file)
   Traps: private windows withheld; the reason is chosen after the refusal, never as part of deciding it (`_require_focus` docstring).
   Skills: none

4. **`tests/test_moved_window.py` (new): moved-window proof.**
   - Within one `run_batch`, a window-addressed click, then a move of that window between lines (stubbed `host.windows` returning new `at` on another output), then a second click. The second line's hit-test uses the new geometry, and both lines are delivered to the right global points.
   - A window on a hidden workspace refuses pointer input, and the message names `window focus <address>`. If that text is missing, add it in `control.py` (one line) and record it under Deviations.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_moved_window`.
   Deps: 0
   Traps: tests cannot reach the desktop.
   Skills: none

5. **`tests/test_grant_scope.py` (new): one grant, fixed endings.**
   - The ending reasons from `_ended` and `set_owner`/`_finish_revocation` are collected by driving each path against stubs. They must equal the documented list: human off, handoff expiry, holder exit, inactivity, instance change. If the code has another legitimate ending, add it to the list and to the docs in step 7, and record it under Deviations.
   - No tool in `mcp.SPECS`, called under a held grant, writes `owner: pending`. `control agent` during a grant raises `not_owner`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_grant_scope`.
   Deps: 0
   Traps: none
   Skills: none

6. **`tests/compositor/`: the end-to-end task.**
   - `guest.nix`: add `pkgs.zenity` to the guest only.
   - Fixture setup: `hyprctl output create headless`, then place the new output right of the first in `hyprland.lua` or with a setup dispatch.
   - `qml/`: a toast layer with `WlrKeyboardFocus.None` at the overlay level, mapped and unmapped on a fixture trigger file, like the existing `start-batch` triggers.
   - `scenario.py`, after the existing handoff part and under the same grant, with no confirm in between:
     1. Start `zenity --file-selection`, then type with `window=<app>`. Expect `wrong_target` with `focused.address` equal to the dialog.
     2. Retarget to the dialog, type a path, press Enter. zenity's stdout equals the path.
     3. Map the toast and check `host.layer_keyboard()`. On `None` (0.56.2), typing gets `wrong_target` with a `blocking` entry; unmap the toast and typing lands. On a measured 0 it lands directly.
     4. `window move` the target to the second output, type, and read the text back.
     5. `control off`.

   → verify by `nix run .#compositor-check` (clean env) passing, with the scenario's new log lines.
   Deps: 2, 3
   Traps: herdr env stripped; the manager runs the check (workers do not run `nix run`); a timeout under a host load above 20 is not a failure of the step, so rerun when the load is lower.
   Skills: none

7. **`docs/usage.md` and `src/ai_mirror/measured.md`** (manager).
   - A "What one grant covers" section: all outputs, all windows and layers, pop-ups, file choosers, moved windows. A table of each refusal (`wrong_target` new surface with `blocking`, `wrong_target` focus with `focused`, hidden workspace, `sensitive`) with the step that gets past it.
   - The input row mentions `blocking` and `focused`.
   - `measured.md`: the `hyprctl repl` median and the interactivity values seen on this host.

   → verify by `python3 -B -m unittest discover -s tests` (the docs tests) and a read-through against the code.
   Deps: 2, 3, 6
   Traps: none
   Skills: none

## Post-merge

None. The live check is pre-merge (O4).

## Tests

- `python3 -B -m unittest discover -s tests`: all pass.
- `node --test tests/test_confirm_keys.mjs`: passes.
- `nix flake check` and `nix build .#ai-mirror .#ai-mirror-input .#plugin .#ai-mirror-overlay`: exit 0.
- `nix run .#compositor-check` from a clean environment: exit 0.
- Live (owner-approved, pre-merge): a toast-like layer with interactivity 0 during typing on 0.57 does not refuse, and an on-demand layer does.

## Rollback

Revert the merge commit. The change is local to the refusal logic and tests; no state format changes, so there is nothing to migrate.

## Deviations

None yet.

## Evidence

## Review triage
