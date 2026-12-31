# Using ai-mirror

## Control model

`$XDG_RUNTIME_DIR/ai-mirror/state.json` holds `{owner: agent|pending|handoff|off, generation, since, enabled_by}`.

- **Ordinary control requires approval.** `control agent` from ordinary MCP, the CLI or the bar
  writes `owner: pending` with a `request {id, by, since, expires}` and opens a dialog on your
  desktop. Only you answer it: **A** allows once the dialog has been up for a second; any
  key before that denies, so typing when it appears refuses it. **Escape**, Enter or Deny
  refuse at any time. A click on Allow counts only after the pointer has moved. An
  unanswered request lapses after 30 seconds and the state goes back to `off`. An active grant
  or a pending request from another caller blocks a new request.
- A confirmed grant records `enabled_by: "human-confirmed"` and `request_by` (who asked).
  An agent cannot answer its own request: `control confirm|deny` over MCP is `not_owner`, and
  no confirm tool exists.
- **A grant expires.** It ends when the requesting MCP server exits, when its Hyprland
  session is lost, when you stop it, or after ten minutes without an admitted write.
  A detached watchdog expires it while the client is idle. Reads leave the deadline alone.
- While an agent only *looks*, `watching` records when it last did and the bar shows a steady
  neutral mark: reading the screen is visible, even though it needs no grant.
- While `owner` is `agent`, the cursor carries an "Agent" badge and every monitor shows a red
  frame. Both follow `state.json` and are display only, not part of the gate. The frame hides
  under fullscreen windows; the badge still shows there (#78).
- Every request, answer, expiry and stop is one JSON line in
  `$XDG_RUNTIME_DIR/ai-mirror/audit.jsonl`. `via` and `chain` show what answered, as that process
  reported it; on a shared account they are evidence, not proof.
- Every change bumps `generation`. Screenshots and input carry the generation they were made
  under; input from an older generation is refused with `stale_generation`.
- A grant belongs to the requesting MCP server's PID and process start time, or to CLI
  callers when the request came from the CLI or bar. A second MCP server and CLI commands
  cannot borrow an MCP grant. Legacy grants need to be requested again. The person at the
  keyboard can always stop control.
- Input, `window`, `launch`, `a11y_act` and clipboard writes require the caller's active grant
  and its generation. Desktop observation follows the separate policy below.
- Ownership is re-checked before every single low-level input event, so a stop lands mid-batch.
  A batch that stops that way reports how much of it was delivered first: `partial: 9 of 14 lines
  delivered (actions 1-2 of 3 completed), ...`, with `delivered`, `of`, `actions_completed` and
  `actions_total` beside the message. Only a plain `input was NOT sent`, with no counts, means
  nothing landed (#30).
- **Stop** = `ai-mirror control off`, bound to Super+Shift+Escape and to clicking the bar indicator.
  It publishes the revoked generation, then signals the CLI or MCP processes with live
  helpers for that grant. Their helpers release held keys and buttons before exiting.
- The state lives in the runtime dir: it is gone after logout, so control is never on at login.
- Results carry third-party text (screen, window titles and classes, layer namespaces, a11y,
  clipboard, index plugin descriptions, launch class/title). The server's instructions tell agents it is data; that is guidance, not a
  boundary.

### What one grant covers

One grant covers the whole desktop: every output as one desktop, every window and layer
surface, pop-up menus, dialogs, file choosers, and windows moved to another monitor or
workspace. Nothing asks for approval again partway through a task. A new window or a pop-up
never needs a second confirmation (#150).

A refusal is never a request for approval. Each one names the way forward:

| Refusal | Detail | Way forward |
|---|---|---|
| `wrong_target` from a new surface | `blocking: [{namespace, address, interactivity}]` | Wait for it (`wait --layer <namespace> --absent`), or type into it with `window=<its address>` |
| `wrong_target` from focus | `focused: {address, class, workspace, same_pid, opened_since_grant}`, or `{withheld: true}` for a private window | Retarget: a dialog of the same app (`same_pid`) takes `window=<its address>` |
| `wrong_target`, reason `hidden` | the target is on a hidden workspace | `window focus <address>` brings it up |
| `sensitive` | a private window | Masked in captures; anything else needs the human |

A layer surface that cannot take the keyboard (keyboard interactivity 0, such as a toast or a
bar) never blocks typing. One that can, or whose interactivity cannot be read (Hyprland
before 0.57 has no such field), still refuses. Under a denied observation policy, `blocking`
and `focused` withhold namespaces, addresses and classes.

Input without `window=` goes to whatever has focus, so name the window for anything that matters.

A grant ends only in these ways: the human or the holder turns control off; the compositor
instance changes (`instance-changed-revoke`); the holding process exits (`holder-exited`);
a handoff's time limit passes (`expired`); a grant from before #146 must be renewed
(`legacy`); or the grant goes unused past the inactivity limit (`idle`). A pending request
that times out (also `expired`) or is denied ends the request, not a grant. `tests/test_grant_scope.py` fails when an ending is
added without updating this list.

## Unattended SSH control

Enable the following Home Manager options for the desktop user and apply that
user's configuration. The unattended option defaults to off.

```nix
programs.ai-mirror = {
  enable = true;
  remote.unattended.enable = true;
};
```

Create a dedicated SSH key and add its public key to the desktop user's
authorized keys with a restricted forced command. Use the absolute launcher
path for that user's installed profile.

```text
restrict,command="/absolute/path/to/ai-mirror-mcp-unattended" ssh-ed25519 <dedicated-public-key>
```

Configure the MCP client to use SSH stdio with that identity, for example
`ssh -T -o IdentitiesOnly=yes -i ~/.ssh/ai-mirror-remote user@desk`. The fixed
launcher ignores commands and arguments supplied by the SSH client. It uses
the desktop user's runtime and configured XDG config directory and requires
one live Hyprland instance. Put the matching `hyprctl` on the host system
profile's PATH. The launcher uses that system PATH for tools such as `qs`.
Keep the dedicated private key with the authorized client. Anyone who can
use that key can request control whenever the session is armed. The forced
command applies to that key. A general shell under the same desktop user can
already answer requests, invoke the launcher and manage the session.

Run `ai-mirror control arm` from the desktop user's trusted shell for each
Hyprland session you want to arm. From a trusted SSH shell, set
`XDG_RUNTIME_DIR` to `/run/user/$(id -u)` and `XDG_CONFIG_HOME` to the user's
configured directory if they are missing. Once armed, the dedicated client
explicitly calls `control agent` to request a grant. The grant uses the
usual indicator and is recorded as `remote-policy`. An ordinary
`ai-mirror mcp` client still asks for manual approval. The observation
policy and separate desktop audio consent still apply.

Press **Super+Shift+Escape** or run `ai-mirror control off` as the owner to
revoke control immediately, release held input and disarm the session.
Reconnects need an explicit re-arm after an owner stop. Agent release,
disconnect and idle expiry leave the live session armed.

To roll back, stop control as the owner, remove the dedicated SSH key binding,
and disable `programs.ai-mirror.remote.unattended.enable` in the applied
configuration. Disabling the option removes the launcher and policy marker
and blocks new unattended grants. Use owner stop for immediate teardown of
the current grant.

## MCP protocol

Start a stdio client with command `ai-mirror` and arguments `["mcp"]`. For
`2026-07-28`, each request declares its protocol version and client capabilities
in `params._meta`. A client can call `server/discover` first or send a request
directly. An unsupported per-request version returns `-32022` and the list of
supported versions.

Legacy clients start with `initialize`. ai-mirror accepts `2024-11-05`,
`2025-03-26`, `2025-06-18`, and `2025-11-25`. An unrecognized version in the
legacy handshake receives `2025-11-25`, which the client can accept if supported.
A discovery probe leaves legacy initialization available. A client using automatic
negotiation falls back to the legacy handshake when the server does not recognize
the discovery probe. The TypeScript MCP client SDK `@modelcontextprotocol/client`
2.4.0 is tested in legacy and modern mode, including fallback against a fixture
that rejects discovery.

A desktop grant belongs to its stdio process in either mode. Requests run in
arrival order. Cancelling a request can stop a wait and skip a queued call.
Input already delivered to the desktop can still take effect. Closing stdin
drops queued calls and releases any grant held by the process.

## Observation policy

Run `ai-mirror observation` locally to check the mode. These settings are available
to the person at the keyboard through the CLI.

| Command | Effect |
|---|---|
| `ai-mirror observation normal` | Allow MCP observations subject to each tool's privacy rules. This is the upgrade default. |
| `ai-mirror observation grant-only` | Allow observations only under the calling MCP server's active grant. |
| `ai-mirror observation paused` | Pause MCP observations and remember the previous mode. |
| `ai-mirror observation resume` | Restore the previous mode. |
| `ai-mirror observation --highlight off` | Stop outlining the pointer target before each action (and skip its 120 ms pause). `on` restores it. |

Right-click the bar indicator to pause or resume. The tooltip shows the current mode.
Left-click and Super+Shift+Escape still stop input control.

The policy covers screenshots, including comparison, file-only and attached captures,
as well as clipboard reads, OCR, accessibility, terminal text, events, windows, shell state,
index, wait predicates and desktop content embedded in action results and errors.
A policy change during a read suppresses its result even if observation is later resumed.
A pause also ends a running `wait` with `observation_denied`, except on `owner`. With the same
exception, a `confirm` on `input` reports `unavailable`, because the input was already sent.

Under restriction, MCP can still discover tools, poll basic status, request control and stop.
An action under an active grant can still return an acknowledgement or partial delivery count
with an `observation_error`. Check the acknowledgement before repeating an action. A standalone
read that cannot share results returns `observation_denied`.

An invalid policy file is treated as paused. Select `normal` or `grant-only` explicitly to recover.
The policy applies to the MCP interface. A caller with an independent shell on the same user
account already has other ways to observe the desktop.

## MCP tools

| Tool | Purpose |
|---|---|
| `speak` (opt-in) | `text` (1–300 characters, no control characters) and the active `generation`. Says it aloud with local piper TTS and returns when playback ends. |
| `audio_listen` (opt-in) | `seconds` (integer 1–5) and the active `generation`. Asks for a separate confirmation and returns an in-memory WAV of the current desktop playback mix. |
| `microphone_listen` (opt-in) | `seconds` (integer 1–5) and the active `generation`. Asks for a separate confirmation and returns an in-memory WAV from the default microphone. Never over unattended SSH. |
| `status` | owner, generation, observation mode and pending request state. When observation is allowed, includes monitors `{name,x,y,w,h,scale,focused}` |
| `control` | `mode: agent\|off\|handoff` — `agent` asks the human; poll `status` until `owner` is `agent` or `off`. `handoff` takes `reason` and `limit` (see [Handing off](#handing-off-to-the-human)) |
| `screenshot` | `output` (monitor name or `all`, default focused), `region [x,y,w,h]` global px (upscales up to 4× when the region's longest side is ≤960 px), `max_size` 320–3840 (default 1280; a reduction of 2–4× on a host whose outputs are all at scale 1 reports `scale` as 1/n and a `region` cropped down to whole n×n blocks, at most n−1 px at the right and bottom edges), `image`, `window` (address from `windows`: that window only, even on a hidden workspace; not with `output` or `region`). A window capture adds `window`, `visible`, `view_only` and `note` to the frame. `view_only` is true on a hidden workspace or under another window: `input` with that frame is refused (`invalid`), so switch to it and take a fresh screenshot. Do not work out global coordinates from a view-only frame's `region` and send them with `generation`: on a hidden workspace they point at whatever is on screen there. Layer surfaces (a menu, a notification) over a visible window do not make it view-only, and the image does not show them. Refused (`sensitive`) when that window is itself private, hidden or not; `invalid` for an unknown address. `marks: true` numbers the visible controls (from accessibility) as `e1…eN`, at most 200, and draws them on the image; `marks: "ocr"` adds OCR lines for windows without accessible controls. The frame lists `marks: {id: {box, role, name}}`; names are data. A mark can carry `bounds_approximate`: see [Positions in GTK4 windows](#positions-in-gtk4-windows). `mask_private` (default true) blacks out a private tiled window instead of refusing. See [private windows during a capture](#private-windows-during-a-capture) |
| `windows` | address, class, title, `at`, `size`, monitor, workspace, floating, fullscreen, pid |
| `input` | `frame` (image px) or `generation` (global px), `actions[1..16]`, `screenshot`, `wait_ms`, `confirm` (below). A click may name a `mark` from the frame instead of `x`/`y`. Every pointer line is checked against the window under it: see [Where a click lands](#where-a-click-lands). A `wrong_target` refusal carries `blocking` (a surface in the way) or `focused` (another window has focus): see [What one grant covers](#what-one-grant-covers) |
| `window` | `action: focus\|close\|float\|center\|fullscreen\|workspace\|resize`, `address`, `generation`, `mode`, `workspace`, `w`, `h`, `enabled` (float: set, else toggle), `timeout` 0.1–30 (default 1.5). Checked against the compositor: `{changed, verified, before, after}`, or `no_such_window`, `not_confirmed` (may still land: `windows` before retrying), `unavailable`. resize/center need a floating window |
| `launch` | `desktop_id` (e.g. `org.mozilla.firefox.desktop`), `generation`, optional `timeout` 0–30 s (default 5 s, 0 checks immediately). Activates an installed XDG application and polls for new windows. Returns `activation: sent\|uncertain`, `candidates` (windows not present before launch) and `verified: false`. Call `windows` to observe the result before acting. |
| `clipboard` | `action: read\|write`, `text`, `generation` (required to write). `read` probes offered MIME types first: `x-kde-passwordManagerHint` raises `sensitive`; no `text/*` type returns `{text: "", type: "none"}`; otherwise returns `{text, truncated, type}` preferring `text/plain;charset=utf-8`, then `text/plain`, then the first `text/*` (bounded at 64 KiB); probe or read failure raises `unavailable`. |
| `a11y_tree` | `app`, `depth`, `max_nodes`. `bounds_approximate`: see [Positions in GTK4 windows](#positions-in-gtk4-windows). `unreadable`: see [When an application does not answer](#when-an-application-does-not-answer) |
| `a11y_find` | `name` (substring), `role` (exact, e.g. `push button`, `entry`, `link`), `app`, `limit`. Nodes may carry `labelled_by` (up to 3 label names) and `caret` (text caret offset). Apps that implement AT-SPI Collection (Chromium) are searched through it; others (GTK4) are walked. `bounds_approximate`: see [Positions in GTK4 windows](#positions-in-gtk4-windows). `unreadable`: see [When an application does not answer](#when-an-application-does-not-answer) |
| `ocr` | `window` (address) or `region [x,y,w,h]`, `language` (one installed Tesseract model, default `eng`), `find` (under 4 letters only a whole line or word, else also substring and fuzzy; each match has `score`: 1.3 exact line, 1.2 word, 1.1 substring, below 1 a guess), `limit` 1–200 (default 50). Reads text with Tesseract: `lines` of `{text, box [x,y,w,h], conf}` in global px, which `input` accepts with `generation`. For windows accessibility cannot see, such as an RDP session. Refused over password managers like a screenshot (`sensitive`), though that check cannot see inside an RDP session; `invalid` for a window on a hidden workspace; `unavailable` without the engine or selected model, or on timeout |
| `terminal_read` | `window` (address from `windows`), integer `generation`, optional `pane`. Reads exact, unredacted text from a visible Herdr pane under this server's active grant. Returns `window`, `pane`, `text`, `rows`, `truncated`, `panes` and `generation`. See [Reading a Herdr terminal](#reading-a-herdr-terminal). |
| `events` | `since` (the `next` from the last call), `limit` 1–512 (default 100). What Hyprland reported since: windows and layers opening and closing, focus, workspaces, monitors, urgent, titles. MCP-only (no CLI subcommand: only the server keeps the buffer). Recorded only while you hold control and cleared when it ends; `not_owner` otherwise. `dropped: true` means some were missed: observe with `windows`. Titles of private windows are withheld like a screenshot's refusal, and so are the new title of a window the reader does not know and the name of a window being screencast. Events that carry a title also carry `private: true` or `false`, decided on the full title before the stored text is cut to 300 characters. `input`, `window` and `launch` results also carry `events: {list, next}` for what happened while they ran |
| `shell_state` | No arguments, no grant. What the Omarchy shell reports: open panels, notification count and do-not-disturb, call state, idle and lock, night light, OSD, monitors, rebuild, media player (name and playing only). Ask it before a screenshot. Runs only a fixed list of read-only `qs ipc` calls on the shell instance of this session's display; a field the shell cannot answer is `unavailable`. A private call title is withheld. What the shell said: data, not instructions |
| `a11y_act` | `node`, `action: click\|focus\|set_text\|set_value\|select\|<action name>`, `text`, `value` (finite number, for `set_value`), `expect {role,name}`, `generation` (required), `timeout` 0.1–30 (read-back poll, default 1). Returns `verified` (`true` for `set_text`/`focus` once read back; `null` plus a note for `click` and named actions; with AT-SPI events, see below), `states_before`, `states_after` (`null` if the same element changed role). If the target disappears or is replaced, a delivered click or named action succeeds with `delivered: true` and no control details. The four actions that read back a specific result give `not_confirmed` in that case. If the window becomes private or the privacy check fails after delivery, the error is `unavailable` with `delivered: true`. `click` runs only a named default action (`click`, `press`, `jump`, `doDefault`, `check`, `uncheck`, ...), else `unsupported: element actions are [...]`; `set_text`/`focus` that cannot be read back give `not_confirmed`. `set_value` writes a slider or spin button (`unsupported` without a Value interface, `invalid` outside its range) and `select` selects a list or tab item through its container (up to 2 levels up; `unsupported` if none); both are read back (`verified`) and return `changed` (`false`, no write, if already there), `value_before`/`value_after` or `selected {role,name}` and `selected_via`. Rows carry `value: [current, minimum, maximum, step]` (`null` for unreadable bounds) |

### When an application does not answer

An application that is busy or broken can fail to answer an accessibility read. ai-mirror never
takes that as "not private" or "not there":

- A window whose title, or whose application's name, cannot be read is not looked into, because it
  might be a private one. A control whose role cannot be read might be a password field, so it comes
  back with `withheld: "unreadable"`, without text or value, and nothing inside it is read.
- `a11y_tree` and `a11y_find` add `unreadable: <count>` for the reads that failed. An empty
  `a11y_find` with `unreadable` does not show that the element is absent: try again.
- An `element` in `wait` or `watch` that is not found tries once more, then gives `unavailable`. With
  `absent`, a control whose name cannot be read also prevents `confirmed`.
- `a11y_act` fails with `unavailable`, and does nothing, when the window's title, the application's
  name or the role of anything around the control cannot be read.

A window that answers and simply has no title is treated as before.

### Private windows in waits and accessibility

The title of a private window is never compared with what you ask for:

- `wait`, `watch` and `confirm` with `window_title` look only at the other windows. If none matches while a
  private window is open, the answer is `not_confirmed` with `withheld: true`, whatever you asked for.
  `absent` is not confirmed then either, because the private window could be the one you mean.
- An `element` that is not found while a window was kept out of the search gives the same answer.
- A `confirm` of `window_title` with `absent` that ends as `confirmed` has `withheld: true` when, before the
  batch, no other window matched and a private window was open: the state before was unknown, so it may have
  been gone already.
- The class of a window is not private, so `window_class` works for every window, also with `absent`.
- `title_changed` works for every window. It says that a title changed, never what it is.

In `a11y_tree`, `a11y_find` and `a11y_act`, a window whose own title shows that it is private is withheld
alone. When only Hyprland can tell that an application has a private window, for example by its class, the
whole application is withheld until that window closes. ai-mirror reads the window list before and after
each look. If a private window turns up in the second list, `a11y_find` returns no nodes, with
`withheld`; try again. If the list cannot be read, `a11y_tree` and `a11y_find` return no nodes, with
`unreadable`, and `a11y_act` and `screenshot` with `marks` fail with `unavailable`; `marks: "ocr"` goes on
with the text it reads.

The search goes 64 levels deep and reads at most 20000 elements. If something lies beyond that, an `element`
wait with `absent` answers `unavailable` instead of `confirmed`, and the `note` of `a11y_find` says so.

Two known limits:

- Hyprland and the accessibility bus must report the same process for an application. A sandboxed
  application may not, and then only the titles it reports itself are checked.
- Windows that are private by title are matched by counting them. If an application reports an extra
  private window that Hyprland does not list, the count can be wrong, and a private window with a
  neutral accessible name can be read.

### Password fields in captures

Screenshots, comparison captures and OCR black out showing AT-SPI password fields on a best-effort
basis and report `password_fields`:

- `hidden`: at least one password field was found and blacked out. Others may have been missed.
- `none`: the windows under the captured area reported no showing password field. That is not proof
  that none is on screen. An app that exposes no accessibility tree, or a web page whose fields are
  not marked as passwords, also reads as `none`. So does a password field on a layer surface (a
  panel, launcher or lock prompt) over an area with no window: layers are not looked at.
- `not_checked`: the check could not run or could not place a box (accessibility is off, or a
  window, a field position or another read under the captured area failed), or its answer is not complete:
  a password field appeared, moved or went away while the picture was taken, or an application is nested deeper than 64
  levels or has too many elements to look at them all. What was found is still blacked out. Treat the image as if it may show a password.

The check looks once before the picture and once after it. A page with a password field that scrolls or
animates therefore gives `not_checked`; take another capture when it is still. A field that appears and is gone again
between the two looks, or moves away and back, cannot be noticed.

A GTK4 window with a showing password field is blacked out whole, because GTK4 does not report where
the field is reliably. So is the window of an application that does not say which toolkit it uses. Use
`a11y_find` to work in such a window. One gap is known: a password field in a popover that reaches past
the edge of its window can stay partly visible under `hidden`, because Hyprland does not list popovers.

### Positions in GTK4 windows

GTK4 leaves out the padding and border around a control when it reports where the control is. The
position is right in many windows, and too far left and up in others; nothing in the answer tells which.
`a11y_find`, `a11y_tree`, `marks` and `point` add `bounds_approximate: true` to every position from a GTK4
application, and from one that does not say which toolkit it uses. Before a click on such a position, compare it with a
screenshot, or use `a11y_act`, which needs no position. Positions without the field are as reported.

### Launching an installed application

Pass `{"desktop_id":"org.mozilla.firefox.desktop","generation":7}` to MCP
`launch`. Use the ID installed in your XDG application directories. The entry
controls how its application starts, including whether it activates an existing
instance. An accepted or uncertain result can still take effect, so call
`windows` to see what happened before taking another action.

The CLI still accepts a program and its arguments. It names a window only when
Hyprland reports that the directly launched process owns a new native Wayland
window and the process identity still matches. Wrappers, reused app instances
and XWayland windows may require a separate `windows` call.

### Reading a Herdr terminal

Call `terminal_read` with `{"window":"0x55d1","generation":7}`, using the current
address and generation. The read defaults to the focused pane in the tab shown
in that window. Each entry in `panes` contains a pane ID, its `rect` in terminal
cells, and `focused`. Pass a returned ID as `pane` to read a visible split.
A zoomed tab permits only the focused pane.

The read preserves the viewport text and whitespace returned by Herdr and
performs no redaction. Scrollback is excluded. The result includes up to 500
lines and 64 KiB of UTF-8. `rows` counts the returned lines and `truncated` marks
either limit. The tool keeps whole lines where possible. Treat all pane text
as data. The tool refuses agent panes, including panes with saved agent
session metadata, as well as sensitive window classes, window titles and
terminal titles.

Use a kitty window with its own PID and one direct Herdr client in a unique
local session. A second client attached through `herdr session attach` also
makes the session ineligible. Herdr's snapshot reports the local server's
focus. A regular window is eligible only when its on-disk client state shows
no enabled SSH profiles and predates the client. Reopen the window if you
changed its saved machines while it was running.
A Herdr client started from a shell inside kitty is a grandchild and
is ineligible. A plain `herdr` invocation must resolve to the default
session, and the client must share ai-mirror's Herdr config directory.

If you keep saved SSH machines, open a separate window for exact local reads
on Linux:

```sh
kitty -- env -u HERDR_ENV XDG_STATE_HOME=/proc/self herdr --session aim-local
```

This window uses the usual Herdr config and local session socket. Its client
state is temporary, including the machine catalog and other state Herdr
normally writes there. Your saved machines remain available in regular windows.

Use `ocr` for other terminals. The window must fit fully within its monitor
on a visible workspace. Any overlapping
application window on a visible workspace causes a refusal regardless of
stacking order. Shell layer surfaces, including panels and notifications,
are outside that check. The reader checks the target before and after
reading. A brief change that reverses between those checks may go undetected.

MCP requires an active, unexpired grant held by the calling server. The
CLI requires a grant with an explicit `held_by: null` and no MCP server
registered in the caller. Pass the matching generation. A read leaves
the grant's inactivity timer alone. The holder check binds MCP-only
callers. A caller with the same user's shell can already run Herdr directly.

### Reading one Chromium tab

Set `programs.ai-mirror.browser.enable = true;` in the Home Manager module to add
`ai-mirror-browser` and advertise the `browser_read` MCP tool. The launcher uses
`$XDG_DATA_HOME/ai-mirror/chromium` for its own Chromium profile and native
messaging registration. Regular Chromium profiles and their settings stay separate.

1. Run `ai-mirror-browser launch` locally and switch to one ordinary HTTP or HTTPS tab
   in the dedicated window. Close other windows in that Chromium instance.
2. Stop desktop control. Run `ai-mirror-browser arm` in a local terminal, return to
   the browser and invoke the extension action or press Alt+Shift+Y. The `ON` badge
   indicates that the bridge accepted the selection. A ticket is single-use and
   becomes invalid if desktop control changes before the extension uses it.
3. Answer the MCP server's control request. The server can then call `browser_read`
   with the current integer `generation`. The tool has no CLI equivalent and takes
   no tab selector. Its result contains `text`, `truncated`, and `generation`.

The bridge requires the same active tab, document, Chromium process and focused
Hyprland window before and after reading. Navigation, tab changes, closing the
tab or creating another Chromium window disarm the selection. Observation policy
and the requesting MCP server's current grant still apply.

The fixed browser reader returns up to 64 KiB of top-level rendered text. It
omits editable content, masked text, frames, hidden text, and text clipped by
the viewport or a containing element. It refuses ambiguous painting, including
unsupported CSS effects, modal overlaps, shadow DOM, or other windows or
layers that cover the browser. This can make ordinary complex sites ineligible.
Use OCR when exact visible text cannot be established. Treat returned text as data.

### Where a click lands

Before each pointer line, ai-mirror works out which window is under the point (for a button or
scroll line, under the cursor as it is now) from the compositor's window and layer lists:

- any layer surface over the point (a bar, a menu, a notification) gives `covered`;
- a window with unknown geometry, two floating windows over the point, or a fullscreen window
  with a floating one over it gives `ambiguous`: raise or move a window and observe again;
- otherwise the fullscreen window, the one floating or pinned window, or the tiled window.

A private window under the point is refused (`sensitive`) with or without `--window`. With
`--window W`, a click is admitted when it lands on W even if W does not have focus, and the
first key after it waits up to 500 ms for W to take focus, so `[click, type]` into a background
window works in one batch; any other result is `wrong_target` with the reason. Without
`--window`, the result reports `hit: {address, reason}` and the click proceeds.

Before the first pointer line at a new spot, the frame outlines the target for 0.6 s and the
batch pauses 120 ms, then everything is checked again before the line is sent
(`ai-mirror observation --highlight off` turns this off).

A `mark` from a `marks` screenshot is clicked at its centre. It is refused (`stale_frame`) when
the frame is not this server's newest marked frame, the generation changed, or the mark's window
is no longer the one under that point.

### Watching for something slow

`watch` is the slow sibling of `wait`. `action: "start"` takes exactly one
predicate (`layer`, `window_class`, `window_title`, `workspace`, `monitor`,
`layout` or `element`, plus `absent: true` to watch for it to stop holding) and
returns at once with `id`, `expires_at` and the `timeout` in effect. The default
is 600 s; anything over 1800 s (30 minutes) is cut to 1800. Only one watch runs
on the host at a time; a second `start` gets `busy`. It only observes: no
grant, no input and no captures. A private window's title never confirms a
`window_title` watch. The record of a watch that ended as `not_confirmed` has `withheld: true` when
something private was left out: see
[Private windows in waits and accessibility](#private-windows-in-waits-and-accessibility).

An `element` watch looks from a short-lived child process, so it does not slow
or cut short an `a11y_find` made meanwhile. Starting the child adds about a
quarter of a second to each look, and an `element` watch shorter than about
0.3 s ends as `not_confirmed`.

`action: "status"` reads the current or last watch, and `action: "cancel"` ends
it. Once `phase` is `ended`, `result` is one of `confirmed`, `not_confirmed`
(it did not hold in time), `cancelled`, `observation_denied` or `unavailable`
(the state could not be read). The watch also ends when its server exits.

The state lives in `$XDG_RUNTIME_DIR/ai-mirror/watch.json`. A new watch copies
the previous result into `last` (`id`, `kind`, `result`, `ended_at`), so a reader
that polls the file sees each result. The reader rule: notify once per `id`
seen ended, either at the top level or in `last`. Labels and titles are never
written to the file or the audit log.

While a watch runs, the frame shows "Watching for <kind> · N min left". The
person at the keyboard stops it with the kill switch, `ai-mirror control off`,
or `ai-mirror watch cancel`; `ai-mirror watch status` prints the record. Only an
MCP server can start one.

### Pointing at a control

`point` shows the person at the keyboard where a control is. It draws a ring
and a label around the control for 4 seconds and changes nothing else: no
input, no focus change, and no control grant needed. `name` matches an
accessible name first, then text on the focused monitor; `role` and `app` narrow
the accessible search.

The ring clears after 4 seconds, or sooner when the active window or workspace
changes. The label is always the control's own text with an `Agent:` prefix;
the caller cannot choose it. `found: false` means the control is absent or that
it was withheld (a private window, a password field, a control on a workspace
that is not shown, or text whose password masking could not be checked), and
the reply never says which. When observation policy does not allow the read,
the call fails with `observation_denied` instead. With `ai-mirror observation --highlight off`
the call still answers, but nothing is drawn.

An overlay started before this release cannot draw the ring: `ai-mirror doctor`
reports `"point": "unsupported"`. Run `omarchy-restart-shell` to load the new one.

### Comparing window captures

MCP `screenshot` accepts `compare: true` with a nonempty `window` address and the current
integer `generation`. It needs an active agent grant held by this MCP server.
`image: false`, `output` and `region` cannot be combined
with comparison. `max_size` defaults to 1280 and may be 320–1280 pixels on the longest edge.
The capture has a five-second deadline and an 8 MiB limit.

The response includes the usual full PNG, frame metadata and `comparison`. The first capture,
or one after the grant, target, geometry, scale, dimensions or visibility changes, returns
`{"status":"baseline","reason":"..."}`. A matching capture returns
`{"status":"unchanged","previous_frame":"f1"}` or `{"status":"changed","previous_frame":"f1"}`.
Each successful comparison replaces the baseline. `comparison` also carries `changed_box`
(`[x, y, w, h]` in global px around what changed, `null` when unchanged) and `unchanged_streak`,
the number of comparisons in a row that found no change; it resets with the baseline. A rising
streak after clicks means the clicks are doing nothing: stop and observe.
Hidden and covered windows remain `view_only`, so `input` with their frame is refused.

This compares captured PNG data. Carets, clocks and animations can change it.
Two requested frames can miss changes between them. To verify a specific effect of an action, use
`input.confirm` with its state predicate.

### Input actions

| type | fields |
|---|---|
| `move` | `x`, `y` |
| `click` | `x`, `y`, `button` (left/right/middle/back/forward), `count` 1–3 |
| `drag` | `x`, `y`, then `to_x`/`to_y` or `path: [[x,y], …]` (≤32 points, emits intermediate motion) |
| `scroll` | `dx`, `dy` steps (positive = right/down), optional `x`, `y` |
| `type` | `text` — Unicode, `\n` and `\t`, ≤4096 UTF-8 bytes, independent of keyboard layout |
| `key` | `keys: ["CTRL","SHIFT","T"]` pressed in order, released in reverse |
| `key_down` / `key_up` | `keys` — hold or release across calls |
| `mouse_down` / `mouse_up` | `button`, optional `x`, `y` |
| `pause` | `ms` (integer 0–2000; total pause per batch ≤5000 ms). Sleeps in 50 ms slices without calling the helper, remains interruptible on cancel/revocation, and rechecks ownership/focus before the next action |

Any action accepts `modifiers: ["SHIFT"]`, held around it (shift-click, ctrl-drag, ctrl-scroll).
`modifiers` takes only Ctrl, Shift, Alt and Super, left or right, by any of their names. Any other key
there is refused with an error that names it. Send it with `key`, `key_down` or `type` instead.
Key names are Linux evdev names without `KEY_` (`CAPSLOCK`, `KP5`, `F24`, `PLAYPAUSE`, `SYSRQ`)
plus aliases `CTRL SHIFT ALT SUPER META WIN ESC RETURN PRINT MENU PGUP PGDN DEL` and single
characters `- = [ ] ; ' \` , . /`. Key codes follow a US layout; use `type` for text.

Some batches are refused with `invalid`, and nothing is sent:

- **A key held from an earlier batch.** While a key other than Ctrl, Shift, Alt or Super is held, every
  batch must name its `window`, a batch with only mouse actions too, and that window must have the focus.
  If another window has it, the batch fails with `wrong_target` instead and every held key is released.
- **The key Space after something else.** Space presses whatever has the focus. Send it in its own batch
  when a click, another key, typed text, a `key_up` or an action with `modifiers` comes before it, or when
  an ordinary key is held. `key ["CTRL", "SPACE"]` as one action is fine.
- **Space or Enter held down.** Until `key_up` releases it, only mouse actions and pauses without
  `modifiers` are accepted, so dragging a canvas with Space held works. `a11y_act`, `window` and `launch` are
  refused too. A held Ctrl+M, Ctrl+J or Ctrl+O counts as a held Enter.
- **Delete held down.** Only `a11y_act`, `window` and `launch` are refused, until `key_up` releases it.

### Confirming an input

`confirm` holds one `wait` predicate (`layer`, `window_class`, `window_title`, `workspace`,
`monitor`, `layout`, `owner` (`agent|off|pending|handoff`), optionally with `absent`), or `focus_changed: true`, or `title_changed:
"<address>"`, plus an optional `timeout` (default 3 s, max 30). The state is read before the
batch and polled after it, and the result gains `confirm: {result, polls, predicate, waited_ms}`.
While this MCP server holds control and its event reader is connected, window, workspace,
monitor, layout and layer predicates wake on Hyprland events instead of polling every 50 ms;
`wait` results say which with `via: events|poll`. `owner` always polls.
`wait` also takes `element: {role?, name?, app?}` (role or name required; polled every 250 ms
through accessibility), `text: {query, region|window}` (OCR every 500 ms) and
`settled: {region|window, quiet_ms 200–3000}` (confirmed when nothing changed for `quiet_ms`).
They follow the same observation and privacy rules as `a11y_find`, `ocr` and `screenshot`; a
`sensitive` refusal is raised at once rather than reported as `not_confirmed`.
It checks that the state *changed*, not just that it holds now:

- `confirmed` — it did not hold before and does now. That is not proof your input caused it.
- `not_confirmed` — it did not hold before the deadline; the input may still land. Never resend
  on it. With `held_before: true` it already held before the input (no polling), so it is no evidence.
- `unavailable` — the state could not be read (`reason`), or a `title_changed` address has no
  window. The input was still sent.

A batch that fails raises as before and is not polled.

### Asking before a risky action

With a grant, `a11y_act` and `input` still stop at some actions and ask the person at the keyboard
"Let the agent do this?". The dialog shows the control's role and name and waits 30 seconds. Nothing
is written or typed before the answer. On a yes the action runs. On a no, or with no answer, the call
fails with `declined`, nothing of it is sent, and the grant is kept: do not retry the same action,
and tell the user what you wanted to do.

`a11y_act` asks when:

- the control's name or description holds a word for sending, deleting, paying, publishing,
  signing in or similar ("Send", "Delete", "Cancel subscription");
- the control sits in a dialog or alert whose text holds such a word, unless the control's own
  name backs out ("Cancel", "No", "Close");
- the action is `set_text` on a password field, whatever its name;
- the control's role, name, description or states, or what it sits in, cannot be read.

`focus` never asks.

`input` asks, once per batch with up to three reasons, when the batch:

- types into a password field, or types text with a line break;
- presses Enter in a multi-line field, a terminal, a password field, a field with a risky name, or
  when no focused element is found;
- types text, or presses Enter, Space, Delete, Ctrl+D or Ctrl+O, when an application did not answer while
  the focused element was looked up, or that search stopped at its time, size or depth limit;
- presses Enter or Space on a button that `a11y_act` would ask about;
- presses or types Space on a menu item, check box, radio button or switch with a risky name. Links and
  list items do not ask;
- presses a send combo (Ctrl+Enter, Alt+S), a close combo (Ctrl+W, Ctrl+Q, Ctrl+F4, Alt+F4), Shift+Delete,
  or Delete outside a text field;
- uses a Hyprland shortcut that closes a window, ends the session or opens the system or power menu: see
  [Hyprland shortcuts](#hyprland-shortcuts). The power key always asks;
- types after a key, a click or an action with `modifiers` in the same batch that may have moved the
  focus. Send that typing as its own batch, so the new field can be read;
- types a space while an ordinary key is held or after a `key_up` in the same batch, or types a space after
  other text in the same batch when a button, menu item, check box, radio button or switch had the focus;
- presses Enter (or Ctrl+M, Ctrl+J) while an ordinary key is held from an earlier batch, after a
  `key_up` in the same batch, or after typed text in the same batch when a button, menu item, check
  box, radio button or switch had the focus;
- holds down or releases Ctrl, Shift, Alt or Super while an ordinary key is held, and the two together are a
  combination that asks: the held key repeats with it, so W and then Ctrl counts as Ctrl+W;
- presses another key or a mouse button, or types text, while Delete is held, because Delete then repeats on whatever gets
  the focus;
- presses Ctrl+O in a terminal, which runs the line in a shell, or when no focused element is found.

Keypad Enter and line feed count as Enter, and the keypad's Delete key counts as Delete.

The rules about the focused control need the application to report its focus. An open menu in GNOME Text
Editor (GTK) reports its item as focused; Qt menus were not measured.

A modifier held by `key_down` in an earlier batch counts: `key_down CTRL`, then `ENTER` in the next
call, is Ctrl+Enter. The question releases every held key. After a yes the held modifiers are
pressed again before the batch; other held keys stay released. After a yes the target window must
hold the keyboard again within 1 second (`wrong_target` otherwise), and the focused element must be
the same one: same application, same place in the tree, same role and name (`stale_node` otherwise).
If the focused element could be read on one side of the question but not the other, typing is refused
with `wrong_target`; nothing is sent. The same change after an application did not answer is
`stale_node`. If it could be read on neither side (an app that never shows its
focus, such as many terminals), only the window check above applies. For
`a11y_act` the control must still have the same role and name. Observe again after any of these
errors. A request that is cancelled while the question is open writes nothing, even after a yes.

A held key is only remembered while the input helper that holds it is alive. If that helper died or
had to be started again (after a monitor layout change, for example), its keys are up, and the next
batch is judged without them.

The audit log records `ask`, `ask-confirmed` and `ask-denied` with the rule, the role and who
answered, never the name or the text.

### Hyprland shortcuts

Before a batch with keys, mouse buttons or scrolling, ai-mirror reads the list of shortcuts from the
Hyprland instance that the grant is for. It includes the defaults and shortcuts added while Hyprland runs.
The shortcuts in `~/.config/hypr/*.lua` are read as well, because only they show the command.

- A shortcut asks when its action, label or command says that it closes, kills, exits or ends the session,
  or when its label or command names the system, session or power menu, the power options or the power
  panel. The main Omarchy menu does not ask.
- Shortcuts on mouse buttons and on scrolling are checked too, also without a modifier.
- A shortcut from Hyprland's list matches with exactly its modifiers, or with any when it has `ignore_mods`.
- Hyprland 0.56 reports less. Its list does not say `ignore_mods`, so there a shortcut also asks with more
  modifiers than its own, but not with fewer. It does not show the action of a Lua shortcut either, so only the
  label, and the command in `~/.config/hypr/*.lua`, can show that it closes something. Nor does it say that a
  shortcut of a submap works in every submap, so there such a shortcut from the list does not ask.
- The list is used for 10 seconds before it is read again. If it cannot be read, the last good list of the
  same instance is used for up to 10 minutes. After that every key, mouse button or scroll with Ctrl, Alt
  or Super asks, and so does every function key, until the list can be read.

### What the check does not cover

The check is a heuristic over names and key patterns. It catches common cases and misses others.
It does not replace watching what the agent does. It does not cover:

- pixel clicks: a pointer click at a position is sent without asking about what is under it. Only a
  Hyprland shortcut on that button asks;
- Space or Enter after a pointer move, a scroll or a pause in the same batch: the control that had the
  focus when the batch began is judged;
- a shortcut on a key that is in another place on your keyboard layout: ai-mirror places key names as on
  a US layout, so with another layout a named key can be matched to the wrong one;
- typed text that triggers a shortcut without modifiers: the characters `type` sends are not compared with
  the shortcuts;
- a shortcut that belongs to a Hyprland submap (unless it works in every submap) or that catches every
  key, and one whose label and command do not say what it does;
- a custom control with no name, an icon-only button, or a name that is not in the word tables
  (which hold a fixed set of words in a few languages);
- an app that is silent to AT-SPI (it reports no focus, rather than failing to answer), and a Chromium page without accessibility turned on: the focused
  element cannot be read, so only the key patterns apply, and after a yes only the window is checked:
  a field that changes inside the same window is not noticed;
- an element the application swaps for another with the same role and name at the same place while
  the question is open: the two cannot be told apart;
- a risky action reached another way: a plain Enter in a single-line field that submits a form, a
  menu shortcut, `launch`, `window` or a clipboard write;
- a password field on a layer surface, or in an app with no accessibility tree: typing into it is
  not recognised as typing a password.

An unattended session has nobody to ask. There every action that would ask is refused at once with
`declined`, and logged as `ask-denied` via `unattended`.

An older overlay cannot show the question, so every ask lapses after 30 seconds. `ai-mirror doctor`
reports this as `ask: unsupported` (see Troubleshooting).

## Coordinates

Everything is in Hyprland's global layout pixels (`hyprctl monitors`: `x`, `y` plus logical size).
Global coordinates may be negative. Pointer points must fall on an active output.
Pass a screenshot's `frame` to `input` to use image-pixel coordinates. Take a fresh frame
after a display layout change or target movement. If a window capture cannot establish
which surface would receive a click, capture the whole output. `region` zooms into detail.
`a11y` bounds are screen coordinates as the
toolkit reports them — on Wayland some toolkits report window-relative values, so prefer
`a11y_act` over clicking a11y bounds.

## CLI

Every command prints JSON; errors are `{"error":{"code","message"}}` with a nonzero exit.

```sh
ai-mirror status
ai-mirror control agent|off              # agent asks; off revokes
ai-mirror observation [normal|grant-only|paused|resume] [--highlight on|off]
ai-mirror control confirm ID | deny [ID]  # answer the waiting request (what the dialog runs)
ai-mirror screenshot [--output DP-1|all] [--region x,y,w,h] [--window ADDR] [--max-size N] [--marks [ocr]] [--no-mask-private] [--out file.png]
ai-mirror windows
ai-mirror input --generation N '[{"type":"click","x":300,"y":200,"modifiers":["CTRL"]}]'
ai-mirror input --generation N --confirm '{"layer":"NAMESPACE"}' '[…]'   # see Confirming an input
ai-mirror window --generation N focus|close|float|center|fullscreen|workspace|resize 0x55d1… [--mode maximized] [--workspace 3] [--w 800 --h 600] [--enabled|--no-enabled] [--timeout S]
ai-mirror launch --generation N [--timeout S] -- uwsm-app -- firefox https://example.com
ai-mirror clipboard read | ai-mirror clipboard write --generation N "text"
ai-mirror wait --layer NAMESPACE | --owner agent|off|pending|handoff | --element JSON | --text JSON | --settled JSON [--absent] [--timeout S]
ai-mirror a11y-tree [--app firefox] [--depth 12] [--max-nodes 400]
ai-mirror a11y-find --name Save [--role "push button"]
ai-mirror ocr --window 0x55d1… --language eng --find Notepad
ai-mirror terminal-read --window 0x55d1 --generation 7 --pane w1:p2
ai-mirror a11y-act --generation N 3.0.2.1 click | ai-mirror a11y-act --generation N 3.0.2.4 set_text --text hello [--expect '{"role":"entry"}'] [--timeout S]
ai-mirror a11y-act --generation N 3.0.2.5 set_value --value 3.5 | ai-mirror a11y-act --generation N 3.0.2.6.1 select
ai-mirror doctor
ai-mirror mcp
```

## Handing off to the human

An agent that needs you (a password, a CAPTCHA, a decision) calls `control` with
`mode: handoff`, a `reason` (at most 120 characters) and a `limit` of 30–300 s
(default 120). The grant stays open but the generation moves on, so input is
refused and held keys are released. A card in the corner shows the reason as
plain text. Click the card, then press **A** to give control back or **Esc** to end it.
Without the click the keys go to the window you are working in. From a shell:

```sh
ai-mirror control resume --id <handoff id from status>
ai-mirror control off
```

`resume` is CLI-only and refuses with `stale_generation` unless the handoff is still
current: same id, the agent's server still alive, same Hyprland session, and
before `limit` runs out. Expiry, the server exiting or `control off` end the grant.
The agent polls `status` (or `wait --owner agent`) and re-reads the generation
after you resume. Unattended SSH grants cannot hand off.

## Live preview

While an agent holds control, the overlay shows a small live view, up to 336 px, in the bottom-left of the focused monitor. It shows the window the agent last addressed, if that window is on a workspace you are not looking at. You can follow the work without switching, focusing or clicking anything.

- **What it shows.** The view is live only while the server's vetting of that window is under 5 seconds old. Each action the agent sends to the window renews it. The window must have no private-window rule and no password field, and its class and title must still match. Otherwise the preview shows a placeholder ("Private window", "Password field" or "Window preview unavailable"). A window on a visible workspace gets no preview, since you can already see it.
- **Hide it.** Press `programs.ai-mirror.preview.key` (default `SUPER + SHIFT + P`), middle-click the bar widget, or run `ai-mirror preview toggle` (also `show` and `hide`). The choice is kept in `$XDG_RUNTIME_DIR/ai-mirror/overlay.json` until you change it.
- **It goes away by itself** when control ends, during a handoff, and while any monitor or region share is running (a screencast, or a one-shot screenshot such as `grim`, which blinks it off for a moment). A window-only share does not hide it, because a window share cannot contain the overlay. Hyprland cannot list the shares already running, so if the shell restarts during a share, the preview does not know about that share.
- **It never takes input.** It sits inside the frame surface: it never takes keyboard focus, never refuses typing, and is never a click target.
- **The agent never sees it.** The agent's own full-output captures black out the preview's box.

Measured on Hyprland 0.57.0 (`src/ai_mirror/measured.md`): a window on a hidden workspace renders live, and the overlay uses about 4% of one core more while it is live. On 0.56.2 a hidden window is not rendered, so the preview shows the placeholder.

## Private windows during a capture

`screenshot` and `ocr` check for private windows before the capture and again
after it. If one has appeared, the capture is dropped with `sensitive`.

**Masking.** An MCP `screenshot` with `mask_private` (default true) blacks out a
visible private window instead of refusing. This applies only when this server holds control and the
event reader is running and caught up. The window must be tiled, not fullscreen, not
focused, and have the pointer outside it. A floating or pinned private window, or one with unknown geometry,
still refuses. The capture goes to memory first and is refused if it takes
over 400 ms, if the private windows change, or if any window, focus, workspace,
monitor or layer event arrives during it. Each box is filled black with 2 px of padding before
the PNG is written, and the reply lists `masked: [{class: "<withheld>", box}]`.
Marks skip masked boxes. `ocr`, `compare` and `wait settled` keep refusing. CLI:
`--no-mask-private`; the CLI holds no event reader, so it always refuses.

- **MCP while you hold control:** the event reader also catches a private window
  that opened and closed during the capture. If events were lost, or the reader
  is not connected, the capture is dropped too; try again. A capture of one
  `window` does not need the reader to be connected.
- **CLI, and MCP without control:** no events are recorded. A private window is
  caught only if it is still present at the second check.

## OCR languages

The default package includes English. Add models through Home Manager with
`programs.ai-mirror.ocr.languages = [ "eng" "deu" ];` and select one model
per request with `--language deu` in the CLI or `"language": "deu"` in MCP.
`ai-mirror doctor` reports the available model codes in `ocr_languages`.

## Desktop playback samples

Set `programs.ai-mirror.audio.enable = true` in the Home Manager module and
reconnect the MCP client after applying the configuration. The
`ai-mirror-with-audio` flake package is also an explicit opt-in. The tool
is available to clients negotiating MCP `2025-03-26` or later.

For every capture, the person at the desktop gets a separate 15-second
confirmation that shows the requested duration. A distinct playback indicator
stays visible while capture runs. The normal kill switch or `ai-mirror control off`
stops it. The active MCP server needs its own desktop grant, and the
observation policy must allow capture throughout the request.

The sample covers the default PipeWire output sink, including playback from
other apps, notifications and calls. The tool uses that sink's monitor and
refuses a missing or changed source. It returns one to five seconds of mono
16-bit PCM at 16 kHz as `audio/wav`, with no recording file. Denial, revocation,
client cancellation, indicator loss or a change to the recorder links discards
the sample.

The TypeScript MCP client `@modelcontextprotocol/client` 2.4.0 decoded synthetic
WAV results over stdio in legacy and 2026-07-28 modes. Availability to a model
depends on the host application's handling of audio content.

### Microphone

The microphone is a second opt-in on top of playback capture: set
`programs.ai-mirror.audio.microphone.enable = true` as well as
`audio.enable` (the module refuses the microphone alone), then reconnect the
MCP client. `microphone_listen` records the default PipeWire source, which hears
everyone in the room, not just the person at the keyboard.

Each request asks the person at the desktop separately. The dialog says
"Allow microphone recording?". While it records, the frame shows a
"Recording microphone" badge on an urgent fill. The kill switch or
`ai-mirror control off` stops it. The sample has the same shape as
`audio_listen` and exists only in memory. An unattended SSH session never sees
the tool and is refused if it calls it, since nobody is there to answer.
Monitor sources and virtual sources (`Audio/Source/Virtual`) are refused.

## Speech

Set `programs.ai-mirror.speech.enable = true` and reconnect the MCP client to
add the `speak` tool. It uses local piper TTS with the `en_US-lessac-medium`
voice, pinned to one revision of `rhasspy/piper-voices`. For a different
voice, set `speech.voice` to a piper `.onnx` file with its `.onnx.json` beside
it. The `ai-mirror-with-speech` flake package enables the default voice.

`speak` needs the control grant, like `input`, and nothing else. Unattended SSH
grants may speak, since speech does not listen to the room. While it
plays, the frame shows an "Agent speaking" badge. Revoking control, the kill
switch or a client cancel stops it mid-sentence.

Limits: 300 characters per call, 30 s of audio, 40 s per call in all, one
utterance at a time on the host (otherwise `busy` with a retry hint), and 10
a minute per server process. The audit log records `speak` with the text before
playback and `speak_end` with `done`, `stopped` or `failed` afterwards. From the
CLI: `ai-mirror speak --generation N "text"`.

## Accessibility per toolkit

The Home Manager option sets `QT_LINUX_ACCESSIBILITY_ALWAYS_ON=1`, `GTK_MODULES=gail:atk-bridge`
and `toolkit-accessibility`; ai-mirror also sets the AT-SPI `IsEnabled` flag on first use.

- GTK and Qt apps: work after a re-login (apps started before need a restart).
- Firefox: restart it after `IsEnabled` is set.
- Chromium, Chrome, Electron (VS Code, Slack…): start with `--force-renderer-accessibility`.

## Desktop compatibility

| Configuration | Verification |
|---|---|
| Nixarchy on x86_64 Linux | Home Manager evaluated with Nixarchy's plugin option. The shared overlay passed consent, input, physical revoke and held-key release in an isolated x86_64 QEMU guest. |
| Plain Hyprland on x86_64 Linux | Home Manager evaluated. Pinned Hyprland 0.56.2 accepted the generated Lua with `--verify-config`. The standalone package pins Quickshell 0.3.1. Both the standalone QML entry point and the packaged launcher passed consent, input, physical revoke and held-key release in an isolated x86_64 QEMU guest. |
| aarch64 Linux | Flake packages and the plain Home Manager branch evaluated for aarch64. The local build stopped at a platform mismatch because a dependency required an aarch64 builder. Runtime support remains unverified. |
| GNOME and KDE | Portal backends are a future integration. |

Use `ai-mirror doctor` from the Hyprland session to check the selected
compositor, display socket and dependencies. Its `capabilities` entries give
a status and reason for each probe. `available` reflects the prerequisites
observed by the probe. `unsupported` means a required interface or feature is
absent. `unavailable` means the probe could not establish readiness, for example
after a timeout, with a mismatched socket or without a mapped window to inspect.

- Input needs a Wayland seat, virtual-keyboard v1, virtual-pointer v2 and the
  ai-mirror input helper. The pointer and keyboard checks report their own
  protocol versions. The helper needs both.
- Monitor capture needs grim and either wlroots screencopy or the ext output
  capture source and image-copy manager. Window capture also needs grim's
  `-T`, the ext foreign-toplevel list and capture source, and a usable
  Hyprland stable ID.
- AT-SPI readiness checks the bindings and whether the session service is already
  present. Herdr is optional and is used for terminal reads.

A GNOME or KDE backend would need the desktop's implementation of the
RemoteDesktop and ScreenCast portals. A session would request keyboard and pointer
devices and the user's chosen capture sources, wait for confirmation, and use the
granted devices and PipeWire streams. Closing or revoking the portal session
would have to stop capture and input and release held keys. [RemoteDesktop portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.RemoteDesktop.html) · [ScreenCast portal](https://flatpak.github.io/xdg-desktop-portal/docs/doc-org.freedesktop.portal.ScreenCast.html)

## Logins for a test desktop

nixarchy's `nixarchy-clone` VM is a clean desktop that is signed in as you. ai-mirror
decides which logins it gets. Off unless you turn it on:

```nix
programs.ai-mirror.testDesktop = {
  enable = true;
  chromeProfile = "Default";      # or "Profile 2"
  extraLogins = [ "aws" ];        # aws, azure, kube, docker
};
```

By default it copies the logins of Chrome (one profile), GitHub, GitLab, Claude, Codex
and agy. nixarchy runs `libexec/ai-mirror-seed --out DIR` at every launch of the VM; no
MCP tool and no `ai-mirror` subcommand reaches it.

- The refresh tokens of GitLab, Claude, Codex, AWS and Azure stay on this host, so the
  VM cannot sign you out here. Its login ends when the copied one does: after up to two
  hours for GitLab, hours for Claude, days for Codex. Start the VM again for a new copy.
- Each launch uses `glab` once on this host, because only that renews GitLab's login.
- Google Cloud is not in the list: it has no login without its refresh token.
- A file with a private key in it stops the launch, and so does a link to another place. So a kubeconfig with a client key
  cannot be copied.
- Chrome's history, tabs, bookmarks, extensions and sync data are not copied. Its
  settings are, and those include names of sites you visited.
- The logins are real. Anything running in the VM can act as you on those services.

## Troubleshooting

- `not_owner` means this caller has no active grant. Check `status` for a pending answer or an
  existing grant before requesting control. After expiry, ask again. `stale_generation` means
  the generation changed;
  take a new screenshot. `wrong_target` — control is still yours, but the thing you aimed at is not
  the one that can be typed into: another window has focus, or a surface is up that is not part of
  the desktop as far as this grant is concerned, and may hold the keyboard (#31, #29). Observe and
  aim again, or wait for the surface to go. The exempt set is whatever was mapped at the grant,
  minus anything a later check found gone — so the confirm dialog drops out on the first call, and
  the refusal says whether a surface opened since the grant or was there, went and came back (#39).
- `doctor` says `ok: false` with `compositor` and `unset` when the shell has no desktop session —
  the usual cause of every command failing at once over ssh (#32). `demo/rz` shows what to export.
- After a Hyprland restart, `doctor` shows `resolved` when its probes can locate
  the new instance. The diagnostic leaves grants and the caller's environment alone.
  An old grant is revoked by the normal control lifecycle (#81).
- If approval stops working after an upgrade, run `ai-mirror doctor` and read
  `confirmation_helper`. With `matching`, the live dialog and doctor use the
  same executable. With `mismatch`, compare `dialog_path` and `diagnostic_path`.
  Different builds can still be compatible. With `unverified`, read `reason`.
  An older overlay may lack the IPC method, or several Quickshell processes may
  share the display. For a stale overlay, turn control off and fully restart the
  Omarchy shell, or relaunch the standalone overlay if you use it. Rerun doctor
  and reconnect any outdated MCP client. The probe does not request a grant.
- If every risky action is refused after 30 seconds and no dialog appears, read `ask` in the same
  `confirmation_helper` result. `supported`: the running overlay can show the question.
  `unsupported`: it was loaded before the question existed, even if the executable matches; fully
  restart the Omarchy shell or relaunch the standalone overlay. `unknown`: the overlay could not
  be asked; `ask_reason` says why. There is no `ask` field when the status is `unverified`.
- Background use: `a11y_act` needs no pointer, so it can work in a window on a workspace you are not
  looking at, and your cursor and focus stay put. Page-owned ARIA state (`aria-selected`) and
  Chrome spin buttons answer `not_confirmed`: screenshot to check, and do not repeat the action.
  Firefox exposes no content while its window is on a hidden workspace, so keep it visible.
  Measured cases: `src/ai_mirror/measured.md` (`index --section measured`).
- AT-SPI events (#150): while this server holds control, `click` and named actions listen to the
  element's application for up to `timeout`, so their reply says what happened:
  - `verified: true`, `observed: {kind, where}` with `where: element` when the element's own
    state changed (`kind` such as `state:checked`), or `where: new-window` when the application
    opened or activated a window;
  - `verified: null`, `observed.where: window` when only other activity in the same window was
    seen, which may not be this action's doing;
  - Delivery succeeds when the control disappears or is replaced. A matching event adds only
    `verified` and `observed: {kind, where}` to the acknowledgement.
  - `not_confirmed` with `delivered: true` when the control remains and nothing was seen. The action landed: observe,
    and do not repeat it.
  Without a listener (`AI_MIRROR_ATSPI=0`, no accessibility bus, or the listener died) the reply
  is the plain read-back above. `wait text` with a `window` and `input confirm=focus_changed` with
  a `window` also wake early on that application's events; the verdict still comes from the same
  read as before. Per-app results: `measured.md`.
- The middle mouse button works — `wev` sees `274 (middle)` and alacritty pastes the primary
  selection from it — but **Chrome ignores it** (a tab does not close, a link does not open in a
  background tab) while `left` and `right` work in the same window. GNOME applications do not paste
  on middle click either, because GNOME sets `gtk-enable-primary-paste = false`; that is the
  desktop, not the event. Use `CTRL+W` and `CTRL+click` in Chrome (#37).
- No dialog appears on Nixarchy. Enable the shared overlay through the plugin
  with `omarchy plugin enable olafkfreund.ai-mirror --section right`.
  On plain Hyprland, confirm the Lua import is loaded and the standalone
  `ai-mirror-overlay` is running. Unanswered requests lapse after 30 seconds.
- `ai-mirror-input helper not found` — use the flake package, or set `AI_MIRROR_HELPER`.
- Kill switch key does nothing. Run `ai-mirror control off`. Check the Nixarchy
  import `pcall(require, "hypr.ai-mirror-binds")` in `bindings.lua` or the plain
  Hyprland import `require("ai-mirror-binds")` in `hyprland.lua`.
- `ai-mirror doctor` lists missing runtime commands.
- Badge or frame stuck, or missing — both are drawn by the shell; restart it after
  `control off` (mid-grant, the frame comes back as a new surface and typing is refused), and the first
  state read restores the cursor saved before the badge was applied. An ordinary shell restart
  leaves your cursor alone. The theme is installed by the Home Manager module (#78).

## Isolated compositor check

Run the check on x86_64 Linux with read/write access to `/dev/kvm`, from a shell
without desktop credentials.

```sh
env -u DISPLAY -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u HYPRLAND_INSTANCE_SIGNATURE \
    -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SYSTEM_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS \
    nix run .#compositor-check
```

The disposable QEMU guest uses its own Wayland socket, D-Bus and synthetic
keyboard seat. A virtual DRM adapter supplies buffers for the software-rendered
Hyprland output. With the guest NIC disabled, a loopback SSH daemon serves
two disposable forced-command keys. Before the target window starts, doctor
must report `mismatch` for the guest-only stale helper. A synthetic A key
confirms an ordinary SSH request. The guest checks the resulting `legacy`
audit event and the refusal of a clipboard write from that same holder.
After replacing the overlay, doctor must report `matching`. The check then
verifies ordinary consent, the unattended launcher's indicator and input,
keyboard stop, and refusal on reconnect until the owner re-arms.

- `--preflight` checks the runtime guard without booting a guest.
- `--check-isolation` boots the guest and proves rendering and overlay mapping
  before any fixture input.
- `--layout FILE` supplies a fixture Lua file. The runner creates the
  `FIXTURE` headless output for it.
- `--shell ENTRY.qml` selects an entry from the packaged plugin directory.
- `--diagnostics DIR` saves a guest screenshot on failure if the display is
  still available. The runner prints bounded guest diagnostics.

The isolated check passed on the GitHub-hosted x86_64 Ubuntu runner.
GitHub Actions runs the experimental job on manual dispatch. The regular
`nix flake check` job runs the fast checks. `tests/smoke.py` targets your live
desktop and can move the mouse.

The check requires KVM. Under software emulation the guest rendered a frame,
then layer IPC timed out before the first consent key.
