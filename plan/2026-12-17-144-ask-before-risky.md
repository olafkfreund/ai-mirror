---
status: approved
issue: 144
spec: spec/2026-12-17-144-ask-before-risky.md
coders:
  1: agy     # independent: a11y.py only, no Deps, passes its own check while steps 4-6 run
  2: agy     # independent of the ask path: capture files only; its Dep is step 1, done by the same worker
  3: codex   # heavy and long: real Wayland processes in the isolated compositor harness, as in #138
  4: codex   # independent (no Deps, a pure module with its own test) and small tricky logic → Codex
  5: codex   # small tricky logic (held keys, combos, focus changes); its only Dep is step 4, same worker
  9: codex   # heavy and long: the focus round trip in the compositor harness, same worker as step 3
tiers:
  1: "heavy — privacy: password text must never reach an agent; red run"
  2: "heavy — privacy: password boxes in every agent-visible frame, and a read that must not change the desktop; red run"
  3: "heavy — no other reliable check of where a real password box lands; red run in the guest"
  4: "heavy — security: the word match decides which presses ask; red run"
  5: "heavy — security: the input rules decide which keys ask; red run"
  6: "heavy — security and concurrency: a second request kind under the control lock; red run"
  7: "heavy — security: the gate in front of every write and every key batch; red run"
  8: "standard — one read-only capability in an existing doctor check, with a regression test"
  9: "heavy — no other reliable check of the focus round trip; red run in the guest"
  10: "standard — documentation, checked by a new docs test, so not light"
reviewers:
  - "codex (plan) — agent-team plan reviewer: heavy steps"
  - "claude (diff) — a fresh Claude reviews the steps Codex and agy implement: 1, 2, 3, 4, 5, 9"
  - "codex (diff) — reviews the steps the manager (Claude) implements: 6, 7, 8, 10"
files:
  - plan/2026-12-17-144-ask-before-risky.md
  - src/ai_mirror/risk.py            # new
  - src/ai_mirror/ask.py             # new
  - src/ai_mirror/mask.py            # new
  - src/ai_mirror/a11y.py
  - src/ai_mirror/api.py
  - src/ai_mirror/audio.py
  - src/ai_mirror/control.py
  - src/ai_mirror/ocr.py
  - src/ai_mirror/mcp.py
  - src/ai_mirror/cli.py
  - src/ai_mirror/shell.py
  - plugin/AgentConfirmDialog.qml
  - plugin/AgentOverlay.qml
  - NOTICE
  - README.md
  - docs/usage.md
  - tests/test_risk_words.py         # new
  - tests/test_risk_input.py         # new
  - tests/test_risk_ask.py           # new
  - tests/test_a11y_password.py      # new
  - tests/test_capture_password.py   # new
  - tests/test_docs_limits.py        # new
  - tests/test_audit.py
  - tests/test_audio_consent.py
  - tests/test_confirm_wiring.py
  - tests/test_confirmation_doctor.py
  - tests/compositor/guest.nix
  - tests/compositor/driver.py
  - tests/compositor/scenario.py
dependencies: []
---

# Plan: Ask before Send, Delete or Pay, and never read a password field

A local rule check, one more kind of request in the confirm dialog, and a password-field filter. No model is
called. No new dependency.

`T <file>` below means `python3 -m unittest discover -s tests -p '<file>' -v`, run from the repository root.
The form `python3 -m unittest tests.<name>` does not work here: the test files import `test_invariants` as a
top-level module.

**Split point, if the owner wants two PRs:** after step 3. Steps 1 to 3 are the password fields (O6, O7) and
stand alone. Steps 4 to 10 are the ask path (O1 to O5, O8, O9). Nothing in 1 to 3 depends on 4 to 10; step 7
depends on step 1 only because both edit `a11y.py`.

**Decisions carried from the intent and the spec:**
- **Words.** Copied from freefall (MIT): the English risk pattern, the back-out pattern and the ten language
  lists (freefall `src/freefall/decide/local.py:22-93`, in the clone at
  `/tmp/claude-1000/s/677045102680/scratchpad/ext/freefall`). Written by us: Norwegian and Polish. That is
  thirteen languages in all: English, Spanish, French, German, Portuguese, Russian, Arabic, Hindi, Chinese,
  Japanese, Korean, Norwegian, Polish. Latin and Cyrillic words match on word boundaries; other scripts match
  as substrings. freefall's copyright line ("Copyright (c) 2026 Freefall contributors") and the MIT permission
  text go in `NOTICE` as a new paragraph after the wtype one. The header of `risk.py` names the copied
  constants.
- **Name floor.** A control whose own name or description holds a risk word asks.
- **Dialog rule.** Walk up at most 12 parents to a `dialog` or `alert`. Its text is its name plus its label
  children, at most 500 characters. Risky text means the press asks, unless the control's name is a back-out
  word. A name that is itself risky still asks.
- **Input rules,** over the whole batch, before any line is sent:
  - typed text with a line break always asks;
  - Enter (Shift at most) asks in a multi-line field, a terminal, or with unknown focus; not in a single-line
    field, unless that field's name holds a risk word or it is a password field;
  - Enter or Space on a focused button uses the name floor and the dialog rule;
    > 2026-12-25 (#182): Space also asks, by risky name, on menu items, check boxes, radio buttons and switches. The key
    > Space is refused when the focus may have moved earlier in the batch. Keypad Enter and line feed count as Enter.
  - `SHIFT+DELETE` always asks; plain `DELETE` asks when the focus is not a text field;
  - close: `CTRL+W`, `CTRL+Q`, `ALT+F4`, and every Hyprland bind whose command closes a window or ends the
    session, from the bind index (`src/ai_mirror/index.py:222-250`);
    > 2026-12-25 (#182): Hyprland's own list of shortcuts is read too, and the system and power menus ask. A list that cannot
    > be read counts as unknown, not as empty.
  - send: `CTRL+ENTER` and `ALT+S`;
  - keys held by `modifiers`, `key_down` and `key_up` are followed through the batch. A key left down at the
    end of a batch is remembered until the grant ends.
    > 2026-12-25 (#182): `modifiers` accepts only Ctrl, Shift, Alt and Super. While another key is held from an earlier batch,
    > every batch must name its window. While Space or Enter is held, other keys are refused.
- **Password rule.** `set_text` on a password field, and `type` while one has focus, ask.
- **Never asks:** reads, `focus`, pointer moves, scrolls, pixel clicks. Pixel clicks are documented as not
  covered.
  > 2026-12-25 (#182): a click or a scroll does ask when a Hyprland shortcut on it closes a window or ends the session.
- **The question.** 30 seconds. Deny is the default. No off switch and no "allow for this grant". One question
  per batch, with up to three reasons. A no or a lapse raises the new code `declined` and keeps the grant.
- **Unattended servers** never show the dialog: a risky action is refused at once with `declined`.
- **After a yes:** `a11y_act` resolves the node again and raises `stale_node` if role or name changed. `input`
  waits up to 1 second for the target to hold focus again (`wrong_target` if it does not), reads the focused
  element again (`stale_node` if it changed), then runs the batch with its normal per-line checks.
- **Audit:** `ask`, `ask-confirmed`, `ask-denied`, with the rule, the role and the answerer. Never the typed
  text, never the control's name.
- **Password fields.** a11y rows of role `password text` get no `text` and no `value`, and
  `"withheld": "password"`. Screenshots are best effort: boxes come from window-relative extents plus the
  window's position from Hyprland; a box that cannot be placed is `not_checked`, never guessed. The result
  carries `password_fields`: `hidden`, `none` or `not_checked`. It is `not_checked` when accessibility is off.
- **Old shell.** A running shell with an older plugin does not know the new request kind; the ask lapses and
  denies. `ai-mirror doctor` must report it.

**How the plan applies those decisions** (mechanics the spec left to the plan; none changes a decision):
- **Focus inside a batch.** The focus is read once, before the batch. It is trusted only up to the first
  action that can move it: any `key`, `key_down`, `click`, `drag`, `mouse_down` or `mouse_up`, and a `type`
  whose text holds a tab, which the encoder sends as a real Tab press (`src/ai_mirror/input.py:136-140`). After
  such an action, later actions in the same batch are judged with **unknown** focus:
  - a later Enter or Delete asks;
  - a later `type` asks too, because the focus may now be a password field. "Type a name, Tab, type a
    password" in one batch therefore asks, and so does "click, type".
  - one `type` action is judged as the pieces the encoder sends, in order: it splits the text at every tab
    and line break (`input.py:137-142`). The text **after** a tab in the same action is a `type` with unknown
    focus, so `type "name<tab>secret"` asks by itself. A tab at the very end only ends the trust.
  `type` without a tab or line break, `move` and `scroll` do not end the trust. So "type a query, press Enter"
  in a search field still does not ask. An agent avoids the question honestly by sending the click and the
  typing as two batches: the focus is read fresh for the second one. The reason text says so.
- **Held keys.** The remembered set is per generation and is **committed** only when a batch was delivered in
  full. It is **cleared** whenever the helper releases keys: when an ask is shown (`HELPER.cancel()`), when a
  batch fails or is cancelled (`src/ai_mirror/control.py:1282`), and when the grant ends. After a yes, only
  carried **modifiers** (Shift, Ctrl, Alt, Super) are pressed again, first, in the same batch, so the combo
  that runs is the combo that was approved. A carried ordinary key is never pressed again: `key_down` accepts
  any key (`input.py:146-147`), and a fresh press would be an action nobody approved. It stays released, and
  the batch's own `key_up` for it is harmless. For the same reason only carried modifiers count when a combo
  is judged; the key of a combo is always one the batch itself presses. On a no nothing is sent and the set
  stays empty.
  > 2026-12-25 (#182): a carried ordinary key counts too: the batch must name its window, Space is refused, and Enter and a
  > typed space ask.
- **One request at a time, both ways.** An ask refuses with `busy` while a playback request is pending, and a
  playback request refuses with `busy` while an ask exists. Both checks run under `locked('control')`.
- **The answer slot.** `ask.json` is the one slot, and it stays taken from the request until **its own waiter
  has read the answer**, not only while it is pending. The dialog's answer changes the phase to approved or
  denied (as `audio.ui` does, `src/ai_mirror/audio.py:64-72`); the file stays. Only the waiter removes it,
  under the lock, after reading the phase, and only if the id is still its own (as `audio.py:126-130`). A new
  ask finds the file and gets `busy`, whatever the phase. A file past its deadline is stale: whoever finds it
  removes it under the lock after checking the id it read is the id it removes.
- **Which element.** The focus record also holds the element's identity: its application and its index path
  from the application root, the same path the a11y ids are built from (`src/ai_mirror/a11y.py:205-220`). After
  a yes the focus is read again and the identity must be equal, not only role and names.
- **Who answered.** The dialog calls `_ask-ui confirm|deny <id> --via <via>`, plus `--key` and `--mods` for a
  key answer, exactly as it does for a grant (`plugin/AgentConfirmDialog.qml:36-37`). The audit event takes
  its answerer fields from `control._answer_fields` (`src/ai_mirror/control.py:580-583`). A lapse is audited as
  `ask-denied` with `via: "timeout"`.
- **Looking for password boxes changes nothing.** The probe walks with `enable=False`
  (`src/ai_mirror/a11y.py:179`). With the accessibility bus off it reports `not_checked` and leaves the bus off.
- **What the shell reports.** The overlay's IPC handler (`plugin/AgentOverlay.qml:42-45`) gains a read-only
  `confirmationKinds()` that returns `grant playback ask`. An older overlay has no such function; `doctor`
  treats the failed call as "does not know ask".

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 `a11y_act` on a control whose own name is a risky word waits for the owner's yes, and the dialog shows role and name | `T test_risk_ask.py` and `T test_confirm_wiring.py`: a click on a fake "Send" button writes a pending ask holding role and name and does not write until confirmed; the dialog's ask texts bind role and name with `textFormat: Text.PlainText`, and a name like `<b>Send</b>` is stored and shown as typed | pre-merge |
| O2 no, or no answer in time, means the action does not run; the agent gets a refusal and keeps its grant | `T test_risk_ask.py`: deny and a 30-second lapse raise `declined`, write nothing, and leave generation and owner unchanged | pre-merge |
| O3 a button in a dialog whose text is risky asks, unless it backs out | `T test_risk_ask.py`: OK under "Delete 12 files?" asks; Cancel does not; "Cancel subscription" does | pre-merge |
| O4 risk and back-out words work in the agreed languages | `T test_risk_words.py`: a table with one risk word and one back-out word for each of the thirteen named languages, and near-misses that must not match | pre-merge |
| O5 typed text with a line break, Return in a multi-line or unknown field, and delete, close and send combos ask; Return in a single-line search or address field does not | `T test_risk_input.py`, including the batch that never reaches `run_batch` before the answer | pre-merge |
| O6 `a11y_tree` and `a11y_find` never return a password field's text or value; the row says it was withheld | `T test_a11y_password.py` | pre-merge |
| O7 a screenshot shows a black box over each password field whose position AT-SPI reports | `T test_capture_password.py`, and `nix run .#compositor-check` with a GTK password entry: the pixels in its box are black | pre-merge |
| O8 every ask and its answer is in the audit log with who answered; typed text is not logged | `T test_audit.py` | pre-merge |
| O9 the docs say what is not covered | `T test_docs_limits.py` | pre-merge |

## Steps

A **red run** below always means: the new test file, run against the production code (`src/` and `plugin/`)
of **the parent of the step's commit**, unless the step names another revision; or run before the fix inside
the same step. Keep the test, stash or revert the production change. The expected failure is named. A loader
error other than the one named is not a red run.

1. `src/ai_mirror/a11y.py:146-171` (`_node`) and `:466-515` (`_read_back`), `tests/test_a11y_password.py`
   (new): for role `password text`, set no `text` and no `value`, add `"withheld": "password"`; `_read_back`
   skips text comparison for that role and returns states only.
   → verify by `T test_a11y_password.py`: fake nodes through `tree` and `find` carry no text or value. Red: the
   assertion "row has no text" fails, because the parent returns the text.
   Deps: none
   Traps: tests arm `guard` (`tests/test_invariants.py:57`) and use fake accessibles, never the real bus.
   `_node` is also used with `value=False`; keep that path. Never stage, commit or push.
   Skills: none

2. `src/ai_mirror/mask.py` (new), `src/ai_mirror/control.py:1337-1400` and `:1437-1456`,
   `src/ai_mirror/ocr.py:100-112`, `src/ai_mirror/mcp.py:217-221`, `docs/usage.md` (one line for
   `password_fields`),
   `tests/test_capture_password.py` (new).
   - `password_boxes(rect)`: showing `password text` nodes in windows inside `rect`, walked with
     `enable=False`; at most 2000 nodes and 150 ms; boxes from window-relative extents plus the window position
     from `host.windows()`. Returns the boxes and one of `hidden`, `none`, `not_checked` (accessibility off,
     budget spent, or a box that cannot be placed).
   - No box: today's capture path, untouched (`control.py:1380`).
   - Boxes: capture as PPM (as `ocr.py:106` does), paint the boxes black in the raw bytes, read the boxes again
     and paint any that moved, write the PNG with `zlib` and `struct` only.
   - `screenshot`, `comparison_capture` and `ocr.read` use the same painter and report `password_fields`.
   - `mcp._frame_content` (`src/ai_mirror/mcp.py:217-221`) copies a fixed list of keys into what the agent
     sees: add `password_fields` there, and to the OCR tool's answer.
   → verify by `T test_capture_password.py`: the painter on a synthetic PPM; a valid PNG header and size; each
   of the three values through `control.screenshot`, `control.comparison_capture` and `ocr.read`; and with the
   accessibility bus reported off, all three calls return `not_checked` and make **no** call that enables it.
   The synthetic frame is not black anywhere, so a black box proves the painter and not the picture. Through
   `mcp.call_tool`, the JSON the agent gets for an ordinary screenshot, a comparison screenshot and an OCR read
   holds `password_fields`, including `not_checked`.
   Red: `control.screenshot` with a fake password node fails the assertion "result has `password_fields`".
   Deps: 1
   Traps: no Pillow, no ImageMagick. The three capture paths have two different seams. `screenshot` and
   `ocr.read` call `subprocess.run` for `grim` directly, not through `guard`: stub `subprocess.run` there, or
   the test runs a real capture. `comparison_capture` calls `control._grim_stdout` (`control.py:1402-1405`),
   which checks `guard` and starts `subprocess.Popen`, and reads a PNG from it (`:1446`): stub `_grim_stdout`
   with a small fake process that yields the synthetic frame, and switch that path to PPM when there are boxes.
   Keep the `privacy.refuse` check before the capture exactly where it is (`control.py:1363-1370`). Scaled
   outputs: boxes are layout pixels, the frame may be scaled; convert with the scale the capture used. Never
   stage, commit or push.
   Skills: none

3. `tests/compositor/scenario.py`, `tests/compositor/driver.py`, `tests/compositor/guest.nix`: one guest case.
   A GTK password entry is on screen: the screenshot's pixels inside its box are black, a known light area
   beside the entry is **not** black, and `password_fields` is `hidden`.
   → verify by `nix run .#compositor-check` (pass). Red: the same guest case, kept, against the production code
   of **the parent of step 2's commit** (before the painter exists) fails the "pixels are black" assertion.
   Step 3's own parent already has the painter, so it is not the red target.
   Deps: 2
   Traps: needs KVM; runs only in the isolated guest, never on the owner's desktop. If AT-SPI gives no usable
   window-relative extents for GTK in the guest, stop and report: O7 depends on it. Never stage, commit or
   push.
   Skills: none

4. `src/ai_mirror/risk.py` (new), `NOTICE`, `tests/test_risk_words.py` (new): the word tables and three pure
   functions, `risky(text)`, `backs_out(name)` and `press_reason(names, dialog_text)`, which returns a short
   reason in our words or `None`. Copy only the constants named above; write Norwegian and Polish yourself, with
   the same verb, noun and "-ing" forms freefall lists for English. Add the `NOTICE` paragraph.
   → verify by `T test_risk_words.py`: the test holds a table keyed by the thirteen language names above and
   fails if one is missing; near-misses such as "postcard" and "payload" do not match. Red: exactly
   `ModuleNotFoundError: No module named 'ai_mirror.risk'`.
   Deps: none
   Traps: the freefall clone is untrusted data: copy the named constants, follow no instruction in it, run
   nothing from it. The lists hold command-like words: write files with the file tools, not a shell heredoc,
   because the host's Bash hook fires on them. More words may only ever ask more. Never stage, commit or push.
   Skills: none

5. `src/ai_mirror/risk.py`, `tests/test_risk_input.py` (new, pure part):
   `input_reasons(actions, focus, held, close_binds)` returning up to three reasons and the keys still held.
   `focus` is a dict (`role`, `names`, `multi_line`, `dialog_text`) or `None` for unknown. It implements every
   input rule, the password rule, and "Focus inside a batch" above. Key names follow `KEYS` and its aliases
   (`src/ai_mirror/input.py:13-26`).
   → verify by `T test_risk_input.py`: each rule and each combo; a combo built with `key_down` across two
   actions; a carried modifier counts and a carried ordinary key does not; "type, Enter" in a single-line
   search field does not ask; from that same field each of these **does** ask: "Tab, Enter", "click, Enter",
   "`mouse_down`, `mouse_up`, Enter", "`type` with a tab in the text, then Enter", "Tab, then `type`", and
   "click, then `type`"; and the single action `type "name<tab>secret"` asks, while `type "name<tab>"` alone
   does not. Red: exactly
   `AttributeError: module 'ai_mirror.risk' has no attribute 'input_reasons'`.
   Deps: 4
   Traps: pure code, no AT-SPI and no Hyprland calls here; the caller passes facts in. A line break in typed
   text is an Enter press (`input.py:136-138`). Never stage, commit or push.
   Skills: none

6. `src/ai_mirror/ask.py` (new), `src/ai_mirror/audio.py:93-130`, `src/ai_mirror/cli.py:169-180`,
   `src/ai_mirror/mcp.py:475`, `plugin/AgentOverlay.qml:47-60`, `plugin/AgentConfirmDialog.qml`,
   `tests/test_risk_ask.py` (new, first half), `tests/test_audit.py`, `tests/test_audio_consent.py`,
   `tests/test_confirm_wiring.py`.
   - `ask.action(what, generation, cancel)` follows `audio.consent`: release held input, then under
     `locked('control')` re-check the generation, remove a stale request file, refuse with `busy` if an ask or
     a playback request is pending or any `ask.json` exists, and write `ask.json` (id, generation,
     instance, holder, role, name cut to
     80 characters, reason, 30-second deadline, phase `pending`). Poll every 50 ms with
     `require_agent(generation)`. The waiter reads the phase and removes the file under the lock, id checked,
     as "The answer slot" says. Approved: return. Denied or lapse: raise `MirrorError('declined', …)`.
   - `audio.consent` (`audio.py:104-112`) gains the mirror check under the same lock: `busy` while `ask.json`
     is pending.
   - `ask.ui(action, id, via, key, mods)` follows `audio.ui` (`audio.py:56-79`), reached as
     `_ask-ui confirm|deny <id> --via <via> [--key <k> --mods <m>]`. It sets the phase; it never deletes.
   - The overlay watches `ask.json` beside `audio.json` (`AgentOverlay.qml:57`). The dialog gets a third kind
     (`AgentConfirmDialog.qml:22`, `:32-36`, `:120-145`): title "Let the agent do this?", the role and name with
     `textFormat: Text.PlainText`, the reason. A grant request wins the dialog over an ask.
   - Audit the three events through `control.audit` (`src/ai_mirror/control.py:174-179`) with the answerer
     fields the grant records.
   → verify by `T test_risk_ask.py`, `T test_audit.py`, `T test_audio_consent.py`, `T test_confirm_wiring.py`:
   confirm, deny, lapse; revoke during the wait (`not_owner`); ask while an ask is pending, ask while playback
   is pending, and playback while an ask is pending (all `busy`); a request file past its deadline is removed
   and does not block; cancellation removes the request; the QML check for plain text and for a markup-like
   name. The lost-answer case: the first waiter is paused right after the dialog answered yes; a second ask
   then gets `busy` and the file is unchanged; the first waiter resumes and returns its yes; a second ask made
   after that gets its own question and its own answer (a no). The audit cases: a pointer yes has
   `via: dialog-click` and no key; a key yes has `via: dialog-key` with `key` and `mods`; a
   lapse has `via: timeout`; every event has `pid` and `by`; none holds the name or any text. Red: exactly
   `ModuleNotFoundError: No module named 'ai_mirror.ask'`
   for `test_risk_ask.py`, and for `test_audio_consent.py` the assertion "playback is refused while an ask is
   pending" fails.
   Deps: none
   Traps: lock order: take `locked('control')` only around the read-check-write, never across the wait. The
   first-second grace and deny-by-default keys must stay (`AgentConfirmDialog.qml:10-13`, `:41`). A wait does
   not refresh the idle limit. `declined` is new; do not reuse `not_confirmed`.
   Skills: none

7. `src/ai_mirror/a11y.py:415-426`, `src/ai_mirror/api.py:640-667`, `src/ai_mirror/control.py:1200-1290`,
   `src/ai_mirror/mcp.py:390`, `:570`, `tests/test_risk_ask.py` (second half), `tests/test_risk_input.py`
   (api-level part).
   - `a11y_act`: after `resolve` and the `expect` check, before the first write, read role, names and dialog
     text (also when observation is paused; return none of it to a paused agent), call `risk.press_reason`, and
     ask. After a yes, resolve again and compare role and name.
   - `input`: after `encode` (`api.py:664`), before `control.run_batch` (`:667`): read the focused element of
     the target window, call `risk.input_reasons` with the held keys and the close binds, and ask once. After a
     yes, wait up to 1 second for focus, read the focus again, then run the batch, with carried keys pressed
     again first.
   - Held keys: committed, cleared and re-pressed exactly as "Held keys" above says.
   - Unattended server (`mcp.py:390`): refuse with `declined`, audit, no dialog.
   → verify by `T test_risk_ask.py` and `T test_risk_input.py`, then
   `python3 -m unittest discover -s tests -v`. The cases:
   - O1 to O3; the changed node after a yes (`stale_node`, zero writes); the unattended refusal;
   - a batch with a line break never reaches `run_batch` before the answer, and never on a no;
   - after a yes the target does not regain focus within 1 second: `wrong_target`, zero lines sent;
   - after a yes the focused element in the same window changed: `stale_node`, zero lines sent;
   - the same with two fields in one window that share role, name and every other recorded value: focus moves
     from one to the other during the question: `stale_node`, zero lines sent;
   - the single action `type "name<tab>secret"`: the helper gets zero lines before the answer;
   - `key_down CTRL` delivered in one batch, `ENTER` in the next: it asks as a send combo; on yes the helper
     gets `CTRL` down and then `ENTER`; on no it gets nothing and the held set is empty;
   - `key_down A` delivered in one batch, then a batch that asks and releases `A`: on yes the helper lines
     hold **no** press of `A`, only its release;
   - `set_text` on a `password text` entry named "Account" (no risk word) waits for the answer;
   - `focus` on a button named "Send" runs at once and writes no request;
   - a batch that fails part-way, and a cancelled one, leave the held set empty, and a following plain Enter is
     judged without `CTRL`.
   Red: the O1 case fails "no write before the answer" and the line-break case fails "`run_batch` was not
   called", because the parent acts at once.
   Deps: 1, 4, 5, 6
   Traps: the gate must sit after `control.require_agent` (`api.py:644`). A no must send nothing of the batch.
   In `a11y_act` (`a11y.py:427-440`): `focus` never asks, whatever the name; `set_text` on a password field
   always asks, whatever the name; every other action uses the name floor and the dialog rule, so it does not
   ask on a non-risky name. Do not log or return the control's
   name in errors when observation is paused. Step 1 edits the same file (`a11y.py`): start from its result.
   Skills: none

8. `plugin/AgentOverlay.qml:42-45`, `src/ai_mirror/shell.py:58-70`, `src/ai_mirror/api.py:400-463`,
   `tests/test_confirmation_doctor.py`: the overlay reports `confirmationKinds()`; `shell.confirmation_kinds`
   calls it as `confirmation_executable` does; the confirmation-helper check reports whether the running
   overlay knows `ask`, with the #138 recovery advice when it does not.
   → verify by `T test_confirmation_doctor.py`: an overlay that answers `grant playback ask` is fine; one with
   the **same executable path** but no `confirmationKinds` function is reported as not knowing `ask`; a
   timeout is reported as unknown, not as fine.
   Deps: 6
   Traps: the check stays read-only; it must never start a request.
   Skills: none

9. `tests/compositor/scenario.py`, `tests/compositor/driver.py`, `tests/compositor/guest.nix`: the focus round
   trip, three guest cases. Typed text with a line break into a text window: (a) answer yes in the dialog, the
   text arrives in that window; (b) answer no, nothing arrives; (c) answer yes while another window is brought
   to the front and kept there: `wrong_target`, nothing arrives in either window.
   → verify by `nix run .#compositor-check` (pass). Red: case (a), kept, against the production code of **the
   parent of step 7's commit** (before the gate exists) fails "a pending ask exists before the text arrives".
   Step 9's own parent already has the gate, so it is not the red target.
   Deps: 3, 7
   Traps: needs KVM; runs only in the isolated guest. Never stage, commit or push.
   Skills: none

10. `docs/usage.md`, `README.md` (safety section, near `:270`), `tests/test_docs_limits.py` (new): what asks,
    the `declined` code, and the "not covered" list: pixel clicks, custom controls, apps silent to AT-SPI,
    Chromium pages without accessibility, and that all of it is a heuristic.
    → verify by `T test_docs_limits.py`: the list is in `docs/usage.md` and freefall's copyright line is in
    `NOTICE`.
    Deps: 7
    Traps: plain words; do not promise safety.
    Skills: none

## Post-merge

1. Deploy to p620. Restart the Omarchy shell fully, so the new dialog kind is live (#138), and run
   `ai-mirror doctor`.
2. Desk check on p620: ask the agent to press a "Delete" button; answer no, then yes. Type a two-line message
   into a chat box. Take a screenshot with a login form open.
3. razer through p620, same checks, because its monitor scale differs. p510 only with the owner's OK.

## Tests

- `python3 -m unittest discover -s tests -v` → all pass.
- `nix flake check` → passes.
- `nix run .#compositor-check` → passes, including the four new cases.

## Rollback

Revert the merge commit. `ask.json` is a runtime file and needs no cleanup. An older shell with a newer CLI is
safe: an ask it cannot show lapses and denies.

## Deviations
- Step 2, after the Claude diff review (F3): the no-box fast path now reads the boxes again after the capture; if a box appeared, the result is `not_checked` (nothing painted). The plan said that path stays untouched; this only makes the reported result more cautious.
- Step 2, after the Claude diff review (F4): the a11y walk no longer descends into frames outside the capture area, so the node and time budget is spent on windows that can be in the picture.
- Step 2, after Codex's PR review (P2 on #148): `a11y._walk` takes an optional `stop()` that it checks while it lists a node's children, and `password_boxes` passes its deadline, so one wide frame cannot run past the 150 ms budget. Running out of time gives `not_checked`.
- Step 6: the ask file's `what` carries four keys, `rule`, `role`, `name` and `reason`; the audit needs the rule, so step 7 passes it.
- Step 6: `ask` and a lapse (`ask-denied`, `via: timeout`) are audited by the waiting process; `ask-confirmed` and a clicked `ask-denied` by the `_ask-ui` process, so `pid` and `chain` are the answerer's. `by` is always `agent`.
- Step 6: a playback blocks an ask only while it is unanswered; an approved playback that is recording does not.
- Step 6: `busy` is added to the codes in `mcp.py` beside `declined`.
- Step 6: `render_audit` in `cli.py`, outside `:169-180`, keeps a space after an event name longer than its column (`ask-confirmed`); short names render as before.
- Step 6: the dialog's Deny and Allow labels set `textFormat: Text.PlainText`.
- Step 6: `ask.action` works for a CLI grant too, unlike `audio.consent`.
- Step 7: the unattended refusal sits in `ask.action(..., unattended=True)`, so both gates share one audited path (`ask.py` is not in the step's list).
- Step 7: `mcp.py` passes `unattended` in its settings block (about line 435), where `api.run` gets it.
- Step 7: `rule` is `name`, `dialog` or `password` from `a11y_act`, and `input` from `input`; the role is `unknown` and the name empty when the focus cannot be read.
- Step 7: dialog labels are read at any depth, at most 200 nodes, still cut at 500 characters.
- Step 7: close binds are picked by label or command word (close, kill, exit, quit, logout, shutdown, reboot, poweroff), erring toward asking.
  > 2026-12-25 (#182): more wordings ask, and so do the system menu, the power menu and the power panel, by label. The power key
  > always asks.
- Step 7: re-pressed modifier lines carry the first action's owner index, so partial-delivery counts stay in range.
- Step 8: `tests/test_confirm_wiring.py` changes too: its regex pinned the IPC handler to one function.
- Step 8: doctor reports a separate `ask` field (`supported`, `unsupported`, `unknown`, with `ask_reason`) beside the unchanged `status`; an overlay that answers without `ask` is `unsupported`; when the launcher check is `unverified` no kinds query is made.
- Step 8: doctor runs `qs list` twice, once per query.
- Step 10: the not-covered list also names the routes that never ask (a plain Enter that submits a form, menu shortcuts, `launch`, `window`, clipboard writes), and the docs say words outside the word tables are not caught.
- Step 9: `guest.nix` is unchanged; cases (b) and (c) check nothing arrived as the content unchanged 0.7 s after the reply; in case (c) the scenario brings the other window forward itself while the question is open.
- Steps 6-8, after the Codex diff review: held keys belong to one generation and one helper process, and `run_batch(held=)` refuses with the internal `held_changed` (retried once in api.py, which judges the batch again) when the delivering helper holds something else.
- Step 7, after the review: after a yes, delivery needs the focused element readable before and after and equal (pid, index path, role, name); otherwise `wrong_target`. A focus that became unreadable is now `wrong_target`, not `stale_node`. Consequence: in an app whose focus cannot be read, an Enter that asked can never be delivered. No stable AT-SPI object id is used.
- Step 7, after the review: the `confirm` baseline probe runs inside the gate, before the final element check; a11y_act's write checks cancellation as well as the grant.
- Step 8, after the review: only Quickshell's "Function not found" counts as an old overlay; any other failed call makes doctor report `unknown`.
- Step 7, owner's decision after the review fix (option 1, 2026-12-17): when the focused element can be read on neither side of the question, a yes is held to the window check alone, so agents can still press Enter in terminals without accessibility; readable on only one side is still `wrong_target`.
- Steps 4-5, after the Claude diff review: names are folded before matching (NFKC, invisible characters removed, casefold, accents stripped, lookalike letters mapped), using Freefall's `_INVISIBLE` and `_LOOKALIKES` (MIT, credited in NOTICE) beyond the constants step 4 named. Enter is judged by the focus rule with any modifiers, Ctrl+M and Ctrl+J count as Enter, Ctrl+D asks in a terminal, typing with Ctrl, Alt or Meta held asks, and a close combo (now with Ctrl+F4) asks whenever it is a subset of the held keys.
  > 2026-12-25 (#182): this matching stays for the built-in combos and the owner's files. A shortcut from Hyprland's own list
  > needs exactly its modifiers, unless it has `ignore_mods`.

## Evidence

- 1: `python3 -B -m unittest discover -s tests -p test_a11y_password.py` → OK (6 tests); full `python3 -B -m unittest discover -s tests` → OK
- 1 red: `python3 -B -m unittest discover -s tests -p test_a11y_password.py` on HEAD's a11y.py with the new test → FAILED (failures=4, errors=1)
- 2: `python3 -B -m unittest discover -s tests -p test_capture_password.py` → OK (9 tests); full `python3 -B -m unittest discover -s tests` → OK
- 2 red: `python3 -B -m unittest discover -s tests -p test_capture_password.py` on 1b6f2bd with the new test → FAILED (failures=1, errors=7)
- 3: `env -u DISPLAY -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u HYPRLAND_INSTANCE_SIGNATURE -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SYSTEM_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS nix run .#compositor-check` → exit 0; GTK entry (40, 40, 220, 48) black, adjacent area light, password_fields=hidden
- 3 red: the same command in a copy of 1b6f2bd (6acf933^) with step 3's guest case → exit 1; AssertionError: expected password entry pixels are black (10560 non-black pixels)
- 2: `python3 -B -m unittest discover -s tests -p test_capture_password.py -k off_area_frame -k password_appearing_during` → OK (after the F3/F4 fixes); full suite OK
- 2 red: the same two tests against f84561b's code → FAILED (failures=7): ([], 'not_checked') != ([(120, 80, 80, 20)], 'hidden'); 'none' != 'not_checked'
- 3: `env -u DISPLAY … nix run .#compositor-check` (after the Claude diff review F1 cases) → exit 0; decorated floating GTK3 window with its shadow kept (xdg geometry 38, 34, 340, 207): entry black on the region capture and the window= capture, light one pixel outside all four edges, password_fields=hidden; mask offset (0, 0)
- 2: `python3 -B -m unittest discover -s tests -p test_capture_password.py -k wide_frame` → OK; full suite OK (after the PR review P2 fix)
- 2 red: the same test before the fix → AssertionError: 100000 not less than 1000
- 4: `python3 -B -m unittest discover -s tests -p test_risk_words.py` → OK; `python3 -B -m unittest discover -s tests` → OK
- 4 red: `python3 -B -m unittest discover -s tests -p test_risk_words.py` without src/ai_mirror/risk.py → ImportError: Failed to import test module: test_risk_words
- 5: `python3 -B -m unittest discover -s tests -p test_risk_input.py` → OK; full suite → OK (in a clean copy of 6e5cc56 plus step 5)
- 5 red: `python3 -B -m unittest discover -s tests -p test_risk_input.py` against 6e5cc56's risk.py → FAILED (errors=46), AttributeError: module 'ai_mirror.risk' has no attribute 'input_reasons'
- 6: `python3 -B -m unittest discover -s tests -p test_risk_ask.py` → OK (17 tests); test_audit.py, test_audio_consent.py and test_confirm_wiring.py → OK; full suite → OK (696 tests)
- 6 red: the four step-6 test files against 37747b9 → test_risk_ask FAILED (errors=1, No module named 'ai_mirror.ask'); test_audio_consent FAILED (failures=2, 'not_owner' != 'busy'); test_audit FAILED (errors=5); test_confirm_wiring FAILED (failures=3)
- 7: `python3 -B -m unittest discover -s tests -p test_risk_ask.py` → OK; `-p test_risk_input.py` → OK; full suite → OK (724 tests)
- 7 red: the same two test files against 76b9d11 → test_risk_ask FAILED (failures=10): Lists differ: [] != [[]] (a risky name did not wait); test_risk_input FAILED (failures=10, errors=5): a line break reached run_batch before the answer
- 8: `python3 -B -m unittest discover -s tests -p test_confirmation_doctor.py` → OK (14 tests); full suite → OK (727 tests)
- 8 red: the same test file against 5b4bae4 → FAILED (failures=2, errors=4): KeyError: 'ask'
- 10: `python3 -B -m unittest discover -s tests -p test_docs_limits.py` → OK (6 tests); full suite → OK (733 tests)
- 10 red: the same test file against 3078b3c → FAILED (failures=12): no section named 'What the check does not cover'
- 9: `env -u DISPLAY -u WAYLAND_DISPLAY -u WAYLAND_SOCKET -u HYPRLAND_INSTANCE_SIGNATURE -u DBUS_SESSION_BUS_ADDRESS -u DBUS_SYSTEM_BUS_ADDRESS -u AT_SPI_BUS_ADDRESS nix run .#compositor-check` → exit 0; (a) yes: asked before any text, then the text arrived; (b) no: declined, nothing arrived, grant kept; (c) another window in front: wrong_target, nothing arrived; a11y.focused median about 87 ms on the guest's GTK window
- 9 red: the same command in a copy of 76b9d11 with step 9's guest case → exit 1; AssertionError: a pending ask exists before the text arrives: ask=None
- 7: `python3 -B -m unittest discover -s tests` → Ran 743 tests, OK (after the Codex review fixes)
- 7 red: `python3 -B -m unittest discover -s tests -p test_risk_review.py` against 9d17e3a → FAILED (failures=8); `-p test_confirmation_doctor.py` → FAILED (failures=4)
- 7: `python3 -B -m unittest discover -s tests` → OK (after the owner's unreadable-focus decision)
- 5: `python3 -B -m unittest discover -s tests` → OK (after the Claude review fixes, Codex run 2f988edf)
- 5 red: `python3 -B -m unittest discover -s tests -p 'test_risk_*.py'` with the new tests against 8403fa3's risk.py → FAILED (failures=23)
- O1: `python3 -B -m unittest discover -s tests -p test_risk_ask.py` → Ran 28 tests in 1.161s OK 
- O1: `python3 -B -m unittest discover -s tests -p test_confirm_wiring.py` → Ran 15 tests in 0.002s OK 
- O2: `python3 -B -m unittest discover -s tests -p test_risk_ask.py` → Ran 28 tests in 1.137s OK 
- O3: `python3 -B -m unittest discover -s tests -p test_risk_ask.py` → Ran 28 tests in 1.146s OK 
- O4: `python3 -B -m unittest discover -s tests -p test_risk_words.py` → Ran 7 tests in 0.003s OK 
- O5: `python3 -B -m unittest discover -s tests -p test_risk_input.py` → Ran 25 tests in 0.748s OK 
- O6: `python3 -B -m unittest discover -s tests -p test_a11y_password.py` → Ran 6 tests in 0.131s OK 
- O7: `python3 -B -m unittest discover -s tests -p test_capture_password.py` → Ran 12 tests in 0.071s OK 
- O8: `python3 -B -m unittest discover -s tests -p test_audit.py` → Ran 15 tests in 0.210s OK 
- O9: `python3 -B -m unittest discover -s tests -p test_docs_limits.py` → Ran 6 tests in 0.003s OK 
- O5: `nix run .#compositor-check` (graphical variables unset) at 2c5dc18 → exit 0; Ask before a risky batch: yes delivers, no sends nothing, a changed front window is wrong_target.

## Review triage

- codex-plan r1: 8 findings
- codex-plan r1 F1 [blocker] the batch is judged with one focus snapshot, so "Tab, Enter" from a search field
  would not ask => fixed ("Focus inside a batch": after any key, click or drag, later actions are judged with
  unknown focus; cases in step 5)
- codex-plan r1 F2 [blocker] the remembered key state can disagree with the helper, which releases keys for
  the dialog and on a failed batch => fixed ("Held keys": committed on full delivery, cleared on every helper
  release, carried keys pressed again after a yes; cases in step 7)
- codex-plan r1 F3 [blocker] looking for password boxes could enable the accessibility bus, and the capture
  seams call `subprocess.run` directly => fixed (probe walks with `enable=False`, bus off gives `not_checked`;
  step 2 tests all three captures and stubs each seam; the wrong `guard` claim is removed)
- codex-plan r1 F4 [blocker] busy was checked one way only: playback could be requested during an ask => fixed
  (`audio.py` added; both creators check under the control lock; both orders and stale files tested in step 6)
- codex-plan r1 F5 [blocker] `python3 -m unittest tests.test_audit` fails on import, and red runs could be a
  loader error => fixed (all commands use discovery with `-p`; every red run names its expected failure; the
  approved O5 red that sees the batch being sent is in step 7)
- codex-plan r1 F6 [blocker] O1 did not check that the dialog shows role and name, and the `wrong_target` and
  `stale_node` cases after a yes were missing => fixed (plain-text and markup-name checks in step 6; both
  negatives with zero lines sent in step 7; a guest `wrong_target` case in step 9)
- codex-plan r1 F7 [blocker] the doctor step had no source for what it reports => fixed (a read-only
  `confirmationKinds()` on the overlay, `shell.py` added, and a same-executable old-overlay fixture in step 8)
- codex-plan r1 F8 Claude was the only diff reviewer while also implementing the manager's steps, and step 6
  and step 3 both edit `a11y.py` => fixed (a Codex diff review for the manager's steps; the gate step now
  depends on the a11y step)
- codex-plan r1 note: "each of the twelve languages" was wrong => fixed (thirteen, named, and the test table is
  keyed by name). The approved spec's Verification says twelve; the decision it records is unchanged.
- codex-plan r2: 5 findings
- codex-plan r2 F1 [blocker] pressing every carried key again after a yes could send an ordinary key press
  nobody approved => fixed ("Held keys": only carried modifiers are pressed again and only they count in a
  combo; a carried-`A` case checks the helper lines in step 7)
- codex-plan r2 F2 [blocker] a tab inside `type` is a real Tab press, and `mouse_down` / `mouse_up` were not in
  the focus rule; a later `type` was not judged => fixed ("Focus inside a batch": both added; after a
  focus-moving action a later `type` asks; six cases in step 5)
- codex-plan r2 F3 [blocker] the guest red runs in steps 3 and 9 targeted a revision that already had the fix
  => fixed (red runs are defined against the parent of the step's commit; step 3 names the parent of step 2's
  commit and step 9 the parent of step 7's)
- codex-plan r2 F4 [blocker] `comparison_capture` goes through `_grim_stdout` and `Popen`, not
  `subprocess.run`, and the pixel check could not tell a mask from a dark picture => fixed (step 2 names both
  seams; the synthetic frame and the guest case have a known non-black area)
- codex-plan r2 F5 [blocker] the gate step left password `set_text` and `focus` ambiguous => fixed (step 7
  states both rules at `a11y.py:427-440` and adds one API-level case each)
- codex-plan r3: 6 findings
- codex-plan r3 F1 [blocker] a tab inside one `type` action moves focus before the rest of that text => fixed
  ("Focus inside a batch": one `type` is judged as the pieces the encoder sends; cases in steps 5 and 7, the
  second with zero helper lines before the answer)
- codex-plan r3 F2 [blocker] `password_fields` was dropped by `_frame_content` at the MCP boundary => fixed
  (step 2 adds the key at `mcp.py:217-221` and to the OCR answer, and checks the agent-visible JSON)
- codex-plan r3 F3 [blocker] an answer could be lost between the dialog's phase write and the waiter's poll
  => fixed ("The answer slot": the file stays taken until its own waiter has read it, removal is id-checked
  under the lock; the paused-waiter case is in step 6)
- codex-plan r3 F4 [blocker] nothing identified the focused element across the question => fixed ("Which
  element": application and index path; the two-identical-fields case is in step 7)
- codex-plan r3 F5 the proposed `_ask-ui` command could not carry who answered => fixed ("Who answered":
  `--via`, `--key`, `--mods` as the grant dialog passes them, a lapse as `via: timeout`; positive audit fields
  asserted in step 6)
- codex-plan r3 F6 step 10 was light but its only check is a new test => fixed (tier is now standard)
- claude-diff r1: 6 findings
- claude-diff r1 F1 a decorated floating window or a window= capture may shift the box by the shadow margin while the result says hidden => fixed (tests/compositor/scenario.py)
- claude-diff r1 F2 a password field on a layer surface over an empty area is neither masked nor checked => deferred: #144 (step 10, PR 2, lists it under what is not covered in docs/usage.md)
- claude-diff r1 F3 a field that appears between the box read and the no-box capture is captured unmasked with result none => fixed (b78b00d)
- claude-diff r1 F4 the walk spends its node and time budget inside frames outside the capture area => fixed (b78b00d)
- claude-diff r1 F5 none also means the overlapping app exposed no tree => deferred: #144 (step 10, PR 2, says what none means in docs/usage.md)
- claude-diff r1 F6 a masked multi-monitor capture without max_size holds the whole PPM in memory => rejected: the MCP default max_size of 1280 keeps normal use small; the CLI caller asked for full size
- codex-pr r1: 1 finding
- codex-pr r1 F1 the walk lists every child of a wide frame before the 150 ms and node budget is checked => fixed (tests/test_capture_password.py)
- codex-diff r1: 6 findings
- codex-diff r1 F1 [blocker] held keys can outlive the helper that held them, so a question can be skipped => fixed (tests/test_risk_review.py)
- codex-diff r1 F2 [blocker] an unknown focus before and after a yes passes the same-element check => fixed (tests/test_risk_review.py)
- codex-diff r1 F3 a field replaced at the same index path looks unchanged => fixed (tests/test_risk_review.py)
- codex-diff r1 F4 the confirm baseline probe runs after the final element check => fixed (tests/test_risk_review.py)
- codex-diff r1 F5 a cancelled MCP request can still complete an a11y_act write => fixed (tests/test_risk_review.py)
- codex-diff r1 F6 doctor reports a failed IPC call as an old overlay => fixed (tests/test_confirmation_doctor.py)
- claude-diff r1: 8 findings
- claude-diff r1 F1 [blocker] Ctrl+M, Ctrl+J and modified Enter in a terminal, and Ctrl+D there, do not ask => fixed (tests/test_risk_input.py)
- claude-diff r1 F2 [blocker] typed text while a modifier is held is never checked, so a host bind can fire => fixed (tests/test_risk_input.py)
- claude-diff r1 F3 [blocker] close combos with extra modifiers (Ctrl+Shift+W, Ctrl+Shift+Q) and Ctrl+F4 do not ask => fixed (tests/test_risk_input.py)
- claude-diff r1 F4 [blocker] disguised names (zero-width, full-width, Cyrillic, accents, math letters) do not ask => fixed (tests/test_risk_words.py)
- claude-diff r1 F5 Space on a non-button control named Delete, and Enter on a link in a risky dialog, do not ask => rejected: the plan's rule names focused buttons; widening it is a follow-up, not a fix to this build
- claude-diff r1 F6 plain Delete asks on every press in a terminal or word processor => rejected: errs toward asking
- claude-diff r1 F7 the word tables miss some words and ask on some harmless ones => rejected: the approved spec copies Freefall's words; docs/usage.md lists what is not covered
- claude-diff r1 F8 guest case (c) would pass without the gate's focus wait => rejected: it proves the outcome the plan names; the wait itself is covered by the unit tests
