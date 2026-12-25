"""Synthetic tool effects behind the real MCP framing, dispatcher and grant registry."""
import base64
import os
from pathlib import Path
import select
import sys
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'src'))
from ai_mirror import a11y, api, control, events, guard, host, mcp

PNG = base64.b64decode(
    'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII='
)


def serve(runtime, legacy_only=False):
    guard.arm()
    os.environ['AI_MIRROR_ATSPI'] = '0'
    os.environ['XDG_RUNTIME_DIR'] = runtime
    os.environ['XDG_CONFIG_HOME'] = runtime
    os.environ[host.SIG] = 'mcp-fixture'
    run = api.run
    dispatch = mcp.Protocol.dispatch

    def log(marker):
        with (Path(runtime) / 'effects.log').open('a') as out:
            print(marker, file=out)

    def fake_tool(name, args, *, by='human', cancel=None, can_observe=None):
        if name == 'screenshot':
            Path(args['out']).write_bytes(PNG)
            return {'path': args['out'], 'width': 1, 'height': 1, 'region': [0, 0, 1, 1],
                    'generation': 1, 'owner': 'off', 'output': 'fixture'}
        if name == 'clipboard':
            return {'bytes': len(args['text'].encode())}
        if name == 'wait':
            layer = args['layer']
            log(layer)
            if layer == 'grant':
                return control.confirm_request(control.read_state()['request']['id'])
            if layer in ('block', 'block-again'):
                reader, writer = os.pipe()
                try:
                    # The capture pipe never becomes readable. Only cancellation can wake it.
                    ready, _, _ = select.select([reader, cancel], [], [], 10)
                    assert cancel in ready, 'blocked tool did not receive cancellation'
                    log('cancelled')
                    cancel.check()
                finally:
                    os.close(reader)
                    os.close(writer)
            return {'layer': layer}
        return run(name, args, by=by, cancel=cancel, can_observe=can_observe)

    def fake_dispatch(protocol, method, params, cancel):
        if legacy_only and method == 'server/discover':
            raise mcp.ProtocolError(-32601, 'Method not found')
        return dispatch(protocol, method, params, cancel)

    with (patch.object(host, 'resolve', return_value=None),
          patch.object(host, 'layers', return_value=[]),
          patch.object(events, 'start'),
          patch.object(control, '_instance_running', return_value=True),
          patch.object(control, '_a11y_setup', return_value={}),
          patch.object(control, '_start_watchdog'),
          patch.object(control.HELPER, 'abort', lambda: log('abort')),
          patch.object(a11y, 'release_bus'),
          patch.object(api, 'run', fake_tool),
          patch.object(mcp.Protocol, 'dispatch', fake_dispatch)):
        return mcp.main()


if __name__ == '__main__':
    raise SystemExit(serve(sys.argv[1], 'legacy-only' in sys.argv[2:]))
