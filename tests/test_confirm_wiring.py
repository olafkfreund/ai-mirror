"""The confirm dialog's QML wiring (#48), checked as text.

A graphical compositor fixture verifies the visible dialog separately.
These checks cover the wiring behind #48: a request
that inherits the previous one's second, and a click that grants without the
pointer having moved. The rule itself is tested in test_confirm_keys.mjs.
"""
import json
from pathlib import Path
import re
import unittest

QML = (Path(__file__).resolve().parents[1] / 'plugin' / 'AgentConfirmDialog.qml').read_text()


def request_handler():
    """onRequestChanged, up to the window it guards."""
    return QML[QML.index('onRequestChanged:'):QML.index('PanelWindow {')]


class ConfirmWiring(unittest.TestCase):
    def test_every_new_request_gets_its_own_second(self):
        body = request_handler()
        new_id = body[body.index('request.id !== armedFor'):]
        self.assertIn('ready = false', new_id)
        self.assertIn('grace.restart()', new_id)

    def test_a_vanished_request_starts_over(self):
        body = request_handler()
        gone = body[:body.index('request.id !== armedFor')]
        for line in ('armedFor = ""', 'ready = false', 'grace.stop()'):
            self.assertIn(line, gone)

    def test_allow_click_needs_pointer_movement_and_nothing_else(self):
        self.assertIn('onClicked: if (root.pointerArmed) root.answer("confirm", "dialog-click")', QML)
        self.assertEqual(QML.count('root.answer("confirm"'), 1)

    def test_every_answer_says_how_it_was_given(self):
        calls = re.findall(r'root\.answer\(.*', QML)
        self.assertEqual(len(calls), 3)
        for call in calls:
            self.assertRegex(call, r'root\.answer\([^,]+, "dialog-')

    def test_keys_go_through_the_tested_rule(self):
        self.assertIn('ConfirmKeys.decide({ ready: root.ready }', QML)


PLUGIN = Path(__file__).resolve().parents[1] / 'plugin'


class OneDialog(unittest.TestCase):
    """#58: the shell makes one overlay, one bar widget per bar."""

    def test_widget_has_no_dialog(self):
        self.assertNotIn('AgentConfirmDialog', (PLUGIN / 'Widget.qml').read_text())

    def test_overlay_owns_exactly_one_dialog(self):
        self.assertEqual((PLUGIN / 'AgentOverlay.qml').read_text().count('AgentConfirmDialog {'), 1)
        for host in ('Overlay.qml', 'Standalone.qml'):
            with self.subTest(host=host):
                qml = (PLUGIN / host).read_text()
                self.assertEqual(qml.count('AgentOverlay {'), 1)
                self.assertNotIn('AgentConfirmDialog', qml)

    def test_ipc_reads_the_executable_used_by_the_dialog(self):
        command = (PLUGIN / 'AgentCommand.qml').read_text()
        overlay = (PLUGIN / 'AgentOverlay.qml').read_text()
        self.assertIn('readonly property string executable: "@ai-mirror@"', command)
        self.assertIn('process.command = [executable].concat(args)', command)
        self.assertIn('AgentCommand { id: dialogCommand }', overlay)
        self.assertRegex(overlay, r'AgentConfirmDialog\s*\{[^}]*command: dialogCommand')
        self.assertRegex(overlay, r'IpcHandler\s*\{\s*target: "ai-mirror"\s*'
                                  r'function confirmationExecutable\(\): string\s*'
                                  r'\{ return dialogCommand\.executable \}\s*'
                                  r'function confirmationKinds\(\): string \{ return "grant playback ask point" \}\s*\}')

    def test_policy_reservations_are_not_presented_for_manual_confirmation(self):
        overlay = (PLUGIN / 'AgentOverlay.qml').read_text()
        widget = (PLUGIN / 'Widget.qml').read_text()
        self.assertIn('controlState.request.authorization !== "remote-policy"', overlay)
        self.assertIn('request: root.pending ? root.controlState.request', overlay)
        self.assertIn('state.request.authorization !== "remote-policy"', widget)
        self.assertIn(': root.pending\n        ? "An agent is asking', widget)

    def test_manifest_declares_overlay(self):
        m = json.loads((PLUGIN / 'manifest.json').read_text())
        self.assertIn('overlay', m['kinds'])
        self.assertEqual(m['entryPoints']['overlay'], 'Overlay.qml')



class AskKind(unittest.TestCase):
    """#144: the third request kind, a yes or no before one risky action."""

    def test_an_ask_is_answered_through_its_own_private_command(self):
        answer = QML[QML.index('function answer('):QML.index('Timer { id: grace')]
        self.assertIn('typeof request.reason === "string"', QML)
        self.assertIn('asking ? "_ask-ui" : "control"', answer)
        self.assertIn('"--via", via', answer)
        self.assertIn('argv.push("--key", String(key), "--mods", String(mods))', answer)

    def test_the_ask_shows_role_name_and_reason_as_plain_text(self):
        self.assertIn('"Let the agent do this?"', QML)
        self.assertIn('root.request.role + ": " + root.request.name', QML)
        self.assertIn('root.request.reason', QML)
        # Every label is plain text, so a name like <b>Send</b> is shown as typed, never rendered.
        self.assertEqual(len(re.findall(r'^\s*Text \{', QML, re.M)), QML.count('textFormat: Text.PlainText'))
        self.assertNotIn('Text.RichText', QML)
        self.assertNotIn('Text.StyledText', QML)
        self.assertNotIn('Text.AutoText', QML)

    def test_deny_stays_the_default_for_an_ask(self):
        # One key handler and one grace timer serve all three kinds.
        dialog, card = QML.split('model: root.handoff ? Quickshell.screens : []')
        self.assertEqual(dialog.count('Keys.onPressed'), 1)
        self.assertEqual(card.count('Keys.onPressed'), 1)
        self.assertNotIn('_ask-ui', card)
        self.assertNotIn('root.answer(', card)
        self.assertEqual(QML.count('Timer { id: grace; interval: 1000'), 1)

    def test_the_overlay_watches_the_ask_file_and_a_grant_request_wins(self):
        overlay = (PLUGIN / 'AgentOverlay.qml').read_text()
        self.assertIn('"/ai-mirror/ask.json"', overlay)
        self.assertIn('ask.phase === "pending"', overlay)
        self.assertIn('ask.generation === controlState.generation', overlay)
        self.assertRegex(overlay, r'request: root\.pending \? root\.controlState\.request\s*'
                                  r': \(root\.currentAsk \? root\.ask\b')


class OverlayState(unittest.TestCase):
    def test_overlay_retries_until_the_state_file_exists(self):
        # A shell started before the first request has no state file to watch;
        # without the retry the dialog never appears (#58 review).
        overlay = (PLUGIN / 'AgentOverlay.qml').read_text()
        timer = overlay[overlay.index('Timer {'):]
        self.assertIn('running: root.controlState === null', timer)
        self.assertIn('file.reload()', timer)

if __name__ == '__main__':
    unittest.main()
