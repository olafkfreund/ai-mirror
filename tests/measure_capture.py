#!/usr/bin/env python3
"""Measure grim capture cost vs. total call time via `ai-mirror mcp`."""

from __future__ import annotations

import argparse
import json
import os
import statistics
import subprocess
import sys
import time
from pathlib import Path

GATE_THRESHOLD = 0.30
ITERATIONS = 30
# Stage 2 (#150): the whole full-output screenshot call must take at most 70% of the baseline's.
STAGE2_KIND = 'screenshot output (image=true)'
STAGE2_RATIO = 0.70


def summarise(rows):
    """Summarise timing rows per call kind.

    Each row is a mapping with:
      - kind: call kind label
      - capture_ms: list[float] or float (capture ms for that call/probe)
      - total_ms: float (total ms for that call; for wait --settled, one probe)

    Gate statistic per call kind:
      median(capture ms per call) / median(total ms per call), computed before rounding.
    Decision: '>= 0.30' if any call kind reaches GATE_THRESHOLD, else 'keep grim'.
    """
    by_kind, through = {}, {}
    for row in rows:
        kind = row['kind']
        cap = row['capture_ms']
        cap_ms = float(sum(cap)) if isinstance(cap, (list, tuple)) else float(cap)
        tot_ms = float(row['total_ms'])
        by_kind.setdefault(kind, []).append((cap_ms, tot_ms))
        if row.get('through_png_ms'):
            through.setdefault(kind, []).append(float(sum(row['through_png_ms'])))

    summary = []
    for kind, pairs in by_kind.items():
        caps = [p[0] for p in pairs]
        tots = [p[1] for p in pairs]
        med_cap = statistics.median(caps)
        med_tot = statistics.median(tots)
        share = (med_cap / med_tot) if med_tot > 0 else 0.0
        summary.append({
            'kind': kind,
            'n': len(pairs),
            'capture_median': med_cap,
            'capture_min': min(caps),
            'capture_max': max(caps),
            'total_median': med_tot,
            'total_min': min(tots),
            'total_max': max(tots),
            'share': share,
            'through_png_median': statistics.median(through[kind]) if kind in through else None,
        })

    passed = any(item['share'] >= GATE_THRESHOLD for item in summary)
    return {
        'kinds': summary,
        'decision': 'stage-2' if passed else 'keep grim',
        'passed': passed,
    }


def format_markdown(result):
    """Format summarise() output as a markdown table and decision line."""
    lines = [
        '| Call kind | n | capture_ms median (min-max) | through_png_ms median | total_ms median (min-max) | share |',
        '|---|---:|---:|---:|---:|---:|',
    ]
    for item in result['kinds']:
        cap_s = f"{item['capture_median']:.1f} ({item['capture_min']:.1f}-{item['capture_max']:.1f})"
        tot_s = f"{item['total_median']:.1f} ({item['total_min']:.1f}-{item['total_max']:.1f})"
        png = item.get('through_png_median')
        png_s = '-' if png is None else f'{png:.1f}'
        lines.append(
            f"| {item['kind']} | {item['n']} | {cap_s} | {png_s} | {tot_s} | {item['share']:.3f} |"
        )
    lines.append('')
    lines.append(
        f"Decision: **{result['decision']}** "
        f"(gate: median(capture_ms) / median(total_ms) >= {GATE_THRESHOLD:.2f})"
    )
    return '\n'.join(lines)


def stage2_gate(before, after, kind=STAGE2_KIND):
    """Compare unrounded median total_ms; None when either side lacks ITERATIONS samples."""
    b = [float(r['total_ms']) for r in before if r['kind'] == kind]
    a = [float(r['total_ms']) for r in after if r['kind'] == kind]
    if len(b) < ITERATIONS or len(a) < ITERATIONS:
        return None
    mb, ma = statistics.median(b), statistics.median(a)
    return {'before': mb, 'after': ma, 'ratio': ma / mb, 'passed': ma <= STAGE2_RATIO * mb}


class _McpClient:
    """Minimal newline-delimited JSON-RPC client for `ai-mirror mcp`."""

    def __init__(self, env, server='ai-mirror'):
        self.proc = subprocess.Popen(
            [server, 'mcp'],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=sys.stderr,
            text=True,
            env=env,
        )
        self._next_id = 1
        self._request('initialize', {
            'protocolVersion': '2024-11-05',
            'capabilities': {},
            'clientInfo': {'name': 'measure_capture', 'version': '1.0'},
        })
        self._notify('notifications/initialized', {})

    def _notify(self, method, params):
        msg = {'jsonrpc': '2.0', 'method': method, 'params': params}
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()

    def _request(self, method, params):
        req_id = self._next_id
        self._next_id += 1
        msg = {'jsonrpc': '2.0', 'id': req_id, 'method': method, 'params': params}
        self.proc.stdin.write(json.dumps(msg) + '\n')
        self.proc.stdin.flush()
        while True:
            line = self.proc.stdout.readline()
            if not line:
                raise RuntimeError('MCP server closed stdout unexpectedly')
            resp = json.loads(line)
            if resp.get('id') == req_id:
                if 'error' in resp:
                    raise RuntimeError(f"MCP error: {resp['error']}")
                return resp['result']

    def call_tool(self, name, arguments=None):
        res = self._request('tools/call', {'name': name, 'arguments': arguments or {}})
        if res.get('isError'):
            raise RuntimeError(f"Tool {name} failed: {res}")
        # The payload is the JSON text item; timings sit beside content (AI_MIRROR_TIMINGS=1).
        out = next((json.loads(c['text']) for c in res.get('content', [])
                    if c.get('type') == 'text' and c['text'].lstrip().startswith('{')), {})
        if 'timings' in res:
            out['timings'] = res['timings']
        return out

    def close(self):
        if self.proc.poll() is None:
            self.proc.stdin.close()
            try:
                self.proc.wait(timeout=5)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                self.proc.wait(timeout=5)


def _unlink_if_exists(path_str):
    if path_str:
        Path(path_str).unlink(missing_ok=True)


def main(window, server='ai-mirror', save=None, baseline=None):
    env = os.environ.copy()
    env['AI_MIRROR_TIMINGS'] = '1'
    client = _McpClient(env, server)
    rows = []
    created_files = []
    try:
        client.call_tool('control', {'mode': 'agent', 'reason': 'measure capture cost (#150)'})
        generation = None
        for _ in range(120):
            st = client.call_tool('status')
            if st.get('owner') == 'agent':
                generation = st['generation']
                break
            if st.get('owner') == 'off':
                raise RuntimeError('Control request was denied or turned off')
            time.sleep(0.25)
        if generation is None:
            raise RuntimeError('Timed out waiting for agent control')

        st = client.call_tool('status')
        monitors = st.get('monitors') or []
        focused = next((m for m in monitors if m.get('focused')), monitors[0])
        out_name = focused['name']
        mx, my, mw, mh = focused['x'], focused['y'], focused['w'], focused['h']
        region = [mx + max(0, (mw - 400) // 2), my + max(0, (mh - 300) // 2), 400, 300]

        # Only the named scratch window is measured, never whichever window happens to be first.
        wins = client.call_tool('windows').get('windows') or []
        if not any(w.get('address') == window for w in wins):
            raise RuntimeError(f'fixture window {window} not found; open a scratch foot window first')
        win_addr = window

        cases = [
            ('screenshot output (image=true)', {'output': out_name}),
            ('screenshot output (image=false)', {'output': out_name, 'image': False}),
            ('screenshot region 400x300 (image=true)', {'region': region}),
            ('screenshot region 400x300 (image=false)', {'region': region, 'image': False}),
            ('screenshot window (image=true)', {'window': win_addr}),
            ('screenshot window (image=false)', {'window': win_addr, 'image': False}),
            ('screenshot window compare=true', {'window': win_addr, 'compare': True, 'generation': generation}),
        ]

        for kind, args in cases:
            for _ in range(ITERATIONS):
                reply = client.call_tool('screenshot', args)
                if 'path' in reply:
                    created_files.append(reply['path'])
                timings = reply.get('timings')
                if timings:
                    rows.append({
                        'kind': kind,
                        'capture_ms': timings['capture_ms'],
                        'through_png_ms': timings.get('through_png_ms'),
                        'total_ms': timings['total_ms'],
                    })

        for _ in range(30):
            settled_reply = client.call_tool('wait', {
                'settled': {'window': win_addr, 'quiet_ms': 200},
                'timeout': 5,
            })
            rows.extend(settled_rows(settled_reply.get('timings')))

        missing = incomplete(rows, [kind for kind, _ in cases])
        if missing:
            # No decision without the evidence: an older server returns no timings at all.
            print(f'incomplete timings, no gate decision: {missing}', file=sys.stderr)
            return 2
        result = summarise(rows)
        print(format_markdown(result))
        if save:
            Path(save).write_text(json.dumps(rows))
        if baseline:
            gate = stage2_gate(json.loads(Path(baseline).read_text()), rows)
            if gate is None:
                print('stage 2: too few full-output screenshot samples, no decision', file=sys.stderr)
                return 2
            print(f"\nStage 2: full-output screenshot total_ms median {gate['before']:.1f} -> "
                  f"{gate['after']:.1f} ms ({gate['ratio']:.3f} of before; pass at <= {STAGE2_RATIO:.2f}): "
                  f"**{'pass' if gate['passed'] else 'miss'}**")
            return 0 if gate['passed'] else 1
        return 0
    finally:
        try:
            client.call_tool('control', {'mode': 'off'})
        except Exception:
            pass
        client.close()
        for path_str in created_files:
            try:
                _unlink_if_exists(path_str)
            except OSError:
                pass


SETTLED = 'wait --settled (1 probe)'


def settled_rows(timings):
    """One row per probe of a settled wait: its capture over that probe, never the whole wait."""
    if not timings or not timings.get('probe_ms'):
        return []
    caps, probes = timings['capture_ms'], timings['probe_ms']
    if len(caps) != len(probes):
        return []  # cannot pair them; incomplete() then refuses a decision
    return [{'kind': SETTLED, 'capture_ms': [cap], 'total_ms': probe} for cap, probe in zip(caps, probes)]


def incomplete(rows, kinds, minimum=ITERATIONS):
    counts = {kind: 0 for kind in [*kinds, SETTLED]}
    for row in rows:
        counts[row['kind']] = counts.get(row['kind'], 0) + 1
    return {kind: n for kind, n in counts.items() if n < minimum}


def _self_test():
    # 0. The settled denominator is each probe, not the whole wait (which includes sleeps).
    reply = {'capture_ms': [40.0, 60.0], 'probe_ms': [80.0, 100.0], 'total_ms': 2000.0}
    rows = settled_rows(reply)
    assert [(r['capture_ms'], r['total_ms']) for r in rows] == [([40.0], 80.0), ([60.0], 100.0)], rows
    assert abs(summarise(rows)['kinds'][0]['share'] - 50.0 / 90.0) < 1e-12  # median 50 of median 90, not of 2000
    assert settled_rows({'capture_ms': [1.0], 'probe_ms': [1.0, 2.0], 'total_ms': 5.0}) == []
    # 0b. Missing timings never reach a decision.
    assert incomplete([], ['screenshot output']) == {'screenshot output': 0, SETTLED: 0}
    assert incomplete([{'kind': SETTLED, 'capture_ms': [1.0], 'total_ms': 2.0}] * ITERATIONS, []) == {}

    # 1. Exact 0.30 boundary must pass the >= 0.30 gate.
    exact = summarise([
        {'kind': 'exact_boundary', 'capture_ms': [30.0], 'total_ms': 100.0},
    ])
    assert exact['passed'] is True, exact
    assert exact['decision'] == 'stage-2', exact
    assert abs(exact['kinds'][0]['share'] - 0.30) < 1e-12, exact

    # 2. Median of per-call shares differs from ratio of medians.
    #    Per-call shares: 0.10, 0.90, 1.00 -> median of shares = 0.90 (would pass).
    #    Ratio of medians: median([10, 90, 10]) / median([100, 100, 10]) = 10 / 100 = 0.10 (must fail).
    diff = summarise([
        {'kind': 'ratio_of_medians', 'capture_ms': [10.0], 'total_ms': 100.0},
        {'kind': 'ratio_of_medians', 'capture_ms': [90.0], 'total_ms': 100.0},
        {'kind': 'ratio_of_medians', 'capture_ms': [10.0], 'total_ms': 10.0},
    ])
    assert diff['passed'] is False, diff
    assert diff['decision'] == 'keep grim', diff
    assert abs(diff['kinds'][0]['share'] - 0.10) < 1e-12, diff

    # 3. Settled denominator is one probe (not the whole wait).
    settled = summarise([
        {'kind': 'wait --settled (1 probe)', 'capture_ms': [12.0], 'total_ms': 50.0},
    ])
    assert settled['passed'] is False, settled
    assert abs(settled['kinds'][0]['share'] - 0.24) < 1e-12, settled

    # 4. Stage 2 gate: unrounded medians, 0.70 boundary passes, too few samples refuse.
    def shots(ms, n=ITERATIONS):
        return [{'kind': STAGE2_KIND, 'capture_ms': [1.0], 'total_ms': ms}] * n
    assert stage2_gate(shots(100.0), shots(70.0))['passed'] is True
    assert stage2_gate(shots(100.0), shots(70.01))['passed'] is False
    assert stage2_gate(shots(100.0, ITERATIONS - 1), shots(50.0)) is None
    assert stage2_gate(shots(100.0), shots(50.0, ITERATIONS - 1)) is None
    # Settled probes carry no through_png_ms and still count as complete.
    assert incomplete([{'kind': SETTLED, 'capture_ms': [1.0], 'through_png_ms': [], 'total_ms': 2.0}] * ITERATIONS, []) == {}
    assert summarise(shots(10.0))['kinds'][0]['through_png_median'] is None

    md = format_markdown(diff)
    assert 'keep grim' in md
    print('measure_capture.py --self-test: OK')
    return 0


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--self-test', action='store_true', help='Run summarise() self-tests')
    parser.add_argument('--window', help='address of the scratch fixture window to measure')
    parser.add_argument('--server', default='ai-mirror', help='ai-mirror executable to run as the MCP server')
    parser.add_argument('--save', help='write the timing rows as JSON, for a later --baseline')
    parser.add_argument('--baseline', help='rows saved by --save on the baseline build; apply the stage-2 gate')
    ns = parser.parse_args()
    if ns.self_test:
        raise SystemExit(_self_test())
    if not ns.window:
        parser.error('--window is required for a live run')
    raise SystemExit(main(ns.window, ns.server, ns.save, ns.baseline))
