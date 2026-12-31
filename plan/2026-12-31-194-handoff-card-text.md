---
status: approved
issue: 194
tiers:
  1: "light — one line of text on the card and the same in three documents"
  2: "light — one picture, taken by the existing command"
reviewers:
  - codex (diff)   # the default diff review
files:
  - plan/2026-12-31-194-handoff-card-text.md
  - plugin/AgentConfirmDialog.qml
  - docs/usage.md
  - docs/announcement-5.2.0.md
  - README.md
  - assets/new-handoff.png
dependencies: []
---

# Plan: the handoff card says that you click it first

## Why

The card says "Press A to give control back", but it takes keys only after a click. A person who follows the text types into
the other window, and the agent keeps waiting.

## Proposed outcome

- **O1.** The card and the documents say to click the card first, and the text fits on the card.

## Design

Only the text changes: "To give control back, click here and press A. To end it, click here and press Esc". The click stays
necessary, because the person is typing in another window at that moment and an A there must not answer the card.
Rejected: giving the card the keyboard when it appears, for the same reason. Risk: a longer text; the card grows with it.

## Done when

| Outcome | Proven by | When |
|---|---|---|
| O1 the card and the documents say to click first | the picture from the test VM, no old text left, compositor-check | pre-merge |

## Steps

1. `plugin/AgentConfirmDialog.qml:215-216`, `docs/usage.md:705`, `docs/announcement-5.2.0.md:19`, `README.md:24`: the text →
   verify by `git grep "Press A"` and `nix run .#compositor-check`.
   Deps: none
   Traps: the invariants of the dialog's keys stay as they are
   Skills: none
2. `assets/new-handoff.png`: taken again with `--pictures` → verify by looking at it.
   Deps: 1
   Traps: run without the desktop's variables
   Skills: none

## Tests

`nix run .#compositor-check`, the unit tests, the checks of the plugin.

## Rollback

Revert the merge.

## Deviations

None yet.

## Evidence

- 1: dd4c093
- 2: f805cc0
- O1: `nix run .#compositor-check` → exit 0
- O1: `git grep "Press A" outside plan/ and spec/` → nothing
- O1: `nix build .#checks.x86_64-linux.unittest .#checks.x86_64-linux.guide .#plugin` → exit 0
- O1: `the picture taken in the test VM at dd4c093` → the whole text is on the card, in two lines

## Review triage

- codex-diff r1: 1 finding
- codex-diff r1 F1 the announcement still shows the picture of v5.2.0 with the old text => rejected: the post is about 5.2.0, whose card looks like that
