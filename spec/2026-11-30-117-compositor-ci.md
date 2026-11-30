---
status: approved
issue: 117
intent: intent/2026-11-30-117-compositor-ci.md
---

# Consent and input release under an isolated compositor

## Design

Add a separate integration check that runs the real packaged helper and plugin against a pinned Hyprland instance inside an ephemeral, isolated session. Use a dedicated runtime directory, Wayland socket, D-Bus session, and synthetic fixture app with observable focus, key down, key up, and received text. Run without host display or desktop-bus credentials. Start on x86_64 Linux with the existing Nix CI runner. Use a software-rendered virtual output and fail clearly if a fixture component cannot start.

Exercise the actual QML confirmation UI. Observe prompt, deny once, confirm a new request, check the visible control state, deliver key down and fixture text, then revoke during a bounded batch. Assert that late input is refused and the fixture sees release. Keep this check separate from fast Python and JavaScript tests. Capture relevant session logs on failure using synthetic data only.

## Alternatives rejected

Source-text assertions cannot demonstrate that QML maps or takes focus. Running tests against the developer's desktop would make CI unsafe and nonreproducible. A full fleet matrix is unnecessary for the first job.

## Risks

CI startup and software rendering can be flaky. Use readiness conditions and bounded waits rather than arbitrary delays. If the current runner cannot launch the pinned session, demonstrate the failure and validate an isolated runner before claiming the check works.

## Verification

Run the check repeatedly on a clean CI runner. Confirm an intentional fixture failure produces diagnostics and all processes are reaped after both success and failure. Exercise this check after #120 and apply its reusable layout fixture to #119.
