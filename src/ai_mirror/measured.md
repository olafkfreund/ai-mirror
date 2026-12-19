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

## AT-SPI events (#150)

**Host:** p620, Hyprland 0.57.0, at-spi2-core 2.62.1, 2026-12-19. Measured with
`tests/measure_atspi.py`: 20 trials per probe, once with events (`AI_MIRROR_ATSPI=1`) and once
polling (`AI_MIRROR_ATSPI=0`), on scratch windows on workspace 9. A click is timed from the call
to the reply. A `focus_changed` trial presses Return on a button that opens a dialog, and is timed
from the call to the confirmation.

| App | Mode | `a11y_act click` on a checkbox | Click median | `input` Return, `confirm: focus_changed` | Median |
|---|---|---|---:|---|---:|
| GTK3 3.24 | events | verified, where `element` (`state:checked`), 20/20 | 18.7 ms | confirmed 20/20 | 74.8 ms |
| GTK3 3.24 | polling | `verified: null` (plain read-back), 20/20 | 7.6 ms | confirmed 20/20 | 100.2 ms |
| GTK4 4.24 | both | `unsupported`: a check button exposes no actions (and its label shares its name, so the script refuses it as ambiguous) | — | not run: `a11y_act focus` is `unavailable`, and Enter on an unknown focus asks | — |
| Chromium | events | verified, where `element`, 20/20 | 22.9 ms | not run (no dialog in the page) | — |
| Chromium | polling | `verified: null`, 20/20 | 10.9 ms | — | — |
| Firefox | events | `verified: null`, where `window`, 20/20 | 22.3 ms | not run | — |
| Firefox | polling | `verified: null`, 20/20 | 9.9 ms | — | — |
| foot | both | no accessible tree | — | — | — |
| Qt | — | not installed on this host | — | — | — |

What the events buy is a verdict, not speed:
- Polling answers a click in about 8-11 ms with "unknown".
- Events answer in about 20 ms with what changed. GTK3 and Chromium report the checkbox's own state.
- Firefox only shows other activity in the same window, which is not proof.
- `focus_changed` gains about 25% (100 to 75 ms). The floor is the dialog mapping, not the poll interval.
- The Firefox rows and GTK4's first `unsupported` reading come from the earlier run, 2026-12-19 00:30.
- The GTK3 and Chromium rows come from the final script.

Guest (step 5, `nix run .#compositor-check`, GTK3, 20 trials) medians:
- `wait element`: 35.3 ms with events, 233.0 ms polling.
- `wait text` (OCR): 1151.5 ms with events, 1104.8 ms polling.
- `wait element` names no window, so events cannot wake it, and the cause of that difference is unverified.
- Both are recorded as measured, not held to a bar (plan revision 2026-12-18).

Against the revised O2 (clicks verify on the element's own event where the toolkit exposes it;
wake-ups no slower than polling), `tests/measure_atspi.py` reports:
- GTK3: pass.
- Chromium: pass.
- GTK4: not applicable; it exposes no actions or accessible focus.
- Firefox: not applicable; it shows window activity only.
- foot: not applicable; it has no accessible tree.
The original bar (focus_changed at most half of polling) was not met; see the plan's deviations.
