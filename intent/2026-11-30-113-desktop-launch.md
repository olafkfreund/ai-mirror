---
status: approved
issue: 113
author: olafkfreund
---

# Intent for make MCP app launches scoped and attributable

## Problem

The MCP app-launch interface accepts executable arguments. Its window confirmation can associate an unrelated newly opened window with the request.

## Proposed outcome

An agent can start an installed desktop application and gets an attributed window when the compositor provides enough evidence. Otherwise the result says the launch was issued and window identity is unverified.

## Affected users and systems

MCP clients, desktop application activation, and callers that use the returned window address.

## Constraints

Keep the CLI automation contract unless a spec explicitly changes it. Apply the current holder check before activation. Verify process reuse, app startup with no window, unrelated windows, and safe handling of the existing MCP API.

## Open questions

The spec should choose a migration for current MCP argv callers and determine which activation modes can provide reliable window attribution.
