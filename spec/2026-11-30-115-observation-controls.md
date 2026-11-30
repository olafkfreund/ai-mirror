---
status: approved
issue: 115
intent: intent/2026-11-30-115-observation-controls.md
---

# Visible and user-controlled desktop observations

## Design

Put observation visibility and permission checks at the shared MCP entry point. Include ordinary screenshots, comparisons, action follow-ups and embedded results in policy coverage. Fix the missing watching indicator for ordinary screenshot calls. Apply the choice at admission and again before returning already-captured content, so pausing discards pending results.

Provide separate modes for normal observation, grant-only observation, and paused observation. Use the shell and a human-only CLI command to set the local policy. Keep the normal mode as the upgrade default. In grant-only mode, use #120's holder and generation checks. Paused mode still allows tool discovery, basic status, control requests, and stop. It withholds pixels, OCR, accessibility content, clipboard contents, window titles and geometry, terminal contents, shell metadata, and other desktop-derived results, including fields returned alongside actions. Return an explicit observation error with completed actions so callers can avoid repeats. Keep existing per-tool restrictions such as the Herdr holder check in every mode.

## Alternatives rejected

A screenshot-only toggle leaves other content paths open. Treating pause as an input stop would couple independent user controls and require requesting the grant again after a brief pause.

## Risks

Agents that observe before asking for control must handle grant-only mode. Existing clients may depend on action response metadata and need documented redaction behavior. The observation toggle does not confine clients with an independent same-user shell.

## Verification

Cover every content-bearing MCP path with fixtures for all three modes. Assert that status and stop remain available, ordinary and attached captures light the indicator when allowed, and a pause during a read suppresses data without misreporting the action result.
