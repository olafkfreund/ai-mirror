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
## Capture cost (#150, frame reuse stage 1)

Measured 2026-12-18 on p620, Hyprland 0.57.0, two 2560x1440 outputs at scale 1, under an owner-confirmed grant, with a scratch `foot` window parked on workspace 9. Command: `python3 -I tests/measure_capture.py --window <scratch address> --server bin/ai-mirror` (30 calls per kind, `AI_MIRROR_TIMINGS=1`). `share` is median(capture_ms) / median(total_ms).

| Call kind | n | capture_ms median (min-max) | total_ms median (min-max) | share |
|---|---:|---:|---:|---:|
| screenshot output (image=true) | 30 | 297.5 (285.7-308.1) | 336.7 (324.6-351.5) | 0.884 |
| screenshot output (image=false) | 30 | 297.0 (281.0-321.1) | 339.9 (320.3-362.3) | 0.874 |
| screenshot region 400x300 (image=true) | 30 | 72.0 (59.2-80.0) | 112.1 (96.3-120.6) | 0.642 |
| screenshot region 400x300 (image=false) | 30 | 71.8 (60.4-80.3) | 110.9 (97.1-122.6) | 0.647 |
| screenshot window (image=true) | 30 | 286.1 (272.6-300.1) | 327.0 (310.3-341.9) | 0.875 |
| screenshot window (image=false) | 30 | 283.1 (269.2-309.9) | 323.8 (308.1-351.1) | 0.874 |
| screenshot window compare=true | 30 | 249.5 (234.6-263.4) | 309.1 (295.4-323.1) | 0.807 |
| wait --settled (1 probe) | 113 | 59.1 (46.7-75.5) | 104.0 (87.7-125.1) | 0.568 |

Gate (owner decision Q1: 0.30): every call kind is at or above it, so stage 2 gets its own spec revision and plan for approval.

What grim's time is, on DP-1 (2560x1440, 15 runs each, output discarded, load average about 13):

| grim argv | median |
|---|---:|
| `-g <DP-1> -t ppm` (unscaled raw pixels) | 66 ms |
| `-g <DP-1> -l 0` (unscaled, PNG stored) | 63 ms |
| `-g <DP-1> -s 0.5 -t ppm` (scaled raw) | 257 ms |
| `-g <DP-1> -s 0.5` (what the server runs, PNG level 6) | 715 ms |

The grab is about 65 ms; grim's software scaling and PNG compression are the rest. So the stage-2 revision (`spec/2026-12-18-150-frame-reuse-stage2.md`, branch `feat/150e-frame-reuse-stage2`, owner decisions 2026-12-18) captures unscaled PPM and scales (box average) and encodes in-process, instead of the C capture helper the first spec proposed. A full output costs about 300 ms in `grim` and 40 ms for everything else; a 400x300 region about 72 ms and 40 ms. Re-measure on your host.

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

## Frame reuse stage 2: in-process downscale (#150)

p620, Hyprland, both outputs 2560x1440 at scale 1, 30 calls a kind, same scratch window, 2026-12-19.
Only an exact 2, 3 or 4x reduction takes the in-process path (the default 1280 on a 2560 output);
every other size keeps `grim -s`. Gate: full-output screenshot `total_ms` median after <= 0.70 x before.

Before (master ebdaa67):

| Call kind | n | capture_ms median (min-max) | through_png_ms median | total_ms median (min-max) | share |
|---|---:|---:|---:|---:|---:|
| screenshot output (image=true) | 30 | 256.3 (242.6-268.5) | - | 362.5 (341.3-428.5) | 0.707 |
| screenshot output (image=false) | 30 | 258.2 (245.0-276.8) | - | 361.5 (346.4-390.8) | 0.714 |
| screenshot region 400x300 (image=true) | 30 | 97.1 (88.4-105.2) | - | 164.3 (150.2-172.9) | 0.591 |
| screenshot region 400x300 (image=false) | 30 | 97.3 (87.1-106.5) | - | 164.8 (151.1-175.3) | 0.590 |
| screenshot window (image=true) | 30 | 71.3 (62.7-78.9) | - | 133.9 (124.0-154.7) | 0.532 |
| screenshot window (image=false) | 30 | 69.5 (61.8-78.6) | - | 135.3 (120.4-150.9) | 0.514 |
| screenshot window compare=true | 30 | 32.5 (24.9-44.6) | - | 122.1 (112.9-154.3) | 0.266 |
| wait --settled (1 probe) | 112 | 34.3 (25.0-43.6) | - | 99.5 (81.7-117.3) | 0.344 |

After:

| Call kind | n | capture_ms median (min-max) | through_png_ms median | total_ms median (min-max) | share |
|---|---:|---:|---:|---:|---:|
| screenshot output (image=true) | 30 | 57.9 (49.2-70.5) | 184.6 | 233.3 (216.0-326.8) | 0.248 |
| screenshot output (image=false) | 30 | 61.4 (53.2-71.7) | 189.0 | 236.9 (218.2-254.8) | 0.259 |
| screenshot region 400x300 (image=true) | 30 | 99.2 (84.1-111.0) | 125.0 | 163.8 (146.3-179.4) | 0.605 |
| screenshot region 400x300 (image=false) | 30 | 98.8 (89.4-106.0) | 127.5 | 167.5 (157.5-195.7) | 0.590 |
| screenshot window (image=true) | 30 | 70.6 (59.6-81.5) | 93.6 | 132.9 (115.2-169.6) | 0.532 |
| screenshot window (image=false) | 30 | 70.6 (60.9-81.1) | 94.0 | 135.8 (122.6-175.3) | 0.520 |
| screenshot window compare=true | 30 | 32.7 (24.8-40.7) | 85.3 | 112.0 (95.9-134.2) | 0.292 |
| wait --settled (1 probe) | 110 | 36.4 (25.0-47.8) | - | 97.9 (81.4-120.5) | 0.372 |

Result: 362.5 -> 233.3 ms, 0.644 of before: pass. Window and region calls do not change: their sizes are rarely
an exact multiple. At exact 2x the box mean is softer than grim's scaling (tesseract misreads a few more words on a
fixed-text window); the owner accepted that on 2026-12-19. The `ocr` tool is unaffected: it captures at `-s 2` itself.

