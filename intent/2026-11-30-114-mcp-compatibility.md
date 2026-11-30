---
status: approved
issue: 114
author: olafkfreund
---

# Intent for verify stdio MCP compatibility across supported client revisions

## Problem

The server implements the older stdio handshake. Client support is advertised more broadly than the current tests establish.

## Proposed outcome

Automated stdio tests verify at least one handshake-era client and the 2026-07-28 protocol revision. Supported client configurations and known limits are documented.

## Affected users and systems

The MCP transport, desktop tool response schemas, and supported client configurations.

## Constraints

Preserve existing handshake clients and stdio framing. Cover negotiation, schema validation, tool errors, and mixed image and text results using synthetic tools or fixtures.

## Open questions

Choose between a small protocol update and using a maintained SDK after comparing behavior and dependency cost.
