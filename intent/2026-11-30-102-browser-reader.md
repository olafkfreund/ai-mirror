---
status: approved
issue: 102
author: olafkfreund
---

# Intent for reading a selected browser tab

## Problem

Agents can read the visible viewport of a supported Herdr pane. Browser reading still depends on the accessibility tree or OCR. When a browser exposes an incomplete tree, OCR can lose links, labels, and exact text that the user can see.

## Proposed outcome

A user can let the current agent read the rendered text of one selected tab in a dedicated browser profile. The agent gets bounded text from that tab and a clear refusal when the tab or grant changes.

## Affected users and systems

ai-mirror MCP users working with a dedicated Chromium-compatible browser profile. The shipped Herdr reader continues to cover supported terminals.

## Constraints

- Scope the feature to a browser session started explicitly for this task and a user-selected tab. Existing personal profiles and unrelated tabs are outside scope.
- Require the active grant held by the requesting client before reading and before returning the result.
- Return bounded rendered text. Hidden DOM, form field values, cookies, storage, scripting, and browser writes are outside scope.
- Test with a synthetic page and verify that a changed tab or revoked grant prevents delivery.

## Open questions

- Can the supported browser configuration associate the selected tab with the ai-mirror target reliably? Resolve this in the spec with a disposable browser session.
