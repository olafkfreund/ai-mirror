---
status: draft
issue: 102
spec: spec/2026-11-30-102-browser-reader.md
coders:
  1: "codex — prove browser identity in the disposable fixture first"
  2: "codex — add the fixed extension read and local bridge"
  3: "codex — filter viewport text and enforce the local grant"
  4: "agy — verify the disposable browser workflow and document coverage"
reviewers:
  - "agy (plan) — check the plan against the approved outcome and testable failure paths"
  - "agy (diff) — independently check implementation and regressions"
---

# Read visible text from one explicitly selected tab

Add a narrowly scoped optional browser reader for a dedicated Chromium-compatible profile. A user arms one tab through an extension with temporary activeTab permission. The tool reads bounded rendered viewport text under a current caller-owned grant and observation policy. It excludes other tabs, profiles, hidden/clipped content, editable values and browser internals. There is no endpoint or tab selector in MCP. Existing Herdr behavior stays in place. Requires #120 and #115.

Source line references are from reviewed upstream `e012995`.

## Steps

1. **Prove browser identity in the disposable fixture first.** Keep the production bridge conditional on a proof with a temporary Chromium profile and a pinned extension/native host fixture. A headless synthetic page has loaded successfully in a private profile, but this does not verify native messaging, tab activation or compositor window identity. Prove that the selected tab and document, bridge connection, dedicated profile process and current visible Hyprland window can be paired without trusting page strings or the apparent window title. Exercise same-origin navigation, another tab and another profile during this proof. Record the evidence and stop for plan revision if the native messaging design cannot prove the binding. See Chrome activeTab and native messaging documentation linked in the approved design and references below.
2. **Add the fixed extension read and local bridge.** After the proof, add the extension and host manifest under browser/ and a bounded native host under src/ai_mirror/browser.py. Install only for the explicitly opted-in profile in the Home Manager section of flake.nix (line 98). The extension has temporary activeTab plus the permissions needed for its fixed reader and native messaging, with no broad host permissions or externally callable browser API. Require user activation, retain one armed document at a time, and disarm on navigation, close or ambiguous focus. Bind the local native-messaging handshake to the enrolled extension and dedicated profile. Keep the bridge private and accept one fixed read request with strict framing and time/byte limits. Do not expose an agent-supplied script or DevTools port.
3. **Filter viewport text and enforce the local grant.** In the browser extension, collect text from visible top-level text nodes only. Exclude editable nodes and values, clipped/hidden text, text with unprovable occlusion, privileged pages, and frames in the first delivery. Use the disposable fixture to prove the conservative visibility filter. In mcp.py tool registration and call_tool (lines 48 and 266) and api.py at the Herdr-adjacent read dispatch (line 289), add browser_read with generation and no caller-controlled target. Apply #120 and #115 before contacting the bridge and before returning the result. Verify the browser session, document, active tab, visible compositor window and revision before and after reading. Cap UTF-8 output at 64 KiB with a truncation flag. Treat all returned text as data and leave no content cache or file. Expose only the approved opt-in MCP interface and document the exception to the CLI tool rule.
4. **Verify the disposable browser workflow and document coverage.** Add tests/test_browser_read.py and an isolated Chromium fixture with a dedicated runtime and synthetic HTML. Use the real extension gesture and bridge for acceptance. Test editable values, hidden and cropped content, unarmed tabs, privileged pages, another profile, navigation and tab changes while reading, foreign or revoked grants, pause, and output length. Document explicit setup, limitations, and OCR fallback in docs/usage.md and the README. Keep Herdr and personal browser profiles outside the changes.

## Tests

Run the Python suite and nix flake check, then the isolated Chromium proof and full fixture. Report unsupported visibility or identity cases as refusals. Verify disabled discovery and unchanged terminal_read behavior.

## Rollback

Disable the optional integration and remove its dedicated fixture profile enrollment. Revert extension, package wiring and MCP tool together. No browser text state requires migration.

## References

[Chromium activeTab](https://developer.chrome.com/docs/extensions/develop/concepts/activeTab) · [Native messaging](https://developer.chrome.com/docs/extensions/develop/concepts/native-messaging)
