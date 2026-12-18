---
status: approved
issue: 146
spec: spec/2026-12-17-146-review-hardening.md
coders:
  1: claude   # Fable (model fable, high): heavy and long; the owner asked Fable to lead the implementation
  2: claude   # Fable, same session as 1: heavy, sequential
  3: claude   # Fable, same session: heavy, sequential
  4: claude   # Fable, same session: heavy, touches the gate
  5: codex    # independent: C helper and compositor scenario only; the owner named Codex
  6: codex    # independent once 1 is integrated; owns only the ocr hunks; the owner named Codex
  7: codex    # independent once 1 is integrated; owns only the a11y hunks; the owner named Codex
  8: agy      # independent once 4 is integrated; owns only its listed hunks; the owner named agy
tiers:
  1: "heavy — privacy: what private content reaches the agent"
  2: "heavy — selects which desktop capture and input reach"
  3: "heavy — transport under every gate query; concurrency with resolve()/#81"
  4: "heavy — helper protocol and the new-surface guard of the ownership gate"
  5: "standard — C memory fix with a valgrind regression check"
  6: "standard — one tool, unit tests"
  7: "standard — local a11y logic, unit tests and a pre-merge live check"
  8: "heavy — adds grant-time execution (pause) and changes sensitive clipboard reads"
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

**Running the tests.** Targeted test commands are run from the repo root as `PYTHONPATH=tests python3 -m unittest <modules> -v`. Plain `python3 -m unittest tests.x` fails to import `test_invariants`.

**Workers and bases.** Workers never commit, push or touch the desktop. Each one works in its own worktree. The manager integrates in step order, reruns the affected checks on the combined tree, and commits.

| Worker | Steps | Base |
|---|---|---|
| Fable | 1, 2, 3 and 4, in one session and one worktree | the approval commit; the manager commits after each step and the session continues on that commit |
| Codex | 5 | the approval commit (C and compositor files only) |
| Codex | 6, then 7, in the same session | the commit that integrates step 1 |
| agy | 8 | the commit that integrates step 4 |

**Hunk ownership in shared files.** No two workers edit the same hunk.

| File | Step 6 | Step 7 | Step 8 |
|---|---|---|---|
| `api.py` | the `ocr` branch | the `a11y_*` branches | the `window`, `launch`, `clipboard` and `wait` branches |
| `mcp.py` | — | the `a11y_*` handlers | the `input`, `wait` and `window` schemas |
| `control.py` | — | — | `run_batch` `W` lines and the screenshot `scale` (Fable owns everything else in `control.py`) |
| `host.py` | — | — | `window_dispatch` (Fable owns everything else in `host.py`) |

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 No content of a private window reaches the agent through `windows`, `events`, `screenshot` or `ocr`, with a marker past character 240 or a window opening during capture (CLI: windows present at the recheck; MCP: also transient ones, via events) | `PYTHONPATH=tests python3 -m unittest test_privacy_hardening test_events test_window_capture -v` | pre-merge |
| O2 Capture, OCR and input refuse to run when `WAYLAND_DISPLAY` does not belong to the selected Hyprland instance | `PYTHONPATH=tests python3 -m unittest test_instance_resolve test_display_check -v` and `nix run .#compositor-check` | pre-merge |
| O3 `ocr(window=…)` returns only text drawn by that window | `PYTHONPATH=tests python3 -m unittest test_window_capture test_rdp -v` | pre-merge |
| O4 No ack mix-up after a timeout; Unicode typing does not leak in the helper; one output's closed layers do not refuse typing on others | `PYTHONPATH=tests python3 -m unittest test_layer_typing test_helper_ack -v` and `nix run .#compositor-check` (valgrind run) | pre-merge |
| O5 The checks on every input line start no `hyprctl` process | `PYTHONPATH=tests python3 -m unittest test_ipc_socket -v` | pre-merge |
| O6 a11y bounds are global and accepted by `input`; `a11y_act` refuses a changed node; walks end within their deadline | `PYTHONPATH=tests python3 -m unittest test_a11y_init test_a11y_targeting -v` and the live click check in step 7 | pre-merge |
| O7 The agent-facing fixes work as described | `PYTHONPATH=tests python3 -m unittest test_agent_fixes -v` | pre-merge |
| O8 Existing tests, flake check and the compositor check pass; invariants hold | `python3 -m unittest discover -s tests` and `nix flake check` and `nix run .#compositor-check` | pre-merge |

## Steps

1. **O1 privacy.**
   - **Classify the full title.** `host.py:267-279`: `windows()` sets `row['private'] = privacy.kind(full class, full title)`. A private row's `title` becomes `<withheld: category>`; any other title is cut to 240 as today.
   - **Callers read the stored verdict.** `privacy.py`: add `of(win)` (returns `win['private']` when that key is present, else `kind(class, title)`), and `refuse()` uses it. Switch these callers to `privacy.of`:
     - `control.py:1321`;
     - `browser.py:203`;
     - `herdr.py:38`.
   - **Events.** `events.py:35-50` (`redact`):
     - `windowtitlev2` whose address is not in `classes` becomes `addr,<withheld: unknown window>`;
     - `screencastv2>>STATE,OWNER,NAME` with OWNER `1` becomes `STATE,1,<withheld>`.
   - **Recheck after capture.**
     - `control.py:1379-1394`: after `grim` succeeds, run the same check again: `privacy.refuse` for a region or output, `_window_capture(window)` for a window target, including a hidden one.
     - `ocr.py:135`: same, after `_recognise`.
     - On a refusal, `dest.unlink(missing_ok=True)` (or drop the text) and raise `sensitive`.
   - **A window that opens during the capture (MCP only).**
     - `mcp.py` passes a hook into `screenshot`/`ocr`. The hook takes the recorder cursor before `grim`, reads `events.RECORDER.since(cursor)` afterwards, and refuses if:
       - any `openwindow` event classifies private (using its class and title from the raw line, before `redact`; see below);
       - or `dropped` is true;
       - or the reader is not connected, unless the capture is a window target that passed its own recheck.
     - The recorder already redacts `openwindow` titles, but the redaction text itself, `<withheld: …>`, marks a private window, so the hook classifies a stored entry as private when its title field starts with `<withheld:`.
   - `docs/usage.md`: state that the CLI catches only windows still present at the recheck.
   - **Tests:** new `tests/test_privacy_hardening.py`:
     - a 300-character title with the marker at character 280 is withheld by `windows`, and `refuse` still refuses its rectangle;
     - the `redact` cases;
     - a window that turns private between the checks, for screenshot and ocr;
     - a hidden window target that turns private;
     - a private `openwindow` recorded during an MCP capture, with a clean window list at both checks;
     - `dropped: true` during a capture.
   - Update the `windows` title assertions only where the title is private.

   → verify by `PYTHONPATH=tests python3 -m unittest test_privacy_hardening test_events test_window_capture test_browser_read test_terminal_read -v`

   Deps: none

   Traps:
   - `events.feed` runs on the reader thread and must not call `host.windows()` or `resolve()` (`events.py:106`).
   - Refusal messages never quote matched text.
   - The hook must not hold `RECORDER.lock` while `grim` runs.

   Skills: none

2. **O2 display check.**
   - `host.py`: add `check_display()`:
     - read `hyprctl instances -j` for `os.environ[SIG]`;
     - compare `WAYLAND_DISPLAY` with that instance's `wl_socket`, using `socket_path` from `advertised_protocols` (`host.py:130-136`), moved to module level and used in both places;
     - raise `MirrorError('wrong_display', "WAYLAND_DISPLAY <a> is not the selected instance's socket <b>")`;
     - an inherited `WAYLAND_SOCKET` raises too.
   - Call it immediately before every Wayland child:
     - `grim` in `control.screenshot` (`control.py:1380`);
     - `control._grim_stdout` (`:1402`);
     - `ocr._recognise` (`ocr.py:106`);
     - `Helper.start` (`control.py:850`).
   - `resolve()` is unchanged: an instance switch still sets the display (`tests/test_instance_resolve.py:84-86`).
   - **Tests:** new `tests/test_display_check.py`:
     - mismatch refused, match passes, `WAYLAND_SOCKET` refused;
     - through the CLI `screenshot` path and the MCP `screenshot` and `input` handlers, the refusal happens **before** `grim` or the helper starts (assert the spawn seam was never called);
     - MCP startup with `resolve()` failing still refuses later at capture.

   → verify by `PYTHONPATH=tests python3 -m unittest test_display_check test_instance_resolve test_doctor_capabilities test_mcp_stdio -v`

   Deps: 1 (same worker, sequential)

   Traps:
   - `doctor` keeps its own comparison and must not raise.
   - `check_display` reads, so it is not guarded; the guarded seams it precedes are `Helper.start` and the `grim` `Popen`.

   Skills: none

3. **O5 socket transport.**
   - `host.py`: generalize `_pointer_monitors` (`:174-193`) into `_ipc(signature, request, timeout)`: same bounded read, 256 KiB cap, and the signature validated with `[A-Za-z0-9_-]+`.
   - In `ctl` (`:87-107`), when `args == (<cmd>, '-j')` and `<cmd>` is not `dispatch`:
     - try `_ipc(sig, 'j/' + cmd, timeout)` first, where `sig` comes from `env` or `os.environ`;
     - on `FileNotFoundError`, `ConnectionRefusedError`, `ConnectionResetError` or a too-large `ValueError`, fall through to the unchanged subprocess path, which keeps `LOST`, `resolve` retry and `before_retry`.
   - `_pointer_monitors` calls `_ipc`.
   - **Tests:** new `tests/test_ipc_socket.py`, with a fake server on `$XDG_RUNTIME_DIR/hypr/<sig>/.socket.sock`:
     - `ctl('layers','-j')` is served with `subprocess.run` patched to fail;
     - a reply over 256 KiB falls back;
     - `dispatch` never uses the socket;
     - a **window-addressed `type`** batch through `run_batch` (fake helper) completes with the per-line target checks served by the socket and zero spawns;
     - socket absent plus a `LOST` reply calls `resolve` and then `before_retry` in that order.

   → verify by `PYTHONPATH=tests python3 -m unittest test_ipc_socket test_instance_resolve test_layer_typing test_verified_input -v`, then `python3 -m unittest discover -s tests`

   Deps: 2

   Traps:
   - The dispatch `guard.check` stays on the subprocess path.
   - Existing tests patch `subprocess.run` with no socket present; the fallback keeps them green. Run the full suite.

   Skills: none

4. **O4 helper and closed layers.**
   - **Ack timeout.** `control.py:895`: `Helper.cmd` calls `self.abort()` before `raise RuntimeError('helper ack timeout')`.
   - **Baseline by surface.**
     - `control.py:537-555`: `_baseline_layers` becomes `_baseline_surfaces`, returning sorted `[[address, namespace], …]` or `None`.
     - The grant (`:610-635`) writes `baseline_surfaces` instead of `baseline_layers`.
   - **Closed-layer records.** `events.py:135-137`: on `closelayer>>NS`, outside `rec.lock`, read `hyprctl layers -j` directly (1 s timeout, the `seed` pattern), then under the lock append `(NS, frozenset(addresses under NS))`, or `(NS, None)` if the read failed. `closed` becomes a list, and `closed_layers()` returns it.
   - **The conservative rule.** `control.py:983-1015` (`_furniture`). For each record:
     - `None` closes every baseline surface of NS;
     - otherwise, if some baseline address of NS is missing from the snapshot, close exactly the missing ones;
     - otherwise (ambiguous) close every baseline surface of NS.
     - A surface whose address is no longer mapped is closed too.
     - `still` and `departed` stay namespace lists for messages and `_forget_departed`.
     - The locked re-read (`:1009-1014`) stays, and the stored `baseline_surfaces` is only ever intersected (shrunk).
   - **Both callers use addresses.** `_refuse_new_surfaces` (`:1040`) and `_require_layer`'s same-level-rival exemption (`:1089-1095`) both test surviving **addresses**.
   - **Existing tests to update:**
     - `tests/test_reporting_truth.py:163,500-586`;
     - `tests/test_grant_ownership.py:417,570`;
     - `tests/test_events.py:105-107`, whose closed records are now lists of tuples.
   - **New tests:**
     - `tests/test_layer_typing.py`:
       - two `omarchy-bar` surfaces, one closed and missing: the other is still furniture;
       - the same address closed and already remapped when the snapshot is taken: refused (ambiguous);
       - a snapshot read that failed: refused;
       - layer-addressed input with two same-name rivals.
     - New `tests/test_helper_ack.py`: the real guarded `Helper.cmd` (with `guard.disarm()` in one line) against an `os.pipe()` fake whose ack arrives after the timeout. `cmd` raises and stdin is closed. A new helper started afterwards answers its next command with its **own** ack.

   → verify by `PYTHONPATH=tests python3 -m unittest test_layer_typing test_helper_ack test_reporting_truth test_grant_ownership test_verified_input test_events -v`

   Deps: 3

   Traps:
   - Every state write happens under `locked('control')` with the re-read.
   - A grant without `baseline_surfaces` returns `None`, which skips the check.
   - The reader-thread query runs outside `rec.lock`.

   Skills: none

5. **O4 keymap leak.**
   - `src/ai_mirror_input/ai_mirror_input.c:75-93` (`send_keymap`):
     - free the string from `xkb_keymap_get_as_string` on every path after the write;
     - return false on a NULL string, a `memfd_create` failure or a short write;
     - the caller replies `ERR keymap` for that line.
   - At `:524-526`, check the initial `send_keymap` return value and exit non-zero on failure. Drop `default_map_str` if nothing else uses it; otherwise free the original string after the `strdup`.
   - Add a test hook: an environment variable `AI_MIRROR_INPUT_FAIL_KEYMAP=1`, read once at start, forces the failure path for the next Unicode line.
   - `tests/compositor/scenario.py` and `guest.nix`:
     - add `valgrind` to the guest;
     - run the helper under `valgrind --leak-check=full --errors-for-leak-kinds=definite --error-exitcode=9`, feed it 50 `T` lines with non-ASCII text and then EOF, and assert exit 0;
     - run once with the fail hook and assert an `ERR keymap` reply.

   → verify by `nix build .#ai-mirror-input` (the Makefile builds with `-Wall -Wextra`; the new code must add no warnings) and `nix run .#compositor-check`

   Deps: none

   Traps:
   - The reply contract is `READY`/`OK`/`ERR <message>` (`:16`).
   - The compositor check runs from a shell without desktop variables (`docs/usage.md#isolated-compositor-check`).

   Skills: none

6. **O3 window OCR.**
   - `api.py:609-628` (Codex owns only this branch): for `window`, call `control._window_capture(window)`, pass `region` and `stable_id` to `ocr.read`, and add `view_only` and `note` to the result. Remove the hidden-workspace refusal at `:619-623`.
   - `ocr.py:103-138`: `_recognise(region, engine, language, stable=None)` uses `['grim', '-T', stable, '-s', str(SCALE), '-t', 'ppm', '-']` when `stable` is given, else `-g`. `read(..., stable=None)` passes it through. Boxes are offset by the region origin. Step 1's recheck runs on the window target.
   - **Tests:**
     - `tests/test_window_capture.py`: grim gets `-T <stableId>` and never `-g`; a covered window returns `view_only: true`; a private window raises `sensitive`.
     - `tests/test_rdp.py:116` changes from "hidden-window OCR fails" to "hidden-window OCR succeeds with `view_only: true`".

   → verify by `PYTHONPATH=tests python3 -m unittest test_window_capture test_ocr_languages test_rdp test_privacy_hardening -v`

   Deps: 1

   Traps:
   - Keep `stdin=DEVNULL` on grim.
   - The RDP typing guard at `api.py:660` belongs to `input`; leave it alone.

   Skills: none

7. **O6 a11y targeting.**
   - **Bounds.** `a11y.py:146-170` (`_node`) takes `origin=None`:
     - with it, read `CoordType.WINDOW` extents plus the origin, and set `row['window']`;
     - without it, keep `SCREEN` and set `row['bounds_space'] = 'toolkit'`.
   - **Window match.** In `_walk` (`:178`), read `host.windows(timeout=remaining)` once. For each level-1 frame, look for the window with the application's `get_process_id()` and a title equal to the frame name. Exactly one match gives the origin `at` and the address; anything else gives `None`.
   - **Deadline.** `_walk` takes `deadline` and `cancel`, and checks them between nodes. Around the walk, `Atspi.set_timeout(1000, startup)` is set and then restored to the previous value in `finally`. The default deadline is 5 s. `tree`/`find` report `truncated: true` on either stop.
   - `api.py` (only the `a11y_tree` and `a11y_find` branches): pass `cancel`.
   - **Node memory.** `mcp.py` (only the a11y handlers): a bounded dict `{id: (role, name)}`, capped at 2,000 entries and cleared when the generation changes, filled from `a11y_find`/`a11y_tree` results. In `a11y_act`, an explicit `expect` wins. A remembered id without `expect` gets the remembered pair. An unknown id acts as today.
   - **Tests:** new `tests/test_a11y_targeting.py`:
     - one match gives global bounds; two give `toolkit`;
     - a remembered id whose name changed raises `stale_node`;
     - explicit `expect` takes precedence;
     - an unknown id passes through;
     - the cache resets on a generation change;
     - a fake call slower than the deadline ends the walk, and the timeout is set and restored;
     - a cancel mid-walk stops it.
   - **Pre-merge live check (manager, with the owner's grant on this desktop):** `a11y_find` a button in gnome-text-editor and in the dedicated Chromium; click the centre of the returned `bounds` with `input`; confirm the element activated (a11y state or screenshot). Record it in Evidence.

   → verify by `PYTHONPATH=tests python3 -m unittest test_a11y_init test_a11y_targeting test_mcp_stdio -v`, plus the live check

   Deps: 1

   Traps:
   - `_busctl` is guarded; reads are not.
   - The privacy withholding in `_walk` (`:202-214`) stays first.
   - A private window's title is withheld, so it never matches, and its bounds stay `toolkit`.

   Skills: none

8. **O7 agent-facing fixes.**
   - **float.** `host.py:313-323`, `window_dispatch(..., enabled=None)`: emit `action = "set"` or `"unset"` when `enabled` is a bool, and `"toggle"` otherwise. `api.py:53` passes `enabled`.
   - **Browser.** `browser.py:113`: add `'--force-renderer-accessibility'`.
   - **Wait for the owner.** `wait.py` `PREDICATES`: add `owner` with values `agent`, `off` and `pending`, read via `control.read_state()`, matching the existing predicate signature. Add it to the `wait` enum in `mcp.py` and the CLI.
   - **launch.** `api.py:225-249`, the `desktop_id` path: take `before` from `host.windows()`, then after activation `wait.poll` until the timeout for windows not in `before`. Return them as `candidates`, with `verified: False`.
   - **input.**
     - `input.py`: `{"type":"pause","ms":0-2000}` encodes `W <ms>`, with at most 5,000 ms per batch;
     - a `type` action counts as **one** line toward `MAX_LINES`, whatever its newlines and tabs produce;
     - a `drag` with only `to_x`/`to_y` emits 10 interpolated `M` lines.
     - `control.run_batch`: a `W` line never reaches `Helper.cmd`. It sleeps in 50 ms slices, checks the batch's cancel or abort in each slice, and does the full recheck before the next line.
   - **Zoom.** `control.py:1376`: `scale = min(4.0 if region is not None and max(width, height) <= 960 else 1.0, max_size / max(width, height))`. Check that `mcp.from_frame` handles a scale above 1.
   - **Clipboard read.** `api.py:570-574`:
     - `wl-paste --list-types`; a probe failure raises `unavailable`;
     - `x-kde-passwordManagerHint` raises `sensitive`, with or without a text type;
     - no `text/*` gives `{'text':'', 'type':'none'}`;
     - otherwise T is `text/plain;charset=utf-8`, else `text/plain`, else the first `text/*`, read with `Popen(['wl-paste','--no-newline','--type',T], stdin=DEVNULL, stdout=PIPE, stderr=PIPE)`;
     - read at most 65,537 bytes, then kill and reap;
     - a non-zero exit whose stderr is not "No selection" or "Nothing is copied" raises `unavailable`.
   - **Tests:** new `tests/test_agent_fixes.py`:
     - the float strings;
     - the browser argv;
     - `wait owner`;
     - `desktop_id` candidates;
     - `pause` encoding, timing, the 5 s cap, and an abort during a pause;
     - a 33-line `type` accepted, and a mixed batch over 64 refused;
     - a stepped drag;
     - a scale above 1 and its `from_frame` round-trip;
     - clipboard: the password hint with and without text, a probe failure, an oversized payload with the child reaped, and the type preference.
   - `docs/usage.md` documents `pause`, `wait owner`, zoom and the clipboard reply.

   → verify by `PYTHONPATH=tests python3 -m unittest test_agent_fixes test_window_verified test_launch_window test_input_confirm test_verified_input -v`

   Deps: 4

   Traps:
   - No `wl-paste` child inherits MCP stdout.
   - The pause must stay interruptible by the SIGUSR1 abort.

   Skills: none

## Post-merge

None.

## Tests

- `python3 -m unittest discover -s tests` → all pass
- `nix flake check` → all checks pass
- `nix build .#ai-mirror .#ai-mirror-input .#plugin` → builds
- `nix run .#compositor-check` → passes, including the valgrind and `ERR keymap` runs

## Rollback

Revert the PR's merge commit. A grant live across a downgrade lacks `baseline_layers`, so its check is skipped until the next grant. There is no other state to undo.

## Deviations

- Step 1 (Fable):
  - the event check is skipped when the reader is not running (`events.RUNNING` false; true in the real server), so direct tool calls in tests and `smoke.py` are not refused;
  - it also refuses on a reader gap, a cleared grant buffer, or an `openwindow` cut before its title;
  - the cursor is taken before the first window check, not just before `grim`;
  - `api.py` passes the hook as the internal `_capture_watch` argument, which agents cannot send;
  - **O1 narrowing:** events are recorded only while the agent holds control, so an ungranted MCP capture is covered like the CLI (windows present at the recheck). Documented in `docs/usage.md`.
  - Residual risk: an event the reader has not yet read when the check runs is missed.
- Step 2 (Fable): a selected instance missing from `hyprctl instances`, or one reporting no socket, also refuses with `wrong_display`. An empty instance list keeps the existing "Hyprland is not running" error (still a refusal). Four existing test files stub `check_display` next to the seams they already stub.
- Step 6 (Codex): OCR returns `stale_frame` when the target's capture metadata changes mid-read. When integrating on top of step 2, the manager kept `host.check_display()` before the window-target `grim` in `ocr._recognise`, and stubbed it in Codex's new OCR test.
- Step 3 (Fable):
  - it also falls back to `hyprctl` on a broken pipe, a full socket queue, or a connection closed without a reply;
  - a compositor that doesn't answer raises `TimeoutExpired` without a fallback;
  - `check_display` still runs `hyprctl instances` (answered by the client, not the socket), so a capture or helper start costs one process, while the checks on each input line start none, as O5 requires.
- Step 5 (Codex): the helper's keymap failure reply is now `ERR keymap` (was `ERR keymap failed`; nothing matches on that text). Startup exits non-zero if the default keymap cannot be sent.
- Step 4 (Fable):
  - **The closed-layer rule counts closes.** Records last for the whole grant and are rechecked on every line, so judging each record on its own either wrongly closes a surviving bar or excuses a later close-and-return. Each missing baseline surface accounts for one `closelayer`, and any close left unaccounted for closes the whole namespace. For a single record this equals the planned rule. It adds the state key `baseline_gone`.
  - `tests/test_observation_policy.py` also changed: it reads the closed-layer record.
  - **Behaviour change:** a bar mapped on a newly connected monitor counts as new and refuses window typing while it is up, where its name used to exempt it.
  - **Residual risks:** a surface that closes and returns within the 1 s layer query is briefly trusted. A layer still listed while it fades out makes the close look ambiguous (refused, safe).
  - The `baseline_layers` comment at `plugin/AgentOverlay.qml:108` is outside this plan's files and is left for a follow-up.
- Step 7 (Codex): the AT-SPI binding has no timeout getter, so the walk restores the documented defaults (800 ms per call, 15 s startup) instead of the previous values. It also touched `tests/test_invariants.py`, `test_observation_policy.py` and `test_reporting_truth.py` for the new row fields.
- Step 8 (agy):
  - `Helper` gains an `aborted` flag, so a pause notices the SIGUSR1 abort between 50 ms slices;
  - the `desktop_id` launch reads windows only when the observation policy allows a readback;
  - `wait` validates `owner` values up front;
  - `tests/test_launch_window.py` was updated for the new launch reply.
- Manager (integration): `flake.nix` is outside the plan's `files:`. Its `ocr-de` check's fake `hyprctl` now answers `instances -j`, and its OCR command sets a matching `HYPRLAND_INSTANCE_SIGNATURE`/`WAYLAND_DISPLAY`, because OCR runs `check_display()` (step 2) before `grim`. `nix flake check` failed on this fixture until then.
- Review fixes (Fable, codex-diff r1):
  - two same-named surfaces vanishing at once (a dock unplugged) make the second close ambiguous, so a third same-named surface is distrusted too;
  - title events carry `private: true|false` (documented in `docs/usage.md` by the manager);
  - a clipboard that changes during a read returns `unavailable` ("try again"), even when the new content is harmless.
- Manager (O6 live check): at-spi2-core 2.62.1 on the owner's host has no `ScreenReaderEnabled` on `org.a11y.Status`, so `a11y.enable_bus` (master too) failed every read. It now skips that property when it cannot be read; `IsEnabled` alone exposed GTK4 and Chromium trees here (measured). Apps started before the bus was enabled still expose nothing until restarted. Test: `test_a_bus_without_screen_reader_enabled_still_enables` in `tests/test_invariants.py`.
- Manager (2026-12-18, master merge a7925e1): origin/master gained #144 (#148, #152), and #147 conflicted. Codex resolved the merge through agent-mcp, and the manager reviewed it. The compositor check then needed two scenario fixes, both in `tests/compositor/scenario.py`. First, #144's password-form check now maps raw-capture pixels through the zoom #146 gives small regions. Second, #144's ask case (c) failed on master too: Hyprland 0.56 ignores a focus dispatch while the confirm dialog holds the keyboard. The case now asserts `wrong_target` when focus does move, and otherwise asserts that the text reaches only the approved window.

## Evidence

- 1 red: `PYTHONPATH=tests python3 -B -m unittest test_privacy_hardening` on ba6fa0d → FAILED (failures=25, errors=3)
- 1: `PYTHONPATH=tests python3 -B -m unittest test_privacy_hardening test_events test_window_capture test_browser_read test_terminal_read` → Ran 97 tests OK
- 1: `python3 -B -m unittest discover -s tests` → Ran 657 tests OK
- O1: tests/test_privacy_hardening.py
- 2 red: `PYTHONPATH=tests python3 -B -m unittest test_display_check` on f3cefbd → FAILED (failures=6, errors=9)
- 2: `PYTHONPATH=tests python3 -B -m unittest test_display_check test_instance_resolve test_doctor_capabilities test_mcp_stdio` → OK
- 2: `python3 -B -m unittest discover -s tests` → OK
- O2: tests/test_display_check.py
- 6 red: `PYTHONPATH=tests python3 -B -m unittest test_window_capture test_rdp` on c07f3f4 with the new tests → FAILED (failures=2, errors=2)
- 6: `PYTHONPATH=tests python3 -B -m unittest test_window_capture test_ocr_languages test_rdp test_privacy_hardening test_display_check` → OK
- 6: `python3 -B -m unittest discover -s tests` → OK
- O3: tests/test_window_capture.py
- O2: `env -i … nix run .#compositor-check` on ddc3c26 (steps 1, 2, 6) → exit=0, VM script finished in 42.26 s
- 3 red: `PYTHONPATH=tests python3 -B -m unittest test_ipc_socket` on ddc3c26 → FAILED (failures=9)
- 3: `PYTHONPATH=tests python3 -B -m unittest test_ipc_socket test_instance_resolve test_layer_typing test_verified_input` → OK
- 3: `python3 -B -m unittest discover -s tests` → OK
- O5: tests/test_ipc_socket.py
- 5: `nix build .#ai-mirror-input --no-link -L` → built, 0 warnings
- 5: `env -i … nix run .#compositor-check` in the step 5 worktree → exit=0; guest log "Valgrind and one-shot keymap failure checks passed." (the first run exited 143: the script passed in 49 s and the VM then hung at shutdown until the 300 s global timeout; the rerun passed)
- O4: tests/compositor/scenario.py (check_keymaps)
- 4 red: `PYTHONPATH=tests python3 -B -m unittest test_layer_typing test_helper_ack test_reporting_truth test_grant_ownership test_verified_input test_events test_observation_policy` on b055a8d with the new tests → FAILED (failures=4, errors=25)
- 4: same command after the fix → OK
- 4: `python3 -B -m unittest discover -s tests` → OK
- O4: tests/test_helper_ack.py, tests/test_layer_typing.py
- 7 red: `PYTHONPATH=tests python3 -B -m unittest test_a11y_targeting` on e5548fb → FAILED (failures=1, errors=2)
- 7: `PYTHONPATH=tests python3 -B -m unittest test_a11y_init test_a11y_targeting test_mcp_stdio` → OK
- 7: `python3 -B -m unittest discover -s tests` → OK
- 8 red: `PYTHONPATH=tests python3 -B -m unittest test_agent_fixes` on b6cc05e → FAILED (failures=10, errors=13)
- 8: `PYTHONPATH=tests python3 -B -m unittest test_agent_fixes test_window_verified test_launch_window test_input_confirm test_verified_input` → OK
- 8: `python3 -B -m unittest discover -s tests` → OK
- O7: tests/test_agent_fixes.py
- O6 live (not passed): with the owner's grant (generation 9), `ai-mirror a11y-find --name "Press me" --app chromium` (built package) → `unavailable: could not set ScreenReaderEnabled: ... No such property "ScreenReaderEnabled"`. The running at-spi-bus-launcher (started 2026-12-15) exposes only `IsEnabled` on `org.a11y.Status`, and origin/master sets the same property, so this is the host's bus, not this diff. Control was turned off and the test apps closed.
- O6 red: `PYTHONPATH=tests python3 -B -m unittest test_invariants.A11yEnablement` before the ScreenReaderEnabled fallback → FAILED (errors=1)
- O6: same command after → OK; `python3 -B -m unittest discover -s tests` → OK
- O6 live (passed, grant generation 14, built package): `a11y-find --name "Press me" --app Chromium` → bounds [1395,208,180,81], global; `input --window` click at the centre → page title became `o6-clicked`. `a11y-find --name "New Tab" --role button --app gnome-text-editor` → [154,41,34,34]; click at the centre → page tabs 0 → 2. Control off, test apps closed, IsEnabled restored to false.
- full checks on 9a51b82: `nix flake check` → exit 0; `nix build .#ai-mirror .#ai-mirror-input .#plugin` → exit 0; `nix run .#compositor-check` (clean env) → exit 0
- review fixes red: the fixed tests on 1b6b924 → FAILED (failures=12, errors=11)
- review fixes: `PYTHONPATH=tests python3 -B -m unittest test_privacy_hardening test_events test_layer_typing test_agent_fixes test_helper_ack` → OK; `python3 -B -m unittest discover -s tests` → OK

## Review triage

- codex r1: 8 findings
- codex r1 F1 [blocker] O2 display check never runs before grim or the helper start, because MCP startup swallows resolve() errors => fixed (spec O2 and step 2: check_display before every Wayland child, with tests through the CLI and MCP)
- codex r1 F2 [blocker] A window that opens and closes during capture, and a hidden OCR target turning private, are not caught => fixed (spec O1.5 and step 1: MCP event-window check, window-target recheck, CLI limit documented)
- codex r1 F3 [blocker] A closelayer snapshot cannot prove surface identity, and _require_layer still exempts by namespace => fixed (spec O4.3 and step 4: conservative rule, both callers on addresses, shrink-only writes)
- codex r1 F4 [blocker] A walk deadline cannot interrupt a blocking AT-SPI call => fixed (spec O6.3 and step 7: Atspi.set_timeout per call, windows() gets the remaining budget, tests)
- codex r1 F5 The targeted unittest commands fail to import; existing assertions that will change are unnamed => fixed (PYTHONPATH=tests form; named the test_events, test_reporting_truth and test_rdp lines)
- codex r1 F6 Worker bases contradict Deps; step 8 should be heavy; the step 7 check was post-merge => fixed (base table, hunk ownership, step 8 heavy, live check moved pre-merge)
- codex r1 F7 The RSS threshold replaced the approved leak check; failure paths and the initial return value were unhandled => fixed (step 5: valgrind run, failure paths, fail hook)
- codex r1 F8 Checks stop short for the ack, socket, a11y cache, type accounting and clipboard => fixed (tests added in steps 3, 4, 7 and 8; type counts as one line, as the spec says)
- codex-diff r1: 5 findings
- codex-diff r1 F1 [blocker] The capture event check does not prove the reader caught up, so a private window can be missed while the reader lags => fixed (events.caught_up() boundary, ReaderLag tests)
- codex-diff r1 F2 [blocker] The 300-character cap can drop the <withheld marker from an openwindow, so a private event passes => fixed (privacy verdict stored on the ring entry before the cap)
- codex-diff r1 F3 [blocker] Later disappearances can explain away an earlier ambiguous layer close => fixed (ordered replay against the immutable grant baseline, sticky disqualification, counterexample test)
- codex-diff r1 F4 [blocker] The clipboard probe and read are separate processes, so a password copied in between is read => fixed (types probed again after the read; hint gives sensitive, any change gives unavailable)
- codex-diff r1 F5 [blocker] The clipboard read can block forever on a stalled owner => fixed (both pipes drained against a 10 s deadline; child killed and reaped)
- agy-diff r1: 1 finding
- agy-diff r1 F1 [blocker] The step 7 pre-merge live click check (O6) is missing from Evidence => fixed (Evidence O6 live: Chromium and gnome-text-editor clicks on a11y bounds)
