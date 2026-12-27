---
status: approved
issue: 144
intent: intent/2026-12-17-144-ask-before-risky.md
---

# Spec: Ask before Send, Delete or Pay, and never read a password field

## Design

Three parts: a local rule check, one more kind of request in the confirm dialog, and a password-field filter.
No model is called. The same input always gives the same answer.

### 1. The rules (`src/ai_mirror/risk.py`, new, pure)

- **Words.** Two tables: risk words and back-out words.
  - *Copied from freefall (MIT):* the English risk pattern, the back-out pattern, and the lists for Spanish,
    French, German, Portuguese, Russian, Arabic, Hindi, Chinese, Japanese and Korean (freefall
    `src/freefall/decide/local.py:22-93`). The file header names the copied constants. freefall's copyright
    line and the MIT permission text go in `NOTICE` as a new paragraph, after the wtype one.
  - *Written by us:* Norwegian and Polish, in the same file, marked as ours.
  - Latin and Cyrillic words match on word boundaries. The other scripts match as substrings, as in freefall.
  - More words only cause more questions. A word list never allows anything.
- **Name floor** (O1). `floor(names)` is true when the control's own name or description holds a risk word.
- **Dialog rule** (O3). Walk up from the control, at most 12 parents, to a node with role `dialog` or `alert`.
  Its text is its name plus its label children, capped at 500 characters. If that text holds a risk word, the
  press asks, unless the control's own name is a back-out word. A name that is itself risky ("Cancel
  subscription") still asks.
- **Input rules** (O5), checked over the whole batch before any line is sent:
  - a `type` action whose text has a line break asks, always (`src/ai_mirror/input.py:136-138`);
  - Enter, with Shift at most, asks when the focused element is a multi-line text field, a terminal, or
    unknown. It does not ask in a single-line field, unless that field's name holds a risk word or it is a
    password field;
  - Enter or Space on a focused button uses the name floor and the dialog rule;
    > 2026-12-25 (#182): Space also asks, by risky name, on menu items, check boxes, radio buttons and switches. The key
    > Space is refused when the focus may have moved earlier in the batch. Keypad Enter and line feed count as Enter.
  - delete: `SHIFT+DELETE` always asks; plain `DELETE` asks when the focus is not a text field;
  - close: `CTRL+W`, `CTRL+Q`, `ALT+F4`, and every Hyprland bind that closes a window or ends the session, read
    from the bind index (`src/ai_mirror/index.py:222-250`);
    > 2026-12-25 (#182): Hyprland's own list of shortcuts is read too, and the system and power menus ask. A list that cannot
    > be read counts as unknown, not as empty.
  - send: `CTRL+ENTER` and `ALT+S`.
  - Keys held by `modifiers`, `key_down` and `key_up` are followed through the batch, so a combo built in
    pieces is still seen. A key left down at the end of a batch is remembered until the grant ends.
    > 2026-12-25 (#182): `modifiers` accepts only Ctrl, Shift, Alt and Super. While another key is held from an earlier batch,
    > every batch must name its window. While Space or Enter is held, other keys are refused.
- **Password rule.** `set_text` on a password field, and `type` while a password field has focus, ask
  (decision 6).
- **What never asks:** reads, `focus`, pointer moves, scrolls and pixel clicks. Pixel clicks stay "documented,
  not covered" (decision 3).
  > 2026-12-25 (#182): a click or a scroll does ask when a Hyprland shortcut on it closes a window or ends the session.

### 2. The question (`src/ai_mirror/ask.py`, new; the dialog; the CLI)

It follows playback consent step for step (`src/ai_mirror/audio.py:93-130`).

**Where the check sits.**
- `a11y_act`: after `resolve` and the `expect` check (`src/ai_mirror/a11y.py:415-419`), before the first write
  (`:426`). The role, name and dialog text are read here even when observation is paused (`:420-425`). They are
  used for the decision and shown to the owner only; a paused agent gets none of them back.
- `input`: after `encode` (`src/ai_mirror/api.py:664`), before `control.run_batch` (`:667`). One question
  covers the whole batch and lists up to three reasons. Nothing of the batch is sent before the answer.
- Both run after `control.require_agent` (`src/ai_mirror/api.py:644`), so there is no question without a grant.

**Order of events.**
1. Release held virtual input first (`control.HELPER.cancel()`, as `audio.py:101-103`), so no key stays down
   under the dialog.
2. Under `locked('control')`: re-check the generation, refuse with `busy` if another ask or a playback request
   is pending, then write `ask.json` with the id, generation, instance, holder, role, name cut to 80
   characters, the reason, and a 30-second deadline (decision 2).
3. Poll every 50 ms. Each turn calls `require_agent(generation)`. If the owner revokes control, the kill
   switch fires, or Hyprland restarts, the wait ends with the usual `not_owner` and the action does not run.
4. Yes: delete the request, then check the target again (below), then act.
5. No, or 30 seconds without an answer: delete the request and raise a new error code, `declined`. The grant is
   kept (O2). `declined` joins the code list at `src/ai_mirror/mcp.py:475`.

**The grant while waiting.** The wait is at most 30 seconds and the idle limit is 600
(`src/ai_mirror/control.py:150-151`), so a wait cannot outlive a grant. A wait does not count as use. The
dialog's cancellation (`mcp.py:390-395`) ends the wait and removes the request.

**After a yes, check again.** The app may have changed while the owner read the question.
- `a11y_act`: resolve the node again. If its role or name differs from what the dialog showed, raise
  `stale_node` and do nothing.
- `input`: the dialog takes the keyboard. Wait up to 1 second for the target window to hold focus again, then
  let `run_batch` do its normal per-line target check (`control.py:1235-1242`). If focus does not come back, the
  existing `wrong_target` is raised and nothing is typed. The focused element is read again; if it changed, the
  batch is refused with `stale_node`.

**Unattended grants** (decision 1). A server started for unattended control (`mcp.py:390`, `:570`) never
shows the dialog. A risky action is refused at once with `declined`, and audited.

**The dialog.** `plugin/AgentConfirmDialog.qml` gets a third kind beside the grant and playback (`:22`,
`:32-36`). Title: "Let the agent do this?". Body: the role and name, shown as plain text, and the reason in
our words ("the button says Delete"). It answers through a private CLI entry, `_ask-ui confirm|deny <id>`,
beside `_audio-ui` (`src/ai_mirror/cli.py:169`). The entry checks, like `audio.ui` (`audio.py:56-79`), that the
request is pending, not expired, and belongs to the active grant. The first-second grace and the
deny-by-default keys are unchanged (`AgentConfirmDialog.qml:10-13`, `:41`). A grant request always wins the
dialog over an ask.

**No off switch, no "allow for this grant"** (decision 4).

**Audit** (O8). Three events through `control.audit` (`control.py:174-179`): `ask` (kind, rule, role),
`ask-confirmed` and `ask-denied`, the last two with the answerer fields the grant already records. Not logged:
typed text, and the control's name. *Spec decision, for the owner:* the name is left out because window and
control names carry private text, as `privacy.py:16-19` argues.

### 3. Password fields

- **a11y reads** (O6). In `_node` (`a11y.py:146-171`), a node with role `password text` gets no `text` and no
  `value`, and gains `"withheld": "password"`. `_read_back` (`:466`) skips text comparison for that role. This
  part is exact wherever the app reports the role.
- **Screenshots** (O7, best effort, decision 7).
  - Before a capture, collect the screen boxes of showing password fields in the windows inside the capture
    rectangle. The walk is bounded: 2000 nodes and 150 ms.
  - No box found: today's path, untouched (`control.py:1380`).
  - Boxes found: capture as PPM (as `ocr.py:106` already does), paint the boxes black in the raw bytes, read
    the boxes again and paint any that moved, then write the PNG with the standard library's `zlib`. No new
    dependency.
  - The same painter serves `ocr.read` (`ocr.py:106`) and `comparison_capture` (`control.py:1437-1456`).
  - The result carries `password_fields`: `"hidden"`, `"none"` or `"not_checked"`. It is `not_checked` when
    AT-SPI is off (no grant) or the walk ran out of budget.
  - *Spec decision, for the owner:* boxes are computed from window-relative extents plus the window's position
    from Hyprland, not from AT-SPI screen coordinates (`a11y.py:154`), which Wayland apps often report wrongly.
    An app whose box cannot be placed is `not_checked`, not guessed.
- The whole-window refusals in `privacy.py` stay as they are.

### 4. Docs (O9)

`docs/usage.md` and the README's safety section list what is covered and what is not: pixel clicks, custom
controls, apps silent to AT-SPI, Chromium pages without accessibility, and that all of this is a heuristic.

## Alternatives rejected

- **A model risk score.** Not repeatable; it also sends the screen to one more company.
- **A second dialog window.** Two prompts could be confused, and the grace and key rules would be duplicated.
- **Resolving pixel clicks to elements.** Decided against for this issue (decision 3).
- **Pillow or ImageMagick for the black boxes.** A new runtime dependency for forty lines of byte painting.
- **Fail closed on screenshots.** Decided against (decision 7); it would refuse most browser captures.
- **Asking per line of a batch.** Half-typed text under a dialog is worse than one question up front.
- **Reusing `not_confirmed`.** It already means "written but could not be read back" (`a11y.py:501-507`).

## Risks

- **p620 and razer (Hyprland, Omarchy shell).**
  - The dialog takes focus. If focus does not return, typing after a yes fails with `wrong_target`. This is
    the riskiest point; the compositor check must prove the round trip.
  - A running shell with an older plugin does not know the new request kind. The ask then lapses and denies.
    That is safe, but looks broken. `ai-mirror doctor` already reports a stale helper (#138); the plan must
    make the new kind part of that check.
  - Question fatigue: words like "post", "reply" and "remove" are common. The audit log shows how often it
    asks.
  - Password boxes may be misplaced on scaled monitors. razer has a different scale from p620.
- **Unattended hosts.** Risky actions are now refused. Flows that relied on them stop; that is the decision.
- **p510.** Not touched without the owner's OK.
- **All hosts.** The PPM path costs time on a 4K frame; it runs only when a password field is on screen.

## Verification

Unit tests arm `guard` (`tests/test_invariants.py:57`). "Red" names a run that must fail before the change.

- O1: `python3 -m unittest tests.test_risk_ask -v`: `a11y_act` click on a fake button named "Send" writes a
  pending ask and does not write until confirmed. Red: the same test on the parent commit (the click runs).
- O2: same file: deny and a 30-second lapse both raise `declined`, perform no write, and leave
  `control.read_state()` with the same generation and owner.
- O3: same file: OK under a dialog "Delete 12 files?" asks; Cancel under it does not; "Cancel subscription"
  does.
- O4: `python3 -m unittest tests.test_risk_words -v`: one risk word and one back-out word per language, all
  twelve; and near-misses that must not match ("postcard", "payload").
- O5: `python3 -m unittest tests.test_risk_input -v`: line break in typed text; Enter in multi-line, unknown
  and single-line search fields; each combo; a combo built with `key_down`. Red: the line-break case on the
  parent commit (the batch is sent).
- O6: `python3 -m unittest tests.test_a11y_password -v`: a fake `password text` node yields no `text` or
  `value` from `tree` and `find`. Red: on the parent commit the text is present.
- O7: `python3 -m unittest tests.test_capture_password -v`: the painter blacks the given boxes in a PPM and
  writes a valid PNG; `password_fields` takes each of its three values. Then `nix run .#compositor-check` with
  a GTK password entry on screen: the pixels inside its box are black.
- O8: `python3 -m unittest tests.test_audit -v`: the three events carry rule, role and answerer; no event holds
  the typed text or the control's name.
- O9: `python3 -m unittest tests.test_docs_limits -v` (new): `docs/usage.md` holds the "not covered" list and
  `NOTICE` holds freefall's copyright line.
- Ordering and grant (heavy): `tests.test_risk_ask` also covers revoke during the wait (`not_owner`, no write),
  a second ask while one is pending (`busy`), a changed node after yes (`stale_node`), and an unattended server
  (`declined`, no dialog). `nix run .#compositor-check` covers the focus round trip: yes, then the text
  arrives in the target window.
- Whole suite: `python3 -m unittest discover -s tests -v` and `nix flake check`.

## Decisions

Owner, 2026-12-17: every point this spec decided beyond the intent is accepted as written.
