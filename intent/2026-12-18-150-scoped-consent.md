---
status: approved
issue: 150
author: olafkfreund
---

# Intent: consent scoped to one window or workspace

## Problem

When you approve a control request, the agent can drive the whole desktop:
every window on every workspace and monitor, the bar, the launcher and the
clipboard. Most requests are about one thing ("fill in this form", "rename
these files in the file manager"), but the grant covers everything. A
mis-aimed click, a stale coordinate or a confused agent can land in your
mail, a terminal or a chat, and the red frame around the whole screen says
nothing about where the agent is meant to be.

The gate already checks owner, holder, generation and compositor instance on
every action, and PR A (#151) hit-tests every pointer line. What the gate
cannot express is *where* the agent may act.

## Proposed outcome

- **O1.** An agent can ask for control of one window or one workspace instead of the whole desktop. The confirm dialog names the scope (the window's class, or the workspace number) before you press A.
- **O2.** While a scoped grant is held, pointer and keyboard input aimed anywhere outside the scope is refused with a distinct error, before anything is delivered. A click that would land on another window, a layer or another workspace counts as outside.
- **O3.** Under a scoped grant, `window` dispatches, `launch` and clipboard writes are refused unless the scope allows them; read-only tools see only the scope (screenshots, OCR and accessibility are limited to the scoped window or workspace).
- **O4.** The red frame borders only the scoped window or workspace, so you can see at a glance what the agent may touch.
- **O5.** If the scoped window closes, or moves to another workspace for a window scope, the grant ends (owner `off`) rather than following it somewhere unexpected.
- **O6.** A whole-desktop grant still works exactly as today, and the dialog says so.

## Affected users and systems

- Everyone who approves control requests: the dialog text changes, and the frame can be smaller than the screen.
- MCP agents: `control` gains an optional scope; some tools refuse more often under a scoped grant.
- `control.py` (grant record, gate checks), `api.py` (per-tool scope checks), `mcp.py` and `cli.py` (arguments), `host.py` (window and workspace lookups), the QML dialog and frame, the unattended SSH path, and the audit log.
- The compositor check scenario.

## Constraints

- The scope is part of the grant the human approved: it can never be widened without a new confirmation.
- Fail closed: if the scope cannot be resolved (window gone, geometry unknown, compositor restarted), refuse and end the grant.
- No change to the whole-desktop path's safety properties; the existing invariants in AGENTS.md all still hold.
- The frame stays a single always-mapped surface (#78): scoping changes only what it draws.
- No new dependencies.

## Open questions

1. Should a scoped window grant follow the window when *you* move it to another workspace, or end? This draft says end (O5).
2. Do workspace grants include windows opened later on that workspace (for example a file dialog the app opens)? Without them, most real tasks break; with them, a new window an agent launches elsewhere and moves in would count too.
3. Should `launch` be allowed under a workspace scope when the new window opens on that workspace?
4. Is a monitor scope (one whole output) also wanted, or only window and workspace?
