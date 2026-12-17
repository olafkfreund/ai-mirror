---
status: draft
issue: 146
spec: spec/2026-12-17-146-review-hardening.md
coders:
  1: claude   # Fable (model fable, high): heavy and long; the owner asked Fable to lead the implementation
  2: claude   # Fable, same session as 1: heavy, sequential after 1 in host.py
  3: claude   # Fable, same session: heavy, sequential in host.py
  4: claude   # Fable, same session: heavy, touches the gate in control.py and events.py
  5: codex    # independent: C helper plus compositor scenario, no shared files with 1-4; owner named Codex
  6: codex    # independent once 1 is done (shares ocr.py); owner named Codex
  7: codex    # independent: a11y.py, a11y branches of api.py and mcp.py; owner named Codex
  8: agy      # independent: O7 items in input/wait/browser and their api/mcp branches; owner named agy
tiers:
  1: "heavy — privacy: what private content reaches the agent"
  2: "heavy — selects which desktop capture and input reach"
  3: "heavy — transport under every gate query; concurrency with resolve()/#81"
  4: "heavy — helper protocol and the new-surface guard of the ownership gate"
  5: "standard — C memory fix with a compositor regression check"
  6: "standard — local change to one tool, with unit tests"
  7: "standard — local a11y logic with unit tests; live bounds check post-merge"
  8: "standard — several small additive tool options, each with a unit test"
reviewers:
  - codex        # plan review (agent-team default)
  - codex-diff   # diff review of steps 1-4 and 8 (implemented by Fable and agy)
  - agy-diff     # diff review of steps 5-7 (implemented by Codex)
files:
  - plan/2026-12-17-146-review-hardening.md
  - src/ai_mirror/host.py
  - src/ai_mirror/privacy.py
  - src/ai_mirror/events.py
  - src/ai_mirror/control.py
  - src/ai_mirror/ocr.py
  - src/ai_mirror/api.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/cli.py
  - src/ai_mirror/a11y.py
  - src/ai_mirror/input.py
  - src/ai_mirror/wait.py
  - src/ai_mirror/browser.py
  - src/ai_mirror/herdr.py
  - src/ai_mirror_input/ai_mirror_input.c
  - tests/**
  - docs/usage.md
  - AGENTS.md
dependencies: []
---

# Plan: Review hardening for privacy, the helper protocol and a11y targeting

This plan implements the approved spec in one PR. It is self-contained.

**Unchanged invariants.** Every AGENTS.md invariant holds:
- tests arm `guard` and cannot reach the desktop;
- owner, holder, generation and instance gate every mutation;
- `run_batch` rechecks before every helper line and sends `C` on failure;
- revocation is published before signalling;
- no free-form string reaches `hyprctl dispatch`;
- nothing inherits MCP stdout (children get `DEVNULL` or a pipe we read);
- unexpected exceptions never kill the MCP server;
- `audit` stays CLI-only.

**Recipe.** A new tool field follows the repo recipe: an `api.run` branch, the `mcp.TOOLS` schema, the CLI where the option exists there, and a test. Standard library only.

**Workers.** Each step's worker runs in its own git worktree off `fix/146-review-hardening` at the approval commit. The manager merges the worktrees in step order, runs the full checks and commits. Workers never commit, push or touch the desktop.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 No content of a private window reaches the agent through `windows`, `events`, `screenshot` or `ocr`, with a marker past character 240 or a window opening during capture | `python3 -m unittest tests.test_privacy_hardening -v` | pre-merge |
| O2 Capture, OCR and input refuse to run when `WAYLAND_DISPLAY` does not belong to the selected Hyprland instance | `python3 -m unittest tests.test_instance_resolve -v` and `nix run .#compositor-check` | pre-merge |
| O3 `ocr(window=…)` returns only text drawn by that window | `python3 -m unittest tests.test_window_capture -v` | pre-merge |
| O4 No ack mix-up after a timeout; Unicode typing does not grow helper memory; one output's closed layers do not refuse typing on others | `python3 -m unittest tests.test_layer_typing tests.test_verified_input -v` and `nix run .#compositor-check` (helper RSS bound) | pre-merge |
| O5 The checks on every input line start no `hyprctl` process | `python3 -m unittest tests.test_ipc_socket -v` | pre-merge |
| O6 a11y bounds are global and accepted by `input`; `a11y_act` refuses a changed node; walks end within their deadline | `python3 -m unittest tests.test_a11y_init tests.test_a11y_targeting -v`; live click on gnome-text-editor and Chromium | post-merge |
| O7 The agent-facing fixes work as described | `python3 -m unittest tests.test_agent_fixes -v` | pre-merge |
| O8 Existing tests, flake check and the compositor check pass; invariants hold | `python3 -m unittest discover -s tests` and `nix flake check` and `nix run .#compositor-check` | pre-merge |

## Steps

1. **O1 privacy.**
   - `src/ai_mirror/host.py:267-279`: `windows()` sets `row['private'] = privacy.kind(full class, full title)`. A private row's `title` is `<withheld: category>`; any other title is cut to 240 as today.
   - `src/ai_mirror/privacy.py`: add `of(win)`, which returns `win['private']` when that key is present and otherwise `kind(class, title)`. `refuse()` uses `of`.
   - Switch these callers to `privacy.of(win)`:
     - `control.py:1321`;
     - `browser.py:203`;
     - `herdr.py:38`.
   - `src/ai_mirror/events.py:35-50` (`redact`):
     - `windowtitlev2` whose address is not in `classes` becomes `addr,<withheld: unknown window>`;
     - `screencastv2>>STATE,OWNER,NAME` with OWNER `1` becomes `STATE,1,<withheld>`;
     - other events are unchanged.
   - `control.py:1379-1394` (`screenshot`): after `grim` succeeds, run the same refusal again (`privacy.refuse` for a region or output, `_window_capture` for a window). On a refusal, `dest.unlink(missing_ok=True)` and raise `sensitive`.
   - `ocr.py:135`: after `_recognise`, recheck `privacy.refuse`; on a refusal, drop the text and raise `sensitive`.
   - New `tests/test_privacy_hardening.py`:
     - a 300-character title with the marker at character 280;
     - `windows` withholds it;
     - `refuse` refuses its rectangle;
     - `redact` cases;
     - a window that turns private between the two checks, for both screenshot and ocr.

   → verify by `python3 -m unittest tests.test_privacy_hardening tests.test_events tests.test_window_capture -v`

   Deps: none

   Traps:
   - `events.feed` runs on the reader thread and must not call `host.windows()` or `resolve()`; see the `seed` comment at `events.py:106`.
   - Keep the refusal message free of the matched text.
   - Some tests assert exact titles in `windows` output; update them only where the title is private.

   Skills: none

2. **O2 display check.**
   - `src/ai_mirror/host.py:74-78` (`resolve`, the branch without an explicit runtime): on every resolution, compare the inherited `WAYLAND_DISPLAY` with `live[new]['wl_socket']`.
     - Both are resolved against `XDG_RUNTIME_DIR`, and an unset value means `wayland-0`. Extract the `socket_path` helper from `advertised_protocols` (`host.py:130-136`) to module level and reuse it there.
     - On a mismatch, raise `RuntimeError("Hyprland: WAYLAND_DISPLAY <a> is not the selected instance's socket <b>")`.
     - An inherited `WAYLAND_SOCKET` raises too.
     - On an instance switch, the display is still set as today.
   - Tests in `tests/test_instance_resolve.py`: mismatch raises, match passes, `WAYLAND_SOCKET` raises, and a switch still sets the display.

   → verify by `python3 -m unittest tests.test_instance_resolve tests.test_doctor_capabilities -v`

   Deps: 1 (same file, same worker)

   Traps: `diagnostic_session` and `doctor` keep their own comparison, so don't make `doctor` raise. Only `resolve` refuses.

   Skills: none

3. **O5 socket transport.**
   - `src/ai_mirror/host.py`: generalize `_pointer_monitors` (`:174-193`) into `_ipc(signature, request, timeout)`: same bounded read, 256 KiB cap, and the signature validated with `[A-Za-z0-9_-]+`.
   - In `ctl` (`:87-107`), when `args` is `(<cmd>, '-j')` and `<cmd>` is not `dispatch`:
     - try `_ipc(sig, 'j/' + cmd, timeout)` first, where `sig` comes from `env` or `os.environ`;
     - on `FileNotFoundError`, `ConnectionRefusedError`, `ConnectionResetError` or `ValueError` (too large), fall through to the unchanged subprocess path, which keeps `LOST`, `resolve` retry and `before_retry`.
   - `_pointer_monitors` calls `_ipc`.
   - New `tests/test_ipc_socket.py`, with a fake Unix socket server under `$XDG_RUNTIME_DIR/hypr/<sig>/.socket.sock`:
     - `ctl('layers','-j')` reads it with `subprocess.run` patched to fail;
     - a reply over 256 KiB falls back to the subprocess;
     - `dispatch` never uses the socket;
     - `run_batch` over a fake helper and a fake socket spawns no process.

   → verify by `python3 -m unittest tests.test_ipc_socket tests.test_instance_resolve tests.test_layer_typing -v`

   Deps: 2

   Traps:
   - The `guard.check` for dispatch stays on the subprocess path.
   - Existing tests patch `host.ctl` or `subprocess.run`; a test that patches only `subprocess.run` now needs the socket to be absent. Under `XDG_RUNTIME_DIR=$TMPDIR` in CI it is absent, so the fallback keeps them green. Verify that.

   Skills: none

4. **O4 helper and closed layers.**
   - `control.py:895`: `Helper.cmd` calls `self.abort()` before `raise RuntimeError('helper ack timeout')`.
   - `control.py:537-555`: `_baseline_layers` becomes `_baseline_surfaces`, returning sorted `[[address, namespace], …]` or `None`. The grant (`:610-635`) writes `baseline_surfaces` and no longer `baseline_layers`.
   - `events.py:135-137`: on `closelayer>>NS`, read `hyprctl layers -j` directly, with a 1 s timeout and the same pattern as `seed`. Record `(NS, frozenset of addresses still mapped under NS)` in `rec.closed`, which becomes a list. If the read fails, record `(NS, None)`.
   - `closed_layers()` returns that list.
   - `control.py:983-1015` (`_furniture`) works on surfaces:
     - a baseline surface is gone if its address is no longer mapped, or if a closed record for its namespace exists whose address set is `None` or lacks the address;
     - `still` and `departed` stay lists of namespaces for the message and `_forget_departed`;
     - the state write stores the surviving `baseline_surfaces`.
   - `_refuse_new_surfaces` (`:1040`) treats a mapped surface as furniture when its **address** is in the surviving baseline.
   - Update the tests that read `baseline_layers` (`tests/test_reporting_truth.py:163,500-581`, `tests/test_grant_ownership.py:417,570`).
   - New tests:
     - two `omarchy-bar` surfaces, one closed: the other is still furniture;
     - the same address closed and then mapped again: refused;
     - a fake helper whose ack arrives after the timeout: `cmd` raises and stdin is closed.

   → verify by `python3 -m unittest tests.test_layer_typing tests.test_reporting_truth tests.test_grant_ownership tests.test_verified_input tests.test_events -v`

   Deps: 3

   Traps:
   - Every state write happens under `locked('control')`, with the re-read at `:1012-1013`; keep it.
   - A grant without `baseline_surfaces` returns `None`, which skips the check.

   Skills: none

5. **O4 keymap leak.**
   - `src/ai_mirror_input/ai_mirror_input.c:75-80` (`send_keymap`): own the string from `xkb_keymap_get_as_string` and `free()` it after the write. If it is NULL, return false, and the caller prints `ERR keymap` for that line.
   - At `:524`, keep a `strdup` copy only if something still uses `default_map_str`. Otherwise drop `default_map_str` and free the original.
   - `tests/compositor/scenario.py`: after the existing typing checks, send 300 `T` lines with a non-ASCII character to the helper. Read `VmRSS` from `/proc/<helper pid>/status` before and after, and assert it grew by less than 4 MiB.

   → verify by `nix build .#ai-mirror-input` and `nix run .#compositor-check`

   Deps: none

   Traps:
   - The C file is built with `-Wall -Werror` in the flake; read the build flags first.
   - The helper's `OK`/`ERR` reply contract is at `:16`.
   - The compositor check runs in QEMU from a shell without desktop variables; follow `docs/usage.md#isolated-compositor-check`.

   Skills: none

6. **O3 window OCR.**
   - `src/ai_mirror/api.py:609-628`: for `window`, call `control._window_capture(window)` instead of building a rectangle. Pass `region` and `stable_id` to `ocr.read`, and add `view_only` and `note` to the result. Remove the hidden-workspace refusal at `:619-622`.
   - `src/ai_mirror/ocr.py:103-138`: `_recognise(region, engine, language, stable=None)` uses `['grim', '-T', stable, …]` when `stable` is given, else `-g`. `read(..., stable=None)` passes it through. Line boxes are still offset by the region origin. The privacy recheck from step 1 stays.
   - Tests in `tests/test_window_capture.py`:
     - grim is called with `-T <stableId>` and never `-g`;
     - a covered window returns `view_only: true`;
     - a private window raises `sensitive`.

   → verify by `python3 -m unittest tests.test_window_capture tests.test_ocr_languages tests.test_rdp -v`

   Deps: 1

   Traps:
   - `_recognise` writes PPM to a pipe; keep `stdin=DEVNULL`.
   - `api.py:660` (RDP) also reads windows; leave it alone.

   Skills: none

7. **O6 a11y targeting.**
   - `src/ai_mirror/a11y.py:146-170` (`_node`): take `origin=None`. When it is given, read extents with `CoordType.WINDOW` and add the origin, and set `row['window']`. Otherwise keep `SCREEN` extents and set `row['bounds_space'] = 'toolkit'`.
   - In `_walk` (`:178`), read `host.windows()` once per walk. For each level-1 frame, pick the windows whose `pid` equals the application's `get_process_id()` and whose title equals the frame name. Exactly one match gives the origin `at` and the address for that frame's subtree; anything else gives `None`.
   - `_walk` takes `deadline` (monotonic seconds) and `cancel`, and stops at either, and `tree`/`find` report `truncated: true`. The default deadline is 5 s.
   - In `api.py`, pass `cancel` to the `a11y_tree` and `a11y_find` branches.
   - `src/ai_mirror/mcp.py`: a bounded dict `{id: (role, name)}` (2,000 entries, cleared when the generation changes), filled from `a11y_find`/`a11y_tree` results. In the `a11y_act` handler, when `expect` is absent and the id is known, pass `expect = {'role':…, 'name':…}`.
   - New `tests/test_a11y_targeting.py`:
     - global bounds with one match;
     - `toolkit` with two;
     - `stale_node` from the remembered expect;
     - a deadline on a fake slow tree.

   → verify by `python3 -m unittest tests.test_a11y_init tests.test_a11y_targeting tests.test_mcp_stdio -v`

   Deps: none

   Traps:
   - A11y reads are not guarded, but `_busctl` is.
   - Privacy withholding in `_walk` (`:202-214`) must stay ahead of everything else.
   - Use the window title from `host.windows()`, which step 1 may withhold. A private window never matches by title, so its bounds stay `toolkit`, which is fine because it is withheld anyway.

   Skills: none

8. **O7 agent-facing fixes.**
   - `host.py:322-323`: `window_dispatch(..., enabled=None)` emits `action = "set"` or `"unset"` when `enabled` is a bool, and `"toggle"` otherwise. `api.py:53` passes `enabled`.
   - `browser.py:113`: add `'--force-renderer-accessibility'` to `args`.
   - `wait.py` `PREDICATES`: add `'owner': lambda value, budget: control.read_state().get('owner', 'off') == value`, following the signatures of the existing predicates. Add `owner` to the `wait` enum in `mcp.py` and the CLI.
   - `api.py:225-249`, the `desktop_id` path: take `before` from `host.windows()` before launching. After activation, call `wait.poll` until the timeout for windows not in `before`, and return them as `candidates`, keeping `verified: False`.
   - `input.py`:
     - a `pause` action `{"type":"pause","ms":0-2000}` encodes `W <ms>`, with at most 5,000 ms per batch;
     - `type` lines no longer count toward `MAX_LINES`, because the existing 4,096-byte cap bounds them;
     - a `drag` with only `to_x`/`to_y` emits 10 interpolated `M` lines from the start point.
   - `control.run_batch`: a `W` line is handled in Python, sleeping in 50 ms slices with the full recheck before the next line, and is never sent to the helper.
   - `control.py:1376`: `scale = min(4.0 if region is not None and max(width, height) <= 960 else 1.0, max_size / max(width, height))`.
   - `api.py:570-574`, clipboard read:
     - `wl-paste --list-types`; no `text/*` gives `{'text':'', 'type':'none'}`;
     - `x-kde-passwordManagerHint` raises `sensitive`;
     - otherwise `Popen(['wl-paste','--no-newline','--type',T], stdout=PIPE, stderr=PIPE, stdin=DEVNULL)`, reading at most 65,537 bytes and then terminating it;
     - a non-zero exit whose stderr is not "No selection" / "Nothing is copied" raises `unavailable`.
   - The `mcp.py` schemas follow for `pause` and `wait owner`.
   - New `tests/test_agent_fixes.py` covers every item above.
   - `docs/usage.md` documents `pause`, `wait owner`, zoom and the clipboard reply.

   → verify by `python3 -m unittest tests.test_agent_fixes tests.test_window_verified tests.test_launch_window tests.test_input_confirm -v`

   Deps: none

   Traps:
   - `W` must never reach `Helper.cmd`.
   - The pause sleep must be interruptible by the SIGUSR1 abort; reuse the batch's cancel check.
   - `from_frame` divides by `scale`; check that `mcp.from_frame` handles scale above 1.
   - `wl-paste` children must not inherit MCP stdout.

   Skills: none

## Post-merge

1. On this desktop, with control granted: `a11y_find` a button in gnome-text-editor and in Chromium (with `--force-renderer-accessibility`), click the returned `bounds` centre, and confirm the element was activated. This closes O6.

## Tests

- `python3 -m unittest discover -s tests` → all pass
- `nix flake check` → all checks pass
- `nix build .#ai-mirror .#ai-mirror-input .#plugin` → builds
- `nix run .#compositor-check` → passes, including the new helper RSS bound

## Rollback

Revert the PR's merge commit. A grant live across a downgrade reads `baseline_layers`, which is missing, so its check is skipped until the next grant. There is no other state to undo.

## Deviations

None yet.

## Evidence

## Review triage
