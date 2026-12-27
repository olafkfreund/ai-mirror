"""Confirmation of a11y_act do_action calls from AT-SPI events (#150)."""
import json
import threading
import time
from unittest.mock import patch

from test_a11y_password import FakeAccessible, FakeAction, FakeAtspi, FakeEditable, FakeText
from test_invariants import Base
from ai_mirror import a11y, atspi_events, guard
from ai_mirror.control import MirrorError


class _ActionWithHook(FakeAction):
    def __init__(self, names, on_do=None):
        super().__init__(names)
        self._on_do = on_do
        self.calls = []

    def do_action(self, index):
        self.calls.append(index)
        if self._on_do is not None:
            return self._on_do(index)
        return True


class _PidAccessible(FakeAccessible):
    def __init__(self, *args, pid=42, on_do=None, **kwargs):
        actions = kwargs.get('actions', ())
        super().__init__(*args, **kwargs)
        self._pid = pid
        if actions:
            self._action = _ActionWithHook(actions, on_do=on_do)

    def get_process_id(self):
        return self._pid


class FakeRecorder:
    """In-memory stand-in for atspi_events.RECORDER with the same contract."""

    def __init__(self, *, available=True, subscribe_hook=None, return_none=False):
        self.available = available
        self._subscribe_hook = subscribe_hook
        self._return_none = return_none
        self.cond = threading.Condition()
        self.ring = []
        self.seq = 0
        self.epoch = 0
        self.subscribed = []
        self.released = []
        self.first_match_calls = []

    def emit(self, row, *, epoch=None):
        with self.cond:
            self.seq += 1
            item = dict(row)
            if 'epoch' not in item:
                item['epoch'] = self.epoch if epoch is None else epoch
            self.ring.append((self.seq, item))
            self.cond.notify_all()

    def subscribe(self, pid, timeout=0.2):
        self.subscribed.append((pid, timeout))
        if self._subscribe_hook is not None:
            self._subscribe_hook(pid)
        if not self.available or self._return_none:
            return None
        with self.cond:
            self.epoch += 1
            return (pid, self.epoch, self.seq)

    def release(self, pid):
        self.released.append(pid)

    revoked = False

    def current(self, cursor):
        return self.available and not self.revoked

    def first_match(self, cursor, matchers, deadline):
        self.first_match_calls.append((cursor, len(matchers), deadline))
        pid, epoch, seq = cursor
        with self.cond:
            while True:
                rows = [row for n, row in self.ring if n > seq and row.get('epoch') == epoch]
                for match in matchers:
                    for row in rows:
                        if match(row):
                            return row
                seq = self.seq
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self.cond.wait(remaining)


class A11yConfirm(Base):
    PID = 42

    def setUp(self):
        super().setUp()
        self.enterContext(patch.object(a11y.host, 'windows', return_value=[]))
        self.on_do = None
        self.button = _PidAccessible(
            'check box', 'Enable',
            pid=self.PID,
            states=('showing', 'enabled', 'focusable'),
            actions=('click',),
            on_do=lambda idx: True if self.on_do is None else self.on_do(idx),
        )
        self.password_text = FakeText('hunter2')
        self.password = _PidAccessible(
            'password text', 'Password',
            pid=self.PID,
            states=('showing', 'enabled', 'editable', 'focusable'),
            text=self.password_text,
            editable=FakeEditable(on_set=lambda _t: None),
            actions=('activate',),
            on_do=lambda idx: True if self.on_do is None else self.on_do(idx),
        )
        frame = _PidAccessible('frame', 'Prefs', pid=self.PID, children=[self.button, self.password])
        app = _PidAccessible('application', 'App', pid=self.PID, children=[frame])
        self.atspi = FakeAtspi([app])
        self.enterContext(patch.object(a11y, '_atspi', return_value=self.atspi))

    def _run_act(self, recorder, node='0.0.0', action='click', text=None, timeout=0.1,
                 recheck=None, can_observe=None, write_passthrough=True):
        with patch.object(atspi_events, 'RECORDER', recorder):
            if write_passthrough:
                with patch.object(a11y, '_write', side_effect=lambda _seam, call: call()):
                    return a11y.act(node, action, text=text, timeout=timeout,
                                    recheck=recheck, can_observe=can_observe)
            return a11y.act(node, action, text=text, timeout=timeout,
                            recheck=recheck, can_observe=can_observe)

    def test_where_element(self):
        rec = FakeRecorder()
        self.on_do = lambda _i: (rec.emit({
            'kind': 'state:checked', 'pid': self.PID,
            'element': [self.PID, '0.0.0', 'check box'], 'window': '0.0', 'detail': 1,
        }), True)[1]
        out = self._run_act(rec)
        self.assertIs(out['verified'], True)
        self.assertEqual(out['observed'], {'kind': 'state:checked', 'where': 'element'})
        self.assertEqual(rec.released, [self.PID])

    def test_where_window_kinds(self):
        for kind in ('focus', 'name', 'text'):
            with self.subTest(kind=kind):
                rec = FakeRecorder()
                self.on_do = lambda _i, k=kind: (rec.emit({
                    'kind': k, 'pid': self.PID,
                    'element': [self.PID, '0.0.5', 'label'], 'window': '0.0',
                    **({'detail': 1} if k == 'focus' else {}),
                }), True)[1]
                out = self._run_act(rec)
                self.assertIsNone(out["verified"])  # same-window activity is observed, not verified
                self.assertEqual(out['observed'], {'kind': kind, 'where': 'window'})
                self.assertEqual(rec.released, [self.PID])

    def test_where_new_window_kinds(self):
        for kind in ('window:create', 'window:activate'):
            with self.subTest(kind=kind):
                rec = FakeRecorder()
                self.on_do = lambda _i, k=kind: (rec.emit({
                    'kind': k, 'pid': self.PID,
                    'element': [self.PID, '0.1', 'dialog'], 'window': '0.1',
                }), True)[1]
                out = self._run_act(rec)
                self.assertIs(out['verified'], True)
                self.assertEqual(out['observed'], {'kind': kind, 'where': 'new-window'})
                self.assertEqual(rec.released, [self.PID])

    def test_preference_order_element_beats_window_and_new_window(self):
        rec = FakeRecorder()

        def emit_all(_i):
            # Emit lowest-ranked first, highest-ranked last.
            rec.emit({'kind': 'window:activate', 'pid': self.PID, 'window': '0.1'})
            rec.emit({'kind': 'focus', 'pid': self.PID,
                      'element': [self.PID, '0.0.2', 'entry'], 'window': '0.0', 'detail': 1})
            rec.emit({'kind': 'state:checked', 'pid': self.PID,
                      'element': [self.PID, '0.0.0', 'check box'], 'window': '0.0', 'detail': 1})
            return True

        self.on_do = emit_all
        out = self._run_act(rec)
        self.assertIs(out['verified'], True)
        self.assertEqual(out['observed'], {'kind': 'state:checked', 'where': 'element'})

    def test_preference_order_window_beats_new_window(self):
        rec = FakeRecorder()

        def emit_both(_i):
            rec.emit({'kind': 'window:create', 'pid': self.PID, 'window': '0.1'})
            rec.emit({'kind': 'text', 'pid': self.PID,
                      'element': [self.PID, '0.0.3', 'label'], 'window': '0.0'})
            return True

        self.on_do = emit_both
        out = self._run_act(rec)
        self.assertIsNone(out["verified"])
        self.assertEqual(out['observed'], {'kind': 'text', 'where': 'window'})

    def test_real_recorder_first_match_honors_preference_order(self):
        rec = atspi_events.Recorder()
        rec.available = True
        rec._sync = lambda: True
        watch = atspi_events._Watch(epoch=1, ready=True)
        rec.watched[self.PID] = watch
        low = {'kind': 'window:create', 'pid': self.PID, 'epoch': 1}
        mid = {'kind': 'focus', 'pid': self.PID, 'epoch': 1, 'window': '0.0'}
        high = {'kind': 'state:checked', 'pid': self.PID, 'epoch': 1,
                'element': [self.PID, '0.0.0', 'check box']}
        rec.ring.extend([(1, low), (2, mid), (3, high)])
        rec.seq = 3
        got = rec.first_match(
            (self.PID, 1, 0),
            [lambda r: r['kind'] == 'state:checked',
             lambda r: r['kind'] == 'focus',
             lambda r: r['kind'] == 'window:create'],
            time.monotonic() + 1,
        )
        self.assertEqual(got, high)

    def test_synchronous_event_during_do_action_is_caught(self):
        rec = FakeRecorder()
        order = []
        orig_sub = rec.subscribe

        def track_sub(pid, timeout=0.2):
            order.append('subscribe')
            return orig_sub(pid, timeout)

        rec.subscribe = track_sub

        def sync_do(_i):
            order.append('do_action')
            rec.emit({'kind': 'state:checked', 'pid': self.PID,
                      'element': [self.PID, '0.0.0', 'check box'], 'window': '0.0', 'detail': 1})
            return True

        self.on_do = sync_do
        out = self._run_act(rec)
        self.assertEqual(order, ['subscribe', 'do_action'])
        self.assertIs(out['verified'], True)
        self.assertEqual(out['observed'], {'kind': 'state:checked', 'where': 'element'})

    def test_focus_on_the_clicked_element_is_not_an_effect(self):
        # GTK focuses a clicked button; that alone must not verify the click.
        rec = FakeRecorder()
        self.on_do = lambda _i: (
            rec.emit({'kind': 'focus', 'pid': self.PID, 'detail': 1,
                      'element': [self.PID, '0.0.0', 'check box'], 'window': '0.0'}),
            rec.emit({'kind': 'focus', 'pid': self.PID, 'detail': 0,
                      'element': [self.PID, '0.0.3', 'entry'], 'window': '0.0'}),
            True,
        )[-1]
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec, timeout=0.06)
        self.assertEqual(err.exception.code, 'not_confirmed')

    def _checked(self, rec):
        rec.emit({'kind': 'state:checked', 'pid': self.PID, 'detail': 1,
                  'element': [self.PID, '0.0.0', 'check box'], 'window': '0.0'})

    def test_event_before_the_action_is_not_its_effect(self):
        # A matching row arriving during write()'s recheck predates do_action.
        rec = FakeRecorder()
        self.on_do = lambda _i: True
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec, timeout=0.06, recheck=lambda: self._checked(rec))
        self.assertEqual(err.exception.code, 'not_confirmed')

    def test_click_that_removes_or_replaces_its_control_is_delivered(self):
        frame = self.atspi.get_desktop(0)._children[0]._children[0]
        ack = {'ok': True, 'node': '0.0.0', 'action': 'click', 'delivered': True}
        for listener, event in ((False, False), (True, False), (True, True)):
            for replaced in (False, True):
                with self.subTest(listener=listener, event=event, replaced=replaced):
                    rec = FakeRecorder(available=listener)
                    frame._children = [self.button]

                    def click(_):
                        frame._children = [self.password] if replaced else []
                        if event:
                            rec.emit({'kind': 'name', 'pid': self.PID, 'window': '0.0',
                                      'name': 'private label'})
                        return True

                    self.on_do = click
                    out = self._run_act(rec, timeout=0)
                    expected = ack.copy()
                    if event:
                        expected.update(verified=None, observed={'kind': 'name', 'where': 'window'})
                    self.assertEqual(out, expected)

    def test_click_that_makes_its_window_private_withholds_details(self):
        frame = self.atspi.get_desktop(0)._children[0]._children[0]
        for listener in (False, True):
            with self.subTest(listener=listener):
                frame._name = 'Prefs'
                rec = FakeRecorder(available=listener)

                def click(_):
                    frame._name = 'Bank 4417'
                    self._checked(rec)
                    return True

                self.on_do = click
                with self.assertRaises(MirrorError) as caught:
                    self._run_act(rec, timeout=0)
                self.assertEqual((caught.exception.code, caught.exception.details), ('unavailable', {'delivered': True}))
                self.assertNotIn('4417', str(caught.exception))

    def test_event_result_rechecks_privacy_after_reading_states(self):
        rec = FakeRecorder()
        self.on_do = lambda _: self._checked(rec) or True
        with patch.object(a11y.host, 'windows', side_effect=[[]] * 4 + [RuntimeError('list unavailable')]), \
                self.assertRaises(MirrorError) as caught:
            self._run_act(rec)
        self.assertEqual((caught.exception.code, caught.exception.details), ('unavailable', {'delivered': True}))

    def test_revoked_while_waiting_returns_the_delivery_only(self):
        rec = FakeRecorder()

        def act(_i):
            self._checked(rec)
            rec.revoked = True
            return True

        self.on_do = act
        out = self._run_act(rec)
        self.assertEqual(out, {'ok': True, 'node': '0.0.0', 'action': 'click', 'delivered': True})

    def test_dead_listener_falls_back_to_the_plain_readback(self):
        rec = FakeRecorder()

        def act(_i):
            rec.available = False
            return True

        self.on_do = act
        with patch.object(a11y, '_read_back', wraps=a11y._read_back) as read_back:
            try:
                self._run_act(rec, timeout=0.06)
            except MirrorError:
                pass
        # The second call is the plain readback: no cursor.
        self.assertEqual(read_back.call_args_list[-1].kwargs.get('cursor'), None)
        self.assertEqual(len(read_back.call_args_list), 2)

    def test_deadline_raises_not_confirmed_with_delivered(self):
        rec = FakeRecorder()
        # Emit non-matching events: wrong element, wrong window, wrong pid.
        self.on_do = lambda _i: (
            rec.emit({'kind': 'state:checked', 'pid': self.PID,
                      'element': [self.PID, '0.0.9', 'check box'], 'window': '0.0'}),
            rec.emit({'kind': 'focus', 'pid': self.PID, 'window': '0.9'}),
            rec.emit({'kind': 'window:create', 'pid': self.PID + 1, 'window': '1.0'}),
            True,
        )[-1]
        before = time.monotonic()
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec, timeout=0.06)
        elapsed = time.monotonic() - before
        self.assertGreaterEqual(elapsed, 0.05)
        self.assertEqual(err.exception.code, 'not_confirmed')
        self.assertTrue(err.exception.details.get('delivered'))
        self.assertIn('do not repeat', str(err.exception))
        self.assertEqual(rec.released, [self.PID])

    def test_revocation_during_subscribe_still_refuses_at_recheck(self):
        revoked = {'now': False}

        def revoke_while_waiting(_pid):
            revoked['now'] = True

        def recheck():
            if revoked['now']:
                raise MirrorError('not_owner', 'control was revoked')

        rec = FakeRecorder(subscribe_hook=revoke_while_waiting)
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec, recheck=recheck)
        self.assertEqual(err.exception.code, 'not_owner')
        self.assertEqual(self.button._action.calls, [])
        self.assertEqual(rec.released, [self.PID])

    def test_none_cursor_matches_todays_reply_byte_for_byte(self):
        unavailable = FakeRecorder(available=False)
        baseline = self._run_act(unavailable)
        self.assertIsNone(baseline['verified'])
        self.assertNotIn('observed', baseline)
        self.assertEqual(unavailable.subscribed, [])

        timed_out = FakeRecorder(available=True, return_none=True)
        fallback = self._run_act(timed_out)
        fallback['waited_ms'] = baseline['waited_ms']   # real elapsed time: 0 or 1 ms under load (#167)
        self.assertEqual(json.dumps(fallback, sort_keys=True),
                         json.dumps(baseline, sort_keys=True))
        self.assertEqual(len(timed_out.subscribed), 1)
        self.assertEqual(timed_out.released, [])

        # Observation off: never subscribes and returns today's exact reply.
        obs_off_baseline = self._run_act(FakeRecorder(available=False), can_observe=lambda: False)
        obs_off_rec = FakeRecorder(available=True)
        obs_off_actual = self._run_act(obs_off_rec, can_observe=lambda: False)
        self.assertEqual(json.dumps(obs_off_actual, sort_keys=True),
                         json.dumps(obs_off_baseline, sort_keys=True))
        self.assertEqual(obs_off_rec.subscribed, [])

    def test_password_set_text_stays_verified_none_and_password_event_never_matches_element(self):
        rec = FakeRecorder()
        out = self._run_act(rec, node='0.0.1', action='set_text', text='new-secret')
        self.assertIsNone(out['verified'])
        self.assertNotIn('observed', out)
        self.assertEqual(rec.subscribed, [])
        self.assertEqual(rec.released, [])

        # A password source emits kind/pid/epoch only (no element, no window).
        rec2 = FakeRecorder()
        self.on_do = lambda _i: (rec2.emit({'kind': 'state:pressed', 'pid': self.PID}), True)[1]
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec2, node='0.0.1', action='activate', timeout=0.05)
        self.assertEqual(err.exception.code, 'not_confirmed')
        self.assertTrue(err.exception.details.get('delivered'))
        self.assertEqual(rec2.released, [self.PID])

    def test_release_runs_on_every_exit(self):
        # 1. Application refuses do_action (returns False).
        rec = FakeRecorder()
        self.on_do = lambda _i: False
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec)
        self.assertEqual(err.exception.code, 'unavailable')
        self.assertEqual(rec.released, [self.PID])

        # 2. do_action raises GLib-like exception.
        rec = FakeRecorder()

        def boom(_i):
            raise RuntimeError('bus vanished')

        self.on_do = boom
        with self.assertRaises(MirrorError) as err:
            self._run_act(rec)
        self.assertEqual(err.exception.code, 'unavailable')
        self.assertEqual(rec.released, [self.PID])

        # 3. guard.Blocked at _write.
        rec = FakeRecorder()
        self.on_do = None
        with self.assertRaises(guard.Blocked):
            self._run_act(rec, write_passthrough=False)
        self.assertEqual(rec.released, [self.PID])

        # 4. Observation turns off after do_action.
        rec = FakeRecorder()
        allowed = {'v': True}
        self.on_do = lambda _i: (allowed.__setitem__('v', False), True)[1]
        out = self._run_act(rec, can_observe=lambda: allowed['v'])
        self.assertEqual(out, {'ok': True, 'node': '0.0.0', 'action': 'click', 'delivered': True})
        self.assertEqual(rec.released, [self.PID])
