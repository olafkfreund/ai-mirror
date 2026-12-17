---
status: approved
issue: 144
author: olafkfreund
---

# Intent: Ask before Send, Delete or Pay, and never read a password field

## Problem

Once the owner grants control, every later action runs without another question.

- **No check before a risky press.** `a11y_act` presses whatever node it is given (`src/ai_mirror/a11y.py:401`).
  A click on "Send", "Delete" or "Pay" runs like a click on "Next".
- **Typed text can send.** The `input` tool turns a line break in typed text into the Enter key
  (`src/ai_mirror/input.py:136-138`). In a chat box that sends the message. Key combos that delete, close or
  send run the same way (`src/ai_mirror/input.py:142-144`).
- **Password fields are read like any other.** `_node` returns the text of every node that has a text interface
  (`src/ai_mirror/a11y.py:160-164`). It does not look at the role.
- **Privacy is per window, not per field.** `privacy.py` refuses whole windows by class and title
  (`src/ai_mirror/privacy.py:25-48`). A login form in an ordinary browser window is not refused, so its password
  box is in the screenshot (`src/ai_mirror/control.py:1337`).

The grant dialog already asks the owner one question per request, with deny as the default
(`plugin/AgentConfirmDialog.qml:7-14`). Playback sampling reuses it for a second kind of request
(`src/ai_mirror/audio.py:93`, `plugin/AgentConfirmDialog.qml:22`). Nothing uses it for a single risky action.

The review of freefall (MIT) showed a rule worth copying: a target whose own name is a risky word always asks,
whatever any score says. Its authors measured the same press on "Delete selected" scoring 0.93, 0.70 and 0.36,
and at 0.36 a report was deleted (freefall `src/freefall/safety/gate.py:1987-1992`).

## Proposed outcome

- **O1.** `a11y_act` on a control whose own name is a risky word (send, delete, pay, submit, sign in, …) waits
  for the owner's yes in the confirm dialog. The dialog shows the control's role and name.
- **O2.** No, or no answer in time, means the action does not run. The agent gets a refusal it can report, and
  keeps its grant.
- **O3.** A press on a button inside a dialog whose title or text is risky ("Delete 12 files?") asks too, unless
  the button backs out (Cancel, No, Close).
- **O4.** The risk words and the back-out words work in the agreed languages, not only English.
- **O5.** In `input`, typed text with a line break asks. So does Return in a multi-line text field or when the
  focused field is unknown, and so do the delete, close and send key combos. Return in a single-line search or
  address field does not ask.
- **O6.** `a11y_tree` and `a11y_find` never return the text or value of a password field. The row says the text
  was withheld.
- **O7.** A screenshot shows a black box over each password field whose position AT-SPI reports.
- **O8.** Every ask and its answer is in the audit log, with who answered. Typed text is not logged.
- **O9.** The docs say what is not covered, so nobody reads this as a guarantee.

## Affected users and systems

- **Owners** who grant desktop control on Hyprland: p620 first, razer through p620. p510 needs the owner's OK.
- **MCP clients.** Claude at Mechanic gets ai-mirror through the bridge
  (`nixi-nixarchy/bridge/trust-policy.js:328-335`). A refused action is a new error it must handle.
- **The shell plugin:** `plugin/AgentConfirmDialog.qml` gains a third kind of request.
- **Later:** the Omarchy adapter (nixi-nixarchy A3) should apply the same rules. Not in this issue.

## Constraints

- **Deny is the default** in every direction, as in the grant dialog: Escape, a lapsed request, a closed
  window, and any key typed in the first second (`plugin/AgentConfirmDialog.qml:10-13, 41`).
- **Reuse** the request path that playback consent uses (`src/ai_mirror/audio.py:93-100`). No second dialog.
- **Names beat scores.** No model call decides. The check is local and gives the same answer every time.
- **Reads never ask.** Only actions that press, type or send a key can open the dialog.
- **Text from the app is untrusted.** The dialog shows the control's name as data, cut to a fixed length.
- **Say it is a heuristic**, as `privacy.py` does (`src/ai_mirror/privacy.py:9-10`). It misses custom controls
  and apps that report nothing to AT-SPI.
- **Licence.** Word lists copied from freefall keep its MIT notice in `NOTICE`.
- **Tests** arm `guard` and never reach the real desktop (`src/ai_mirror/guard.py:1-14`). No new dependencies.
- **Unchanged:** the grant, its 10-minute idle limit, owner stop and the kill switch
  (`src/ai_mirror/control.py:150-151`).

## Open questions

1. **Unattended grants.** A remote policy can grant control with nobody at the desk
   (`src/ai_mirror/control.py:458-473`). Should a risky action then be refused, or run? Proposed: refused.
2. **Time to answer.** 15 seconds like playback consent (`src/ai_mirror/audio.py:14`), or 30 like the grant
   (`src/ai_mirror/control.py:150`)? Proposed: 30.
3. **Pixel clicks.** The issue says to document that raw `input` clicks are not covered. freefall looks up the
   element under the click. Do we stay with "documented, not covered"? Proposed: yes for this issue.
4. **An off switch.** freefall lets the user turn confirmations off. Proposed: no switch, and no "allow for the
   rest of this grant".
5. **Languages.** freefall's lists cover ten languages. Take all ten, or only English, Norwegian and Polish
   (Nixi's languages) plus the big European ones? More words only mean more questions. Norwegian is not in
   freefall's lists and must be written by us.
6. **Typing into a password field.** Refuse, ask, or allow (the agent writes but never reads)? Proposed: ask.
7. **Password boxes in screenshots.** Best effort (black out what AT-SPI reports) or fail closed (no screenshot
   when the focused field cannot be read)? freefall fails closed on macOS. Proposed: best effort, and say so.
   Chromium reports little to AT-SPI.
8. **Return in a terminal.** Typed text with a line break always asks under O5. Should a plain Return in a
   terminal window ask as well? Proposed: yes, as an unknown multi-line field.
9. **Sharing the word list.** Should the lists live where the A3 adapter can import them later? Proposed:
   decide in A3.

**Team plan (proposal).** Codex: the name matcher and the Return and key-combo rules (small, tricky logic).
agy: the password-field skip and the screenshot black-out, and the docs (independent of the rest). Manager: the
dialog request, the audit lines and the MCP wiring. A provider other than the implementer reviews each diff.

## Decisions

Owner, 2026-12-17: every open question above is settled as its "Proposed" answer. One change: risk and back-out words cover freefall's ten languages plus Norwegian and Polish, which we write ourselves (the companion speaks en, nb and pl).
