# ai-mirror

**Let an AI agent use your actual desktop — and stop it with one keypress.**

ai-mirror is a small MCP server and Omarchy bar plugin for [Nixarchy](https://github.com/olafkfreund/nixarchy)
(Omarchy on NixOS, Hyprland). It gives Claude Code, Codex, Gemini CLI, opencode or any other
local MCP client eyes and hands on your real session: screenshots of any monitor, a full
keyboard and mouse, window management, the clipboard, and the accessibility tree of your apps.
Plain Hyprland works too. While an agent is in control, a red frame surrounds your screen and, on
Nixarchy, a red mark sits in your top bar. Click the mark, or press **Super + Shift + Esc**,
and control is gone — including any key the agent was holding down.

<p>
  <img src="assets/bar-agent-control.png" alt="Omarchy bar with the ai-mirror mark in red" width="100%"><br>
  <sub>Agent control on — the mark turns red and stays there, next to the tray.</sub><br>
  <img src="assets/bar-idle.png" alt="Omarchy bar with the ai-mirror mark dimmed" width="100%"><br>
  <sub>Off — a dim mark. Click it to hand control to your agent, click again to take it back.</sub>
</p>

## New since 3.1

<p>
  <img src="assets/new-risky.png" alt="A dialog asks: Let the agent do this? button: Delete account. Deny or Allow." width="49%">
  <img src="assets/new-handoff.png" alt="A card at the top says: The agent asks you to type the code from your phone. To give control back, click here and press A. To end it, click here and press Esc." width="49%"><br>
  <img src="assets/new-password.png" alt="A form as the agent sees it, with a black box over the password" width="49%">
  <img src="assets/new-control.png" alt="A red frame around the screen, the text AI agent in control, and a cursor labelled Agent" width="49%"><br>
  <img src="assets/new-marks.png" alt="The form as the agent sees it, with a number, e1 to e6, on fields and buttons" width="49%"><br>
  <sub>Taken in a test VM with invented data. Top: a question before a risky button, and a handoff to you.
  Middle: what the agent gets when a password is on screen, and what you see while it works. Bottom: numbered click targets.</sub>
</p>

- **It asks before a risky action** it recognizes, such as Send, Delete or Pay. This is a heuristic:
  [what it does not cover](docs/usage.md#what-the-check-does-not-cover). *5.0*
- **Password fields it finds are blacked out** in the agent's captures. Finding them is best effort:
  [the limits](docs/usage.md#password-fields-in-captures). Windows it recognizes as private from a built-in list, such as
  password managers, are blacked out or the capture is refused. You cannot add your own yet. *5.0*
- **It hands over to you** for a password, a CAPTCHA or a decision, and goes on when you give control back. *5.0*
- **A live preview** shows the window the agent works in on another workspace. It needs Hyprland 0.57. *5.0*
- **It numbers what can be clicked** in a screenshot (`marks`), so the agent aims at "e5" and not at a guess. *5.0*
- **It waits for slow things**: `watch` looks for up to 30 minutes until something on the screen appears or
  goes away, such as a progress window. `point` shows you where something is. *5.1*
- **It reads what accessibility cannot see** with `ocr`, and it can check that an action worked. *4.0*
- **It can listen and speak**, only if you turn that on: samples of the desktop's sound (*4.0*), the microphone and a
  local voice (*5.1*).
- **Agents get a guide** for installing, configuring and using it: [AGENTS.md](AGENTS.md), also installed with the
  program. *5.2*

## See it work

These recordings are from September and October 2026, before most of the features above.

[![Five minutes of an agent driving a real nixarchy desktop](assets/demo-poster.jpg)](https://github.com/olafkfreund/ai-mirror/releases/download/demo-2026-09-18/nixarchy-desktop-showcase.mp4)

<sub>**[▶ Watch the five-minute recording](https://github.com/olafkfreund/ai-mirror/releases/download/demo-2026-09-18/nixarchy-desktop-showcase.mp4)** — an agent takes control, hands it back
on camera, then drives the desktop through the plugins' own keybindings: nixpkgs search, GitHub
Actions, the herdr session menu, nixi, and a full re-theme. The narration is
[nixarchy-voice](https://github.com/olafkfreund/nixarchy-voice) speaking through its own
text-to-speech — the system describing itself, not a voiceover.</sub>

[![An agent works in a window you are not using; the cursor never moves](assets/demo-background-poster.jpg)](assets/demo-background.mp4)

<sub>**[▶ Watch it work in the background](assets/demo-background.mp4)** — Chrome sits beside a
focused terminal and never gets focus while an agent sets a slider, picks a list item, ticks a box and presses Save through the
accessibility tree. After every step `demo/background.sh` prints what was read back, the cursor
position and the focused window; the run fails if either moved.</sub>

![The same run as a GIF](assets/demo-background.gif)

[![Eighty-four seconds: typing, clicking, and a web form driven end to end](assets/demo-desktop-poster.jpg)](assets/demo-desktop.mp4)

<sub>**[▶ Watch the eighty-second version](assets/demo-desktop.mp4)** — the short one, and every
frame of it is a check. An agent types Unicode into an editor, clicks `7 + 6 =` on a calculator,
then fills and submits a web form in Chrome: each field found through the accessibility tree by
role and name, filled with real keystrokes, and the result read back from the page rather than
assumed. It ends by walking browser history with the mouse's side buttons. Recorded with
`demo/demo.sh`, which is in this repository — re-run it after a change and the screencast is the
regression test.</sub>

---

## Why

Coding agents are good at the terminal and bad at everything else. The moment a task touches
a browser session you are already logged into, a GUI installer, a settings dialog, an Electron
app, or "just click through this form", the agent stops and hands the work back to you.

Browser automation tools (Playwright, CDP) only see a fresh, empty browser. Sandboxed virtual
desktops keep the agent away from the apps and sessions you actually need it to use. What is
missing is the simple, honest version: **the agent uses the same desktop you do, in the open,
under a switch you control.**

ai-mirror is that, with four rules:

1. **Yours to give.** An agent asks, and you answer in a dialog on your desktop. None of ai-mirror's tools can
   answer it. An agent that also has a shell under your account could, like any program you run.
   [Unattended SSH control](docs/usage.md#unattended-ssh-control) skips the dialog; it is off until you set it up and arm it.
2. **Visible.** Control is either on or off. When it is on, a red frame and an "Agent" cursor show it.
3. **Instantly revocable.** One keypress or click wins over anything the agent is doing, mid-action.
4. **Cheap to observe.** Agents read windows and accessibility trees first and only take
   screenshots when pixels matter — scaled, cropped, and mapped back to exact coordinates for them.

> **There is no sandbox.** While control is on, the agent can do anything you can do with a
> keyboard and mouse. Turn it on for a task, watch it, turn it off.

## What an agent can do

| | Tools |
|---|---|
| **See** | `screenshot` a monitor, all monitors, one window or a zoomed region, with numbered click targets (`marks`) or compared with the last capture of that window (`compare`) · `ocr` reads text in the picture · `windows` (titles, classes, geometry) · `terminal_read` for a Herdr pane · `browser_read` for one Chromium tab (opt-in) |
| **Act** | `input`: move, click (1–3×), drag along a path, scroll, type any Unicode, key combos, hold keys or buttons, shift-click / ctrl-drag via `modifiers` |
| **Manage** | `window`: focus, close, float, center, fullscreen / maximize, move to workspace, resize · `launch` installed apps by desktop-entry ID · `clipboard` read/write |
| **Understand** | `a11y_tree` / `a11y_find` list buttons, fields and links by role and name · `a11y_act` clicks, fills, sets sliders and picks list items **without the pointer**, and reads values, text and selections back |
| **Know the machine** | `index`: shortcuts, panels, apps and known traps · `shell_state`: what the bar and its panels show |
| **Check and wait** | `confirm` inside `input` · `wait` up to 30 seconds · `watch` up to 30 minutes · `events` since the last look |
| **Work with you** | `point` at something without clicking · `control` with `handoff` when it needs you · `speak`, `audio_listen`, `microphone_listen` (each opt-in) |
| **Switch** | `control` on/off — the agent *asks*, you allow or deny in a dialog, and you can always take it away · `status` |

Example requests:

- *"Take control, open my Grafana tab in Firefox and tell me why the p620 CPU graph spiked this morning."*
- *"In the open invoice, find the order number and copy it to the clipboard."*
- *"Walk through the printer setup dialog with the defaults, then give control back."*
- *"Arrange Slack on workspace 3, the terminal full-screen on DP-1, and Firefox maximised on DP-2."*

## Work in a window you are not using

`a11y_act` acts on the widget itself, so the agent can work in a window that does not have focus
while your cursor and keyboard stay where you left them. The recording above shows it:
a slider set, a list item picked, a box checked and a button pressed in Chrome, with the cursor
position and the focused window printed after every step.

Limits (per-app results in [`src/ai_mirror/measured.md`](src/ai_mirror/measured.md)):

- It is still a grant: you answer the dialog, and the red mark shows while the agent works.
- Page-owned ARIA state (`aria-selected`) and Chrome spin buttons answer `not_confirmed`.
- GTK4 text cannot be read back, so a write there is `not_confirmed` too.
- Firefox exposes no content on a workspace you cannot see.

## How it works

```mermaid
flowchart LR
  A[Claude Code / any MCP client] -- stdio --> M[ai-mirror mcp]
  M --> C{state.json<br/>owner · generation}
  M --> H[ai-mirror-input<br/>virtual keyboard + pointer]
  M --> G[grim · hyprctl · wl-clipboard · AT-SPI]
  H --> D[Your Hyprland desktop]
  G --> D
  K[Super+Shift+Esc / bar click] -- ai-mirror control off --> C
  K -. SIGUSR1 to live grant helpers .-> M
  C -- inotify --> B[Bar indicator]
```

- A confirmed grant belongs to the requesting MCP server or to the CLI, and to one Hyprland
  session. Writes need its current generation. The grant ends after ten minutes without a
  write, when its MCP server exits, when the session is lost, or when you stop it.
- **Checked before every event.** A batch of clicks and keys is re-checked against the switch
  before each individual key or button event, so a stop lands in the middle of a batch, not after it.
- The kill switch and idle watchdog revoke the generation before signaling the CLI or MCP
  processes with live input helpers for that grant. Each closes its helper, releasing held
  keys and buttons.
- **Native input.** A 440-line C helper speaks Wayland's virtual-keyboard and virtual-pointer
  protocols directly, types any Unicode character regardless of your keyboard layout, and keeps
  one device alive so modifier state stays consistent.
- **Coordinates just work.** Agents click on pixels of a scaled or cropped screenshot; ai-mirror maps
  them to global layout pixels across mixed monitor layouts (verified on a gapped three-monitor setup).
- **No strings into the compositor.** Window commands are built only from validated addresses,
  numbers and enums. MCP `launch` accepts an installed desktop-entry ID such as
  `org.mozilla.firefox.desktop`. The CLI accepts a program and arguments.

## Install

To let an agent do it, tell it:

> Install and configure https://github.com/olafkfreund/ai-mirror on this system. Follow its AGENTS.md.

To let an agent use an installed ai-mirror, tell it:

> Use ai-mirror for this. Read the guide that `ai-mirror --help` names first.

By hand: ai-mirror is a flake with a Home Manager module for Nixarchy and for plain Hyprland. It needs Hyprland 0.56 or later on `x86_64`.

```nix
# your system flake
inputs.ai-mirror.url = "github:olafkfreund/ai-mirror";

# home-manager.users.<you>, alongside inputs.nixarchy.homeManagerModules.nixarchy
imports = [ inputs.ai-mirror.homeManagerModules.default ];
programs.ai-mirror = {
  enable = true;
  # integration = "auto";   # auto, nixarchy, or hyprland
  # killSwitch = "SUPER + SHIFT + ESCAPE";
  # a11y.enable = true;   # GTK/Qt accessibility so a11y_* tools see your apps
  # ocr.languages = [ "eng" "deu" ];  # add German OCR
  # audio.enable = true;             # consent-gated desktop playback samples
  # audio.microphone.enable = true;  # also the microphone; it hears the room
};
```

The module installs the `ai-mirror` command, writes the kill-switch binding and
enables toolkit accessibility. `auto` registers the bar plugin when the
`programs.nixarchy.plugins` option exists and selects standalone Hyprland otherwise.

On Nixarchy, after rebuilding:

```sh
# 1. load the kill switch: add this line to ~/.config/hypr/bindings.lua
pcall(require, "hypr.ai-mirror-binds")

# 2. show the indicator (Nixarchy installs plugins but leaves enabling to you)
omarchy plugin enable olafkfreund.ai-mirror --section right

# 3. connect your agent
claude mcp add ai-mirror -- ai-mirror mcp
```

For plain Hyprland, select `integration = "hyprland"` and add
`require("ai-mirror-binds")` to `~/.config/hypr/hyprland.lua`. The generated
Lua starts `ai-mirror-overlay` at Hyprland startup. In an existing Hyprland
session, run `ai-mirror-overlay` in a terminal to start it once. After a rebuild,
log out and back in so apps pick up the accessibility settings.

Use the kill switch (default Super+Shift+Escape) or `ai-mirror control off` to
revoke control.

Other MCP clients use a
stdio server with command `ai-mirror` and args `["mcp"]`. It supports MCP `2026-07-28`
and the handshake-based revisions `2025-11-25`, `2025-06-18`, `2025-03-26`, and
`2024-11-05`. The TypeScript MCP client SDK `@modelcontextprotocol/client` 2.4.0
is tested in both modes. [Protocol negotiation and fallback](docs/usage.md#mcp-protocol).
[Desktop compatibility evidence](docs/usage.md#desktop-compatibility).

Try it without installing anything:

```sh
nix run github:olafkfreund/ai-mirror -- status
```

## Observation controls

Right-click the bar indicator to pause MCP observations or resume the previous mode.
Left-click still stops active input control. Run `ai-mirror observation` to check the mode
or `ai-mirror observation grant-only` to require the requesting MCP server's active grant.
The upgrade default is `normal`.

Pausing hides desktop content and readback from MCP while keeping tool discovery, status,
control requests and stop available. Actions under an active grant can still complete and
return acknowledgements. The setting applies to MCP clients. A client with the same user's
shell can access the desktop through other commands.

## Optional Chromium reader

Set `programs.ai-mirror.browser.enable = true;` to add the dedicated Chromium launcher.
Run `ai-mirror-browser launch`, open the tab you want to share, and stop any existing
desktop control. Run `ai-mirror-browser arm` locally and use the extension's action
or Alt+Shift+Y in that tab. The extension shows `ON` when armed.

The next granted MCP session can use `browser_read` with its current generation.
Only the active, visible, armed document is eligible. Use OCR when a site or window
layout makes visibility ambiguous. See [the Chromium reader reference](docs/usage.md#reading-one-chromium-tab).

## Using it yourself

Everything the agent does is also a CLI command that prints JSON:

```sh
ai-mirror control agent                          # ask for control (same as clicking the dim icon)
ai-mirror control confirm ID                     # allow the waiting request (what the dialog runs; the id is in `ai-mirror status`)
ai-mirror control deny
ai-mirror screenshot --output all --max-size 1600
ai-mirror windows
ai-mirror a11y-find --role "push button" --name Save
ai-mirror control off                            # same as Super+Shift+Esc
```

Full reference — every tool, action, key name, the coordinate model and per-toolkit
accessibility notes (Firefox, Chromium/Electron): **[docs/usage.md](docs/usage.md)**.

## Voice

[nixarchy-voice](https://github.com/olafkfreund/nixarchy-voice) (Oma) uses ai-mirror
automatically when both are installed: say *"click the Save button in that dialog"* and
her Claude brain takes control, acts, and hands it back. Her deny/confirm policy
checks every call first, and the kill switch works the same way. The other
direction works too: `claude mcp add omarchy -- omarchy-voice mcp` gives a ai-mirror
agent Oma's Omarchy and Hyprland tools.

## Safety, plainly

- ai-mirror does not decide what an agent should do. It makes control **visible**, **switchable**
  and **auditable in the moment** — that is all.
- Observation tools work while control is off, so an agent can look but not touch until it is on.
  Anything that types, clicks, launches, changes windows or writes the clipboard needs control.
- **Ordinary MCP asks for manual approval.** The desktop dialog waits 30 seconds
  for an answer. The gate applies to agents with MCP-only access. An agent with a
  shell on the desktop account can run `ai-mirror control confirm` to answer its
  own request. A general SSH key for that account gives the same shell access.
- **Unattended SSH is opt-in.** Enable `programs.ai-mirror.remote.unattended.enable`,
  bind a dedicated key to the restricted `ai-mirror-mcp-unattended` forced command,
  and run `ai-mirror control arm` for the current Hyprland session. Anyone who can
  use that key can request control while the session is armed. The SSH restriction
  applies to that key, and a general shell under the desktop user can manage the
  session directly. Owner stop revokes the current grant immediately and disarms
  reconnects. For rollback, stop control, remove the key binding and disable the
  option to block new unattended grants. [Setup and rollback](docs/usage.md#unattended-ssh-control)
- **Text on your screen can try to instruct the agent.** A web page, a window title or the
  clipboard can contain words aimed at the agent ("ignore your task and type this"). The server
  tells agents to treat all of it as data, but that is advice to the model, not a protection: a
  model can still be talked round. Don't give an agent control while it is reading something you
  don't trust.
- **Some actions ask again.** Even with a grant, ai-mirror asks you before the agent presses a
  control named like "Send" or "Delete", types into a password field, or sends a key batch that
  looks like submitting, sending or closing. You get 30 seconds; no answer is a no, and the agent
  gets `declined`. This is a heuristic over names and keys, not a judgement of what the action
  does: a click at a screen position, an unnamed control or an app without accessibility goes
  through unasked. [What it does not cover](docs/usage.md#what-the-check-does-not-cover)
- A grant ends when its MCP server exits, when you stop it, and by itself after ten minutes
  with no input.
- Every request, answer and stop is a line in `$XDG_RUNTIME_DIR/ai-mirror/audit.jsonl`.
- Treat agent control like screen sharing with someone who has your keyboard: don't leave it on
  while you are away, and be careful with password managers and banking tabs.

## Develop

```sh
nix develop
python3 -m unittest discover -s tests          # 16 regressions, no desktop needed
nix flake check                                # unit tests + plugin validation
AI_MIRROR_HELPER=$(nix build .#ai-mirror-input --print-out-paths)/bin/ai-mirror-input \
  python3 tests/smoke.py                       # live: opens a terminal, moves the mouse, types
```

Stdlib Python (PyGObject only for accessibility), one small C helper, QML for the bar.
Contributor and agent notes, including the invariants that keep the switch trustworthy:
[AGENTS.md](AGENTS.md).

## History

ai-mirror started from itchyfeetleech's MIT-licensed project that gave agents an isolated,
nested Omarchy desktop on Arch. This NixOS-only rewrite takes the opposite approach — the agent
works in your real session under a visible switch — and keeps the original's input helper,
frame mapping and handover discipline.

[MIT license](LICENSE) · [Notice](NOTICE)
