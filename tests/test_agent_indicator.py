"""The agent indicator (#78): cursor badge and frame, checked as text.

Both follow state.json and are display only. What matters here is what would
quietly break the gate: a frame that unmaps when idle maps at the grant, is
new to _refuse_new_surfaces, and refuses all typing.
"""
from pathlib import Path
import struct
import unittest

ROOT = Path(__file__).resolve().parents[1]
CURSOR = ROOT / 'cursor'
QML = (ROOT / 'plugin' / 'AgentOverlay.qml').read_text()


class AgentIndicator(unittest.TestCase):
    def test_active_indicators_follow_owner_for_every_authorization_source(self):
        self.assertIn('readonly property bool agent: controlState !== null && controlState.owner === "agent"\n', QML)
        widget = (ROOT / 'plugin' / 'Widget.qml').read_text()
        self.assertIn('readonly property bool on: state !== null && state.owner === "agent"\n', widget)
        self.assertIn('active: root.on', widget)

    def test_cursor_helper_receives_only_the_owner_mode(self):
        self.assertIn('["@ai-mirror-cursor@", runningMode]', QML)
        self.assertIn('next && next.owner === "agent" ? "agent" : "desktop"', QML)
        self.assertNotIn('Quickshell.env("XCURSOR_THEME")', QML)
        self.assertNotIn('dispatch', QML)

    def test_frame_stays_mapped_for_the_input_gate(self):
        frame = QML[QML.index('Variants {'):]
        # Also the model: a frame filtered by root.agent maps at the grant just like a visible: one.
        for line in ('model: Quickshell.screens\n', 'omarchy-ai-mirror-frame', 'mask: Region {}', 'WlrKeyboardFocus.None', 'WlrLayer.Top',
                     'border.width: root.agent ? 4 : 0'):
            self.assertIn(line, frame)
        window_settings = frame[:frame.index('Rectangle {')]
        self.assertNotIn('visible:', window_settings)
        self.assertIn('visible: root.audioRecording || root.speaking || (root.standaloneIndicator && root.agent)', frame)

    def test_speech_badge_follows_its_record_and_clears_on_the_clock(self):
        self.assertIn('"/ai-mirror/speech.json"', QML)
        timer = QML[QML.index('Timer', QML.index('id: speechFile')):]
        timer = timer[:timer.index('}\n  }') + 1]
        self.assertIn('running: root.agent\n', timer)
        self.assertNotIn('speech === null', timer[:timer.index('onTriggered')])
        self.assertIn('root.now = Date.now() / 1000', timer)
        # A crashed speaker leaves a valid record; only the clock clears the badge.
        self.assertIn('now < speech.expires', QML)
        self.assertIn('speech.phase === "playing"', QML)    # not while piper may still fail
        self.assertIn('speech.generation === controlState.generation', QML)
        self.assertIn('"Agent speaking"', QML)

    def test_recording_badge_names_its_source(self):
        for line in ('readonly property bool micRecording: audioRecording && audio.source === "microphone"\n',
                     'color: root.micRecording ? root.appearance.urgent : root.appearance.background\n',
                     'text: (root.micRecording ? "Recording microphone"\n',
                     ': root.audioRecording ? "Capturing desktop playback"\n',
                     ': root.speaking ? "Agent speaking" : "AI agent in control")\n',
                     '+ "  ·  " + root.killKey + " to stop"'):
            self.assertIn(line, QML)

    def test_consent_dialog_names_its_source(self):
        dialog = (ROOT / 'plugin' / 'AgentConfirmDialog.qml').read_text()
        for line in ('readonly property bool microphone: playback && request.source === "microphone"\n',
                     'root.microphone ? "Allow microphone recording?"', 'seconds from the microphone',
                     'It hears everyone in the room.', 'root.playback ? "Allow desktop playback capture?"',
                     '" seconds of desktop playback, including other apps and calls. "'):
            self.assertIn(line, dialog)

    def test_cursor_configs_point_at_images_that_hold_the_hotspot(self):
        cfgs = sorted(CURSOR.glob('*.cfg'))
        self.assertEqual(len(cfgs), 3)
        for cfg in cfgs:
            lines = cfg.read_text().splitlines()
            self.assertEqual(len(lines), 1, cfg)
            size, x, y, name = lines[0].split()
            self.assertEqual(size, '24')
            data = (CURSOR / name).read_bytes()
            w, h = struct.unpack('>II', data[16:24])
            self.assertLessEqual(w, 64)
            self.assertLessEqual(h, 40)
            self.assertLess(int(x), w)
            self.assertLess(int(y), h)

    def test_cursor_dir_has_no_symlinks(self):
        self.assertEqual([p for p in CURSOR.rglob('*') if p.is_symlink()], [])


if __name__ == '__main__':
    unittest.main()
