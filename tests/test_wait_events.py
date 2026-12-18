"""Event-driven wait (#149, O2): Recorder condition + wait.until/poll event path.

No desktop: hyprctl and control state are stubbed.
"""
import json
import sys
import threading
import time
import unittest
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import control, events, host, mcp, wait

from test_events import ME, state
from test_invariants import Base


def layers(*names):
    return {'DP-1': {'levels': {'0': [{'namespace': n} for n in names]}}}


class RecorderCondition(Base):
    def test_snapshot_and_wait_for_add(self):
        rec = events.Recorder()
        snap = rec.snapshot()
        self.assertEqual(snap, (0, 0))
        woke = []

        def waiter():
            woke.append(rec.wait_for(snap, 2.0))

        t = threading.Thread(target=waiter)
        t.start()
        time.sleep(0.02)
        t0 = time.monotonic()
        rec.add('openlayer', 'panel')
        t.join(1.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(woke, [True])
        self.assertLess(time.monotonic() - t0, 0.1)
        self.assertEqual(rec.snapshot(), (1, 0))

    def test_event_before_wait_for_returns_immediately(self):
        rec = events.Recorder()
        snap = rec.snapshot()
        rec.add('openwindow', '1a,1,foot,~')
        t0 = time.monotonic()
        self.assertTrue(rec.wait_for(snap, 2.0))
        self.assertLess(time.monotonic() - t0, 0.1)

    def test_gap_wakes_waiter(self):
        rec = events.Recorder()
        snap = rec.snapshot()
        woke = []

        t = threading.Thread(target=lambda: woke.append(rec.wait_for(snap, 2.0)))
        t.start()
        time.sleep(0.02)
        t0 = time.monotonic()
        rec.gap('socket lost')
        t.join(1.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(woke, [True])
        self.assertLess(time.monotonic() - t0, 0.1)

    def test_clear_increments_epoch_and_wakes_waiter(self):
        rec = events.Recorder()
        snap = rec.snapshot()
        woke = []

        t = threading.Thread(target=lambda: woke.append(rec.wait_for(snap, 2.0)))
        t.start()
        time.sleep(0.02)
        t0 = time.monotonic()
        rec.clear(2)
        t.join(1.0)
        self.assertFalse(t.is_alive())
        self.assertEqual(woke, [True])
        self.assertLess(time.monotonic() - t0, 0.1)
        self.assertEqual(rec.snapshot(), (0, 1))

    def test_wait_for_timeout_returns_false(self):
        rec = events.Recorder()
        snap = rec.snapshot()
        self.assertFalse(rec.wait_for(snap, 0.02))


class WaitEvents(Base):
    def setUp(self):
        super().setUp()
        self.rec = events.Recorder()
        self.rec.clear(1)
        self.st = state()
        self.caught_up_calls = []

        def caught_up(timeout=0.25):
            self.caught_up_calls.append(timeout)
            return True

        for target, name, value in (
            (events, 'RECORDER', self.rec),
            (events, 'RUNNING', True),
            (events, 'CONNECTED', True),
            (events, 'caught_up', caught_up),
            (control, 'SERVER', ME),
            (control, '_load', lambda: self.st),
        ):
            p = patch.object(target, name, value)
            p.start()
            self.addCleanup(p.stop)

    def test_confirmed_within_100ms_of_notify(self):
        present = False
        probed = threading.Event()
        notified_at = []

        def ctl(request, *args, **kwargs):
            self.assertFalse(self.rec.lock.locked())
            if request == 'layers':
                probed.set()
                return json.dumps(layers('panel') if present else layers())
            raise AssertionError(request)

        def trigger():
            nonlocal present
            self.assertTrue(probed.wait(1.0))
            time.sleep(0.03)
            present = True
            notified_at.append(time.monotonic())
            self.rec.add('openlayer', 'panel')

        t = threading.Thread(target=trigger)
        t.start()
        with patch.object(host, 'ctl', side_effect=ctl):
            out = wait.until({'layer': 'panel', 'timeout': 3.0}, recorder=self.rec)
        done_at = time.monotonic()
        t.join(1.0)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'events')
        self.assertEqual(out['polls'], 2)
        self.assertLess(done_at - notified_at[0], 0.1)

    def test_event_between_snapshot_and_probe_still_wakes_waiter(self):
        # Event arrives during probe 1 (after snapshot, before wait_for):
        # wait_for must return immediately rather than sleeping 0.5 s.
        calls = 0

        def ctl(request, *args, **kwargs):
            nonlocal calls
            self.assertFalse(self.rec.lock.locked())
            calls += 1
            if calls == 1:
                self.rec.add('openlayer', 'panel')
                return json.dumps(layers())
            return json.dumps(layers('panel'))

        t0 = time.monotonic()
        with patch.object(host, 'ctl', side_effect=ctl):
            out = wait.until({'layer': 'panel', 'timeout': 3.0}, recorder=self.rec)
        elapsed = time.monotonic() - t0
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'events')
        self.assertEqual(out['polls'], 2)
        self.assertLess(elapsed, 0.1)

    def test_clear_wakes_waiter_promptly_and_rechecks_eligibility(self):
        probed = threading.Event()
        present = False
        cleared_at = []

        def ctl(request, *args, **kwargs):
            self.assertFalse(self.rec.lock.locked())
            probed.set()
            return json.dumps(layers('panel') if present else layers())

        def trigger():
            nonlocal present
            self.assertTrue(probed.wait(1.0))
            time.sleep(0.03)
            present = True
            cleared_at.append(time.monotonic())
            self.rec.clear(2)

        t = threading.Thread(target=trigger)
        t.start()
        with patch.object(host, 'ctl', side_effect=ctl):
            out = wait.until({'layer': 'panel', 'timeout': 3.0}, recorder=self.rec)
        done_at = time.monotonic()
        t.join(1.0)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'events')
        self.assertLess(done_at - cleared_at[0], 0.1)

    def test_clear_on_revoke_falls_back_to_poll(self):
        probed = threading.Event()
        calls = 0

        def ctl(request, *args, **kwargs):
            nonlocal calls
            calls += 1
            probed.set()
            return json.dumps(layers('panel') if calls >= 3 else layers())

        def revoke():
            self.assertTrue(probed.wait(1.0))
            time.sleep(0.02)
            self.st = state(owner='off')
            self.rec.clear(None)

        t = threading.Thread(target=revoke)
        t.start()
        with patch.object(host, 'ctl', side_effect=ctl):
            out = wait.until({'layer': 'panel', 'timeout': 1.0}, recorder=self.rec)
        t.join(1.0)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'poll')
        self.assertEqual(out['polls'], 3)

    def test_cancellation_stops_event_wait(self):
        cancel = threading.Event()
        probed = threading.Event()

        def ctl(request, *args, **kwargs):
            probed.set()
            return json.dumps(layers())

        def do_cancel():
            self.assertTrue(probed.wait(1.0))
            time.sleep(0.02)
            cancel.set()

        t = threading.Thread(target=do_cancel)
        t.start()
        t0 = time.monotonic()
        with patch.object(host, 'ctl', side_effect=ctl):
            out = wait.until({'layer': 'panel', 'timeout': 5.0}, cancel=cancel, recorder=self.rec)
        elapsed = time.monotonic() - t0
        t.join(1.0)
        self.assertEqual(out['result'], 'cancelled')
        self.assertLess(elapsed, 1.0)

    def test_expiry_returns_not_confirmed_via_events(self):
        t0 = time.monotonic()
        with patch.object(host, 'ctl', return_value=json.dumps(layers())):
            out = wait.until({'layer': 'panel', 'timeout': 0.15}, recorder=self.rec)
        elapsed = time.monotonic() - t0
        self.assertEqual(out['result'], 'not_confirmed')
        self.assertEqual(out['via'], 'events')
        self.assertLess(elapsed, 0.5)

    def test_poll_without_grant(self):
        self.st = state(owner='off')
        calls = 0

        def ctl(request, *args, **kwargs):
            nonlocal calls
            calls += 1
            return json.dumps(layers('panel') if calls >= 2 else layers())

        with patch.object(host, 'ctl', side_effect=ctl), \
                patch.object(self.rec, 'wait_for', side_effect=AssertionError('should not wait_for')):
            out = wait.until({'layer': 'panel', 'timeout': 0.5}, recorder=self.rec)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'poll')
        self.assertEqual(out['polls'], 2)

    def test_poll_without_reader_or_recorder(self):
        for label, running, caught, rec in (
            ('not_running', False, True, self.rec),
            ('not_caught_up', True, False, self.rec),
            ('no_recorder_cli', True, True, None),
        ):
            with self.subTest(label):
                calls = 0

                def ctl(request, *args, **kwargs):
                    nonlocal calls
                    calls += 1
                    return json.dumps(layers('panel') if calls >= 2 else layers())

                with patch.object(events, 'RUNNING', running), \
                        patch.object(events, 'caught_up', lambda timeout=0.25: caught), \
                        patch.object(host, 'ctl', side_effect=ctl), \
                        patch.object(self.rec, 'wait_for', side_effect=AssertionError('should not wait_for')):
                    out = wait.until({'layer': 'panel', 'timeout': 0.5}, recorder=rec)
                self.assertEqual(out['result'], 'confirmed')
                self.assertEqual(out['via'], 'poll')

    def test_owner_always_polls(self):
        reads = 0

        def read_state():
            nonlocal reads
            reads += 1
            return {'owner': 'off' if reads >= 2 else 'agent'}

        with patch.object(control, 'read_state', side_effect=read_state), \
                patch.object(self.rec, 'wait_for', side_effect=AssertionError('owner must poll')):
            out = wait.until({'owner': 'off', 'timeout': 0.5}, recorder=self.rec)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['via'], 'poll')
        self.assertEqual(out['polls'], 2)

    def test_already_holding_predicate_returns_on_first_probe(self):
        with patch.object(host, 'ctl', return_value=json.dumps(layers('panel'))), \
                patch.object(self.rec, 'wait_for', side_effect=AssertionError('should not wait')):
            out = wait.until({'layer': 'panel', 'timeout': 3.0}, recorder=self.rec)
        self.assertEqual(out['result'], 'confirmed')
        self.assertEqual(out['polls'], 1)
        self.assertEqual(out['via'], 'poll')

    def test_mcp_call_tool_passes_recorder(self):
        present = False
        probed = threading.Event()
        notified_at = []

        def ctl(request, *args, **kwargs):
            probed.set()
            return json.dumps(layers('panel') if present else layers())

        def trigger():
            nonlocal present
            self.assertTrue(probed.wait(1.0))
            time.sleep(0.03)
            present = True
            notified_at.append(time.monotonic())
            self.rec.add('openlayer', 'panel')

        t = threading.Thread(target=trigger)
        t.start()
        with patch.object(host, 'ctl', side_effect=ctl):
            res = mcp.call_tool('wait', {'layer': 'panel', 'timeout': 3.0})
        done_at = time.monotonic()
        t.join(1.0)
        self.assertFalse(res['isError'], res)
        body = json.loads(res['content'][0]['text'])
        self.assertEqual(body['result'], 'confirmed')
        self.assertEqual(body['via'], 'events')
        self.assertLess(done_at - notified_at[0], 0.1)


if __name__ == '__main__':
    unittest.main()
