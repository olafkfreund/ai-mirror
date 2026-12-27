"""One accessibility lookup in a child process, for the `element` watch (#164).

libatspi keeps one timeout and other unlocked state per process, so only the MCP
server's main thread may use it. The watch thread asks a child instead.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from . import a11y, guard, wait
from .control import MirrorError

STEP = 0.05     # seconds between looks at `stopped`


def _spawn():
    guard.check('accessibility probe', 'a11y_probe._spawn')
    return subprocess.Popen([sys.executable, '-m', 'ai_mirror.a11y_probe'],
                            env=dict(os.environ, PYTHONPATH=os.pathsep.join(filter(None, (
                                str(Path(__file__).resolve().parents[1]), os.environ.get('PYTHONPATH'))))),
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)


def ask(value: dict, budget: float, stopped, *, absent: bool = False):
    """Whether an element matching `value` is showing. False once `stopped()` or out of budget.
    wait.WITHHELD when it was not found and something private was not looked into.

    `absent`: a no will be taken as proof that it is gone, so the child also checks unnamed controls.
    """
    deadline = time.monotonic() + budget
    request = json.dumps({'query': value, 'absent': absent, 'deadline': deadline}).encode()
    with _spawn() as child:
        try:
            while True:
                left = deadline - time.monotonic()
                if left <= 0 or stopped():
                    return False
                try:
                    out, _ = child.communicate(request, timeout=min(STEP, left))
                    break
                except subprocess.TimeoutExpired:
                    request = None      # already handed over; a second input is refused
        finally:
            child.kill()    # does nothing once the child has been reaped
    try:
        reply = json.loads(out)
    except ValueError:
        reply = None
    if (child.returncode == 0 and isinstance(reply, dict) and reply.keys() == {'found', 'complete', 'withheld'}
            and all(type(flag) is bool for flag in reply.values()) and (reply['found'] or reply['complete'])):
        return reply['found'] or (wait.WITHHELD if reply['withheld'] else False)
    if time.monotonic() >= deadline or stopped():
        return False
    raise MirrorError('unavailable', 'accessibility search failed or was incomplete')


def main() -> None:
    request = json.load(sys.stdin)
    result = a11y.look(request['query'], absent=request['absent'], enable=False, deadline=request['deadline'])
    withheld = bool(result.get('withheld'))
    # Booleans only: nodes and find's note hold names from the screen.
    print(json.dumps({'found': bool(result['nodes']), 'withheld': withheld,
                      'complete': not result.get('truncated') and not result.get('unreadable')
                                  and (result.get('content') is not False or withheld)}))


if __name__ == '__main__':
    main()
