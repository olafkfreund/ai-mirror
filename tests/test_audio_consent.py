"""Playback consent is local, per request, and tied to the current grant."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import audio, control, mcp
from test_invariants import Base, grant


class AudioConsent(Base):
    def setUp(self):
        super().setUp()
        identity = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        server = patch.object(control, 'SERVER', identity)
        server.start()
        self.addCleanup(server.stop)
        self.generation = grant()['generation']

    def approve(self, _):
        request = audio._load()
        audio.ui('confirm', request['id'])
        audio.ui('visible', request['id'])

    def test_mcp_requires_human_answer_and_a_matching_mapped_overlay(self):
        with patch.object(audio, '_wait', self.approve), patch.object(audio, '_overlay_mapped', return_value=True):
            with audio.consent(2, self.generation) as request_id:
                self.assertEqual(audio._load()['seconds'], 2)
                audio.require_visible(request_id, self.generation)
                with patch.object(audio.os, 'getppid', return_value=os.getpid()):
                    with self.assertRaisesRegex(control.MirrorError, 'not associated'):
                        audio.ui('visible', request_id)
            self.assertEqual(audio._load(), {})

    def test_stale_overlay_visibility_aborts_capture(self):
        with patch.object(audio, '_wait', self.approve), patch.object(audio, '_overlay_mapped', return_value=True):
            with audio.consent(1, self.generation) as request_id:
                with patch.object(control, 'monotonic', return_value=audio._load()['visible_at'] + 2):
                    with self.assertRaisesRegex(control.MirrorError, 'indicator was lost'):
                        audio.require_visible(request_id, self.generation)

    def test_deny_and_revoke_discard_the_pending_request(self):
        def deny(_):
            audio.ui('deny', audio._load()['id'])

        for reply in (deny, lambda _: control.set_owner('off', 'human')):
            with self.subTest(reply=reply), patch.object(audio, '_wait', reply):
                with self.assertRaises(control.MirrorError):
                    with audio.consent(1, self.generation):
                        self.fail('unapproved audio recording')
                self.assertEqual(audio._load(), {})

    def test_cancellation_wakes_the_consent_wait(self):
        cancel = Mock()
        cancel.wait.side_effect = lambda _: setattr(cancel.check, 'side_effect',
                                                    control.MirrorError('cancelled', 'request cancelled'))
        with self.assertRaisesRegex(control.MirrorError, 'request cancelled'):
            with audio.consent(1, self.generation, cancel):
                self.fail('cancelled audio recording')
        self.assertEqual(audio._load(), {})

    def test_playback_is_refused_while_an_ask_is_pending(self):
        # Written by hand: the two request kinds share one dialog, so only one may wait (#144).
        state = control.read_state()
        path = control.root() / 'ask.json'
        control.atomic_write_json(path, {
            'id': 'ask', 'generation': self.generation, 'instance': state['instance'],
            'holder': state['held_by'], 'phase': 'pending', 'deadline': control.monotonic() + 30})
        before = path.read_text()
        with patch.object(audio, '_wait', lambda _: audio.ui('deny', audio._load()['id'])):
            with self.assertRaises(control.MirrorError) as caught:
                with audio.consent(1, self.generation):
                    self.fail('unapproved audio recording')
        self.assertEqual(caught.exception.code, 'busy', 'playback is refused while an ask is pending')
        self.assertEqual(audio._load(), {})
        self.assertEqual(path.read_text(), before)

    def test_an_ask_past_its_deadline_does_not_block_playback(self):
        path = control.root() / 'ask.json'
        control.atomic_write_json(path, {'id': 'old', 'phase': 'pending', 'deadline': control.monotonic() - 1})
        with patch.object(audio, '_wait', self.approve), patch.object(audio, '_overlay_mapped', return_value=True):
            with audio.consent(1, self.generation):
                pass
        self.assertFalse(path.exists())

    def test_overlay_confirmation_is_not_an_mcp_tool(self):
        result = mcp.call_tool('_audio-ui', {'action': 'confirm', 'id': 'fixture'})
        self.assertTrue(result['isError'])
        self.assertIn('Unknown tool', json.loads(result['content'][0]['text'])['message'])


if __name__ == '__main__':
    unittest.main()
