# Measured: what a11y_act does, per app

**Measured examples, not a toolkit rule** (Hyprland, 2026-10-23, target window
unfocused): no action below changed the active window, the workspace or the
pointer. Re-measure on your host.

| App | Element | Actions offered | Tried | Result |
|---|---|---|---|---|
| GTK4 calculator | button | `click` | click | ok |
| GTK4 calculator | entry | `text.*`, `clipboard.*`, `menu.popup` | set_text | the app accepts it, but the text cannot be read back, so `not_confirmed`: screenshot to check |
| GTK4 calculator | button | `click` | focus | `atspi_error` (grab_focus unsupported) |
| Chrome | button | `press` | click | ok, in-page focus moves |
| Chrome | check box | `check` | click | ok (`check` counts as a click since #65) |
| Chrome | entry | `activate` | set_text | `unsupported` (no EditableText) |
| Chrome | entry | `activate` | focus | ok, in-page focus moves |
| Chrome | link | `jump` | click | ok |
| Firefox | button, link | `press`, `jump` | click | ok |
| Firefox | check box | `check` | click | ok (`check` counts as a click since #65) |
| Firefox | entry | `activate` | set_text, focus | ok |
| Chrome, Firefox | slider | Value | set_value | ok, read back (#70) |
| Chrome | spin button | Value | set_value | value unchanged: `not_confirmed` |
| Firefox | spin button | Value | set_value | ok |
| Chrome, Firefox | `<select size=4>` item | Selection on parent | select | ok, read back |
| Chrome, Firefox | ARIA `role=option` | Selection on parent | select | `not_confirmed`: the page owns `aria-selected` |
| Chrome | ARIA tab | Selection on parent | select | `unavailable` |
| Firefox | browser tab | Selection on tab bar | select | switches the tab |

Firefox exposes no content while its window is on a hidden workspace; Chrome
and GTK4 do.

## a11y_find speed (#149)

Hyprland, 2026-12-17: `find(role='button', app=…, limit=5)`, median of 20 warm
calls in one process, before (c38ad41) and after the Collection-backed search.

| App | Before | After | Nodes visited |
|---|---|---|---|
| Chromium (`--force-renderer-accessibility`) | 18.1 ms | 15.1 ms | 12 → 7 |
| gnome-text-editor (GTK4) | 65.3 ms | 56.5 ms | 79 → 79 (no Collection; the walk is unchanged) |

From the CLI the call takes about 260 ms (Chromium) and 300-320 ms (editor) both
before and after: process start-up dominates, so the gain shows only in the
long-running MCP server.

## Layer keyboard interactivity (#150)

`host.layer_keyboard()` (`hyprctl repl` with a fixed Lua snippet over `hl.get_layers()`)
on Hyprland 0.57.0, 2026-12-18: median 16.7 ms, min 14.5, max 17.8 over 21 calls. Values
seen on this host: `omarchy-background`, `omarchy-bar`, `omarchy-dock`,
`omarchy-notifications` and `omarchy-ai-mirror-frame` are 0 (none); `nixi-companion` was 2
(on-demand) earlier the same day. nixpkgs Hyprland 0.56.2 has `hl.get_layers` but no
`keyboard_interactivity` field, so the read returns `None` there and the old rule applies.
Re-measure on your host.

## Live preview (#150)

Measured 2026-12-18 on p620, Hyprland 0.57.0, under an owner-confirmed CLI grant. The branch overlay ran as a second `quickshell 0.3.2` instance (the host's). A scratch GTK3 window sat tiled on hidden workspace 9 (2560x1440, not 1920x1080). The agent's `a11y-act set_text` renewed the vetting every 2 s.

- **Hidden-workspace window:** renders live (the fixture's green background in the 336 px box). On Hyprland 0.56.2 in the compositor guest it is not rendered, and the placeholder shows.
- **CPU of the overlay process,** 30 s each, three runs:

  | Run | Live | Hidden |
  |---|---:|---:|
  | 1 | 4.33% | 0.23% |
  | 2 | 4.47% | 0.27% |
  | 3 | 4.17% | 0.20% |

  The difference is about 4.1% of one core, under the 5% ceiling. The frame rate was not measured.
- **Hide and show.** From the overlay's decision log, after `ai-mirror preview hide` it reached `none` in about 160 ms, and after `toggle` it was `live` again in about 175 ms.
- **Screencast.** `wf-recorder -o DP-3` is a `region` share on 0.57 (`screencastv2>>1,region,DP-3`). The overlay reached `none` within about 60 ms and was `live` again after the recording stopped.
- **One-shot captures.** Each `grim` is a `monitor` or `region` share, so the preview blinks off for each one, about 7 ms.
- **The preview's own capture** of its toplevel is a `window` share (`screencastv2>>1,window,<title>`). Counting it hid the preview in a loop, so window shares are not counted.
- `control off` removed the preview from the state and the overlay drew nothing.
