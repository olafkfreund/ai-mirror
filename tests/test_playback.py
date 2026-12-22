"""Private-pipe playback and MCP regressions with no sound hardware or desktop."""
from contextlib import ExitStack, contextmanager
import io
import json
import os
from pathlib import Path
import select
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
import wave

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import control, guard, mcp, playback

BYTES = 32000


def hx(value):
    return value.encode().hex()


def observer(directory, case):
    def emit(*rows):
        print('\n'.join(rows), flush=True)

    microphone = case.startswith('mic')
    source = 'fake-mic' if case == 'no-sink' or microphone and case != 'mic-default-sink' else 'sink'
    recorder_name = 'ai-mirror-microphone-fixture' if microphone else 'ai-mirror-playback-fixture'
    emit('A M 1', 'D 1 ' + hx(json.dumps({'name': source})), 'A N 2',
         f'N 2 102 {hx("sink")} {hx("Audio/Sink")} -', 'A P 3', f'P 3 103 {hx("2")} {hx("true")} o',
         'A N 6', f'N 6 106 {hx("fake-mic")} {hx("Audio/Source")} -',
         'A P 7', f'P 7 107 {hx("6")} {hx("true") if case == "mic-monitor" else "-"} o')
    if case == 'mic-duplicate':
        emit('A N 8', f'N 8 108 {hx("fake-mic")} {hx("Audio/Source")} -')
    linked = False
    while True:
        if not linked and (directory / 'pid').exists():
            pid = (directory / 'pid').read_text()
            if not pid:
                continue
            emit('A C 10', f'C 10 110 {hx(pid)}',
                 'A N 11', f'N 11 111 {hx(recorder_name)} {hx("Stream/Input/Audio")} {hx("10")}',
                 'A P 12', f'P 12 112 {hx("11")} - i',
                 'A L 13', 'L 13 113 6 7 11 12' if case == 'wrong-link' or microphone and case != 'mic-sink-monitor'
                 else 'L 13 113 2 3 11 12')
            (directory / 'linked').touch()
            linked = True
        if (directory / 'change').exists():
            if case == 'relink':
                emit('A L 18', 'R 18')
            elif case == 'switch':
                emit('D 1 ' + hx('{"name":"fake-mic"}'))
            elif case == 'mic-switch':
                emit('D 1 ' + hx('{"name":"other-mic"}'))
            else:
                emit('R 2')
            (directory / 'change').unlink()
        if select.select([sys.stdin], [], [], 0.01)[0]:
            command = os.read(sys.stdin.fileno(), 1)
            if not command:
                return
            assert command == b'S'
            emit('B')


def recorder(directory, case):
    while not (directory / 'linked').exists():
        time.sleep(0.005)
    if case in ('relink', 'switch', 'removed', 'silent'):
        if case != 'silent':
            (directory / 'change').touch()
        time.sleep(20)
    count = {'short': 1024, 'oversized': BYTES + 1}.get(case, BYTES)
    sys.stdout.buffer.write(b'\0' * count)
    sys.stdout.buffer.flush()


class CaptureTests(unittest.TestCase):
    def setUp(self):
        guard.arm()
        self.addCleanup(guard.disarm)
        runtime = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(runtime)
        self.children = []
        self.argv = None
        self.case = 'valid'

        def spawn(argv, *, observer=False):
            child = subprocess.Popen([sys.executable, __file__, 'observer' if observer else 'recorder',
                                      runtime, self.case], stdin=subprocess.PIPE if observer else subprocess.DEVNULL,
                                     stdout=subprocess.PIPE, stderr=subprocess.DEVNULL if observer else subprocess.PIPE,
                                     bufsize=0)
            self.children.append(child)
            if observer:
                self.observer_argv = argv
            else:
                self.argv = argv
                (self.directory / 'temp-pid').write_text(str(child.pid))
                (self.directory / 'temp-pid').rename(self.directory / 'pid')
            return child

        self.enterContext(patch.object(playback, '_spawn', side_effect=spawn))

    def sample(self, check=lambda: None, cancel=None):
        with ExitStack() as scope:
            wav, verify = playback.capture(1, 'fixture', check, cancel, scope)
            verify()
            return wav

    def microphone(self, case='mic'):
        self.case = case
        with ExitStack() as scope:
            wav, verify = playback.capture(1, 'fixture', lambda: None, None, scope, 'microphone')
            if case == 'mic-switch':
                (self.directory / 'change').touch()
            verify()
            return wav

    def assert_reaped(self):
        self.assertTrue(self.children)
        for child in self.children:
            self.assertIsNotNone(child.poll())
            self.assertTrue(child.stdout.closed)

    def test_verified_target_and_full_silent_sample(self):
        sample = self.sample()
        self.assertIn('pw-record', self.argv)
        args = self.argv
        self.assertEqual(args[args.index('--target') + 1], '102')
        self.assertEqual(args[args.index('--sample-count') + 1], '16000')
        properties = json.loads(args[args.index('--properties') + 1])
        for key in ('stream.capture.sink', 'node.dont-fallback', 'node.dont-reconnect', 'node.dont-move'):
            self.assertIs(properties[key], True)
        with wave.open(io.BytesIO(sample), 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()),
                             (1, 2, 16000, 16000))
            self.assertEqual(wav.readframes(16000), b'\0' * BYTES)
        self.assert_reaped()

    def test_never_falls_back_to_microphone(self):
        self.case = 'no-sink'
        with self.assertRaisesRegex(control.MirrorError, 'not a unique live Audio/Sink'):
            self.sample()
        self.assertIsNone(self.argv)
        self.assert_reaped()

    def test_wrong_link_fails(self):
        self.case = 'wrong-link'
        with self.assertRaisesRegex(control.MirrorError, 'other than the approved output'):
            self.sample()
        self.assert_reaped()

    def test_ephemeral_relink_fails_even_without_link_details(self):
        self.case = 'relink'
        with self.assertRaisesRegex(control.MirrorError, 'graph changed|link disappeared'):
            self.sample()
        self.assert_reaped()

    def test_selected_sink_change_fails(self):
        self.case = 'switch'
        with self.assertRaisesRegex(control.MirrorError, 'Default PipeWire output|sink changed'):
            self.sample()
        self.assert_reaped()

    def test_sink_removal_fails(self):
        self.case = 'removed'
        with self.assertRaisesRegex(control.MirrorError, 'graph changed|output'):
            self.sample()
        self.assert_reaped()

    def test_microphone_records_the_default_source(self):
        with wave.open(io.BytesIO(self.microphone()), 'rb') as wav:
            self.assertEqual((wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()),
                             (1, 2, 16000, 16000))
        self.assertEqual(self.observer_argv[1:], ['default.audio.source'])
        self.assertEqual(self.argv[self.argv.index('--target') + 1], '106')
        properties = json.loads(self.argv[self.argv.index('--properties') + 1])
        self.assertEqual(properties, {'node.name': 'ai-mirror-microphone-fixture', 'node.dont-fallback': True,
                                      'node.dont-reconnect': True, 'node.dont-move': True})
        self.assert_reaped()

    def test_microphone_refuses_any_other_link(self):
        for case, reason in (('mic-monitor', 'not from the approved input source'),
                             ('mic-sink-monitor', 'other than the approved input source')):
            with self.subTest(case=case):
                # Each fake graph signals through files, so it needs a clean directory.
                for name in ('pid', 'linked'):
                    (self.directory / name).unlink(missing_ok=True)
                with self.assertRaisesRegex(control.MirrorError, reason):
                    self.microphone(case)
                self.assert_reaped()

    def test_microphone_needs_one_live_default_source(self):
        for case in ('mic-duplicate', 'mic-default-sink'):
            with self.subTest(case=case):
                with self.assertRaisesRegex(control.MirrorError, 'not a unique live Audio/Source'):
                    self.microphone(case)
                self.assertIsNone(self.argv)
                self.assert_reaped()

    def test_microphone_change_before_delivery_fails(self):
        with self.assertRaisesRegex(control.MirrorError, 'input source'):
            self.microphone('mic-switch')
        self.assertIsNotNone(self.argv)
        self.assert_reaped()

    def test_short_read_fails(self):
        self.case = 'short'
        with self.assertRaisesRegex(control.MirrorError, 'short sample'):
            self.sample()
        self.assert_reaped()

    def test_oversized_read_fails(self):
        self.case = 'oversized'
        with self.assertRaisesRegex(control.MirrorError, 'byte limit'):
            self.sample()
        self.assert_reaped()

    def test_silent_capture_cancels_immediately(self):
        self.case = 'silent'
        cancel = mcp.Cancellation()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        try:
            start = time.monotonic()
            with self.assertRaisesRegex(control.MirrorError, 'cancelled'):
                self.sample(check=cancel.check, cancel=cancel)
            self.assertLess(time.monotonic() - start, 1.3)
        finally:
            timer.cancel()
            timer.join()
            cancel.close()
        self.assert_reaped()

    def test_stalled_read_fails_at_deadline(self):
        self.case = 'silent'
        with self.assertRaisesRegex(control.MirrorError, 'timed out'):
            self.sample()
        self.assert_reaped()



def stdio_fixture(directory, case):
    from ai_mirror import a11y, audio
    guard.arm()

    def marker(name):
        (directory / name).touch()

    @contextmanager
    def consent(seconds, generation, cancel, *source):
        marker('consent')
        try:
            if case == 'confirmation-wait':
                cancel.wait(3)
                cancel.check()
            yield 'fixture'
        finally:
            marker('closed')

    def visible(request_id, generation, cancel):
        cancel.check()

    def sample(seconds, request_id, check, cancel, scope, *source):
        marker('recording')
        if case == 'capture-wait':
            cancel.wait(3)
            cancel.check()

        def verify():
            if case == 'delivery-refuse':
                raise control.MirrorError('not_owner', 'revoked before delivery')
            check()

        return playback._wave(bytes(BYTES)), verify

    with (patch.object(audio, 'consent', consent), patch.object(audio, 'require_visible', visible),
          patch.object(playback, 'capture', sample), patch.object(mcp.host, 'resolve'),
          patch.object(mcp.events, 'start'), patch.object(mcp.atspi_events, 'start'), patch.object(a11y, 'release_bus')):
        return mcp.main()


class AudioStdio(unittest.TestCase):
    def start(self, case='okay', *, enabled=True, microphone=False):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.directory = Path(directory)
        env = {'XDG_RUNTIME_DIR': directory, 'AI_MIRROR_AUDIO': '1' if enabled else '0',
               'AI_MIRROR_MICROPHONE': '1' if microphone else '0'}
        process = subprocess.Popen([sys.executable, __file__, 'stdio', directory, case],
                                   env={**os.environ, **env}, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        self.process = process

        def cleanup():
            if process.poll() is None:
                process.kill()
            process.wait(timeout=5)
            for stream in (process.stdin, process.stdout, process.stderr):
                stream.close()

        self.addCleanup(cleanup)

    def send(self, method, params=None, *, identifier=None):
        payload = {'jsonrpc': '2.0', 'method': method, 'params': params or {}}
        if identifier is not None:
            payload['id'] = identifier
        self.process.stdin.write(json.dumps(payload).encode() + b'\n')
        self.process.stdin.flush()

    def receive(self):
        self.assertTrue(select.select([self.process.stdout], [], [], 4)[0])
        return json.loads(self.process.stdout.readline())

    def init(self, version='2025-11-25'):
        self.send('initialize', {'protocolVersion': version}, identifier=1)
        self.assertEqual(self.receive()['result']['protocolVersion'], version)

    def call_audio(self, seconds=1, name='audio_listen'):
        self.send('tools/call', {'name': name, 'arguments': {'seconds': seconds, 'generation': 4}},
                  identifier=2)

    def wait_for(self, marker):
        deadline = time.monotonic() + 3
        while not (self.directory / marker).exists() and time.monotonic() < deadline:
            time.sleep(0.01)
        self.assertTrue((self.directory / marker).exists())

    def close(self):
        self.process.stdin.close()
        self.assertEqual(self.process.wait(timeout=3), 0)
        self.assertEqual(self.process.stdout.read(), b'')
        self.assertEqual(self.process.stderr.read(), b'')

    def test_default_discovery_omits_capture(self):
        self.start(enabled=False)
        self.init()
        self.send('tools/list', identifier=3)
        self.assertNotIn('audio_listen', {entry['name'] for entry in self.receive()['result']['tools']})
        self.close()

    def test_legacy_revision_without_audio_omits_tool(self):
        self.start()
        self.init('2024-11-05')
        self.send('tools/list', identifier=3)
        self.assertNotIn('audio_listen', {entry['name'] for entry in self.receive()['result']['tools']})
        self.call_audio()
        self.assertEqual(self.receive()['error']['code'], -32602)
        self.assertFalse((self.directory / 'consent').exists())
        self.close()

    def test_opt_in_discovery_and_invalid_args_precede_consent(self):
        self.start()
        self.init()
        self.send('tools/list', identifier=3)
        self.assertIn('audio_listen', {entry['name'] for entry in self.receive()['result']['tools']})
        self.call_audio(True)
        self.assertTrue(self.receive()['result']['isError'])
        self.assertFalse((self.directory / 'consent').exists())
        self.close()

    def test_audio_result_is_valid_wav(self):
        import base64
        self.start()
        self.init()
        self.call_audio()
        result = self.receive()['result']
        self.assertFalse(result['isError'])
        media = result['content'][0]
        self.assertEqual((media['type'], media['mimeType']), ('audio', 'audio/wav'))
        with wave.open(io.BytesIO(base64.b64decode(media['data'])), 'rb') as wav:
            self.assertEqual(wav.getnframes(), 16000)
        self.wait_for('closed')
        self.close()

    def test_revoke_at_delivery_discards_audio(self):
        self.start('delivery-refuse')
        self.init()
        self.call_audio()
        result = self.receive()['result']
        self.assertTrue(result['isError'])
        self.assertEqual([item['type'] for item in result['content']], ['text'])
        self.wait_for('closed')
        self.close()

    def test_microphone_revoked_at_delivery_sends_no_audio(self):
        self.start('delivery-refuse', microphone=True)
        self.init()
        self.call_audio(name='microphone_listen')
        result = self.receive()['result']
        self.assertTrue(result['isError'])
        self.assertEqual([item['type'] for item in result['content']], ['text'])
        self.wait_for('closed')
        self.close()

    def test_microphone_absent_from_legacy_revision_and_refused(self):
        self.start(microphone=True)
        self.init('2024-11-05')
        self.send('tools/list', identifier=3)
        self.assertNotIn('microphone_listen', {entry['name'] for entry in self.receive()['result']['tools']})
        self.call_audio(name='microphone_listen')
        self.assertEqual(self.receive()['error']['code'], -32602)
        self.assertFalse((self.directory / 'consent').exists())
        self.close()

    def test_microphone_is_opt_in_separately_from_playback(self):
        for microphone in (False, True):
            with self.subTest(microphone=microphone):
                self.start(microphone=microphone)
                self.init()
                self.send('tools/list', identifier=3)
                names = {entry['name'] for entry in self.receive()['result']['tools']}
                self.assertIn('audio_listen', names)
                self.assertEqual('microphone_listen' in names, microphone)
                self.close()

    def test_notification_cancels_while_consent_pending(self):
        self.start('confirmation-wait')
        self.init()
        self.call_audio()
        self.wait_for('consent')
        self.send('notifications/cancelled', {'requestId': 2})
        self.wait_for('closed')
        self.assertFalse((self.directory / 'recording').exists())
        self.close()

    def test_kill_switch_cancels_silent_capture(self):
        self.start('capture-wait')
        self.init()
        self.call_audio()
        self.wait_for('recording')
        self.process.send_signal(signal.SIGUSR1)
        result = self.receive()['result']
        self.assertTrue(result['isError'])
        self.assertEqual([item['type'] for item in result['content']], ['text'])
        self.wait_for('closed')
        self.close()

    def test_eof_cancels_while_capture_is_silent(self):
        self.start('capture-wait')
        self.init()
        self.call_audio()
        self.wait_for('recording')
        self.close()
        self.wait_for('closed')



def pipewire_fixture(case):
    """Run with the private Pulse-free graph from check_playback.sh."""
    original_wait = playback.Graph.wait
    original_spawn = playback._spawn
    microphone = case.startswith('microphone')
    relinked = False

    def spawn(argv, *, observer=False):
        # Aim the real recorder at the sink monitor while the microphone is the approved node.
        if case == 'microphone-monitor' and not observer:
            objects = json.loads(subprocess.check_output(['pw-dump'], timeout=2))
            serial = next(row['info']['props']['object.serial'] for row in objects
                          if row.get('info', {}).get('props', {}).get('node.name') == 'aim-fixture')
            argv = list(argv)
            argv[argv.index('--target') + 1] = str(serial)
            position = argv.index('--properties') + 1
            argv[position] = json.dumps({**json.loads(argv[position]), 'stream.capture.sink': True})
        return original_spawn(argv, observer=observer)

    def watch(graph, check, cancel, deadline, *streams):
        nonlocal relinked
        if graph.links and not relinked and case == 'brief-relink':
            microphone = next(ident for ident, (kind, info) in graph.objects.items()
                              if kind == 'N' and info and info[1] == 'aim-fake-mic')
            source = next(ident for ident, (kind, info) in graph.objects.items()
                          if kind == 'P' and info and info[1] == microphone and info[3] == 'o')
            dest = next(iter(graph.links.values()))[4]
            subprocess.run(['pw-link', str(source), str(dest)], check=True, timeout=1)
            subprocess.run(['pw-link', '-d', str(source), str(dest)], check=True, timeout=1)
            relinked = True
        return original_wait(graph, check, cancel, deadline, *streams)

    if case == 'missing':
        objects = json.loads(subprocess.check_output(['pw-dump'], timeout=2))
        sink = next(row['id'] for row in objects if row.get('info', {}).get('props', {}).get('node.name') == 'aim-fixture')
        subprocess.run(['pw-cli', 'destroy', str(sink)], timeout=2, check=True)
        subprocess.run(['pw-metadata', '-n', 'default', '0', 'default.audio.sink',
                        '{"name":"aim-fake-mic"}', 'Spa:String:JSON'],
                       check=True, timeout=2, stdout=subprocess.DEVNULL)
    try:
        for tries_left in reversed(range(20)):
            try:
                with (patch.object(playback.Graph, 'wait', watch), patch.object(playback, '_spawn', spawn),
                      ExitStack() as scope):
                    sample, verify = playback.capture(1, 'isolated', lambda: None, None, scope,
                                                      *(('microphone',) if microphone else ()))
                    verify()
                break
            except control.MirrorError as exc:
                # WirePlumber can briefly unset a default while nodes settle. 'missing' tests that refusal.
                if (case == 'missing' or relinked or not tries_left
                        or 'Could not verify the default' not in str(exc)):
                    raise
                time.sleep(0.1)
        assert case in ('positive', 'microphone'), f'{case} returned audio'
        with wave.open(io.BytesIO(sample), 'rb') as wav:
            assert (wav.getnchannels(), wav.getsampwidth(), wav.getframerate(), wav.getnframes()) == (1, 2, 16000, 16000)
            import struct
            assert max(struct.unpack('<16000h', wav.readframes(16000))) > 1500
        print(f'{case}: verified 16000 mono samples of the synthetic tone')
    except control.MirrorError as exc:
        if case in ('positive', 'microphone'):
            raise
        if case == 'microphone-monitor':
            assert 'other than the approved input source' in str(exc), exc
            print(f'{case}: rejected without audio, {exc}')
            return
        if case == 'brief-relink':
            # PipeWire can remove the brief link before the observer binds it.
            assert relinked and ('link' in str(exc).lower()
                                 or str(exc) == 'unavailable: PipeWire observer lost synchronization'), exc
        else:
            assert 'output sink' in str(exc).lower() or 'audio/sink' in str(exc).lower(), exc
        print(f'{case}: rejected without audio, {exc}')


if __name__ == '__main__':
    if len(sys.argv) == 4 and sys.argv[1] in ('observer', 'recorder'):
        (observer if sys.argv[1] == 'observer' else recorder)(Path(sys.argv[2]), sys.argv[3])
    elif len(sys.argv) == 3 and sys.argv[1] == 'pipewire':
        assert os.environ.get('AI_MIRROR_TEST_PIPEWIRE') == 'isolated'
        pipewire_fixture(sys.argv[2])
    elif len(sys.argv) == 4 and sys.argv[1] == 'stdio':
        raise SystemExit(stdio_fixture(Path(sys.argv[2]), sys.argv[3]))
    else:
        unittest.main()
