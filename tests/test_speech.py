"""Speech stops with the grant. Fake children on real pipes: no sound, no desktop."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import threading
import time
import unittest
from unittest.mock import patch

sys.path[:0] = [str(Path(__file__).resolve().parents[1] / 'src'), str(Path(__file__).resolve().parent)]
from ai_mirror import api, cli, control, guard, mcp, speech
from test_invariants import Base, grant

RATE = 22050
SECOND = RATE * 2
ROOT = Path(__file__).resolve().parents[1]

# Another process, holding the same CLI grant, tries to speak.
RIVAL = '''
from unittest.mock import patch
from ai_mirror import control, guard, speech
guard.arm()
with patch.object(control, '_instance_running', lambda sig: True):
    try:
        speech.say('me too', %d)
    except control.MirrorError as exc:
        print(exc)
'''

# A fresh server process, because mcp.TOOLS is built at import. api.run is stubbed.
SERVER = '''
import json, sys
from unittest.mock import patch
from ai_mirror import control, guard, mcp
guard.arm()
seen = {'spec': 'speak' in mcp.SPECS, 'calls': [], 'errors': []}
def run(name, args, **settings):
    seen['calls'].append([name, args, settings.get('cancel') is cancel, settings['by']])
    return {'ok': True}
cancel = mcp.Cancellation()
for unattended in (None, ('/policy', 'test_sig')):
    protocol = mcp.Protocol(unattended=unattended)
    protocol.dispatch('initialize', {'protocolVersion': '2025-11-25'}, cancel)
    seen.setdefault('listed', []).append(
        'speak' in [tool['name'] for tool in protocol.dispatch('tools/list', {}, cancel)['tools']])
    with patch.object(mcp.api, 'run', run):
        for args in json.loads(sys.argv[1]):
            result = protocol.dispatch('tools/call', {'name': 'speak', 'arguments': args}, cancel)
            seen['errors'].append(result['isError'])
print(json.dumps(seen))
'''


class Child:
    """A process double: real non-blocking pipes on our side, a thread on the other."""

    def __init__(self, output=b'', *, drains=True, exits=True, status=0, stubborn=False, on_exit=None):
        self.far_in, near_in = os.pipe2(os.O_CLOEXEC)
        near_out, self.far_out = os.pipe2(os.O_CLOEXEC)
        for fd in (near_in, near_out):
            os.set_blocking(fd, False)
        self.stdin, self.stdout = open(near_in, 'wb', 0), open(near_out, 'rb', 0)
        self.output, self.drains, self.exits = output, drains, exits
        self.status, self.stubborn, self.on_exit = status, stubborn, on_exit
        self.received, self.returncode, self.signals = bytearray(), None, []
        self.ended, self.reaped = threading.Event(), None
        self.thread = threading.Thread(target=self.run, daemon=True)
        self.thread.start()

    def run(self):
        if not self.drains:
            return
        while data := os.read(self.far_in, 65536):
            self.received += data
        if not self.exits:
            return
        try:
            with open(self.far_out, 'wb', 0, closefd=False) as out:
                left = memoryview(self.output)
                while left:
                    left = left[out.write(left):]
        except BrokenPipeError:
            pass
        os.close(self.far_out)
        self.far_out = None
        if self.on_exit:
            self.on_exit()
        self.end(self.status)

    def end(self, status):
        if self.returncode is None:
            self.returncode = status
        self.ended.set()

    def poll(self):
        return self.returncode

    def terminate(self):
        self.signals.append('TERM')
        if not self.stubborn:
            self.end(-15)

    def kill(self):
        self.signals.append('KILL')
        self.end(-9)

    def wait(self, timeout=None):
        if not self.ended.wait(timeout):
            raise subprocess.TimeoutExpired('fake', timeout)
        self.reaped = time.perf_counter()
        return self.returncode

    def full(self):
        """Block until our side has filled the pipe this child does not drain."""
        end = time.perf_counter() + 5
        while time.perf_counter() < end:
            if not self.stdin.closed and not select.select([], [self.stdin], [], 0)[1]:
                return True
            time.sleep(0.005)
        return False

    def close(self):
        for stream in (self.stdin, self.stdout):
            stream.close()
        self.thread.join(5)
        for fd in (self.far_in, self.far_out):
            if fd is not None:
                os.close(fd)


class Speech(Base):
    def setUp(self):
        super().setUp()
        voice = control.root() / 'voice.onnx'
        Path(f'{voice}.json').write_text(json.dumps({'audio': {'sample_rate': RATE}}))
        self.enterContext(patch.dict(os.environ, {
            'AI_MIRROR_SPEECH': '1', 'AI_MIRROR_PIPER': '/fake/piper', 'AI_MIRROR_PIPER_VOICE': str(voice)}))
        speech._recent.clear()
        self.addCleanup(speech._recent.clear)
        self.spawned = []
        self.clock = 0.0
        real = time.monotonic
        self.enterContext(patch.object(time, 'monotonic', lambda: real() + self.clock))
        self.generation = grant()['generation']

    def children(self, *makers):
        """Stub the spawn: the nth child comes from the nth maker, made when it is spawned."""
        makers = iter(makers)

        def spawn(argv):
            child = next(makers)()
            self.addCleanup(child.close)
            self.spawned.append((argv, child))
            return child
        self.enterContext(patch.object(speech, '_spawn', spawn))

    def audit(self, *events):
        path = control.root() / 'audit.jsonl'
        lines = [json.loads(line) for line in path.read_text().splitlines()]
        return [line for line in lines if line['event'] in (events or ('speak', 'speak_end'))]

    def refused(self, code, text='hello', generation=None, cancel=None):
        with self.assertRaises(control.MirrorError) as caught:
            speech.say(text, self.generation if generation is None else generation, cancel)
        self.assertEqual(caught.exception.code, code, caught.exception)
        return str(caught.exception)

    def outcome(self, expected):
        self.assertEqual([line['outcome'] for line in self.audit('speak_end')], [expected])
        self.assertFalse(speech._path().exists())


class Refusals(Speech):
    def setUp(self):
        super().setUp()
        self.children()

    def test_bad_text_and_generation(self):
        for text in ('', 'x' * 301, 'a\nb', 'a\x7fb', 'a\ud800b', None, 7, b'hi'):
            with self.subTest(text=text), self.assertRaises(ValueError):
                speech.say(text, self.generation)
        for generation in (None, True, '1'):
            with self.subTest(generation=generation), self.assertRaises(ValueError):
                speech.say('hi', generation)
        self.assertEqual(self.spawned, [])

    def test_disabled_or_unconfigured(self):
        for name, value in (('AI_MIRROR_SPEECH', '0'), ('AI_MIRROR_SPEECH', ''), ('AI_MIRROR_PIPER', ''),
                            ('AI_MIRROR_PIPER_VOICE', ''), ('AI_MIRROR_PIPER_VOICE', '/missing.onnx')):
            with self.subTest(name=name, value=value), patch.dict(os.environ, {name: value}):
                self.refused('unavailable')
        with patch.dict(os.environ):
            del os.environ['AI_MIRROR_SPEECH']
            self.refused('unavailable')
        self.assertFalse(speech._path().exists())

    def test_without_the_callers_own_current_grant(self):
        self.refused('stale_generation', generation=self.generation - 1)
        with patch.object(control, 'SERVER', {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}):
            self.refused('not_owner')
        control.set_owner('off', 'human')
        self.refused('not_owner')
        self.assertEqual((self.spawned, self.audit()), ([], []))

    def test_already_cancelled(self):
        cancel = mcp.Cancellation()
        self.addCleanup(cancel.close)
        cancel.set()
        self.refused('cancelled', cancel=cancel)
        self.assertEqual(self.spawned, [])
        self.outcome('stopped')


class Speaking(Speech):
    def test_returns_after_the_player_exits(self):
        pcm = os.urandom(SECOND * 4)     # more than one pipe's worth
        seen = {}
        finish = threading.Event()

        def player():
            seen['audit'] = self.audit()
            seen['record'] = speech._load()
            return Child(on_exit=lambda: finish.wait(5))
        self.children(lambda: Child(pcm), player)
        threading.Timer(0.3, finish.set).start()
        before = time.perf_counter()
        with patch.object(control, 'atomic_write_json', wraps=control.atomic_write_json) as write:
            self.assertEqual(speech.say('x' * 299 + 'é', self.generation), {'ok': True})
        self.assertGreaterEqual(time.perf_counter() - before, 0.25)
        (synth_argv, synth), (play_argv, play) = self.spawned
        self.assertEqual(synth_argv, ['/fake/piper', '-m', os.environ['AI_MIRROR_PIPER_VOICE'], '--output-raw'])
        self.assertEqual(play_argv, ['pw-play', '--raw', '--rate', '22050', '--format', 's16', '--channels', '1', '-'])
        self.assertEqual(synth.received.decode(), 'x' * 299 + 'é\n')
        self.assertEqual(bytes(play.received), pcm)
        self.assertIn(speech._path(), [call.args[0] for call in write.call_args_list])
        record = seen['record']
        self.assertEqual((record['pid'], record['start'], record['generation'], record['instance'], record['holder']),
                         (os.getpid(), control.proc_start(os.getpid()), self.generation, 'test_sig', None))
        self.assertAlmostEqual(record['expires'], time.time() + 40, delta=5)
        self.assertEqual([(line['event'], line['text']) for line in seen['audit']], [('speak', 'x' * 299 + 'é')])
        self.outcome('done')

    def test_an_admitted_utterance_refreshes_the_idle_deadline(self):
        control._write({**control._load(), 'idle_deadline': control.monotonic() + 5})
        self.children(lambda: Child(b'\0' * 2), lambda: Child())
        speech.say('hi', self.generation)
        self.assertGreater(control._load()['idle_deadline'], control.monotonic() + 60)

    def test_thirty_seconds_exactly_and_one_sample_over(self):
        limit = SECOND * 30
        self.children(lambda: Child(bytes(limit)), Child, lambda: Child(bytes(limit + 2)))
        speech.say('long', self.generation)
        self.assertEqual(len(self.spawned[1][1].received), limit)
        self.assertIn('30 s', self.refused('unavailable'))
        self.assertEqual(len(self.spawned), 3)     # no second player
        self.assertEqual([line['outcome'] for line in self.audit('speak_end')], ['done', 'failed'])

    def test_failed_children(self):
        cases = {'synthesizer status': [lambda: Child(b'ab', status=1)],
                 'no audio': [Child],
                 'player status': [lambda: Child(b'ab'), lambda: Child(status=1)]}
        for name, makers in cases.items():
            with self.subTest(name):
                self.spawned.clear()
                self.children(*makers)
                self.refused('unavailable')
                self.assertEqual(len(self.spawned), len(makers))
                self.assertEqual(self.audit('speak_end')[-1]['outcome'], 'failed')
        with patch.object(speech, '_spawn', side_effect=FileNotFoundError('piper')):
            self.refused('unavailable')
        self.assertFalse(speech._path().exists())


class Stopping(Speech):
    def stalled(self, stop, code, cancel=None, **options):
        """Stop a call whose player has left a full pipe undrained; returns the player."""
        stopped = []

        def interrupt(player):
            if player.full():
                stopped.append(time.perf_counter())
                stop()

        def player():
            child = Child(drains=False, **options)
            thread = threading.Thread(target=interrupt, args=(child,), daemon=True)
            thread.start()
            self.addCleanup(thread.join, 5)
            return child
        self.children(lambda: Child(bytes(SECOND * 10)), player)
        self.refused(code, cancel=cancel)
        child = self.spawned[1][1]
        self.assertTrue(stopped, 'the player pipe never filled')
        self.outcome('stopped')
        return child, child.reaped - stopped[0]

    def test_cancel_fd_stops_a_player_that_does_not_drain(self):
        identity = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        self.enterContext(patch.object(control, 'SERVER', identity))
        self.generation = grant()['generation']
        cancel = mcp.Cancellation()
        self.addCleanup(cancel.close)
        child, took = self.stalled(cancel.set, 'cancelled', cancel)
        self.assertEqual(child.signals, ['TERM'])
        self.assertLess(took, 0.3)

    def test_revocation_stops_the_cli_which_has_no_cancel_fd(self):
        child, took = self.stalled(lambda: control.set_owner('off', 'human'), 'not_owner')
        self.assertEqual(child.signals, ['TERM'])
        self.assertLess(took, 0.3)

    def test_an_idle_expiry_stops_the_player_before_the_revocation_cleanup(self):
        seen = []
        real = control._finish_revocation

        def cleanup(*args, **kwargs):
            seen.append(list(self.spawned[-1][1].signals))     # what the player had been sent by then
            return real(*args, **kwargs)
        self.enterContext(patch.object(control, '_finish_revocation', cleanup))

        def expire():
            with control.locked('control'):
                control._write({**control._load(), 'idle_deadline': control.monotonic() - 1})
        child, took = self.stalled(expire, 'not_owner')
        self.assertEqual(seen[:1], [['TERM']])
        self.assertLess(took, 0.3)

    def test_a_child_that_ignores_terminate_is_killed(self):
        child, took = self.stalled(lambda: control.set_owner('off', 'human'), 'not_owner', stubborn=True)
        self.assertEqual(child.signals, ['TERM', 'KILL'])
        self.assertLess(took, 0.6)

    def test_revoked_during_synthesis(self):
        def synth():
            revoke = threading.Timer(0.1, control.set_owner, ('off', 'human'))
            self.addCleanup(revoke.join, 5)     # its revocation cleanup still writes after the refusal
            revoke.start()
            return Child(exits=False)
        self.children(synth)
        self.refused('not_owner')
        self.assertIsNotNone(self.spawned[0][1].reaped)
        self.outcome('stopped')

    def test_revoked_between_synthesis_and_playback(self):
        def synth():
            child = Child(b'ab')
            real = child.poll

            def poll():      # revoke once the loop has seen the exit, so only the check before the spawn is left
                status = real()
                if status == 0 and control.read_state()['owner'] == 'agent':
                    control.set_owner('off', 'human')
                return status
            child.poll = poll
            return child
        self.children(synth)
        self.refused('not_owner')
        self.assertEqual(len(self.spawned), 1)
        self.outcome('stopped')

    def test_silent_synthesizer_is_killed_at_eight_seconds(self):
        def synth():
            self.clock += 7.7
            return Child(exits=False)
        self.children(synth)
        before = time.perf_counter()
        self.refused('unavailable')
        self.assertGreater(time.perf_counter() - before, 0.2)     # not before the deadline
        self.assertLess(time.perf_counter() - before, 1)
        child = self.spawned[0][1]
        self.assertEqual(child.signals, ['TERM'])
        self.assertIsNotNone(child.reaped)
        self.outcome('failed')

    def test_player_that_never_exits_is_killed_two_seconds_past_the_audio(self):
        def player():
            child = Child(exits=False)
            real = child.poll

            def poll():
                if len(child.received) == SECOND and not self.clock:
                    self.clock = 2.7
                return real()
            child.poll = poll
            return child
        self.children(lambda: Child(bytes(SECOND)), player)
        before = time.perf_counter()
        self.refused('unavailable')
        self.assertGreater(time.perf_counter() - before, 0.2)
        self.assertLess(time.perf_counter() - before, 1)
        self.assertEqual(self.spawned[1][1].signals, ['TERM'])
        self.outcome('failed')


class Claims(Speech):
    def record(self, **fields):
        value = {'id': 'other', 'pid': os.getpid(), 'start': control.proc_start(os.getpid()),
                 'expires': time.time() + 20, 'deadline': control.monotonic() + 20, **fields}
        control.atomic_write_json(speech._path(), value)
        return value

    def test_a_second_process_is_busy_while_this_one_speaks(self):
        said = []

        def player():
            said.append(subprocess.run([sys.executable, '-c', RIVAL % self.generation], text=True,
                                       capture_output=True, timeout=20,
                                       env={**os.environ, 'PYTHONPATH': str(ROOT / 'src')}))
            return Child()
        self.children(lambda: Child(b'ab'), player)
        speech.say('first', self.generation)
        self.assertRegex(said[0].stdout, r'^busy: speech in progress; try again in \d+ s', said[0].stderr)
        self.assertEqual([line['text'] for line in self.audit('speak')], ['first'])
        self.outcome('done')

    def test_a_wall_clock_step_does_not_free_a_live_claim(self):
        self.children(lambda: Child(b'ab'), Child)
        self.record(expires=time.time() - 3600)      # the wall clock jumped; the monotonic deadline did not
        self.refused('busy')
        self.assertEqual(self.spawned, [])

    def test_the_record_says_playing_only_once_synthesis_is_done(self):
        phases = []

        def synth():
            phases.append(speech._load().get('phase'))
            return Child(b'ab')

        def player():
            phases.append(speech._load().get('phase'))
            return Child()
        self.children(synth, player)
        speech.say('hello', self.generation)
        self.assertEqual(phases, ['synthesizing', 'playing'])

    def test_live_record_is_kept_and_dead_or_expired_ones_replaced(self):
        other = subprocess.Popen(['sleep', '60'], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        self.children(*[lambda: Child(b'ab'), Child] * 2)
        live = self.record(pid=other.pid, start=control.proc_start(other.pid))
        self.assertIn('try again in 20 s', self.refused('busy'))
        self.assertEqual((speech._load(), self.spawned), (live, []))
        self.record(pid=other.pid, start=live['start'], deadline=control.monotonic() - 1)
        speech.say('expired', self.generation)
        self.record(pid=other.pid, start='1')      # the pid was reused
        speech.say('dead', self.generation)
        self.assertEqual(len(self.spawned), 4)

    def test_a_grant_handover_keeps_the_newer_record(self):
        newer = {}

        def hand_over():
            with control.locked('control'):     # the old call sees nothing until the newer record is there
                control.set_owner('off', 'human')
                newer.update(self.record(id='newer', generation=grant()['generation']))
        self.children(lambda: Child(b'ab'), lambda: Child(on_exit=hand_over, status=1))
        self.refused('stale_generation')
        self.assertEqual(speech._load(), newer)

    def test_eleventh_call_in_a_minute_is_busy(self):
        self.children(*[lambda: Child(b'ab'), Child] * 11)
        for _ in range(10):
            speech.say('hi', self.generation)
        self.assertRegex(self.refused('busy'), r'try again in \d+ s')
        self.assertEqual(len(self.spawned), 20)
        self.assertFalse(speech._path().exists())
        self.clock += 60
        speech.say('hi', self.generation)


class Spawn(Speech):
    def test_guard_stops_the_real_spawn(self):
        with patch.object(subprocess, 'Popen') as popen, self.assertRaises(guard.Blocked):
            speech.say('hello', self.generation)
        popen.assert_not_called()
        self.outcome('failed')

    def test_children_get_non_blocking_pipes_and_never_our_stdout(self):
        guard.disarm()     # the stdio wiring is the thing under test; the child only sleeps
        child = speech._spawn(['sleep', '60'])
        try:
            fds = [os.readlink(f'/proc/{child.pid}/fd/{fd}') for fd in (0, 1, 2)]
            self.assertEqual(fds[1], os.readlink(f'/proc/self/fd/{child.stdout.fileno()}'))
            self.assertEqual(fds[2], '/dev/null')
            self.assertFalse(os.get_blocking(child.stdin.fileno()) or os.get_blocking(child.stdout.fileno()))
        finally:
            speech._stop(child)
        self.assertEqual(child.returncode, -15)


class Wiring(Speech):
    def server(self, enabled, *calls):
        env = {**os.environ, 'PYTHONPATH': str(ROOT / 'src'), 'AI_MIRROR_SPEECH': enabled}
        done = subprocess.run([sys.executable, '-c', SERVER, json.dumps(calls)], text=True,
                              capture_output=True, timeout=20, env=env)
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def test_mcp_offers_speak_only_when_enabled(self):
        good = {'text': 'hi', 'generation': 3}
        for enabled in ('0', ''):
            with self.subTest(enabled=enabled):
                self.assertEqual(self.server(enabled, good), {
                    'spec': False, 'listed': [False, False], 'calls': [], 'errors': [True, True]})
        # The control grant is the consent, so an unattended connection has it too.
        self.assertEqual(self.server('1', good), {
            'spec': True, 'listed': [True, True], 'calls': [['speak', good, True, 'agent']] * 2,
            'errors': [False, False]})

    def test_mcp_rejects_bad_arguments_before_dispatch(self):
        bad = [{}, {'text': 'hi'}, {'generation': 3}, {'text': 7, 'generation': 3}, {'text': 'hi', 'generation': '3'},
               {'text': 'hi', 'generation': True}, {'text': 'hi', 'generation': 3, 'voice': 'x'}]
        seen = self.server('1', *bad)
        self.assertTrue(seen['spec'])
        self.assertEqual((seen['calls'], seen['errors']), ([], [True] * 2 * len(bad)))

    def test_api_gates_and_dispatches(self):
        with patch.object(speech, 'say', return_value={'ok': True}) as say:
            with self.assertRaises(ValueError):
                api.run('speak', {'text': 'hi'})
            self.assertEqual(api.run('speak', {'text': 'hi', 'generation': self.generation}), {'ok': True})
            say.assert_called_once_with('hi', self.generation, cancel=None)
            control.set_owner('off', 'human')
            with self.assertRaises(control.MirrorError) as caught:
                api.run('speak', {'text': 'hi', 'generation': control.read_state()['generation']})
        self.assertEqual(caught.exception.code, 'not_owner')
        say.assert_called_once()

    def test_cli(self):
        self.assertEqual(vars(cli.build_parser().parse_args(['speak', '--generation', '3', 'hi'])),
                         {'op': 'speak', 'generation': 3, 'text': 'hi'})
        with patch.object(api, 'run', return_value={'ok': True}) as run, patch('builtins.print'):
            self.assertEqual(cli.main(['speak', '--generation', '3', 'hi']), 0)
        run.assert_called_once_with('speak', {'generation': 3, 'text': 'hi'}, by='human')


if __name__ == '__main__':
    unittest.main()
