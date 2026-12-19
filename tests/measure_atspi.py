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


def measure_app(client, label, title):
    rows = []
    generation = grant(client)
    windows, _ = client.tool('windows')
    window = next((w['address'] for w in windows.get('windows', []) if str(w.get('title', '')).startswith(title)), None)
    if window is None:
        return [{'probe': 'click', 'outcome': 'no-window', 'ms': None}]
    client.tool('window', action='focus', address=window, generation=generation)
    name = f'{CHECKBOX} {label}'  # one name per app: the browsers would otherwise share it
    found, _ = client.tool('a11y_find', name=name)
    nodes = [n for n in found.get('nodes', []) if n.get('name') == name]
    found, _ = client.tool('a11y_find', name=f'aim150 dialog {label}')
    buttons = [n for n in found.get('nodes', []) if n.get('name') == f'aim150 dialog {label}']
    for _ in range(TRIALS if buttons else 0):
        # Known focus on a plainly named button: Enter on an unknown focus asks the person (risk.py).
        focused, failed = client.tool('a11y_act', node=buttons[0]['id'], action='focus',
                                      generation=generation, timeout=1)
        if failed:
            rows.append({'probe': 'focus_changed', 'outcome': f"no-focus-{focused.get('code')}", 'ms': None})
            break  # Enter without a known focus would ask the person
        started = time.perf_counter()
        payload, err = client.tool('input', generation=generation, window=window,
                                   actions=[{'type': 'key', 'keys': ['ENTER']}],
                                   confirm={'focus_changed': True, 'timeout': 2})
        result = (payload.get('confirm') or {}).get('result') if not err else payload.get('code')
        rows.append({'probe': 'focus_changed', 'outcome': result or 'unknown',
                     'ms': (time.perf_counter() - started) * 1000})
        if result in ('declined', 'not_owner'):
            break  # never put a run of questions in front of the person
        time.sleep(0.6)  # the fixture's dialog closes itself after 300 ms
    for _ in range(TRIALS):
        if not nodes:
            rows.append({'probe': 'click', 'outcome': 'no-accessible', 'ms': None})
            break
        node = nodes[0]
        started = time.perf_counter()
        payload, err = client.tool('a11y_act', node=node['id'], action='click', generation=generation,
                                   expect={'name': node['name'], 'role': node['role']}, timeout=2)
        rows.append({'probe': 'click', 'outcome': outcome(payload, err),
                     'ms': (time.perf_counter() - started) * 1000})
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


def passes(events, polling):
    """The plan's bar: the click verifies on its element, and focus_changed is at most half of polling."""
    click = events['click']['counts']
    focus_e, focus_p = events['focus_changed']['median_ms'], polling['focus_changed']['median_ms']
    return (click.get('verified-element', 0) >= TRIALS * 3 // 4
            and focus_e is not None and focus_p is not None and focus_e <= focus_p / 2)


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
        finally:
            client.close()
    print(table(results))
    for label, modes in results.items():
        print(f"{label}: {'pass' if passes(modes['events'], modes['polling']) else 'below the bar'}")
    return 0


def self_test():
    rows = ([{'probe': 'click', 'outcome': 'verified-element', 'ms': 40.0}] * 15
            + [{'probe': 'click', 'outcome': 'not_confirmed', 'ms': 2000.0}] * 5
            + [{'probe': 'focus_changed', 'outcome': 'confirmed', 'ms': ms} for ms in (30.0, 50.0, 70.0)])
    events = summarise(rows)
    assert events['click'] == {'counts': {'verified-element': 15, 'not_confirmed': 5}, 'median_ms': 40.0}, events
    assert events['focus_changed']['median_ms'] == 50.0, events
    polling = summarise([{'probe': 'focus_changed', 'outcome': 'confirmed', 'ms': 100.0}])
    assert passes(events, polling)
    assert not passes(events, summarise([{'probe': 'focus_changed', 'outcome': 'confirmed', 'ms': 99.0}]))
    assert not passes(summarise(rows[5:]), polling)  # 10 of 20 verified is below 15
    assert outcome({'verified': None, 'observed': {'where': 'window'}}, False) == 'observed-window'
    assert outcome({'code': 'not_confirmed'}, True) == 'not_confirmed'
    assert outcome({'ok': True, 'delivered': True}, False) == 'delivered'
    assert summarise([])['click'] == {'counts': {}, 'median_ms': None}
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
