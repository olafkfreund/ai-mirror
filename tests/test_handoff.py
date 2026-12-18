"""Human handoffs keep one grant alive across three input generations."""
import json
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from pathlib import Path
from unittest.mock import patch

from test_invariants import Base, FakeHelper, grant
from ai_mirror import api, cli, control, events, host, mcp, wait


signal_helpers = control.signal_helpers


class Handoff(Base):
    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(host, 'layers', return_value=[]))
        self.enterContext(patch.object(host, 'windows', return_value=[]))
        self.enterContext(patch.object(control, 'SERVER', {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}))
        self.signals = self.enterContext(patch.object(control, 'signal_helpers'))
        self.clock = self.enterContext(patch.object(control, 'monotonic', return_value=1000))
        self.granted = grant()

    def pause(self, **kwargs):
        return control.set_owner('handoff', 'agent', reason='<b>Please type</b>', **kwargs)

    def resume(self, id):
        return api.run('control', dict(mode='resume', id=id), by='human')

    def test_live_helpers_release_without_cancelling_handoff(self):
        helper = FakeHelper()
        helper.generation = self.granted['generation']
        helper.cmd('K 30 1')
        peer = os.getppid()
        for pid in (os.getpid(), peer):
            record = dict(pid=pid, start=control.proc_start(pid), holder=control.SERVER,
                          instance=self.granted['instance'], generation=helper.generation)
            control.atomic_write_json(control.root() / 'input.d' / f'{pid}.json', record)
        sent = []
        cancel = mcp.Cancellation()
        self.addCleanup(cancel.close)
        def send(fd, sig):
            pid = int(next(line.split()[1] for line in Path(f'/proc/self/fdinfo/{fd}').read_text().splitlines()
                           if line.startswith('Pid:')))
            sent.append((pid, sig, control._load()['owner'], 'control' in control._LOCKS.held))
            if pid == os.getpid():
                cancel.set()
        with patch.object(control, 'signal_helpers', signal_helpers), patch.object(control, 'HELPER', helper), \
                patch.object(control.signal, 'pidfd_send_signal', side_effect=send):
            reply = mcp.call_tool('control', {'mode': 'handoff'}, cancel=cancel)
        self.assertFalse(reply['isError'], reply)
        self.assertEqual(json.loads(reply['content'][0]['text'])['owner'], 'handoff')
        self.assertFalse(cancel.is_set())
        self.assertEqual(helper.sent, ['K 30 1', 'C'])
        self.assertEqual(sent, [(peer, control.signal.SIGUSR1, 'handoff', False)])

    def test_layer_continuity_across_handoff(self):
        layer = dict(address='0xb1', namespace='bar', level=2, monitor='DP-1')
        host.layers.return_value = [layer]
        self.enterContext(patch.object(host, 'focused_address', return_value='0xa'))
        self.enterContext(patch.object(events, 'seed', return_value={}))
        self.enterContext(patch.object(events, 'mapped_under', return_value=frozenset({'0xb1'})))
        for case in ('before', 'during', 'continuous', 'gap'):
            with self.subTest(case=case), patch.object(events, 'RECORDER', events.Recorder()):
                state = grant()
                events.feed('workspace>>1', state)
                if case == 'before':
                    events.feed('closelayer>>bar', state)
                paused = self.pause()
                events.feed('closelayer>>bar' if case == 'during' else 'workspace>>2', paused)
                self.assertFalse(events.RECORDER.since(0, events.SIZE)['events'])
                if case == 'gap':
                    events.RECORDER.gap('socket lost')
                resumed = self.resume(paused['handoff']['id'])
                events.feed('workspace>>3', resumed)
                helper = FakeHelper()
                def type_key():
                    control.run_batch(['K 30 1'], resumed['generation'], helper, window='0xa')
                if case == 'continuous':
                    type_key()
                    self.assertIn('K 30 1', helper.sent)
                else:
                    with self.assertRaisesRegex(control.MirrorError, 'wrong_target'):
                        type_key()
                    self.assertNotIn('K 30 1', helper.sent)

    def test_round_trip(self):
        self.signals.side_effect = lambda old, **kw: self.assertEqual(control._load()['owner'], 'handoff')
        paused = self.pause()
        self.signals.assert_called_once()
        self.assertEqual(self.signals.call_args.args[0], self.granted)
        self.assertEqual(paused['handoff']['until'], 1120)
        for key in ('held_by', 'instance', 'grant_id'):
            self.assertEqual(paused[key], self.granted[key])
        with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
            control.require_agent(paused['generation'])
        self.clock.return_value += 20
        resumed = self.resume(paused['handoff']['id'])
        self.assertEqual(resumed['generation'], self.granted['generation'] + 2)
        self.assertEqual(resumed['idle_deadline'], 1020 + control.IDLE_LIMIT)
        helper = FakeHelper()
        with patch.object(helper, 'bind'):
            control.run_batch(['K 30 0'], resumed['generation'], helper)
        self.assertEqual(helper.sent, ['K 30 0'])
        self.signals.side_effect = None
        self.clock.return_value = resumed['idle_deadline']
        self.assertEqual(control.read_state()['owner'], 'off')
        self.assertFalse(any(self.bus.values()))

    def test_stale_answers(self):
        for cause in ('id', 'instance', 'off', 'expiry'):
            with self.subTest(cause=cause):
                paused = self.pause(limit=30)['handoff']
                if cause == 'off':
                    control.set_owner('off', 'human')
                if cause == 'expiry':
                    self.clock.return_value = paused['until']
                with patch.dict(os.environ, {host.SIG: 'other'} if cause == 'instance' else {}):
                    with self.assertRaisesRegex(control.MirrorError, 'stale_generation'):
                        self.resume('wrong' if cause == 'id' else paused['id'])
                control.set_owner('off', 'human')
                grant()

    def test_resume_racing_owner_stop(self):
        handoff = self.pause()['handoff']
        start = Barrier(2, timeout=2)
        def resume():
            start.wait()
            try:
                return self.resume(handoff['id'])['owner']
            except control.MirrorError as exc:
                return exc.code
        with ThreadPoolExecutor(max_workers=1) as pool:
            result = pool.submit(resume)
            start.wait()
            control.set_owner('off', 'human')
            self.assertIn(result.result(), ('agent', 'stale_generation'))
        self.assertEqual(control.read_state()['owner'], 'off')

    def test_holder_dies_and_competitor(self):
        self.pause()
        with patch.object(control, 'SERVER', None):
            with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
                control.set_owner('agent', 'agent')
        with patch.object(control, 'proc_start', return_value='reused'):
            self.assertEqual(control.read_state()['owner'], 'off')

    def test_watchdog_tracks_grant_through_resume(self):
        control.set_owner('off', 'human')
        pending = control.set_owner('agent', 'agent')
        request_id = pending['request']['id']
        def advance(_interval):
            state = control._load()
            if state['owner'] == 'pending':
                control.confirm_request(request_id)
            elif state['generation'] == pending['generation'] + 1:
                self.pause()
            elif state['owner'] == 'handoff':
                self.resume(state['handoff']['id'])
            else:
                self.clock.return_value = state['idle_deadline']
        read_fd, write_fd = os.pipe()
        self.addCleanup(os.close, read_fd)
        with patch.object(control.time, 'sleep', side_effect=advance):
            self.assertEqual(control.watchdog(write_fd, pending['generation'] + 1, request_id), 0)
        self.assertEqual(os.read(read_fd, 1), b'1')
        self.assertEqual(control._load()['owner'], 'off')

    def test_unattended_and_validation(self):
        for values in [dict(limit=29), dict(limit=301), dict(reason='a'*121)]:
            with self.assertRaisesRegex(control.MirrorError, 'invalid'):
                control.set_owner('handoff', 'agent', **values)
        control._write(self.granted | {'enabled_by': control.REMOTE_POLICY})
        with self.assertRaisesRegex(control.MirrorError, 'invalid'):
            self.pause()

    def test_owner_only(self):
        handoff = self.pause()['handoff']
        with self.assertRaisesRegex(control.MirrorError, 'not_owner'):
            api.run('control', dict(mode='resume', id=handoff['id']), by='agent')
        self.assertNotIn('resume', mcp.SPECS)
        self.assertNotIn('resume', mcp.SPECS['control']['inputSchema']['properties']['mode']['enum'])
        self.assertIn('handoff', wait.OWNERS)
        self.assertEqual(cli.build_parser().parse_args(['control', 'resume', '--id', 'abc']).id, 'abc')

    def test_card(self):
        source = (Path(__file__).resolve().parents[1] / 'plugin/AgentConfirmDialog.qml').read_text()
        self.assertRegex(source, r'(?s)The agent asks you to:.*?textFormat: Text.PlainText')
        self.assertIn('WlrKeyboardFocus.OnDemand', source)
