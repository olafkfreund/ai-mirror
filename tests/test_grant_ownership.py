"""#40: a grant belongs to whoever was granted it, and only they may end it."""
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

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import api, control, host
from ai_mirror.control import MirrorError

from test_invariants import Base, FakeHelper, grant


class Unattended(Base):
    def setUp(self):
        super().setUp()
        self.policy = control.root() / 'unattended'
        self.policy.touch()
        self.instance = os.environ[host.SIG]
        control.register_server()
        self.addCleanup(control.unregister_server)
        # Revoking this test server must not send SIGUSR1 to the test runner.
        signals = patch.object(control, 'signal_helpers')
        self.signals = signals.start()
        self.addCleanup(signals.stop)

    def arm(self, instance=None):
        return control.arm_unattended(instance or self.instance, self.policy)

    def request(self, instance=None):
        return control.set_owner('agent', 'agent', unattended=(self.policy, instance or self.instance))

    def assert_policy_refusal(self, call):
        with self.assertRaises(MirrorError) as caught:
            call()
        self.assertEqual(caught.exception.code, 'remote_policy')

    def test_missing_unreadable_or_disarmed_state_leaves_no_pending_request(self):
        path = control.root() / 'state.json'
        self.assert_policy_refusal(self.request)
        self.assertFalse(path.exists())

        armed = self.arm()
        with patch.object(Path, 'read_text', side_effect=PermissionError):
            self.assert_policy_refusal(self.request)
        self.assertEqual(control._load(), armed)

        off = control.set_owner('off', 'human')
        self.assertEqual(off['generation'], armed['generation'] + 1)
        self.assertNotIn('armed_instance', off)
        self.assert_policy_refusal(self.request)
        self.assertEqual(control._load(), off)

    def test_disabled_policy_prevents_arming_and_reservation(self):
        armed = self.arm()
        self.policy.unlink()
        self.assert_policy_refusal(self.arm)
        self.assert_policy_refusal(self.request)
        self.assertEqual(control._load(), armed)

    def test_removing_policy_during_watchdog_start_aborts_the_grant(self):
        self.arm()
        with patch.object(control, '_start_watchdog', side_effect=lambda *_: self.policy.unlink()):
            self.assert_policy_refusal(self.request)
        self.assertEqual(control.read_state()['owner'], 'off')
        self.assertEqual(self.bus, {'ScreenReaderEnabled': False, 'IsEnabled': False})

    def test_unregistered_server_cannot_reserve(self):
        armed = self.arm()
        with patch.object(control, 'SERVER', None):
            self.assert_policy_refusal(self.request)
        self.assertEqual(control._load(), armed)

    def test_unregistered_holder_cannot_publish_after_watchdog_start(self):
        self.arm()
        with patch.object(control, '_start_watchdog', side_effect=lambda *_: control.unregister_server()):
            self.assert_policy_refusal(self.request)
        self.assertEqual(control.read_state()['owner'], 'off')

    def test_dead_bound_instance_cannot_reserve(self):
        armed = self.arm()
        with patch.object(control, '_instance_running', return_value=False):
            self.assert_policy_refusal(self.request)
        self.assertEqual(control._load(), armed)

    def test_reservation_and_grant_exclude_other_holders_and_stale_generations(self):
        armed = self.arm()
        other = {'pid': os.getppid(), 'start': control.proc_start(os.getppid())}

        def watchdog(pending, grant):
            self.assertEqual(pending, control._load())
            self.assertEqual(pending['request']['server'], control.SERVER)
            self.assertEqual(pending['instance'], self.instance)
            self.assertEqual(pending['armed_instance'], self.instance)
            with patch.object(control, 'SERVER', other):
                with self.assertRaisesRegex(MirrorError, 'not_owner'):
                    self.request()

        with patch.object(control, '_start_watchdog', side_effect=watchdog):
            granted = self.request()
        self.assertEqual(granted['generation'], armed['generation'] + 2)
        self.assertEqual(granted['held_by'], control.SERVER)
        self.assertEqual(granted['enabled_by'], 'remote-policy')
        self.assertEqual(granted['armed_instance'], self.instance)
        with self.assertRaisesRegex(MirrorError, 'stale_generation'):
            control.require_agent(granted['generation'] - 1)
        with patch.object(control, 'SERVER', other):
            with self.assertRaisesRegex(MirrorError, 'not_owner'):
                self.request()
            with self.assertRaisesRegex(MirrorError, 'not_owner'):
                control.require_agent(granted['generation'])
        self.assertEqual(control.require_agent(granted['generation']), granted)

    def test_stop_during_finalization_invalidates_old_reservation_after_rearm(self):
        self.arm()

        def stopped(pending):
            published = control._load()
            self.assertEqual(published['owner'], 'off')
            self.assertNotIn('armed_instance', published)
            self.assertEqual(published['generation'], pending['generation'] + 1)

        def watchdog(pending, grant):
            self.signals.side_effect = stopped
            control.set_owner('off', 'human')
            self.signals.assert_called_once_with(pending)
            self.assert_policy_refusal(self.request)
            self.arm()

        with patch.object(control, '_start_watchdog', side_effect=watchdog):
            with self.assertRaisesRegex(MirrorError, 'bad_request'):
                self.request()
        state = control.read_state()
        self.assertEqual((state['owner'], state['armed_instance']), ('off', self.instance))
        self.assertEqual(self.request()['generation'], state['generation'] + 2)
        self.assertNotIn('armed_instance', control.set_owner('off', 'human'))

    def test_agent_release_disconnect_and_idle_expiry_preserve_arming(self):
        self.arm()
        control.confirm_request(control.set_owner('agent', 'agent')['request']['id'])
        self.assertEqual(control.set_owner('off', 'agent')['armed_instance'], self.instance)
        self.request()
        self.assertTrue(control.release_if_held(control.SERVER))
        self.assertEqual(control.read_state()['armed_instance'], self.instance)

        granted = self.request()
        with patch.object(control, 'monotonic', return_value=granted['idle_deadline']):
            off = control.read_state()
        self.assertEqual((off['owner'], off['armed_instance']), ('off', self.instance))
        self.assertIn('unused', off['why'])
        self.assertEqual(self.request()['owner'], 'agent')

    def test_replacing_the_compositor_requires_rearm_and_a_new_bound_server(self):
        self.arm()
        self.request()
        with patch.dict(os.environ, {host.SIG: 'replacement'}), \
                patch.object(control, '_instance_running', side_effect=lambda instance: instance == 'replacement'):
            self.assert_policy_refusal(self.request)
            off = control.read_state()
            self.assertEqual(off['owner'], 'off')
            self.assertNotIn('armed_instance', off)
            self.assert_policy_refusal(lambda: self.request('replacement'))
            self.arm('replacement')
            self.assert_policy_refusal(self.request)
            self.assertEqual(self.request('replacement')['instance'], 'replacement')


class Registration(Base):
    """register_server publishes an identity; unregister_server takes it back."""

    def tearDown(self):
        control.SERVER = None
        super().tearDown()

    def test_registering_sets_the_identity(self):
        control.register_server()
        self.addCleanup(control.unregister_server)
        self.assertEqual(control.SERVER['pid'], os.getpid())
        self.assertEqual(control.SERVER['start'], control.proc_start(os.getpid()))

    def test_unregistering_clears_it(self):
        control.register_server()
        control.unregister_server()
        self.assertIsNone(control.SERVER)


class Recording(Base):
    """The request carries who asked; the grant carries who holds it."""

    def tearDown(self):
        control.SERVER = None
        super().tearDown()

    def test_a_cli_grant_is_explicit(self):
        granted = grant()
        self.assertIsNone(granted['held_by'])
        self.assertIn('held_by', granted)  # null, not absent: a CLI caller holds it

    def test_a_server_grant_records_the_server(self):
        control.register_server()
        self.addCleanup(control.unregister_server)
        granted = grant()
        self.assertEqual(granted['held_by'], control.SERVER)

    def test_the_request_carries_it_before_the_answer(self):
        control.register_server()
        self.addCleanup(control.unregister_server)
        pending = control.set_owner('agent', 'agent')
        self.assertEqual(pending['request']['server'], control.SERVER)



class Releasing(Base):
    """Only the holder ends a grant -- and the person at the keyboard, always."""

    def tearDown(self):
        control.SERVER = None
        super().tearDown()

    def as_a_server(self):
        """Use this process's identity without involving subprocess lifecycle."""
        control.SERVER = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        return control.SERVER

    def _grant_held_by(self, held_by):
        grant()
        state = control.read_state()
        if held_by is control.SERVER and held_by is None:
            state.pop('held_by', None)
        else:
            state['held_by'] = held_by
        control._write(state)
        return state

    def test_an_agent_may_end_its_own_grant(self):
        self.as_a_server()
        grant()
        self.assertEqual(control.set_owner('off', 'agent')['owner'], 'off')

    def test_an_agent_may_not_end_a_live_foreign_grant(self):
        self.as_a_server()
        # another process, demonstrably alive: this test's own parent
        self._grant_held_by({'pid': os.getppid(), 'start': control.proc_start(os.getppid())})
        with self.assertRaises(MirrorError) as caught:
            control.set_owner('off', 'agent')
        self.assertEqual(caught.exception.code, 'not_owner')
        self.assertIn('another agent', str(caught.exception))
        self.assertEqual(control.read_state()['owner'], 'agent')

    def test_an_agent_may_not_end_a_cli_grant(self):
        self.as_a_server()
        self._grant_held_by(None)
        with self.assertRaises(MirrorError):
            control.set_owner('off', 'agent')

    def test_a_grant_from_before_this_change_is_still_releasable(self):
        self.as_a_server()
        grant()
        state = control.read_state()
        del state['held_by']
        control._write(state)
        self.assertEqual(control.set_owner('off', 'agent')['owner'], 'off')

    def test_a_grant_whose_holder_is_gone_is_releasable(self):
        self.as_a_server()
        self._grant_held_by({'pid': 2 ** 22, 'start': '12345'})  # no such process
        self.assertEqual(control.set_owner('off', 'agent')['owner'], 'off')

    def test_a_reused_pid_does_not_count_as_the_holder(self):
        self.as_a_server()
        self._grant_held_by({'pid': os.getppid(), 'start': 'not-the-birth-time'})
        self.assertEqual(control.set_owner('off', 'agent')['owner'], 'off')

    def test_the_person_at_the_keyboard_is_never_refused(self):
        self.as_a_server()
        for held_by in ({'pid': os.getppid(), 'start': control.proc_start(os.getppid())}, None):
            self._grant_held_by(held_by)
            self.assertEqual(control.set_owner('off', 'human')['owner'], 'off')


class ServerShutdown(Base):
    """#40: a server ending takes its own grant with it, and nobody else's."""

    def tearDown(self):
        control.SERVER = None
        super().tearDown()

    def test_it_ends_its_own_grant(self):
        control.SERVER = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        mine = control.SERVER
        grant()
        self.assertTrue(control.release_if_held(mine))
        self.assertEqual(control.read_state()['owner'], 'off')

    def test_it_leaves_another_agents_grant_alone(self):
        # The grant this session lost twice on razer: held by someone else's
        # server, ended by ours exiting.
        control.SERVER = {'pid': os.getppid(), 'start': control.proc_start(os.getppid())}
        grant()
        control.SERVER = None
        self.assertFalse(control.release_if_held({'pid': os.getpid(), 'start': 'whatever'}))
        self.assertEqual(control.read_state()['owner'], 'agent')

    def test_it_leaves_a_cli_grant_alone(self):
        grant()  # no SERVER: a CLI caller holds it
        self.assertFalse(control.release_if_held({'pid': os.getpid(), 'start': 'whatever'}))
        self.assertEqual(control.read_state()['owner'], 'agent')

    def test_a_server_that_never_registered_releases_nothing(self):
        grant()
        self.assertFalse(control.release_if_held(None))
        self.assertEqual(control.read_state()['owner'], 'agent')

    def test_it_lapses_its_own_unanswered_request(self):
        control.SERVER = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        mine = control.SERVER
        control.set_owner('agent', 'agent')  # asked, nobody answered yet
        self.assertTrue(control.release_if_held(mine))
        self.assertEqual(control.read_state()['owner'], 'off')


class Audit(Base):
    """#40: the log names which agent, which is what took an hour to work out by hand."""

    def tearDown(self):
        control.SERVER = None
        super().tearDown()

    def _lines(self):
        import json
        path = control.root() / 'audit.jsonl'
        return [json.loads(line) for line in path.read_text().splitlines() if line.strip()]

    def test_a_server_grant_names_the_holder(self):
        control.SERVER = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        grant()
        confirmed = [line for line in self._lines() if line['event'] == 'confirmed'][-1]
        self.assertEqual(confirmed['holder'], os.getpid())

    def test_a_cli_grant_names_nobody(self):
        grant()
        confirmed = [line for line in self._lines() if line['event'] == 'confirmed'][-1]
        self.assertIsNone(confirmed['holder'])

    def test_the_release_names_who_held_it(self):
        control.SERVER = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        grant()
        control.set_owner('off', 'human')
        off = [line for line in self._lines() if line['event'] == 'off'][-1]
        self.assertEqual(off['holder'], os.getpid())


class Lifecycle(Base):
    def worker(self, call):
        errors = []

        def run():
            try:
                call()
            except Exception as exc:
                errors.append(exc)

        thread = threading.Thread(target=run, daemon=True)
        thread.start()
        self.addCleanup(thread.join, 3)
        return thread, errors

    def test_other_server_cannot_replace_pending_or_active_grant(self):
        holder = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        other = {'pid': os.getppid(), 'start': control.proc_start(os.getppid())}
        with patch.object(control, 'SERVER', holder):
            pending = control.set_owner('agent', 'agent')
            self.assertEqual(control.set_owner('agent', 'agent'), pending)
        with patch.object(control, 'SERVER', other):
            for mode in ('agent', 'off'):
                with self.assertRaisesRegex(MirrorError, 'not_owner'):
                    control.set_owner(mode, 'agent')
        state = control.confirm_request(pending['request']['id'])
        for server in (holder, other, None):
            with patch.object(control, 'SERVER', server):
                with self.assertRaisesRegex(MirrorError, 'not_owner'):
                    control.set_owner('agent', 'agent')
        self.assertEqual(control.read_state(), state)

    def test_legacy_grant_denies_writes_and_can_be_requested_again(self):
        state = grant()
        state.pop('held_by')
        control._write(state)
        with self.assertRaisesRegex(MirrorError, 'must be renewed'):
            control.require_agent(state['generation'])
        self.assertEqual(control.set_owner('agent', 'agent')['owner'], 'pending')

    def test_old_exit_cannot_release_a_later_grant_even_to_same_holder(self):
        holder = {'pid': os.getpid(), 'start': control.proc_start(os.getpid())}
        with patch.object(control, 'SERVER', holder):
            old = grant()['generation']
            new = grant()
            self.assertFalse(control.release_if_held(holder, old))
            self.assertEqual(control.read_state(), new)

    def test_stop_during_slow_confirmation_invalidates_the_exact_request(self):
        pending = control.set_owner('agent', 'agent')
        preflight, resume = threading.Event(), threading.Event()

        def baseline():
            preflight.set()
            if not resume.wait(3):
                raise AssertionError('stop was held by the compositor query')
            return []

        with patch.object(control, '_baseline_surfaces', baseline):
            thread, errors = self.worker(lambda: control.confirm_request(pending['request']['id']))
            self.assertTrue(preflight.wait(3))
            try:
                self.assertEqual(control.set_owner('off', 'human')['owner'], 'off')
                new = control.set_owner('agent', 'agent')
            finally:
                resume.set()
            thread.join(3)
        self.assertEqual([error.code for error in errors], ['bad_request'])
        self.assertEqual(control.read_state(), new)

    def test_stop_serializes_with_an_admitted_refresh(self):
        grant_state = grant()
        refreshing, resume, stopping = threading.Event(), threading.Event(), threading.Event()
        original = control._write

        def write(state):
            if state.get('owner') == 'agent':
                refreshing.set()
                if not resume.wait(3):
                    raise AssertionError('refresh stalled')
            return original(state)

        def stop():
            stopping.set()
            control.set_owner('off', 'human')

        with patch.object(control, '_write', write):
            refresh, errors = self.worker(lambda: control.require_agent(grant_state['generation'], refresh=True))
            try:
                self.assertTrue(refreshing.wait(3))
                stopper, stop_errors = self.worker(stop)
                self.assertTrue(stopping.wait(3))
                self.assertEqual(control._load()['owner'], 'agent')
            finally:
                resume.set()
            refresh.join(3)
            stopper.join(3)
        self.assertEqual(errors + stop_errors, [])
        self.assertEqual(control.read_state()['owner'], 'off')
        self.assertEqual(control.read_state()['generation'], grant_state['generation'] + 1)

    def test_stop_publishes_and_signals_before_slow_or_failed_cleanup(self):
        generation = grant()['generation']
        signalled, cleanup, resume = threading.Event(), threading.Event(), threading.Event()

        def signal(state):
            self.assertEqual(control._load()['owner'], 'off')
            self.assertEqual(state['generation'], generation)
            signalled.set()

        def delayed(*args):
            self.assertTrue(signalled.is_set())
            cleanup.set()
            if not resume.wait(3):
                raise AssertionError('cleanup stalled')
            raise OSError('cleanup failed')

        with patch.object(control, 'signal_helpers', signal), patch.object(control, '_cleanup_a11y', delayed):
            stopper, errors = self.worker(lambda: control.set_owner('off', 'human'))
            try:
                self.assertTrue(cleanup.wait(3))
                with self.assertRaises(MirrorError):
                    control.run_batch(['K 30 1'], generation, FakeHelper())
            finally:
                resume.set()
            stopper.join(3)
        self.assertEqual(errors, [])
        self.assertEqual(control.read_state()['owner'], 'off')

    def test_stale_or_foreign_helper_record_does_not_receive_the_signal(self):
        state = grant()
        record = {'pid': os.getpid(), 'start': control.proc_start(os.getpid()),
                  'instance': state['instance'], 'generation': state['generation'], 'holder': None}
        for fields in ({'generation': state['generation'] - 1}, {'instance': 'other'},
                       {'start': 'reused'}, {'holder': {'pid': 1}}):
            control.atomic_write_json(control._helper_record(), record | fields)
            with patch.object(control.os, 'pidfd_open') as open_pid:
                control.signal_helpers(state)
            open_pid.assert_not_called()

    def test_status_expires_at_same_monotonic_deadline_as_the_write_gate(self):
        state = grant()
        with patch.object(host, 'monitors', return_value=[]), \
                patch.object(control, 'monotonic', return_value=state['idle_deadline']):
            status = api.run('status')
            self.assertEqual((status['owner'], status['generation']), ('off', state['generation'] + 1))
            with self.assertRaisesRegex(MirrorError, 'went unused'):
                control.require_agent(state['generation'])

    def test_watchdog_start_failure_rolls_back_provisional_accessibility(self):
        pending = control.set_owner('agent', 'agent')
        with patch.object(control, '_start_watchdog', side_effect=MirrorError('unavailable')):
            with self.assertRaisesRegex(MirrorError, 'unavailable'):
                control.confirm_request(pending['request']['id'])
        self.assertEqual(control._load()['owner'], 'off')
        self.assertEqual(self.bus, {'ScreenReaderEnabled': False, 'IsEnabled': False})
        self.assertFalse((control.root() / 'a11y-restore.json').exists())


class WatchdogProcess(Base):
    def setUp(self):
        super().setUp()
        # Runs before Base removes the temp dir (LIFO): a detached watchdog still
        # taking the control lock there broke the removal once (#158).
        self.addCleanup(self.wait_for_watchdogs, os.environ['XDG_RUNTIME_DIR'])
        # A named, disposable process stands in for the compositor. The child
        # env carries no real display or bus and all paths live under this test.
        self.env = {'PATH': os.environ['PATH'], 'XDG_RUNTIME_DIR': os.environ['XDG_RUNTIME_DIR'],
                    host.SIG: os.environ[host.SIG], 'PYTHONPATH': str(Path(control.__file__).parents[1]),
                    'DBUS_SESSION_BUS_ADDRESS': f'unix:path={os.environ["XDG_RUNTIME_DIR"]}/no-session'}
        compositor = self.child(
            "import ctypes, signal; ctypes.CDLL(None).prctl(15, b'Hyprland-test', 0, 0, 0); "
            "print('ready', flush=True); signal.pause()")
        self.assertEqual(self.line(compositor), 'ready')
        path = Path(self.env['XDG_RUNTIME_DIR']) / 'hypr' / self.env[host.SIG] / 'hyprland.lock'
        path.parent.mkdir(parents=True)
        path.write_text(f'{compositor.pid}\n')
        executable = Path(self.env['XDG_RUNTIME_DIR']) / 'fake-helper'
        self.input_log = executable.with_suffix('.log')
        executable.write_text(f'#!{sys.executable}\n' + '''
import os
from pathlib import Path
import sys

log = Path(os.environ['XDG_RUNTIME_DIR']) / 'fake-helper.log'
print('READY', flush=True)
for line in sys.stdin:
    if line.strip() == 'K 30 1':
        log.write_text('pressed')
    print('OK', flush=True)
if log.exists():
    log.write_text('released')
''')
        executable.chmod(0o700)
        self.env['AI_MIRROR_HELPER'] = str(executable)

    def wait_for_watchdogs(self, runtime):
        """Fail, never kill, if this test's watchdog outlives control by 5 s."""
        mine = f'XDG_RUNTIME_DIR={runtime}'.encode()

        def alive():
            pids = []
            for proc in Path('/proc').iterdir():
                try:
                    if not proc.name.isdigit() or proc.stat().st_uid != os.getuid():
                        continue
                    if b'_watchdog' in (proc / 'cmdline').read_bytes().split(b'\0') \
                            and mine in (proc / 'environ').read_bytes().split(b'\0'):
                        pids.append(int(proc.name))
                except OSError:
                    continue
            return pids

        deadline = time.monotonic() + 5
        while (pids := alive()) and time.monotonic() < deadline:
            time.sleep(.05)
        self.assertEqual(pids, [], 'grant watchdog still running at cleanup')

    def child(self, code, *args):
        proc = subprocess.Popen([sys.executable, '-c', code, *args], env=self.env,
                                stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)

        def cleanup():
            if proc.poll() is None:
                proc.kill()
            proc.communicate(timeout=3)

        self.addCleanup(cleanup)
        return proc

    def line(self, proc):
        self.assertTrue(select.select([proc.stdout], [], [], 5)[0], 'child did not report readiness')
        return proc.stdout.readline().strip()

    def confirm(self, pending, startup_failure=False):
        code = ("from ai_mirror import cli, control; import sys; "
                "control._baseline_surfaces=lambda: []; "
                "control._a11y_setup=lambda _: {}; ")
        if startup_failure:
            code += "control.sys.executable='/does-not-exist'; "
        child = self.child(code + "sys.exit(cli.main(sys.argv[1:]))",
                           'control', 'confirm', pending['request']['id'])
        result, _ = child.communicate(timeout=5)
        return child.returncode, json.loads(result)

    def expire_after_readiness(self):
        # A loaded runner can take seconds to start the synthetic input helper.
        with control.locked('control'):
            state = control._load()
            self.assertEqual(state['owner'], 'agent')
            control._write({**state, 'idle_deadline': control.monotonic()})

    def wait_off(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            state = control._load()  # a status call would itself perform expiry
            if state['owner'] == 'off':
                return state
            time.sleep(.05)
        self.fail('detached watchdog did not revoke')

    def wait_released(self):
        deadline = time.monotonic() + 5
        while time.monotonic() < deadline:
            if self.input_log.read_text() == 'released':
                return
            time.sleep(.05)
        self.fail('helper did not receive EOF and release held input')

    def held_cli_helper(self, generation):
        proc = self.child(
            "from ai_mirror import control, host; import signal, sys; "
            "host.layout_box=lambda: (0, 0, 20, 20); host.check_display=lambda: None; "
            "signal.signal(signal.SIGUSR1, lambda *_: control.HELPER.abort()); "
            "control.run_batch(['K 30 1'], int(sys.argv[1])); "
            "print('holding', flush=True); signal.pause()",
            str(generation))
        self.assertEqual(self.line(proc), 'holding')
        self.assertEqual(self.input_log.read_text(), 'pressed')
        return proc

    def held_mcp_helper(self):
        proc = self.child(
            "from ai_mirror import control, host, mcp; import signal, sys; "
            "host.layout_box=lambda: (0, 0, 20, 20); host.check_display=lambda: None; "
            "signal.signal(signal.SIGUSR1, mcp.release); control.register_server(); "
            "print('registered', flush=True); "
            "control.run_batch(['K 30 1'], int(sys.stdin.readline())); "
            "print('holding', flush=True); signal.pause()")
        self.assertEqual(self.line(proc), 'registered')
        identity = {'pid': proc.pid, 'start': control.proc_start(proc.pid)}
        with patch.object(control, 'SERVER', identity):
            pending = control.set_owner('agent', 'agent')
        code, granted = self.confirm(pending)
        self.assertEqual(code, 0, granted)
        proc.stdin.write(str(granted['generation']) + '\n')
        proc.stdin.flush()
        self.assertEqual(self.line(proc), 'holding')
        self.assertEqual(self.input_log.read_text(), 'pressed')
        return proc

    def test_watchdog_survives_cli_confirm_and_releases_a_cli_hold(self):
        code, granted = self.confirm(control.set_owner('agent', 'agent'))
        self.assertEqual(code, 0, granted)
        self.held_cli_helper(granted['generation'])
        self.expire_after_readiness()
        self.assertIn('unused', self.wait_off()['why'])
        self.wait_released()

    def test_watchdog_releases_an_idle_mcp_hold(self):
        self.held_mcp_helper()
        self.expire_after_readiness()
        self.assertIn('unused', self.wait_off()['why'])
        self.wait_released()

    def test_human_stop_releases_an_mcp_hold(self):
        self.held_mcp_helper()
        self.assertEqual(control.set_owner('off', 'human')['owner'], 'off')
        self.wait_released()

    def test_hard_mcp_exit_revokes_before_the_idle_deadline(self):
        holder = self.held_mcp_helper()
        deadline = control._load()['idle_deadline']
        holder.kill()
        holder.wait(timeout=3)
        final = self.wait_off()
        self.assertIn('server exited', final['why'])
        self.assertLess(time.monotonic(), deadline)
        self.wait_released()

    def test_real_confirmation_subprocess_fails_closed_without_watchdog(self):
        code, result = self.confirm(control.set_owner('agent', 'agent'), startup_failure=True)
        self.assertEqual((code, result['error']['code']), (1, 'unavailable'))
        self.assertEqual(control._load()['owner'], 'off')


if __name__ == '__main__':
    unittest.main()
