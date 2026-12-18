---
status: approved
issue: 150
spec: spec/2026-12-18-150-scoped-consent.md
coders:
  1: agy      # independent: host.py and its own test file, passes its own check alone
  2: codex    # heavy and long: the keyboard gate in control.py (#29, #39)
  3: codex    # heavy: the focus refusal and the grant window baseline; Deps 2 (same file), so the same Codex session
  4: agy      # independent once 2 is integrated: moved-window and hidden-workspace tests plus the hint in control.py
  5: agy      # independent: one new test file
  6: codex    # heavy fixture work, independent once 2 and 3 are integrated
tiers:
  1: "standard — new parser around a fixed hyprctl repl snippet, with unit tests"
  2: "heavy — security: decides when a keystroke may be sent past a new surface (#29, #39)"
  3: "heavy — privacy: the refusal names the focused window, so private windows must stay withheld"
  4: "standard — regression tests for moved windows and a one-line hint, with a regression check"
  5: "standard — invariant test over the revocation paths, with its own check"
  6: "standard — compositor fixture and scenario; the check is the compositor run itself"
  7: "light — documentation and measured.md only, with an existing check"
reviewers:
  - codex      # plan review (agent-team default)
  - codex-diff # diff review of the agy steps 1, 4 and 5
  - agy-diff   # diff review of the Codex steps 2, 3 and 6
files:
  - src/ai_mirror/host.py
  - src/ai_mirror/control.py
  - src/ai_mirror/mcp.py          # only the observation-denied filter for the new fields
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
- **Typing is refused only for surfaces that can take the keyboard.** The test is the layer's `keyboard_interactivity` (Hyprland 0.57 Lua `hl.get_layers()`: 0 none, 1 exclusive, 2 on-demand).
  - Interactivity 0 never blocks.
  - 1, 2, or unmeasurable (0.56.2, an error, a missing field) refuses as today. Fail closed.
- **Refusals say how to continue.** They carry `blocking: [{namespace, address, interactivity}]` and the next step.
- **A dialog that takes focus is named, never followed** (#29). A private window stays withheld everywhere in the error.
- **Moved windows are reachable.** Geometry is re-read every line, and coordinates are global.
- **End-to-end in the VM.** The compositor check runs one task under a single confirm: a second output, a pop-up menu, zenity's file chooser, a keyboard-less toast.

**Measured,** 2026-12-18 on Hyprland 0.57.0. The Lua `hl.get_layers()` snippet, run 15 times as `hyprctl repl '<snippet>'`, had a median of 17 ms. The bar, dock, ai-mirror frame, notifications and background read 0, and `nixi-companion` reads 2. The VM's 0.56.2 binary has `hl.get_layers` and `hyprctl repl` but no `keyboard_interactivity` string.

**Correction of the spec's wording.** The spec's hint "address it with `input --layer <namespace>`" names a flag that does not exist. `--layer` belongs to `wait`, and `input` addresses a layer with `--window <layer address>` (`cli.py:93`). The plan uses the real flags. The decision is unchanged.

## Prerequisites

- **Before step 1:** #147, #151 and #153 are merged and `feat/150-scoped-consent` is rebased onto `master`. If the owner asks to start earlier, cut the implementation from `feat/149b-mask-handoff` and record that under Deviations.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 One grant covers the whole desktop; nothing asks again; it ends only by the listed paths | tests/test_grant_scope.py; compositor scenario with exactly one confirmation dialog | pre-merge |
| O2 Pop-ups, dialogs and file choosers are reachable with the same tools | tests/test_focus_refusal.py; compositor steps 2–3 | pre-merge |
| O3 A window moved to another output or workspace stays reachable | tests/test_moved_window.py; compositor step 5 | pre-merge |
| O4 A surface that cannot take the keyboard never blocks typing; others refuse with a way forward | tests/test_layer_keyboard.py; tests/test_new_surfaces.py; compositor step 4; live toast check on 0.57 | pre-merge |
| O5 A scripted task runs end to end in the compositor check under one grant | `nix run .#compositor-check` | pre-merge |

## Steps

1. **`src/ai_mirror/host.py`: `layer_keyboard() -> list[dict] | None`, next to `layers()`.**
   - A module constant `LAYER_KEYBOARD_LUA`, with no interpolation. For each mapped layer (`l.mapped`) it emits `address|namespace|layer|keyboard_interactivity`, one per line:
     ```lua
     local o={} for _,l in ipairs(hl.get_layers()) do if l.mapped then o[#o+1]=tostring(l.address).."|"..tostring(l.namespace).."|"..tostring(l.layer).."|"..tostring(l.keyboard_interactivity) end end return table.concat(o,"\n")
     ```
   - Run it with its own `subprocess.run(['hyprctl', '--instance', <sig>, 'repl', LAYER_KEYBOARD_LUA], stdin=DEVNULL, capture_output=True, timeout=1.0)`. Do not use `ctl`, which inherits stdin and can retry on reconnect, so it cannot hold a single 1 s deadline. Take the instance the same way `ctl` does.
   - Parse each line to `{address, namespace, level: int, interactivity: int}`.
   - Return `None` when:
     - the call fails, times out or exits non-zero;
     - any line does not split into 4 fields;
     - a level is not an int;
     - any interactivity is `nil` (0.56.2) or outside 0–2.
   - Reads are not guarded.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_layer_keyboard` (new). The test stubs `subprocess.run` and asserts:
   - argv ends in exactly `['repl', LAYER_KEYBOARD_LUA]`, with `stdin=DEVNULL` and `timeout=1.0`;
   - values 0, 1 and 2 parse;
   - `nil`, garbage, a 3-field line, a non-zero exit and `TimeoutExpired` each give `None`;
   - unmapped layers are absent, because the snippet filters them.

   Deps: none
   Traps: no free-form string reaches hyprctl; nothing inherits the MCP stdout.
   Skills: none

2. **`src/ai_mirror/control.py`: keyboard-capable rivals only, from one snapshot.**
   - **`_refuse_new_surfaces` (~1108).** When `host.layer_keyboard()` returns a list, it is the single snapshot for identity, level and interactivity: `new` and the departure check (`_furniture`, `KEYBOARD_LEVEL`, the #153 grant-keyed history) are computed from it, not from a second `host.layers()` read.
     - Surfaces with interactivity 0 are dropped from `new`.
     - Any other value refuses.
     - When it returns `None`, keep today's `host.layers()` path unchanged: every new or returned surface at `KEYBOARD_LEVEL` or above refuses.
   - **The two early returns stay as they are,** for reasons that do not bypass the check:
     - a failed `host.layers()` read on an ordinary grant: `_require_focus` already passed, and the hit-test still runs;
     - `furniture is None` when no baseline exists.

     Do not add new early returns.
   - **`_require_layer` rivals (~1182)** use the same snapshot when it is available. A rival with interactivity 0 is not a rival. A rival with 1, 2 or an unknown value still refuses, and `None` keeps today's rule.
   - **Both refusals** (`wrong_target`) gain the detail `blocking: [{namespace, address, interactivity (int or null)}]` and the message "wait for it to close (`wait --layer <namespace> --absent`), or type into it with `--window <its address>`".
   - **Observation-denied filtering.** Under the observation-denied response (`mcp.py` ~455–465, `control.py` ~1240–1251), `blocking` is filtered the way the existing detail fields are: namespace and address are withheld when observation is not allowed.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_new_surfaces test_handoff test_layer_typing test_verified_input test_observation_policy` (`test_new_surfaces` new). With `host.layer_keyboard` and the helper stubbed:
   - a toast with 0 lets typing through, and the helper gets the line;
   - 1, 2, an address missing from the snapshot, and `None` with a new surface each refuse with `blocking` and zero helper lines;
   - a returned surface with 0 passes;
   - a layer-addressed line with a 0-interactivity toast above passes, and one with a 1 above refuses;
   - the snapshot is read once per line;
   - observation-denied responses carry no namespace or address.

   Deps: 1
   Traps: #29 and #39 still refuse for capable surfaces; fail closed; tests cannot reach the desktop.
   Skills: none

3. **`src/ai_mirror/control.py`: the focus refusal names the focused window, from a grant window baseline.**
   - **`_finalize` (~666)** records `baseline_windows`: the sorted addresses of all windows from `host.windows()` at grant time. A failed read records nothing, and the key stays absent.
     - Handoff and resume keep it, because they copy the state.
     - `set_owner` does not touch it.
   - **`_require_focus` (~1014)**, on `focused != window`, reads `host.windows()` once.
     - **A non-private focused row** (`privacy.of` falsy) gives the detail `focused: {address, class, workspace, same_pid, opened_since_grant}`:
       - `same_pid` is the row's pid equal to the target row's pid;
       - `opened_since_grant` is `address not in baseline_windows`, or `null` when the baseline is absent.
     - **A private, missing or unreadable row** gives `focused: {withheld: true}`.
   - **The message** is chosen after the refusal:
     - "focus moved to <class> (<address>); if it is a dialog of this app, address it with window=<address>";
     - for withheld rows, "focus is on another window; observe again". It carries no address, class, title or workspace.

     Replace the existing message that interpolates the raw focused address.
   - **The click-then-type focus timeout (~1443–1464)** raises the same refusal through the same function, so it carries `focused` too.
   - **Partial-batch errors** (`_partial`) keep the details. The observation-denied filter withholds `focused` like `blocking`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_focus_refusal test_verified_input test_hit_test test_handoff test_observation_policy` (`test_focus_refusal` new). Cases:
   - a same-pid dialog opened after the grant;
   - another app's window that existed at the grant;
   - no baseline (`null`);
   - a private focused window: the entire serialized MCP error, including a partial-batch error after one delivered line, contains none of its address, class, title or workspace;
   - a failed lookup;
   - the click-then-type timeout path;
   - the baseline survives handoff and resume.

   Deps: 2 (same file and session)
   Traps: private windows withheld; the reason is chosen after the refusal (the `_require_focus` docstring).
   Skills: none

4. **Moved windows: `tests/test_moved_window.py` (new), plus a hint in `control.py` `_recheck_line` (~1344–1366).**
   - **Within one `run_batch`:**
     - a window-addressed click at a point inside the window on output 1 is delivered;
     - between lines, the stubbed `host.windows` moves the window to output 2;
     - a click at a point inside its new box is delivered;
     - a click at the old point refuses with zero button lines, because nothing translates old points.
   - **Hidden workspace.** When the pointer target window exists but its workspace is not visible, `_recheck_line` raises `wrong_target` with reason `hidden` and the message "window <address> is on a hidden workspace; bring it up with `window focus <address>`". It is selected only when the target row exists and its workspace is not in `host.visible_workspaces()`; an ordinary miss keeps its current message. The test covers both.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_moved_window test_hit_test`.
   Deps: 2 (integrated first, because both touch `control.py`)
   Traps: tests cannot reach the desktop; the hint never changes whether a line is sent.
   Skills: none

5. **`tests/test_grant_scope.py` (new): one grant, fixed endings.**
   - **The invariant.** A valid live grant (owner `agent` or `handoff`) ends only through the revocation path (`_revoke_locked` / `_finish_revocation`) with one of the documented reasons. Handoff is a pause of the same grant, not an ending.
     - From `_ended`: `instance-changed-revoke`, `holder-exited`, `expired` (inactivity deadline, or handoff limit), `legacy` (a pre-#146 grant that must be renewed), `idle`.
     - From `set_owner('off')`: release by the human or by the holder itself.
     - Pending-request expiry and denial end a request, not a grant, and are listed separately.
   - **A static check** parses `control.py` with `ast`. It collects every string literal returned from `_ended` and every event name passed to `_audit_transition` on a revocation path, and asserts the set equals the documented list. An ending added later fails this test until the list and the docs change, which needs a plan of its own.
   - **Driven checks:** each `_ended` reason, with stubs, revokes to `off`. No tool in `mcp.SPECS`, called under a held grant, writes `owner: pending`. `control agent` during a grant raises `not_owner`.

   → verify by `PYTHONPATH=tests python3 -B -m unittest test_grant_scope`.
   Deps: none
   Traps: none
   Skills: none

6. **`tests/compositor/`: one task under one confirm.**
   - **`guest.nix`:** add `pkgs.zenity` to the guest packages, next to `pkgs.python3` (~line 155).
   - **Second output.** Fixture setup in `driver.py`, before the scenario starts:
     - run `hyprctl output create headless` (it creates the output `HEADLESS-2`);
     - add an `hl.monitor({ output = "HEADLESS-2", mode = "800x600@60", position = "800x0", scale = 1 })` line to `hyprland.lua`, next to the existing monitor lines (~8–9);
     - add a workspace rule binding workspace 9 to it.
   - **Pop-up menu.** In `qml/target.qml`, a button opens a Quickshell `PopupWindow` (an xdg_popup) with one item. Choosing it sets the window title to `popup-chosen`.
   - **Toast.** A new `qml/toast.qml` layer with `WlrKeyboardFocus.None` at the overlay level, mapped while the trigger file `/run/ai-mirror-fixture/toast` exists. The trigger works like the existing `start-batch` files.
   - **`scenario.py`: a new function `one_grant_task(mcp)`,** called right after the first `control agent` confirmation and before the existing handoff and resume part. It asserts the confirmation dialog opened exactly once from the request through the end of the task; the fixture log already prints dialog opens. Then:
     1. Request is confirmed once.
     2. Click the popup button, then click its item (the hit-test applies). The title becomes `popup-chosen`.
     3. Start `zenity --file-selection` with `launch`, or with the fixture's spawn helper if `launch` needs a desktop entry. Type with `window=<target>` and expect `wrong_target` with `focused.address` equal to zenity's window and `same_pid: false`. Retarget with `window=<zenity>`, type `/etc/hostname`, then press Enter. zenity's stdout, captured by the fixture, equals `/etc/hostname`.
     4. Create the toast trigger and read `host.layer_keyboard()` in the guest.
        - On `None` (0.56.2): typing into the target gets `wrong_target` with a `blocking` entry for the toast namespace. Remove the trigger, wait for `--layer <toast> --absent`, and typing lands.
        - On a list: typing lands with the toast up.
     5. `window workspace 9` on the target. `windows` shows its monitor is `HEADLESS-2`. `window focus` it, type `moved`, and read it back with ctrl+A and ctrl+C plus `clipboard read`, the way the existing scenario reads text.
     6. Continue into the existing scenario (handoff, resume, …).

   → verify by `nix run .#compositor-check` from a clean environment, passing, with the new log lines `one-grant task verified` and the dialog-open count of 1.
   Deps: 2, 3
   Traps: herdr env stripped; the manager runs the check (workers do not run `nix run`); a timeout while the host load is above 20 is environmental, so rerun when it is lower; nothing inherits the MCP stdout.
   Skills: none

7. **`docs/usage.md` and `src/ai_mirror/measured.md`** (manager).
   - A "What one grant covers" section: all outputs as one desktop, all windows and layers, pop-ups, file choosers, moved windows. It ends with the documented list of grant endings from step 5.
   - A table of each refusal and the step past it:
     - `wrong_target` from a new surface carries `blocking`: wait for it, or `--window <layer address>`;
     - `wrong_target` from focus carries `focused`: retarget;
     - `hidden`: `window focus`;
     - `sensitive`: masking or a human.
   - The guidance that untargeted input goes to whatever has focus, so prefer `window=` for anything that matters.
   - The `input` row mentions `blocking` and `focused`.
   - `measured.md`: the `hyprctl repl` median with its command, and the interactivity values seen on this host.

   → verify by `python3 -B -m unittest discover -s tests` and a read-through against the code.
   Deps: 2, 3, 4, 5, 6
   Traps: none
   Skills: none

## Post-merge

None. The live check is pre-merge (O4).

## Tests

- `python3 -B -m unittest discover -s tests`: all pass.
- `node --test tests/test_confirm_keys.mjs`: passes.
- `nix flake check` and `nix build .#ai-mirror .#ai-mirror-input .#plugin .#ai-mirror-overlay`: exit 0.
- `nix run .#compositor-check` from a clean environment: exit 0.
- Live, owner-approved, on Hyprland 0.57: a layer with interactivity 0 mapped while the agent types into a scratch window does not refuse. A layer with 2 does, and carries `blocking`.

## Rollback

Revert the merge commit. `baseline_windows` is an extra key in the state file that older code ignores, so there is nothing to migrate.

## Deviations

- Prerequisites: on 2026-12-18 the owner chose to start before #147, #151 and #153 merge. `feat/150-scoped-consent` merges `feat/149b-mask-handoff` (#153), which carries origin/master (#144) through the stack. Its PR is stacked on #153.
- Step 2: `run_batch`'s delivery note for a layer target no longer calls it "the topmost surface on screen". A surface that never takes the keyboard (interactivity 0) may now sit above it.
- Step 3: both focus refusals end in "; input was NOT sent." (the plan's wording without it). A refusal says nothing was sent, and `_partial` strips that clause, so a partial-batch error keeps the hint.
- Step 6: the second output is created by name, `hyprctl output create headless FIXTURE2`, like the existing `FIXTURE` output, and not as `HEADLESS-2`. In the guest an unnamed headless output is called `HEADLESS-1`, so the plan's name never appeared and the first run timed out waiting for it.
- Step 7: the docs describe the endings as the code does. `idle` is the inactivity deadline. `expired` is a handoff's time limit or a lapsed pending request. Step 5's text had put the inactivity deadline under `expired`. The reason set the test pins is unchanged.

## Evidence

- 1: `PYTHONPATH=tests python3 -B -m unittest test_layer_keyboard` → OK (5 tests); full suite OK; live read-only `host.layer_keyboard()` on Hyprland 0.57 → bar, dock, frame, notifications at interactivity 0
- 1 red: `PYTHONPATH=tests python3 -B -m unittest test_layer_keyboard` at 140ddb2 with the step 1 worktree's new test file copied in → FAILED (errors=10, one per test and subtest: no `layer_keyboard`)
- 2: `PYTHONPATH=tests python3 -B -m unittest test_new_surfaces test_handoff test_layer_typing test_verified_input test_observation_policy` → OK (111 tests); full suite OK (959); live: `host.layer_keyboard()` and `host.layers()` give identical addresses and levels on Hyprland 0.57
- 2 red: `PYTHONPATH=tests python3 -B -m unittest test_new_surfaces` at c020550 → FAILED (failures=2, errors=6)
- 5: `PYTHONPATH=tests python3 -B -m unittest test_grant_scope` → OK (5 tests; the static set of `_ended` reasons matches the plan's list); full suite OK
- 3: `PYTHONPATH=tests python3 -B -m unittest test_focus_refusal test_verified_input test_hit_test test_handoff test_observation_policy` → OK; full suite OK (969)
- 3 red: `PYTHONPATH=tests python3 -B -m unittest test_focus_refusal` at 4c06ae5 (test file from the step 3 worktree) → FAILED (failures=3, errors=3); the serialized MCP error exposed the synthetic private address
- 4: `PYTHONPATH=tests python3 -B -m unittest test_moved_window test_hit_test` → OK (14 tests); full suite OK
- 6: `env -i HOME="$HOME" USER="$USER" PATH="$PATH" TERM=dumb nix run .#compositor-check` → exit 0; `one-grant task verified (confirmation dialog opens: 1)`, with popup, zenity refusal and retarget, toast (None branch on 0.56.2) and workspace 9 on FIXTURE2 asserted inline
- O5: `nix run .#compositor-check` → exit 0, `one-grant task verified (confirmation dialog opens: 1)`
- 7: `python3 -B -m unittest discover -s tests` → OK; docs/usage.md "What one grant covers" and the `input` row read against `_ended`, `_blocked_by` and `_focus_refusal`; measured.md layer_keyboard median 16.7 ms over 21 calls on 0.57.0
- O1: tests/test_grant_scope.py; compositor `one-grant task verified (confirmation dialog opens: 1)`
- O2: tests/test_focus_refusal.py; compositor popup and zenity sub-steps (4cc2a47)
- O3: tests/test_moved_window.py; compositor workspace 9 on FIXTURE2 (4cc2a47)
- 4 (review fixes): `PYTHONPATH=tests python3 -B -m unittest test_moved_window` → FAILED (failures=3) without the fix, OK with it (17 tests with test_hit_test); full suite OK
- O4: live on Hyprland 0.57.0 (owner-approved, self-confirmed, CLI from this branch): a layer `aim150-toast` mapped after the grant with `WlrKeyboardFocus.None` read as interactivity 0, and `ai-mirror input --window <scratch foot>` typed `o4-live` into the scratch file; the same toast with `OnDemand` read as 2 and got `wrong_target` with `blocking: [{namespace: aim150-toast, address, interactivity: 2}]` and the wait-or-retarget hint, nothing typed; control off and both surfaces gone afterwards
- O4: tests/test_layer_keyboard.py; tests/test_new_surfaces.py; compositor toast sub-step (None branch on 0.56.2)

## Review triage

- codex r1: 9 findings
- codex r1 F1 [blocker] keyboard decision taken from two layer snapshots; the failed-read early returns => fixed (step 2: one Lua snapshot is authoritative; the early returns are kept for stated reasons and no new ones are added)
- codex r1 F2 [blocker] the private focused window leaked through the message and serialized error => fixed (step 3: a generic message for withheld rows; the whole serialized error, partial batches included, is tested; observation-denied filtering)
- codex r1 F3 layer-addressed typing kept refusing for keyboard-less rivals; wrong hint flag => fixed (step 2 covers `_require_layer`; hint uses `--window <layer address>`; spec wording corrected above)
- codex r1 F4 the scenario lacked an xdg_popup, used a nonexistent `window move`, and ran after a resume => fixed (step 6: PopupWindow click, `window workspace 9` on a second output, a separate single-confirm task asserting one dialog open). Standalone zenity is kept: it is an app's file chooser in its own process, the case the spec chose.
- codex r1 F5 no grant window baseline for `opened_since_grant`; the click-then-type timeout path => fixed (step 3: `baseline_windows` recorded at `_finalize`, kept across handoff; the timeout path tested)
- codex r1 F6 the ending list omitted legacy and holder release and could not catch new endings => fixed (step 5: documented invariant, static `ast` check over `_ended` and `_audit_transition`, legacy and holder release listed)
- codex r1 F7 the moved-window test assumed translated points; the hidden-workspace hint was undefined => fixed (step 4: explicit points on each output, old point refuses; `hidden` selected only for an existing target on a non-visible workspace)
- codex r1 F8 `ctl` inherits stdin and retries; the snippet did not filter mapped => fixed (step 1: its own subprocess call with stdin DEVNULL and a 1 s timeout; the snippet filters `l.mapped`)
- codex r1 F9 step 0 had no tier; coder reasons; step 4's control.py edit; step 7 deps => fixed (prerequisites section; coder reasons restated; step 4 depends on 2; step 7 depends on 2–6)
- codex-diff r1: 7 findings
- codex-diff r1 F1 [blocker] test_grant_scope's ast check ignored events outside the allowlist and skipped set_owner's variable event => fixed (manager commit after 3d5498f: events traced to their literal sources; unresolved expressions fail)
- codex-diff r1 F2 [blocker] the tool sweep called tools with empty arguments, so handlers never ran, and only the final owner was sampled => fixed (valid arguments per tool under a fresh grant; every state write checked for pending)
- codex-diff r1 F3 the tool sweep could read a live accessibility bus or Hyprland => fixed (read seams stubbed; unexpected subprocess calls blocked)
- codex-diff r1 F4 the driven endings did not check which reason reached the revocation path; pending expiry was driven on a grant => fixed (reason asserted at _finish_revocation; pending expiry and denial driven separately)
- codex-diff r1 F5 layer_keyboard raised UnicodeDecodeError instead of returning None => fixed (host.py; regression test)
- codex-diff r1 F6 the mapped-only filter was not pinned independently of the production constant => fixed (test_layer_keyboard checks the Lua text)
- codex-diff r1 F7 step 1 Evidence gave 10 tests and a red run against a file absent at 140ddb2 => fixed (Evidence lines corrected)
- agy-diff r1: 2 findings
- agy-diff r1 F1 an unplanned wording change in run_batch's delivery note => fixed (recorded under Deviations)
- agy-diff r1 F2 test_new_surfaces checked only half of the hint and not the rival refusal's hint => fixed (both hints asserted on both refusals)
- codex-diff r2: 3 findings
- codex-diff r2 F1 [blocker] the hidden-workspace hint confirmed that a private target exists and that its workspace is hidden => fixed (manager: hint skipped for private rows; test_moved_window asserts the miss reads exactly like a miss on an absent address)
- codex-diff r2 F2 a failed visible-workspace read during the hint changed the refusal's code to unavailable => fixed (the hint's read is optional; the refusal stays wrong_target)
- codex-diff r2 F3 a pinned window outside the click got the hidden hint => fixed (pinned rows keep the plain miss)
- agy-diff r2: not obtained (head_moved: the manager committed step 7 during the run)
- agy-diff r3: 0 findings
