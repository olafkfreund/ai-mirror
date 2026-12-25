"""The bounded watch (#145): one background wait, one file. Every desktop reader is stubbed."""
import io
import json
import subprocess
import sys
import threading
import time
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, a11y_probe, api, cli, control, host, mcp, wait
from test_invariants import Base, grant

REAL_ASK = a11y_probe.ask     # Watch.setUp stubs it
PREDICATES = {
    'layer': 'panel', 'window_class': 'foot', 'window_title': 'Inbox', 'workspace': 8,
    'monitor': 'DP-1', 'layout': 'English (US)', 'element': {'name': 'Ready'},
}


class WatchApi(Base):
    """What the CLI and the bar reach. `start` needs a server to live in, so it is not here."""

    def test_start_is_refused_outside_mcp(self):
        with self.assertRaises(Exception) as refused:
            api.run('watch', {'action': 'start', 'layer': 'panel'})
        self.assertIn('MCP-only', str(refused.exception))
        self.assertEqual(refused.exception.code, 'invalid')
        self.assertFalse((control.root() / 'watch.json').exists())

    def test_status_and_cancel_with_no_watch(self):
        for action in ('status', 'cancel'):
            self.assertEqual(api.run('watch', {'action': action}), {'phase': 'none'})
        self.assertFalse((control.root() / 'watch.json').exists())
        with self.assertRaises(control.MirrorError) as refused:
            api.run('watch', {'action': 'pause'})
        self.assertEqual(refused.exception.code, 'invalid')


class Watch(Base):
    def setUp(self):
        super().setUp()
        global watch
        from ai_mirror import watch
        self.enterContext(patch.object(watch, 'MINE', None))
        self.enterContext(patch.object(watch, 'INTERVAL', 0.005))
        self.clients = []
        self.true = False   # whether every other predicate holds
        self.asked = self.enterContext(patch.object(wait, '_ask', side_effect=self.ask))
        self.enterContext(patch.object(host, 'monitors', side_effect=lambda timeout=None: [
            {'name': 'DP-1', 'focused': self.true}]))
        self.found = self.enterContext(patch.object(a11y_probe, 'ask', side_effect=lambda *a, **k: self.true))
        self.enabled = self.enterContext(patch.object(a11y, 'ensure_enabled'))
        self.addCleanup(self.stop_threads)

    def stop_threads(self):
        watch.cancel('test')
        for thread in threading.enumerate():
            if thread.name == watch.THREAD:
                thread.join(5)
                self.assertFalse(thread.is_alive())

    def ask(self, request, budget):
        return {
            'layers': {'DP-1': {'levels': {'0': [{'namespace': 'panel' if self.true else 'bar'}]}}},
            'clients': self.clients + ([{'class': 'foot', 'title': 'Inbox leaked-title'}] if self.true else []),
            'activeworkspace': {'id': 8 if self.true else 1},
            'devices': {'keyboards': [{'active_keymap': 'English (US)' if self.true else 'Danish'}]},
        }[request]

    def start(self, can_observe=lambda: True, **args):
        return watch.start({'timeout': 30, **args}, can_observe=can_observe)

    def record(self):
        return json.loads((control.root() / 'watch.json').read_text())

    def until(self, check):
        deadline = time.monotonic() + 5
        while not check():
            self.assertLess(time.monotonic(), deadline, 'timed out')
            time.sleep(0.002)

    def ended(self):
        self.until(lambda: self.record()['phase'] == 'ended')
        watch.MINE[2].join(5)
        self.assertFalse(watch.MINE[2].is_alive())
        return self.record()

    def audited(self, event):
        return [e for e in control.read_audit(0)['entries'] if e['event'] == event]

    def refused(self, code, **args):
        with self.assertRaises(control.MirrorError) as caught:
            self.start(**args)
        self.assertEqual(caught.exception.code, code)

    # -- start --

    def test_each_predicate_watches_then_confirms_once_without_touching_the_desktop(self):
        ops, real = [], api.run
        self.enterContext(patch.object(api, 'run', lambda op, *a, **kw: (ops.append(op), real(op, *a, **kw))[1]))
        shot = self.enterContext(patch.object(control, 'screenshot'))
        for kind, value in PREDICATES.items():
            with self.subTest(kind=kind):
                self.true = False
                reply = self.start(**{kind: value})
                running = self.record()
                self.assertEqual((running['phase'], running['kind'], running['id'], running['result']),
                                 ('watching', kind, reply['id'], None))
                self.assertEqual(reply, {'id': running['id'], 'expires_at': running['expires_at'], 'timeout': 30})
                self.true = True
                done = self.ended()
                self.assertEqual((done['id'], done['result']), (reply['id'], 'confirmed'))
                # Nothing leaves `ended` again.
                watch.cancel('test')
                watch.stop_for_exit()
                self.assertEqual(self.record(), done)
        self.assertEqual(len(self.audited('watch-end')), len(PREDICATES))
        self.assertEqual(ops, [])
        shot.assert_not_called()

    def test_the_element_watch_leaves_libatspi_to_the_main_thread(self):
        # #164: libatspi's timeout and state are per process and unlocked.
        with patch.object(a11y, '_atspi', side_effect=AssertionError('libatspi in the server')) as atspi, \
                patch.object(a11y, 'find', side_effect=AssertionError('a walk in the server')) as find, \
                patch.object(a11y_probe, 'ask', return_value=True) as ask:
            self.start(element={'name': 'Ready'})
            self.assertEqual(self.ended()['result'], 'confirmed')
        ask.assert_called_once()
        self.assertIs(ask.call_args.kwargs['absent'], False)
        atspi.assert_not_called()
        find.assert_not_called()

    def test_the_child_is_told_that_a_no_means_gone(self):
        self.true = False
        self.start(element={'name': 'Ready'}, absent=True)
        self.assertEqual(self.ended()['result'], 'confirmed')
        self.assertIs(self.found.call_args.kwargs['absent'], True)

    def test_refused_predicates(self):
        for args in ({'text': {'query': 'x', 'region': [0, 0, 2, 2]}},
                     {'settled': {'quiet_ms': 200, 'region': [0, 0, 2, 2]}},
                     {'owner': 'agent'}, {'layer': 'panel', 'owner': 'agent'},
                     {'layer': 'panel', 'window_class': 'foot'}, {}, {'layer': ''},
                     {'element': {'app': 'foot'}}, {'element': 'Ready'},
                     {'layer': 'panel', 'timeout': float('nan')}, {'layer': 'panel', 'timeout': -1}):
            with self.subTest(args=args):
                self.refused('invalid', **args)
        self.assertFalse((control.root() / 'watch.json').exists())
        self.asked.assert_not_called()
        self.found.assert_not_called()

    def test_second_start_is_busy_and_changes_nothing(self):
        self.start(layer='panel')
        before = self.record()
        self.refused('busy', window_class='foot')
        self.refused('busy', element={'name': 'Ready'})
        self.enabled.assert_not_called()    # a refused start must not switch accessibility on
        self.assertEqual(self.record(), before)

    def test_timeout_default_and_clamp(self):
        for given, effective in (({'timeout': 5000}, 1800), ({}, 600)):
            with self.subTest(given=given):
                reply = watch.start({'layer': 'panel', **given}, can_observe=lambda: True)
                record = self.record()
                self.assertEqual(reply['timeout'], effective)
                self.assertAlmostEqual(record['expires_at'] - record['started_at'], effective, places=3)
                watch.cancel('test')

    def test_until_gets_the_watch_limits(self):
        with patch.object(wait, 'until', return_value={'result': 'not_confirmed'}) as until:
            self.start(layer='panel', timeout=5000)
            self.ended()
        kwargs = until.call_args.kwargs
        self.assertEqual((kwargs['max_timeout'], kwargs['min_interval'], kwargs['strict']),
                         (1800, watch.INTERVAL, True))
        self.assertEqual(until.call_args.args[0]['timeout'], 1800)

    def test_label_is_the_callers_value_and_short(self):
        self.start(window_title='x' * 90)
        self.assertEqual(self.record()['label'], 'x' * 60)
        watch.cancel('test')
        self.start(element={'role': 'button', 'name': 'Ready'})
        self.assertEqual(self.record()['label'], 'button Ready')

    def test_thread_that_cannot_start_frees_the_slot(self):
        with patch.object(threading.Thread, 'start', side_effect=RuntimeError("can't start new thread")):
            with self.assertRaises(RuntimeError):
                self.start(layer='panel')
        self.assertEqual((self.record()['phase'], self.record()['result']), ('ended', 'unavailable'))

    # -- how it ends --

    def test_timeout_and_absent(self):
        self.start(layer='panel', timeout=0.03)
        self.assertEqual(self.ended()['result'], 'not_confirmed')
        self.start(layer='panel', absent=True)
        self.assertEqual(self.ended()['result'], 'confirmed')

    def test_match_after_the_deadline_is_not_confirmed(self):
        def late(request, budget):
            time.sleep(0.08)
            return {'DP-1': {'levels': {'0': [{'namespace': 'panel'}]}}}

        self.asked.side_effect = late
        self.start(layer='panel', timeout=0.03)
        self.assertEqual(self.ended()['result'], 'not_confirmed')

    def test_wall_clock_expiry_ends_it_after_a_suspend(self):
        # The monotonic clock stops in suspend; the chip hides at expires_at, so the watch must stop too.
        self.start(layer='panel')
        self.until(lambda: self.asked.called)
        with patch.object(control, 'now', return_value=self.record()['expires_at'] + 1):
            self.assertEqual(self.ended()['result'], 'not_confirmed')

    def test_a_probe_that_outlasts_the_policy_or_the_deadline_publishes_nothing(self):
        self.true = True
        allowed = [True]
        for kind, reader, args in (('policy', self.asked, {}), ('deadline', self.asked, {})):
            with self.subTest(kind=kind):
                real = reader.side_effect

                def read(*a, **k):
                    if kind == 'policy':
                        allowed[0] = False      # paused while the read was in flight
                    return self.ask(*a)
                reader.side_effect = read
                expected = 'observation_denied'
                if kind == 'deadline':
                    allowed[0] = True
                    expected = 'not_confirmed'
                    late = patch.object(control, 'now', side_effect=self.late_clock())
                    late.start()
                    self.addCleanup(late.stop)
                self.start(lambda: allowed[0], window_title='Inbox')
                self.assertEqual(self.ended()['result'], expected)
                reader.side_effect = real
                if kind == 'deadline':
                    late.stop()

    def late_clock(self):
        """Wall time that jumps past any expiry after the first two reads (start and the pre-probe check)."""
        calls = [0]
        base = time.time()

        def now():
            calls[0] += 1
            return base if calls[0] <= 2 else base + 10_000
        return now

    def test_reader_failure_and_unexpected_exception_are_unavailable(self):
        self.asked.side_effect = OSError('no socket')
        self.start(layer='panel')
        self.assertEqual(self.ended()['result'], 'unavailable')
        with patch.object(wait, 'until', side_effect=ZeroDivisionError), \
                patch.object(threading, 'excepthook') as escaped:
            self.start(layer='panel')
            self.assertEqual(self.ended()['result'], 'unavailable')
        escaped.assert_not_called()

    def test_observation_change_stops_the_next_probe(self):
        for kind, reader in (('window_class', self.asked), ('element', self.found)):
            for absent in (False, True):
                with self.subTest(kind=kind, absent=absent):
                    control.set_observation_policy('normal')
                    reader.reset_mock()
                    self.true = absent   # so the predicate does not hold either way
                    self.start(mcp._Observation().allowed, absent=absent, **{kind: PREDICATES[kind]})
                    self.until(lambda: reader.call_count >= 2)

                    real = control.read_observation_policy
                    after = []

                    def policy():
                        after.append(reader.call_count)
                        return {**real(), 'mode': 'paused'}

                    with patch.object(control, 'read_observation_policy', policy):
                        self.assertEqual(self.ended()['result'], 'observation_denied')
                    self.assertEqual(reader.call_count, after[0])

    def test_observation_denied_inside_the_element_probe(self):
        # Paused while the child was looking: its match is dropped and the refusal keeps its name.
        self.true = True
        answers = iter([True, True, False])     # at start, before the probe, after it
        self.start(lambda: next(answers), element={'name': 'Ready'})
        self.assertEqual(self.ended()['result'], 'observation_denied')
        self.found.assert_called_once()

    def test_a_failed_element_probe_is_unavailable_even_for_absent(self):
        self.found.side_effect = control.MirrorError('unavailable', 'child died')
        for absent in (False, True):
            with self.subTest(absent=absent):
                self.start(element={'name': 'Ready'}, absent=absent)
                self.assertEqual(self.ended()['result'], 'unavailable')

    def test_accessibility_is_switched_on_by_start_and_only_for_an_element(self):
        self.start(layer='panel')
        watch.cancel('test')
        self.enabled.assert_not_called()
        threads = []
        self.enabled.side_effect = lambda: threads.append(threading.current_thread())
        self.start(element={'name': 'Ready'})
        watch.cancel('test')
        self.assertEqual(threads, [threading.current_thread()])
        before = self.record()
        self.enabled.side_effect = control.MirrorError('unavailable', 'no bus')
        self.refused('unavailable', element={'name': 'Ready'})
        self.assertEqual(self.record(), before)     # no slot taken
        self.enabled.reset_mock()
        self.start(lambda: False, element={'name': 'Ready'})
        self.assertEqual(self.ended()['result'], 'observation_denied')
        self.enabled.assert_not_called()

    def test_every_way_to_stop_reaps_a_stuck_child(self):
        children = []

        def spawn():
            children.append(subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'],
                                             stdin=subprocess.PIPE, stdout=subprocess.PIPE))
            return children[-1]

        self.found.side_effect = REAL_ASK
        self.enterContext(patch.object(a11y_probe, '_spawn', spawn))
        stops = {
            'mcp cancel': lambda: self.call(action='cancel'),
            'control off': lambda: control.set_owner('off', 'human'),
            'server exit': watch.stop_for_exit,
            'slot reused': lambda: (watch.cancel('test'), self.start(layer='panel')),
        }
        for how, stop in stops.items():
            for absent in (False, True):
                with self.subTest(how=how, absent=absent):
                    children.clear()
                    mine = self.start(element={'name': 'Ready'}, absent=absent)
                    thread = watch.MINE[2]
                    self.until(lambda: children)
                    stop()
                    thread.join(1)
                    self.assertFalse(thread.is_alive())
                    self.assertEqual(len(children), 1)
                    self.assertIsNotNone(children[0].returncode)
                    self.assertEqual(self.audited('watch-end')[-1]['result'], 'cancelled')
                    self.assertEqual(self.record()['id'] == mine['id'], how != 'slot reused')
                    watch.cancel('test')

    def test_cancel_during_a_blocked_probe_wins(self):
        entered, release = threading.Event(), threading.Event()
        self.addCleanup(release.set)

        def blocked(request, budget):
            entered.set()
            release.wait(5)
            return [{'class': 'foot', 'title': ''}]

        self.asked.side_effect = blocked
        self.start(window_class='foot')
        self.assertTrue(entered.wait(5))
        cancelled = api.run('watch', {'action': 'cancel'})
        self.assertEqual((cancelled['phase'], cancelled['result']), ('ended', 'cancelled'))
        release.set()
        self.assertEqual(self.ended(), cancelled)
        self.assertEqual([e['result'] for e in self.audited('watch-end')], ['cancelled'])

    def test_cancel_by_another_process_stops_the_polling(self):
        self.start(layer='panel')
        self.until(lambda: self.asked.called)
        with control.locked('watch'):
            control.atomic_write_json(control.root() / 'watch.json',
                                      {**self.record(), 'phase': 'ended', 'result': 'cancelled'})
        watch.MINE[2].join(5)
        self.assertFalse(watch.MINE[2].is_alive())
        self.assertEqual(self.record()['result'], 'cancelled')

    # -- the slot and the file --

    def foreign(self, **changes):
        """A watching record some other server wrote."""
        record = {'id': 'theirs', 'phase': 'watching', 'kind': 'layer', 'label': 'panel', 'absent': False,
                  'started_at': time.time(), 'expires_at': time.time() + 60, 'ended_at': None,
                  'deadline': time.monotonic() + 60, 'result': None, 'last': None, **changes}
        control.atomic_write_json(control.root() / 'watch.json', record)
        return record

    def test_exit_ends_only_this_servers_watch(self):
        theirs = self.foreign()
        watch.stop_for_exit()
        self.assertEqual(self.record(), theirs)
        watch.cancel('test')
        mine = self.start(layer='panel')
        thread = watch.MINE[2]
        watch.stop_for_exit()
        self.assertFalse(thread.is_alive())
        done = self.record()
        self.assertEqual((done['id'], done['phase'], done['result']), (mine['id'], 'ended', 'cancelled'))
        # Our id is remembered, but the slot has since gone to another server.
        theirs = self.foreign()
        watch.stop_for_exit()
        self.assertEqual(self.record(), theirs)

    def test_last_keeps_the_previous_result(self):
        self.true = True
        first = self.start(window_title='Inbox')
        done = self.ended()
        self.true = False
        self.start(layer='panel')
        self.assertEqual(self.record()['last'], {'id': first['id'], 'kind': 'window_title',
                                                 'result': 'confirmed', 'ended_at': done['ended_at']})

    def test_crashed_servers_record_does_not_block(self):
        late = watch.GRACE + 1
        for stale in ({'expires_at': time.time() - late}, {'deadline': time.monotonic() - late}, {'deadline': None}):
            with self.subTest(stale=stale):
                theirs = self.foreign(**stale)
                reply = self.start(layer='panel')
                # The dead watch's outcome is kept for a reader that missed it.
                self.assertEqual((self.record()['id'], self.record()['last']),
                                 (reply['id'], {'id': 'theirs', 'kind': 'layer', 'result': 'not_confirmed',
                                                'ended_at': theirs['expires_at']}))
                watch.cancel('test')

    def test_a_watch_just_past_its_deadline_keeps_the_slot_to_write_its_result(self):
        # Without the grace, a start in that moment overwrote the result before it was written.
        for stale in ({'expires_at': time.time() - 1}, {'deadline': time.monotonic() - 1}):
            with self.subTest(stale=stale):
                self.foreign(**stale)
                self.refused('busy', layer='panel')

    # -- the human's stop --

    def test_human_off_cancels_the_watch_even_when_control_is_already_off(self):
        self.start(layer='panel')
        before = control.read_state()
        self.assertEqual(before['owner'], 'off')
        state = control.set_owner('off', 'human')
        self.assertEqual((state['owner'], state['generation']), ('off', before['generation'] + 1))
        self.assertEqual(control.read_state(), state)
        self.assertEqual(self.record()['phase'], 'ended')
        self.assertEqual(self.record()['result'], 'cancelled')
        self.assertEqual([e['by'] for e in self.audited('watch-end')], ['owner'])

    def test_agent_off_leaves_the_watch(self):
        theirs = self.foreign()
        grant()
        self.assertEqual(control.set_owner('off', 'agent')['owner'], 'off')
        self.assertEqual(self.record(), theirs)

    def test_human_off_revokes_before_it_waits_for_the_watch_lock(self):
        self.foreign()
        grant()
        generation = control.read_state()['generation']
        real, nested = watch.cancel, []

        def cancel(by):
            nested.append('control' in control._LOCKS.held)
            return real(by)

        self.enterContext(patch.object(watch, 'cancel', cancel))
        off = threading.Thread(target=control.set_owner, args=('off', 'human'), daemon=True)
        with control.locked('watch'):
            off.start()
            self.until(lambda: nested)
            state = control.read_state()
            self.assertEqual((state['owner'], state['generation']), ('off', generation + 1))
            self.assertTrue(off.is_alive())
            self.assertEqual(self.record()['phase'], 'watching')
        off.join(5)
        self.assertFalse(off.is_alive())
        self.assertEqual(self.record()['result'], 'cancelled')
        self.assertEqual(nested, [False])

    def test_failed_watch_cancel_does_not_fail_human_off(self):
        grant()
        with patch.object(watch, 'cancel', side_effect=OSError('disk full')) as cancel:
            self.assertEqual(control.set_owner('off', 'human')['owner'], 'off')
        cancel.assert_called_once_with('owner')
        self.assertEqual(control.read_state()['owner'], 'off')
        self.assertEqual([e['error'] for e in self.audited('watch-cancel-failed')], ['disk full'])

    def test_cli_status_and_cancel_print_json(self):
        def run(action):
            with redirect_stdout(io.StringIO()) as out:
                self.assertEqual(cli.main(['watch', action]), 0)
            return json.loads(out.getvalue())

        self.assertEqual(run('status'), {'phase': 'none'})
        theirs = self.foreign()
        self.assertEqual(run('status'), theirs)
        ended = run('cancel')
        self.assertEqual((ended['id'], ended['phase'], ended['result']), ('theirs', 'ended', 'cancelled'))
        self.assertEqual(run('status'), ended)
        self.assertEqual([e['by'] for e in self.audited('watch-end')], ['human'])

    # -- privacy --

    def everything_written(self, *replies):
        return json.dumps([self.record(), watch.status(), *replies]) + (control.root() / 'audit.jsonl').read_text()

    def test_private_title_never_confirms(self):
        self.clients = [{'class': 'firefox', 'title': 'Inbox hidden-words - Private Browsing'}]
        reply = self.start(window_title='Inbox', timeout=0.05)
        self.assertEqual(self.ended()['result'], 'not_confirmed')
        self.assertGreater(self.asked.call_count, 0)
        self.assertNotIn('hidden-words', self.everything_written(reply))

    def test_gone_is_not_confirmed_while_a_private_window_is_open(self):
        # #182 O9: the window watched for may be the one whose title is withheld.
        self.clients = [{'class': 'firefox', 'title': 'Inbox hidden-words - Private Browsing'}]
        for guess in ('hidden-words', 'something else'):
            with self.subTest(guess=guess):
                self.start(window_title=guess, absent=True, timeout=0.05)
                ended = self.ended()
                self.assertEqual((ended['result'], ended.get('withheld')), ('not_confirmed', True))
        self.clients = []
        self.start(window_title='hidden-words', absent=True, timeout=5)
        ended = self.ended()
        self.assertEqual(ended['result'], 'confirmed')
        self.assertNotIn('withheld', ended)

    def test_a_withheld_element_is_neither_there_nor_gone(self):
        self.found.side_effect = lambda *a, **k: wait.WITHHELD
        for absent in (False, True):
            with self.subTest(absent=absent):
                self.start(element={'name': 'Send'}, absent=absent, timeout=0.05)
                ended = self.ended()
                self.assertEqual((ended['result'], ended.get('withheld')), ('not_confirmed', True))

    def test_what_matched_is_never_written(self):
        self.true = True
        for kind in ('window_title', 'element'):
            with self.subTest(kind=kind):
                reply = self.start(**{kind: PREDICATES[kind]})
                self.assertEqual(self.ended()['result'], 'confirmed')
                self.assertNotIn('leak', self.everything_written(reply))
        for event, fields in (('watch-start', {'kind'}), ('watch-end', {'kind', 'result', 'duration'})):
            for entry in self.audited(event):
                self.assertEqual(entry.keys(), {'event', 'at'} | fields)

    # -- MCP --

    def call(self, error=False, **args):
        response = mcp.call_tool('watch', args)
        self.assertEqual(response['isError'], error, response)
        return json.loads(response['content'][0]['text'])

    def test_mcp_lists_watch_without_a_timeout_maximum(self):
        listed = {t['name']: t for t in mcp.Protocol().handle({
            'jsonrpc': '2.0', 'id': 1, 'method': 'tools/list', 'params': {'_meta': {
                mcp.PROTOCOL_VERSION: mcp.MODERN_VERSION, mcp.CLIENT_CAPABILITIES: {}}}})['result']['tools']}
        properties = listed['watch']['inputSchema']['properties']
        self.assertNotIn('maximum', properties['timeout'])  # it would refuse 5000 instead of clamping it
        self.assertEqual(properties.keys(), watch.KINDS | {'action', 'absent', 'timeout'})
        self.assertIn('watch', api.OBSERVING)

    def test_cli_has_no_start(self):
        with self.assertRaises(SystemExit), patch('sys.stderr'):
            cli.build_parser().parse_args(['watch', 'start'])

    def test_mcp_start_status_cancel_without_a_grant(self):
        self.assertEqual(control.read_state()['owner'], 'off')
        started = self.call(action='start', layer='panel', timeout=5000)
        self.assertEqual(started['timeout'], 1800)
        self.assertTrue((control.root() / 'watching').exists())
        self.assertEqual(self.call(action='status')['id'], started['id'])
        self.assertEqual(self.call(True, action='start', layer='panel')['code'], 'busy')
        self.assertEqual(self.call(action='cancel')['result'], 'cancelled')
        self.assertEqual([e['by'] for e in self.audited('watch-end')], ['agent'])

    def test_mcp_failures_are_results(self):
        self.assertEqual(self.call(True, action='start')['code'], 'invalid')
        self.assertEqual(self.call(True, action='start', element={})['code'], 'invalid')
        with patch.object(watch, 'start', side_effect=RuntimeError('boom')):
            self.assertEqual(self.call(True, action='start', layer='panel')['code'], 'RuntimeError')

    def test_mcp_policy_change_ends_the_watch(self):
        self.call(action='start', layer='panel')
        self.until(lambda: self.asked.call_count >= 2)
        control.set_observation_policy('paused')
        self.assertEqual(self.ended()['result'], 'observation_denied')

    def test_mcp_paused_observation_refuses_start_and_status_but_not_cancel(self):
        self.foreign()
        control.set_observation_policy('paused')
        for args in ({'action': 'start', 'layer': 'panel'}, {'action': 'status'}):
            self.assertEqual(self.call(True, **args)['code'], 'observation_denied')
        self.assertEqual(self.record()['id'], 'theirs')
        self.assertNotIn('label', self.call(action='cancel'))
        self.assertEqual(self.record()['result'], 'cancelled')

    def serve(self, during):
        with patch.object(mcp.host, 'resolve'), patch.object(mcp.events, 'start'), \
                patch.object(mcp.atspi_events, 'start'), patch('signal.signal'), \
                patch.object(mcp.Stdio, 'serve', lambda *_: during()):
            return mcp.main()

    def test_server_exit_cancels_its_own_watch_and_keeps_the_file(self):
        self.serve(lambda: self.call(action='start', layer='panel'))
        self.assertFalse(watch.MINE[2].is_alive())
        self.assertEqual(self.record()['result'], 'cancelled')

    def test_idle_server_exit_leaves_another_servers_watch(self):
        theirs = self.foreign()
        self.serve(lambda: None)
        self.assertEqual(self.record(), theirs)

    def test_failed_watch_stop_still_releases_everything(self):
        order = []
        with patch.object(control.HELPER, 'abort', lambda: order.append('abort')), \
                patch.object(watch, 'stop_for_exit', side_effect=OSError('disk full')) as stop, \
                patch.object(control, 'release_if_held', lambda _: order.append('release')), \
                patch.object(control.HELPER, 'stop', lambda: order.append('stop')), \
                self.assertRaises(OSError):
            self.serve(lambda: None)
        stop.assert_called_once_with()
        self.assertEqual(order, ['abort', 'release', 'stop'])


if __name__ == '__main__':
    import unittest
    unittest.main()
