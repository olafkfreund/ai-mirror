---
status: draft
issue: 150
intent: intent/2026-12-18-150-scoped-consent.md
---

# Spec: consent scoped to one window or workspace

Builds on the gate as it stands after #147, #151 and #153: `_recheck_line`
hit-tests every pointer line, the grant record carries `grant_id`, and the
watchdog follows it. Implementation starts once those three PRs are on
`master`; the plan names that as a dependency, not as part of this work.

## Design

### The scope is part of the request

- **Request.** `control mode=agent` gains an optional `scope`:
  - `{window: "<address>"}`;
  - `{workspace: "<name>"}`;
  - absent: the whole desktop, as today.

  `set_owner` (`control.py:525`) resolves it once with `host.windows()`.
  - **Window scope:** the window must exist, must not be private (`privacy.of`), and must have known geometry. Its class and workspace are copied into `request.scope`.
  - **Workspace scope:** the workspace must exist.
  - Anything else gives `invalid`. The resolved scope is stored in `request.scope = {kind, address?, workspace, class?}`.
- **Dialog.** `AgentConfirmDialog.qml` shows the scope before the human answers: "Only this window: <class> on workspace <n>", or "Only workspace <n>", or "The whole desktop".
  - The class is shown as `Text.PlainText`. It is data the app chose, but the user needs it to recognise the window.
  - `ConfirmKeys.decide` is unchanged.
- **Grant.** `_finalize` (`control.py:666`) copies `request.scope` into the grant as `scope`. Nothing ever changes `scope` afterwards: a new scope means a new request and a new answer.
  - Handoff and resume (#153) keep it.
  - The unattended SSH path takes a scope as well: scope only narrows, so the owner's arming is still the consent.

### One check: `control.in_scope`

`in_scope(state, *, address=None, layer=None, point=None)` is a pure function
of the grant and the current host rows. It returns a refusal or `None`.

- **Whole-desktop grant:** always `None`.
- **Window scope:** only that address is allowed. Every layer, every other window and every point outside the window's current box is refused.
- **Workspace scope:** allowed are windows whose `workspace` equals the scope and that are not pinned, plus points inside such windows. Layers, including the bar and launcher, are refused, and so are points on other workspaces or monitors.
- **Refusal code:** a new code, `out_of_scope`. The intent asks for a distinct error, and it differs from `wrong_target`: aiming again inside the scope works, but nothing outside ever will under this grant.

### Where it is enforced

- **Input.** `run_batch` already resolves each line's target and hit in `_recheck_line` (`control.py:1324`), before every helper line and again after the highlight pause.
  - `in_scope` runs there on the hit, the target window and, for keyboard lines, the focused window.
  - That puts it under the same rule as the hit-test: before delivery, and rechecked after any pause, with `C` on failure.
  - A `window` argument outside the scope refuses before anything is sent.
- **Mutating tools** (`api.MUTATING`, `api.py:18`):
  - `window`: the target address must be in scope, and a move must not take it out. A window-scope grant refuses `move` entirely, because a move ends the grant (O5).
  - `a11y_act`: the action's frame must belong to an in-scope window. This uses the frame-to-window mapping that `a11y.find`'s privacy vetting already does.
  - `launch`: refused under a window scope. Under a workspace scope it is allowed only while the scoped workspace is the active one on the focused monitor. A window that opens elsewhere is simply out of scope.
  - Clipboard write: refused under any scope. The clipboard is shared with every app.
- **Observation** (`api.OBSERVING`, `api.py:20`): a scoped grant narrows what it reads.
  - `screenshot`: the capture area is intersected with the scope. A window scope captures that window, through the existing `window` capture path; a workspace scope captures its monitor and blacks out everything outside the in-scope windows, reusing #153's masking fill. A region wholly outside gives `out_of_scope`.
  - `ocr` and `a11y_find`/`a11y_tree`: limited to in-scope windows and frames.
  - `windows`: lists only in-scope windows.
  - `events`: drops events about other windows.
  - `terminal_read` and `browser_read`: refused unless their window is in scope.
  - Clipboard read: refused.
  - `index`, `status` and `wait` on owner or layer state are unchanged. They describe the desktop's configuration, not its contents.

### Ending the grant (O5)

`_ended` (`control.py:381`), which the watchdog and every gate entry call,
gains scope checks:
- **Window scope:** the address is gone, or its workspace differs from the one recorded.
- **Workspace scope:** the workspace no longer exists.

Either revokes to `off` with the reason "the scoped window closed or moved;
ask again", through the existing revocation path: publish, then signal. A
lookup that fails counts as gone (fail closed).

### The frame (O4)

`AgentOverlay.qml` keeps its single always-mapped frame surface (#78). Only
what it draws changes:
- **Whole desktop:** the full-screen border, as today.
- **Window scope:** a border around the window's box. It is re-read from the state file with the same `FileView` and 250 ms timer pattern as the target outline.
- **Workspace scope:** the full border, drawn only on the monitor that shows the scoped workspace. When the workspace is hidden there is no border, and a small "agent on workspace <n>" chip shows on the frame instead.

The box comes from the state file. The server writes `scope_box` beside
`scope` whenever `_ended` re-reads geometry, so the QML never runs
`hyprctl`.

### Answers to the intent's open questions

1. **A scoped window the human moves to another workspace:** the grant ends (O5). Following it would move the agent's reach without a new answer.
2. **Workspace scope and windows opened later:** they are in scope.
   - An agent cannot move an outside window in: `window move` needs the source window in scope.
   - Anything the human moves in is the human's choice.
   - Pinned windows are excluded, because they show on every workspace.
3. **`launch`:** allowed under a workspace scope only while that workspace is active. Under a window scope it is refused.
4. **A monitor scope:** not in this work (see Alternatives rejected).

## Alternatives rejected

- **A soft scope, where the agent is only told its scope.** A confused agent is exactly the case this protects against, so the check has to be in the gate.
- **A monitor scope.** A monitor's contents change whenever the human switches workspaces there, so the consent would cover things the human never saw. Workspace scope covers the use case.
- **Following a moved window.** See answer 1.
- **A separate frame surface per scoped window.** Mapping a surface at grant time breaks #78, where a new surface refuses all typing.
- **Scoping by app class.** One class spans many windows, including the human's own, and a class string is not identity.
- **Widening a scope in place** (`control scope add`). Any change needs a new human answer, and that is just a new request.

## Risks

- **Pop-up dialogs under a window scope.** A file chooser or permission prompt is another window, so a window-scoped agent cannot use it. This is by design and the error says so. A workspace scope is the remedy.
- **Masking cost.** A workspace scope blacks out everything outside its windows on every screenshot, using the masking path's in-memory capture. Measured in the plan; that path's 400 ms limit already bounds it.
- **Geometry races.** A window that resizes between the check and delivery. `_recheck_line` already re-reads geometry before every line, so the window is the same as for the hit-test.
- **Dialog clutter.** One more line, which must stay readable at the dialog's size.
- **The CLI owner.** `--generation` input by the human holding a CLI grant: the CLI can request a scope too. With no scope it behaves as today.

## Verification

- **O1:** unit tests for `set_owner` scope resolution: invalid, private and unknown-geometry windows refuse, and the scope is stored in the request and the grant. A QML check that the dialog shows the scope line. A compositor scenario requests a window scope and checks the confirm dialog text in the fixture log.
- **O2:** unit tests for `in_scope` (window, workspace, layer, other monitor, pinned), and `run_batch` tests where a click outside or a keyboard line with focus outside gets `out_of_scope` with no helper line sent. A compositor scenario: in a window-scoped grant, a click on another window refuses and a click in scope lands.
- **O3:** unit tests per tool (`window`, `a11y_act`, `launch`, clipboard, `screenshot`, `ocr`, `a11y_find`, `windows`, `events`, `terminal_read`, `browser_read`) under each scope kind. A test that a workspace-scope screenshot has zero non-black pixels outside the in-scope windows.
- **O4:** a QML test of the border geometry from a state file, and a live grim check that the frame borders only the scoped window.
- **O5:** watchdog tests: close the window, move it, remove the workspace, a failed lookup. Each revokes to `off`, publishing before signalling. A compositor scenario closes the scoped window and sees `off`.
- **O6:** the existing suite and compositor check pass unchanged with no scope, and the dialog reads "The whole desktop".
