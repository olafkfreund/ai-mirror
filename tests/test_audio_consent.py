"""Playback consent is local, per request, and tied to the current grant."""
import json
import os
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import audio, control, mcp, playback
from test_invariants import Base, grant

REAL_CAPTURE = playback.capture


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
        audio.ui('confirm', request['id'], request['source'])
        audio.ui('visible', request['id'], request['source'])

    def at_the_limit(self):
        # Whole seconds: with a fraction, rounding can put the exact limit just below itself (#192).
        request = audio._load() | {'visible_at': int(audio._load()['visible_at'])}
        control.atomic_write_json(audio._path(), request)
        return request['visible_at'] + audio.INDICATOR_TIMEOUT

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
                with patch.object(control, 'monotonic', return_value=self.at_the_limit()):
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


class MicrophoneListen(AudioConsent):
    """microphone_listen asks per request, names its source and never records unasked (#141)."""

    def setUp(self):
        super().setUp()
        specs = patch.dict(mcp.SPECS, {'microphone_listen': mcp.MICROPHONE})
        specs.start()
        self.addCleanup(specs.stop)
        mapped = patch.object(audio, '_overlay_mapped', return_value=True)
        mapped.start()
        self.addCleanup(mapped.stop)
        self.calls = []

        def capture(seconds, request_id, check, cancel, scope, source='playback'):
            self.calls.append(source)
            check()
            return b'RIFF-fixture', check

        stub = patch('ai_mirror.playback.capture', capture)
        stub.start()
        self.addCleanup(stub.stop)

    def call(self, **extra):
        return mcp._call_tool('microphone_listen', {'seconds': 1, 'generation': self.generation}, **extra)

    def code(self, result):
        self.assertTrue(result['isError'], result)
        return json.loads(result['content'][0]['text'])['code']

    def test_an_overlay_that_names_no_source_cannot_approve_or_show_the_microphone(self):
        # An overlay older than the microphone passes no source and would show a playback prompt (#141).
        refused = []

        def old_overlay(_):
            request_id = audio._load()['id']
            try:
                audio.ui('confirm', request_id)
            except control.MirrorError as exc:
                refused.append(str(exc))
            audio.ui('deny', request_id)

        with patch.object(audio, '_wait', old_overlay):
            self.assertTrue(self.call()['isError'])
        self.assertEqual(len(refused), 1)
        self.assertIn('did not show this audio source', refused[0])
        self.assertEqual(self.calls, [])
        self.assertEqual(audio._load(), {})

    def test_audio_only_after_the_human_confirms(self):
        seen = []

        def approve(_):
            seen.append(audio._load()['source'])
            self.approve(_)

        with patch.object(audio, '_wait', approve):
            result = self.call()
        self.assertFalse(result['isError'], result)
        self.assertEqual(result['content'][0]['type'], 'audio')
        self.assertEqual(seen[0], 'microphone')
        self.assertEqual(self.calls, ['microphone'])
        self.assertEqual(audio._load(), {})

    def test_deny_timeout_and_no_answer_return_no_audio(self):
        def deny(_):
            audio.ui('deny', audio._load()['id'])

        cases = {'deny': (deny, None),
                 'timeout': (lambda _: None, patch.object(audio, 'CONSENT_TIMEOUT', 0))}
        for label, (reply, extra) in cases.items():
            with self.subTest(label), patch.object(audio, '_wait', reply):
                if extra:
                    extra.start()
                try:
                    result = self.call()
                finally:
                    if extra:
                        extra.stop()
                self.assertEqual(self.code(result), 'not_owner')
                self.assertIn('microphone', json.loads(result['content'][0]['text'])['message'])
        self.assertEqual(self.calls, [])

    def test_unattended_sessions_are_refused_before_any_request(self):
        result = self.call(unattended=('policy', 'signature'))
        self.assertEqual(self.code(result), 'not_owner')
        self.assertEqual(audio._load(), {})
        self.assertFalse(audio._path().exists())
        self.assertEqual(self.calls, [])

    def test_revocation_mid_capture_returns_no_audio(self):
        def revoke(seconds, request_id, check, cancel, scope, source='playback'):
            control.set_owner('off', 'human')
            check()
            return b'RIFF-fixture', check

        with patch.object(audio, '_wait', self.approve), patch('ai_mirror.playback.capture', revoke):
            result = self.call()
        self.assertTrue(result['isError'])
        self.assertNotIn('audio', [c.get('type') for c in result['content']])

    def test_a_lost_indicator_gives_unavailable(self):
        def lose(seconds, request_id, check, cancel, scope, source='playback'):
            with patch.object(control, 'monotonic', return_value=self.at_the_limit()):
                check()
            return b'RIFF-fixture', check

        with patch.object(audio, '_wait', self.approve), patch('ai_mirror.playback.capture', lose):
            self.assertEqual(self.code(self.call()), 'unavailable')

    def test_real_capture_never_spawns_without_a_visible_approval(self):
        # O4: the real playback.capture behind the MCP dispatch, with the spawn seam watched.
        spawned = []

        def approve_hidden(_):
            if audio._load().get('phase') == 'pending':
                audio.ui('confirm', audio._load()['id'], 'microphone')

        def deny(_):
            audio.ui('deny', audio._load()['id'])

        for label, reply in {'deny': deny, 'timeout': lambda _: None, 'never visible': approve_hidden}.items():
            with (self.subTest(label), patch.object(audio, '_wait', reply),
                  patch.object(audio, 'CONSENT_TIMEOUT', {'deny': 5, 'timeout': 0}.get(label, 0.5)),
                  patch('ai_mirror.playback.capture', REAL_CAPTURE),
                  patch.object(playback, '_spawn', lambda *a, **k: spawned.append(a))):
                self.assertEqual(self.code(self.call()), 'not_owner')
        self.assertEqual(spawned, [])

if __name__ == '__main__':
    unittest.main()
