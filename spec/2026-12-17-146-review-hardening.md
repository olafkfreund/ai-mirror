---
status: approved
issue: 146
intent: intent/2026-12-17-146-review-hardening.md
---

# Spec: Review hardening for privacy, the helper protocol and a11y targeting

## Design

Each change lives in the module that already owns the concern. No new module and no new dependency. Grouped by intent outcome.

### O1: private windows

1. **Classify before cutting.** `host.windows()` (`host.py:267`) computes `privacy.kind(class, title)` on the full strings and stores the result as `row['private']` (a category string or `None`).
   - When the row is private, its `title` becomes `<withheld: category>`. Otherwise it is cut to 240 characters as today.
   - `windows` (`api.py:550`) returns these rows, so it no longer leaks.
2. **Callers read the stored verdict.** A new helper `privacy.of(win)` returns `win['private']` when that key is present, and falls back to `kind(class, title)` for rows built elsewhere. `refuse`, `control._window_capture` (`control.py:1321`), `browser.py:203` and `herdr.py:38` call `privacy.of`, so a withheld title cannot reclassify as clean.
3. **Events.** In `events.redact` (`events.py:35`):
   - `windowtitlev2` for an address missing from `rec.classes` is withheld as `<withheld: unknown window>`. An unknown class can no longer slip through.
   - `screencastv2` keeps its state and owner fields and withholds the name when the owner is a window (owner `1`). Monitor names stay.
   - Every other event is unchanged.
4. **Recheck after capture.**
   - In `control.screenshot`, the check runs again after `grim` returns: `privacy.refuse` for a region or output, and `_window_capture` for a window.
   - In `ocr.read`, the check runs again after `_recognise`.
   - On a refusal, the capture is deleted (or the OCR text dropped) and `sensitive` is raised. The check before capture stays.

### O2: Wayland display and Hyprland instance

`host.resolve()` (`host.py:74-78`) currently sets `WAYLAND_DISPLAY` only when the instance changes. It will compare the inherited `WAYLAND_DISPLAY` with the selected instance's `wl_socket` on every resolution. The comparison uses the same path rules as `advertised_protocols`: relative to `XDG_RUNTIME_DIR`, then resolved.

- On a mismatch, it raises `RuntimeError('Hyprland: WAYLAND_DISPLAY <x> is not the selected instance's socket <y>')`. Capture, OCR and helper start all go through `resolve`, so they all refuse.
- An inherited `WAYLAND_SOCKET` is refused the same way, because it cannot be verified.
- `doctor` already reports the comparison and needs no change.

### O3: OCR of one window

`api.run('ocr', window=…)` (`api.py:615`) stops turning the window into a rectangle.

- It calls `control._window_capture(window)`, which carries the privacy check, the `stableId`, the visibility flags and the region.
- `ocr._recognise` gains a `target` argument. For a window it runs `grim -T <stableId> -s SCALE -t ppm -`; for a region it keeps `-g`.
- Line boxes are offset by the window's `at`, as today.
- The result carries `view_only` and `note` from `_window_capture`, as `screenshot` does. A window that is covered or on a hidden workspace can be read, but its coordinates are marked as not a target.
- This replaces today's `invalid` refusal for hidden workspaces. That refusal existed only because the rectangle showed the wrong pixels.

### O4: helper protocol

1. **Ack timeout.** `Helper.cmd` (`control.py:895`) calls `self.abort()` before raising `helper ack timeout`. The helper releases input on EOF and exits, and the next batch starts a fresh helper.
   - No later `readline` can consume a stale ack.
   - `cancel()` keeps its fallback.
2. **Keymap leak.** `send_keymap` (`ai_mirror_input.c:75`) frees the string from `xkb_keymap_get_as_string` after the fd is written. The `default_map_str` fallback is removed.
   - If serialization fails, the helper replies `ERR keymap` for that line rather than silently using the US map for a Unicode map.
   - `main` stops double-allocating: it keeps the `strdup`, and frees the original.
3. **Closed layers by surface.** Today the baseline is a list of namespaces, and a `closelayer>>NS` event removes every surface with that name.
   - The grant stores `baseline_surfaces: [[address, namespace], …]` in place of `baseline_layers` (`control.py:537`).
   - On `closelayer`, `events.feed` reads `hyprctl layers -j` directly, as `seed` does, with a 1 s timeout. It records `(namespace, addresses still mapped under it)`.
   - `_furniture` treats a baseline surface as closed when a record for its namespace lacks its address. If that read failed, it falls back to treating the whole namespace as closed, which is today's fail-closed behaviour.
   - A surface that closes and remaps under the same address is still caught, because the closing record lacks it.
   - A grant written before this change has no `baseline_surfaces`, and the check is skipped, as for pre-#26 grants today.
   - `status` and the tests that read `baseline_layers` move to the new key.

### O5: no `hyprctl` processes on the input path

`host.ctl` (`host.py:87`) sends read-only queries (`<cmd> -j`, never `dispatch`) as `j/<cmd>` on `.socket.sock`. It generalizes `_pointer_monitors` (`host.py:174`) into `_ipc(signature, request, timeout)`, with the same bounded read and 256 KiB cap.

- The signature comes from `env` when one is given, otherwise from `os.environ`.
- On `FileNotFoundError` or `ConnectionRefusedError` it falls through to today's subprocess path. The `LOST` detection, `resolve()` retry and `before_retry` hook (#81) stay exactly as they are.
- `dispatch` keeps `hyprctl` and its `guard.check`.
- `_pointer_monitors` becomes a call to `_ipc`.

### O6: a11y targeting

1. **Global bounds.** `_node` (`a11y.py:154`) reads extents in `CoordType.WINDOW` and adds the origin of the Hyprland window the node belongs to.
   - That window is found by the application's PID (`get_process_id`) plus the frame name (the level-1 node) matching the window title. The window list is read once per walk.
   - When exactly one window matches, `bounds` is global and the row gains `window: <address>`.
   - Otherwise `bounds` keeps the toolkit value and the row gains `bounds_space: "toolkit"`. The agent is told what it is holding rather than given a guess.
2. **Node identity by default.** The MCP server (`mcp.py`) remembers `{id: (role, name)}` from its latest `a11y_find`/`a11y_tree` results, capped at 2,000 entries and cleared when the generation changes. When `a11y_act` arrives without `expect`, the remembered pair becomes `expect`.
   - An id it never returned acts as today.
   - The CLI is one-shot and unchanged.
3. **Walk deadline.** `_walk` (`a11y.py:178`) takes `deadline` and `cancel`, and stops with `truncated: true` when either fires.
   - The default deadline is 5 s for `tree`/`find`.
   - `api.run` passes its `cancel`, so a queued `control off` is not blocked.

### O7: agent-facing fixes

- **float:** `window_dispatch('float', …, enabled)` emits `action = "set"` or `"unset"` when `enabled` is given, and `toggle` only when it is not (`host.py:323`). Read-back is unchanged.
- **Browser:** `browser.launch` (`browser.py:113`) adds `--force-renderer-accessibility`.
- **Wait for the owner:** `wait` gains the predicate `owner` (value `agent`, `off` or `pending`), read with `control.read_state()`. It is listed in `PREDICATES` and the MCP schema, so the agent can block during the 30 s dialog.
- **launch:** #54 already returns the window for `argv` launches. The remaining gap is the `desktop_id` path (`api.py:246`), which returns once `gio` exits. It will poll `host.windows()` with the same `wait.poll` and timeout as the argv path, and return windows not in `before` as `candidates`. It stays `verified: false`, because a D-Bus activation has no PID to attribute.
- **input** (`input.py`):
  - `{"type": "pause", "ms": 0–2000}` encodes as a helper-free line `W <ms>`. `run_batch` sleeps through it with the same recheck before the next line; the total pause per batch is capped at 5 s.
  - `MAX_LINES` stays 64 for actions other than `type`. Newlines and tabs inside one `type` count once per action, so the cap is set by the existing 4,096-byte limit.
  - A `drag` with only `to_x`/`to_y` sends 10 interpolated `M` lines.
- **Zoom:** `screenshot` allows `scale` up to 4 when `region` is given and the region's longest side is 960 or less (`control.py:1376`). `from_frame` mapping already divides by `scale`.
- **Clipboard read** (`api.py:571`):
  - `wl-paste --list-types` runs first. If no `text/*` type is offered, it returns `{text: '', type: 'none'}`.
  - If `x-kde-passwordManagerHint` is offered, it raises `sensitive`.
  - Otherwise it reads `wl-paste --no-newline --type text/plain;charset=utf-8` (or the first `text/*` offered) through `Popen`, stopping at 65,537 bytes.
  - A non-zero exit other than "no selection" raises `unavailable`.

### Unchanged

The gate, revocation order, `run_batch` rechecks, the no-free-form-dispatch rule, stdout isolation and `audit` being CLI-only.

## Alternatives rejected

- **Refuse instead of correcting `WAYLAND_DISPLAY`:** chosen, because O2 says refuse. Silently rewriting the variable would hide a misconfigured launcher.
- **A persistent `hyprctl` connection or Hyprland plugin for O5:** one fresh socket per query already removes the process cost and keeps each answer fresh. The rest is not worth its state.
- **ext-foreign-toplevel / image-copy capture in our own code for O3:** `grim -T` already uses it.
- **Encoding role and name into node ids:** this changes a public id format that agents and tests rely on. A server-side memory needs no API change.
- **Withholding every `windowtitlev2`:** too blunt. Only unknown classes lose their title.
- **Masking private windows instead of refusing:** Tier 2, tracked separately.

## Risks

- **O2 can refuse on hosts with an inconsistent inherited environment** that worked by luck. The message names both sockets, `doctor` already explains it, and the fix is to launch from the session.
- **O5 changes the transport for every query.** A reply larger than 256 KiB (`clients` on a huge desktop) raises `ValueError`. Mitigation: fall back to the subprocess for that call, and add a test with a large fake reply.
- **O6.1 bounds depend on toolkit behaviour.** GTK4, Qt6 and Chromium differ, and a wrong origin would click the wrong place. Mitigation: global only when the window match is exact; measured on the live desktop before release (post-merge row).
- **O4.3 changes the grant state format.** A grant live across the upgrade skips the check until it ends, as pre-#26 grants did. Upgrades happen with control off in practice.
- **O1.3 can withhold titles of ordinary windows** whose `openwindow` the recorder missed. That is acceptable, since it errs toward privacy.
- **O7 `pause` adds wall-clock time inside a held grant.** It is capped, and rechecked before the next line.

## Verification

Every item gets a unit test that fails before the change. Tests use `guard`, fakes for `hyprctl`, the socket, `grim` and `wl-paste`, and do not reach the desktop.

- **O1:**
  - `windows()` with a 300-character title whose marker is at character 280 is withheld, and `privacy.refuse` still refuses its rectangle.
  - `redact` withholds `windowtitlev2` for an unknown address and `screencastv2` with owner `1`.
  - `screenshot` and `ocr` delete their output and raise `sensitive` when the fake window list turns private between the two checks.
- **O2:**
  - `resolve()` with a mismatched `WAYLAND_DISPLAY` raises, and with a matching one passes.
  - `nix run .#compositor-check` passes.
- **O3:** `ocr(window=…)` invokes `grim -T <stableId>`, never `-g`, and returns `view_only` for a covered window.
- **O4:**
  - A fake helper that acks late makes `cmd` raise and close stdin, and the next `cmd` gets its own ack.
  - Repeated Unicode `T` lines under valgrind or ASan in the C check show no leak growth.
  - Two `omarchy-bar` surfaces in the baseline with one closed leave the other as furniture.
  - The same address closed and remapped is refused.
- **O5:** `run_batch` over a fake socket with `subprocess.run` patched to fail completes without spawning, and the fallback path still retries via `resolve`.
- **O6:**
  - `_node` with fake WINDOW extents and one matching window returns global bounds.
  - With two candidate windows it returns `bounds_space: "toolkit"`.
  - `a11y_act` without `expect` on a remembered id whose name changed raises `stale_node`.
  - A walk with a fake slow app ends by its deadline.
  - Post-merge: an `a11y_find` and click on gnome-text-editor and Chromium on this desktop lands on the element.
- **O7:**
  - A unit test per item: the float dispatcher string, the browser argv, `wait owner`, `desktop_id` candidates, `pause` encoding and timing, a multi-line `type` of 33 lines, a stepped drag, a zoom scale above 1 on a small region, and clipboard type and size handling.
- **O8:**
  - `python3 -m unittest discover -s tests` passes.
  - `nix flake check` passes.
  - `nix build .#ai-mirror .#ai-mirror-input .#plugin` passes.
  - `nix run .#compositor-check` passes.
