#!/usr/bin/env python3
"""Live AT-SPI events measurement (#150, plan 2026-12-18-150-atspi-events step 6).

Run against scratch apps already on screen, each showing a checkbox named
`CHECKBOX <label>` and a button `aim150 dialog <label>` that opens a dialog on Return, under an owner-confirmed grant (the script asks; the owner answers):

    python3 -I tests/measure_atspi.py --server <ai-mirror> --app gtk3=<window title> ...

For each app it runs 20 `input` Return with `confirm: focus_changed` (the dialog takes the
window focus; it closes itself), then 20 `a11y_act click` on the checkbox,
first with events (AI_MIRROR_ATSPI=1) and then polling (AI_MIRROR_ATSPI=0), and prints a
markdown table. `--self-test` checks the summary without a desktop.
"""
import argparse
import json
import os
import statistics
import subprocess
import sys
import time

CHECKBOX = 'aim150 checkbox'
TRIALS = 20


class Client:
    """Newline-delimited JSON-RPC client for `ai-mirror mcp`."""

    def __init__(self, server, atspi):
        env = dict(os.environ, AI_MIRROR_ATSPI=atspi)
        self.proc = subprocess.Popen([server, 'mcp'], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                     stderr=sys.stderr, text=True, env=env)
        self.next_id = 1
        self.request('initialize', {'protocolVersion': '2024-11-05', 'capabilities': {},
                                    'clientInfo': {'name': 'measure_atspi', 'version': '1'}})
        self.send({'jsonrpc': '2.0', 'method': 'notifications/initialized', 'params': {}})

    def send(self, msg):
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()

    def request(self, method, params):
        rid, self.next_id = self.next_id, self.next_id + 1
        self.send({'jsonrpc': '2.0', 'id': rid, 'method': method, 'params': params})
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError('the MCP server closed stdout')
            resp = json.loads(line)
            if resp.get('id') == rid:
                if 'error' in resp:
                    raise RuntimeError(f"MCP error: {resp['error']}")
                return resp['result']

    def tool(self, tool_name, **args):
        """Return (payload, is_error); a tool error is data here (not_confirmed is a result)."""
        res = self.request("tools/call", {"name": tool_name, "arguments": args})
        text = next((c['text'] for c in res.get('content', []) if c.get('type') == 'text'), '{}')
        try:
            payload = json.loads(text)
        except ValueError:
            payload = {'message': text}
        return payload, bool(res.get('isError'))

    def close(self):
        try:
            self.tool('control', mode='off')
        except Exception:
            pass
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()


def outcome(payload, is_error):
    """One click reply as a support-table cell: verified-<where>, observed-<where>, or the error code."""
    if is_error:
        return payload.get('code') or 'error'
    where = (payload.get('observed') or {}).get('where')
    if payload.get('verified') is True:
        return f'verified-{where}' if where else 'verified'
    if where:
        return f'observed-{where}'
    if payload.get('delivered'):
        return 'delivered'  # observation withheld
    return 'unverified' if payload.get('ok') else 'unknown'  # the plain readback: verified null


def grant(client):
    client.tool('control', mode='agent')
    deadline = time.monotonic() + 30
    while time.monotonic() < deadline:
        status, _ = client.tool('status')
        if status.get('owner') == 'agent':
            return status['generation']
        if status.get('owner') == 'off':
            raise RuntimeError('control was declined or expired')
        time.sleep(0.2)
    raise RuntimeError('no answer to the control request')


class Stop(Exception):
    """The person declined, or control was lost: no further action or grant request."""


STOP_CODES = ('declined', 'not_owner', 'stale_generation')


def unique(client, name):
    """(element, None) for the one accessible element with exactly this name, else (None, reason)."""
    found, _ = client.tool('a11y_find', name=name)
    nodes = [n for n in found.get('nodes', []) if n.get('name') == name]
    if len(nodes) > 1:
        return None, 'ambiguous'  # two elements with one name: refuse, never guess
    return (nodes[0], None) if nodes else (None, 'no-accessible')


def measure_app(client, label, title):
    rows = []
    generation = grant(client)
    windows, _ = client.tool('windows')
    window = next((w['address'] for w in windows.get('windows', []) if str(w.get('title', '')).startswith(title)), None)
    if window is None:
        return [{'probe': 'click', 'outcome': 'no-window', 'ms': None}]
    client.tool('window', action='focus', address=window, generation=generation)
    time.sleep(0.5)  # the toolkit's accessible focus follows the window activation
    node, missing = unique(client, f'{CHECKBOX} {label}')  # one name per app: the browsers would otherwise share it
    button, _ = unique(client, f'aim150 dialog {label}')
    for _ in range(TRIALS if button else 0):
        # Verified focus on a plainly named button: Enter on an unknown focus asks the person (risk.py).
        for _attempt in range(2):  # one retry: focus can lag the window activation
            focused, failed = client.tool('a11y_act', node=button['id'], action='focus',
                                          generation=generation, timeout=1)
            if not failed and focused.get('verified') is True:
                break
            if failed and focused.get('code') in STOP_CODES:
                break
            time.sleep(0.3)
        if failed and focused.get('code') in STOP_CODES:
            raise Stop(focused.get('code'))
        if failed or focused.get('verified') is not True:
            rows.append({'probe': 'focus_changed', 'ms': None,
                         'outcome': f"no-focus-{focused.get('code') or 'unverified'}"})
            break  # Enter without a known focus would ask the person
        started = time.perf_counter()
        payload, err = client.tool('input', generation=generation, window=window,
                                   actions=[{'type': 'key', 'keys': ['ENTER']}],
                                   confirm={'focus_changed': True, 'timeout': 2})
        result = (payload.get('confirm') or {}).get('result') if not err else payload.get('code')
        rows.append({'probe': 'focus_changed', 'outcome': result or 'unknown',
                     'ms': (time.perf_counter() - started) * 1000})
        if result in STOP_CODES:
            raise Stop(result)  # never put a run of questions in front of the person
        time.sleep(0.6)  # the fixture's dialog closes itself after 300 ms
    for _ in range(TRIALS):
        if node is None:
            rows.append({'probe': 'click', 'outcome': missing, 'ms': None})
            break
        started = time.perf_counter()
        payload, err = client.tool('a11y_act', node=node['id'], action='click', generation=generation,
                                   expect={'name': node['name'], 'role': node['role']}, timeout=2)
        rows.append({'probe': 'click', 'outcome': outcome(payload, err),
                     'ms': (time.perf_counter() - started) * 1000})
        if err and payload.get('code') in STOP_CODES:
            raise Stop(payload['code'])
        time.sleep(0.15)
    client.tool('control', mode='off')
    return rows


def summarise(rows):
    """Per probe: counts of each outcome and the median ms of the successful ones."""
    out = {}
    for probe in ('click', 'focus_changed'):
        mine = [r for r in rows if r['probe'] == probe]
        # Latency of every reply that answered (verified, observed, unverified, confirmed), not errors.
        ok = [r['ms'] for r in mine if r['ms'] is not None
              and r['outcome'].split('-')[0] in ('verified', 'observed', 'unverified', 'confirmed')]
        counts = {}
        for r in mine:
            counts[r['outcome']] = counts.get(r['outcome'], 0) + 1
        out[probe] = {'counts': counts, 'median_ms': round(statistics.median(ok), 1) if ok else None}
    return out


def verdict(events, polling):
    """O2 (revised): every click verifies on its own element, and confirmed focus is no slower than polling.

    Returns 'pass', 'fail' or 'not applicable' (the toolkit exposes no element event to verify on).
    """
    clicks = events['click']['counts']
    if clicks.get('verified-element', 0) == 0:
        return 'not applicable'
    if clicks.get('verified-element') != TRIALS:
        return 'fail'
    e, p = events['focus_changed'], polling['focus_changed']
    if not (e['counts'] or p['counts']):
        return 'pass'  # no dialog fixture for this app: the click alone is the claim
    full = all(c.get('confirmed', 0) == TRIALS for c in (e['counts'], p['counts']))
    return 'pass' if full and e['median_ms'] <= p['median_ms'] else 'fail'


def table(results):
    lines = ['| App | Mode | Click outcomes | Click median ms | focus_changed outcomes | focus_changed median ms |',
             '|---|---|---|---:|---|---:|']
    for app, modes in results.items():
        for mode, s in modes.items():
            fmt = lambda c: ', '.join(f'{k} {v}' for k, v in sorted(c.items())) or 'none'
            lines.append(f"| {app} | {mode} | {fmt(s['click']['counts'])} | {s['click']['median_ms']} | "
                         f"{fmt(s['focus_changed']['counts'])} | {s['focus_changed']['median_ms']} |")
    return '\n'.join(lines)


def main(server, apps):
    results = {}
    for mode, atspi in (('events', '1'), ('polling', '0')):
        client = Client(server, atspi)
        try:
            for label, title in apps:
                results.setdefault(label, {})[mode] = summarise(measure_app(client, label, title))
                print(f'{label} {mode}: {results[label][mode]}', file=sys.stderr, flush=True)
        except Stop as stop:
            print(f'stopped: {stop}; no further action or control request', file=sys.stderr)
            return 3
        finally:
            client.close()
    print(table(results))
    for label, modes in results.items():
        print(f"{label}: {verdict(modes['events'], modes['polling'])}")
    return 0


def self_test():
    def rows(click, n, focus=()):
        return ([{'probe': 'click', 'outcome': click, 'ms': 20.0}] * n
                + [{'probe': 'focus_changed', 'outcome': 'confirmed', 'ms': ms} for ms in focus])
    events = summarise(rows('verified-element', TRIALS, [70.0] * TRIALS))
    assert events['click'] == {'counts': {'verified-element': TRIALS}, 'median_ms': 20.0}, events
    assert events['focus_changed']['median_ms'] == 70.0, events
    polling = summarise(rows('unverified', TRIALS, [100.0] * TRIALS))
    assert verdict(events, polling) == 'pass'
    assert verdict(summarise(rows('verified-element', TRIALS, [101.0] * TRIALS)), polling) == 'fail'
    assert verdict(summarise(rows('verified-element', TRIALS - 1)), polling) == 'fail'
    assert verdict(events, summarise(rows('unverified', TRIALS, [100.0]))) == 'fail'  # one polling sample is not a comparison
    assert verdict(summarise(rows('verified-element', TRIALS)), summarise(rows('unverified', TRIALS))) == 'pass'
    assert verdict(summarise(rows('observed-window', TRIALS)), polling) == 'not applicable'
    assert outcome({'verified': None, 'observed': {'where': 'window'}}, False) == 'observed-window'
    assert outcome({'code': 'not_confirmed'}, True) == 'not_confirmed'
    assert outcome({'ok': True, 'verified': None}, False) == 'unverified'
    assert outcome({'ok': True, 'delivered': True}, False) == 'delivered'
    assert summarise([])['click'] == {'counts': {}, 'median_ms': None}

    class Fake:
        def __init__(self, nodes): self.nodes = nodes
        def tool(self, _name, **_args): return {'nodes': self.nodes}, False
    one = {'id': '1.0', 'name': 'x', 'role': 'check box'}
    assert unique(Fake([one]), 'x') == (one, None)
    assert unique(Fake([one, dict(one, id='2.0')]), 'x') == (None, 'ambiguous')
    assert unique(Fake([dict(one, name='xy')]), 'x') == (None, 'no-accessible')
    print('measure_atspi.py --self-test: OK')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument('--self-test', action='store_true')
    parser.add_argument('--server', default='ai-mirror')
    parser.add_argument('--app', action='append', default=[], metavar='LABEL=WINDOW_TITLE')
    args = parser.parse_args()
    if args.self_test:
        raise SystemExit(self_test())
    if not args.app:
        parser.error('give at least one --app LABEL=WINDOW_TITLE')
    raise SystemExit(main(args.server, [tuple(a.split('=', 1)) for a in args.app]))
