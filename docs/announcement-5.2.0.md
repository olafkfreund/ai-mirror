**ai-mirror 5.2.0 is out. It lets an AI agent use your real desktop, and you stop it with one key. This is what is new since 3.1.**

An agent asks for control and you answer in a dialog. While it works, a red frame surrounds the screen and the cursor says "Agent". **Super+Shift+Escape** takes control back at any moment.

![A dialog asks: Let an AI agent use this desktop? Deny or Allow](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-ask.png)

![A red frame around the screen, and a cursor labelled Agent](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-control.png)

## Added

**It asks before a risky action.** When the agent wants to press a button it recognizes as risky, such as Delete, Send or Pay, you get a second question. Without a yes from you, it is not done. (5.0)

![A dialog asks: Let the agent do this? button: Delete account](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-risky.png)

**Passwords are blacked out.** The agent gets a picture with a black box over each password field that ai-mirror finds. Windows it recognizes as private, such as password managers, are blacked out or not captured at all. (5.0)

![A form with a black box over the password](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-password.png)

**It hands over to you.** For a code, a CAPTCHA or a decision, the agent gives you the desktop and says what it needs. When you are done, click the card and press A, and it goes on. (5.0)

![A card says: The agent asks you to type the code from your phone](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-handoff.png)

**It numbers what can be clicked.** The agent can ask for a picture with a number on the fields and buttons it finds, and aim at "e5" instead of guessing a position. (5.0)

![A form with a number, e1 to e6, on fields and buttons](https://raw.githubusercontent.com/olafkfreund/ai-mirror/v5.2.0/assets/new-marks.png)

| Also new | What it does | Since |
| --- | --- | --- |
| Live preview | Shows the window the agent works in on another workspace. Needs Hyprland 0.57 | 5.0 |
| `watch` | Waits up to 30 minutes until something on the screen appears or goes away, such as a progress window | 5.1 |
| `point` | Shows you where something is, without clicking | 5.1 |
| `ocr` | Reads text in windows that accessibility cannot see | 4.0 |
| `confirm` | Checks that a key press or click had its effect | 4.0 |
| Plain Hyprland | Works without nixarchy | 4.0 |
| Sound, microphone, speech | The agent can listen or speak. Each is off until you turn it on | 4.0, 5.1 |
| A guide for agents | Installing, configuring and using it, in one file | 5.2 |

## Let your agent set it up

On nixarchy ai-mirror is already installed, and by default no agent is connected to it. This connects Claude Code, Codex and opencode, and also Pi if you have it enabled. Set it and rebuild:

```nix
programs.nixarchy.aiMirror.mcp = true;
```

On plain Hyprland with Home Manager, tell your agent:

```text
Install and configure https://github.com/olafkfreund/ai-mirror on this system. Follow its AGENTS.md.
```

Then, in a new session:

```text
Use ai-mirror for this. Read the guide that `ai-mirror --help` names first.
```

After an update, run `ai-mirror doctor`. If `confirmation_helper` says `mismatch`, the dialog is still the old one: on nixarchy run `omarchy-restart-shell`, on plain Hyprland restart `ai-mirror-overlay`.

## Before you try it

- **There is no sandbox.** While an agent has control, it can do what you can do. Turn it on for a task, watch it, and turn it off.
- **The question before a risky action is a heuristic.** It does not see a click at a position, for example. [What it does not cover](https://github.com/olafkfreund/ai-mirror/blob/v5.2.0/docs/usage.md#what-the-check-does-not-cover)
- **Blacking out passwords is best effort.** Some applications do not say where their password fields are, and the list of private windows is built in. [The limits](https://github.com/olafkfreund/ai-mirror/blob/v5.2.0/docs/usage.md#password-fields-in-captures)
- It needs Hyprland 0.56 or later on `x86_64`.

The pictures come from a test VM, and the data in them is invented.

The manual: [README](https://github.com/olafkfreund/ai-mirror/blob/v5.2.0/README.md) · [every tool](https://github.com/olafkfreund/ai-mirror/blob/v5.2.0/docs/usage.md) · [the guide for agents](https://github.com/olafkfreund/ai-mirror/blob/v5.2.0/AGENTS.md)
