---
status: approved
issue: 150
intent: intent/2026-12-18-150-scoped-consent.md
---

# Spec: one grant covers the whole desktop, without mid-task stops

Builds on the gate after #147, #151 and #153 (hit-testing, handoff, the
grant-keyed layer history). Implementation starts once those are on `master`.

## Measured facts (2026-12-18)

- **No interactivity field in `hyprctl layers -j`.** It reports only `address, x, y, w, h, alpha, namespace, pid`. Confirmed in the 0.57.0 binary's format string.
- **The Lua API has it.** Hyprland 0.57's `hl.get_layers()` returns `HL.LayerSurface` objects with `keyboard_interactivity`, using the protocol enum: 0 none, 1 exclusive, 2 on-demand. It also returns `namespace`, `address`, `layer`, `mapped` and `pid`. `hyprctl repl '<lua>'` evaluates a getter and prints the result.
- **What this desktop shows.** The bar, dock, ai-mirror frame, notifications and background are all `0` (none). `nixi-companion` is `2` (on-demand).
- **Not in 0.56.2.** The compositor check pins nixpkgs Hyprland 0.56.2. Its binary has `hl.get_layers` and `hyprctl repl`, but no `keyboard_interactivity` key, so the VM exercises the fallback below.
- **No dialog links in windows.** `HL.Window` has no `parent`, `modal` or `transient_for`. `pid` is available.

## Design

### O4: refuse typing only for surfaces that can take the keyboard

- **`host.layer_keyboard()`.** One fixed `hyprctl repl` Lua snippet, a constant with no interpolation. It returns `{address: interactivity}` for mapped layers, or `None` when:
  - the call fails or times out (1 s);
  - the output does not parse;
  - any layer lacks the field, as on 0.56.

  No string from the agent ever reaches `repl`, so this follows the "no free-form string reaches hyprctl dispatch" invariant: the snippet is a constant, like `READS` in `shell.py`.
- **`_refuse_new_surfaces`** (`control.py:1108`) keeps its "new or returned since the grant" set, then filters it:
  - **Interactivity 0 (none):** dropped. Such a surface cannot take keyboard focus, so it can never be where a keystroke lands. This covers toasts, OSDs, the frame and the bar.
  - **1 (exclusive) or 2 (on-demand):** still refuses.
  - **`None` (not measurable):** refuses as today. Fail closed.
- **Saying what to do next.** The refusal message gains steps the agent can take by itself:
  - "wait for it to close: `wait --layer <namespace> --absent`";
  - or "address it directly with `input --layer <namespace>`".

  It also gains `blocking: [{namespace, address, interactivity}]`, so an agent can act on it without parsing prose.

### O2: pop-ups and file choosers

- **Pop-up menus** (xdg_popup) are part of their window. A click lands through the existing hit-test, and typing goes to the window, which owns the popup's grab. This is already the case; the compositor scenario proves it.
- **Dialogs and file choosers** are new toplevel windows: GTK's own, or the portal's in another process. When the agent types with `window=<app>` and focus has moved to the dialog, `_require_focus` (`control.py` ~1014) refuses with `wrong_target`, correctly, but today the message names only an address. It gains:
  - `focused: {address, class, workspace, same_pid, opened_since_grant}` for a non-private focused window, so the agent can retarget in one step. A private window keeps it withheld.
  - The message: "focus moved to <class> (<address>), likely a dialog of this app; address it with `window=<address>`".

  Nothing is delivered to a window the agent did not name. Focus following is not automatic, because typing where the agent did not aim is the #29 failure.
- **Untargeted input** (no `window`) is unchanged. It goes to whatever has focus, under the hit-test, so a dialog that grabbed focus receives it. Docs say to prefer `window=` for anything that matters.

### O3: windows that move

- **Addresses are stable.** Every window-addressed action re-reads geometry and workspace from `host.windows()` per line in `_recheck_line`, and coordinates are global across all outputs (`input.point`). So a window moved to another monitor or workspace is already reachable.
- **What changes is proof.** A compositor scenario moves the window to a second output and types into it. A unit test checks that `_recheck_line` uses fresh geometry after a move between lines of one batch.
- **Hidden workspaces.** A window on a hidden workspace still refuses pointer input (`not visible`), because a click there cannot land. The message points to `window focus <address>` to bring it up. That needs no human.

### O1: one grant, no new prompts

- **The ending paths are fixed.** `_ended` (`control.py:381`) and `set_owner` are the only places a grant ends. A test enumerates their reasons:
  - human `off`;
  - handoff (agent-initiated) and its expiry;
  - holder exit;
  - inactivity;
  - instance change.

  It fails if a new reason appears without being added to the documented list.
- **No new pending request mid-grant.** A test checks that no tool path writes `owner: pending` while a grant is held; `control agent` during a grant is already refused.
- **Docs.** `docs/usage.md` gains a short "What one grant covers" section: all outputs, all windows and layers, pop-ups, file choosers, and moved windows. It also lists each refusal with the step that gets past it.

### O5: an end-to-end task in the compositor check

`tests/compositor/` gains:
- **A second output.** `hyprctl output create headless` in the fixture setup, positioned right of the first.
- **A file-chooser app.** `zenity --file-selection` (GTK), added to the guest packages. It prints the chosen path to stdout.
- **A toast surface.** A fixture QML layer with `WlrKeyboardFocus.None` at the overlay level, mapped mid-task.
- **A scenario under one grant,** with no human input after the confirm:
  1. Start zenity. The dialog window takes focus.
  2. Type into the app with `window=<app>`: `wrong_target` naming the dialog. Retarget to the dialog, type the path, press Enter. zenity's stdout equals the path.
  3. Map the toast. Typing into the target window still lands on 0.57, while on 0.56 the fallback refuses with a `blocking` entry. The scenario checks the mode it is in from `host.layer_keyboard()`, then the toast closes and typing lands.
  4. Move the target window to the second output with `window move`, type into it, and check the text.
  5. `control off`.

## Alternatives rejected

- **A namespace allow-list** (notifications, OSD, frame). The owner preferred measuring. A name is chosen by the client and proves nothing about keyboard behaviour.
- **Following focus automatically to a dialog.** It types where the agent did not aim (#29); naming the dialog costs one retry and no human.
- **Dropping the new-surface check entirely.** It reopens #29 and #39 for surfaces that really do take the keyboard.
- **Upgrading the VM's Hyprland to 0.57.** It is not in nixpkgs yet. The fallback path is the one the VM can test, and the measured path is covered by unit tests and a live check.

## Risks

- **The Lua API may change** between Hyprland releases. Any parse failure or missing field falls back to refusing, which is today's behaviour, never to allowing.
- **On-demand layers** (like `nixi-companion`) mapped after the grant still refuse typing, because they can take focus when clicked. It is conservative, and the message says how to get past it.
- **`hyprctl repl` cost.** A process spawn per keyboard-line check. Measure it in the plan. If it is over about 30 ms, query only when the new-surface set is non-empty, which is the only time the result is needed.
- **zenity in the guest.** It adds a GTK dependency to the test VM only, not to the package.

## Verification

- **O1:** a unit test enumerates `_ended`/`set_owner` revocation reasons against the documented list, plus a test that no tool path writes `pending` during a grant. The compositor scenario runs steps 1–5 with one confirm.
- **O2:** unit tests for the `wrong_target` `focused` field (same pid, private withheld). Compositor scenario steps 1–2.
- **O3:** a unit test that `_recheck_line` re-reads moved-window geometry within one batch. Compositor scenario step 4.
- **O4:** unit tests for `host.layer_keyboard` parsing (0/1/2, missing field gives `None`, timeout gives `None`) and for `_refuse_new_surfaces` filtering (0 allowed; 1, 2 and `None` refused; `blocking` filled in). Compositor step 3. A live check on Hyprland 0.57: a `None`-interactivity toast during typing does not refuse.
- **O5:** `nix run .#compositor-check` passes with the new scenario.
