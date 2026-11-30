"""A packaged MCP connection and loopback-only synthetic browser pages."""
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
from pathlib import Path
import select
import socket
import subprocess
import sys
import threading

runtime = Path(os.environ['XDG_RUNTIME_DIR'])
path = runtime / 'scenario.sock'
body = '''<!doctype html>
<title>Synthetic Chromium fixture</title>
<style>
  body { font: 16px sans-serif; margin: 24px; background: white; }
  .clip { width: 42px; overflow: hidden; white-space: nowrap; }
  .offscreen { position: absolute; top: 1400px; }
  .covered { position: relative; width: 300px; }
  .mask { position: absolute; inset: 0; background: black; pointer-events: none; }
  input, [contenteditable] { margin: 10px 0; }
</style>
<p>Visible fixture text Ω</p>
<p hidden>HIDDEN-FIXTURE</p>
<p style="color:white">SAME-COLOR-FIXTURE</p>
<p style="-webkit-text-security: disc">MASKED-SECRET-FIXTURE</p>
<p class="clip">CLIPPED-FIXTURE-TEXT</p>
<p class="offscreen">OFFSCREEN-FIXTURE</p>
<div class="covered">OCCLUDED-FIXTURE<div class="mask"></div></div>
<input value="EDITABLE-VALUE-FIXTURE">
<div contenteditable="true">EDITABLE-NODE-FIXTURE</div>
<script>
  document.addEventListener('keydown', e => {
    if (e.key === 'n') location.pathname = '/next';
    if (e.key === 'm') {
      let dialog = document.createElement('dialog');
      dialog.textContent = 'MODAL-FIXTURE';
      document.body.append(dialog);
      dialog.showModal();
    }
  });
</script>'''.encode()


class Page(BaseHTTPRequestHandler):
    def do_GET(self):
        self.send_response(200)
        self.send_header('Content-Type', 'text/html; charset=utf-8')
        self.send_header('Content-Length', str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.path == '/':
            (runtime / 'page-loaded').touch()

    def log_message(self, *args):
        pass


def rpc(process, counter, method, params):
    process.stdin.write(json.dumps({'jsonrpc': '2.0', 'id': counter, 'method': method,
                                    'params': params}) + '\n')
    process.stdin.flush()
    ready, _, _ = select.select([process.stdout], [], [], 12)
    if not ready:
        raise TimeoutError('fixture MCP timed out')
    response = json.loads(process.stdout.readline())
    assert response.get('id') == counter and 'result' in response, response
    return response['result']


def expect(command, arguments, process, counter):
    result = rpc(process, counter, 'tools/call', {'name': command, 'arguments': arguments})
    return {'error': result['isError'], 'payload': json.loads(result['content'][0]['text'])}


def serve():
    http = ThreadingHTTPServer(('127.0.0.1', 8765), Page)
    threading.Thread(target=http.serve_forever, daemon=True).start()
    process = subprocess.Popen(['ai-mirror', 'mcp'], text=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
    counter = 1
    initialized = rpc(process, counter, 'initialize', {'protocolVersion': '2025-11-25',
                      'capabilities': {}, 'clientInfo': {'name': 'browser-fixture', 'version': '1'}})
    assert initialized['serverInfo']['name'] == 'ai-mirror'
    process.stdin.write('{"jsonrpc":"2.0","method":"notifications/initialized","params":{}}\n')
    process.stdin.flush()
    generation = None
    with socket.socket(socket.AF_UNIX) as listener:
        listener.bind(str(path))
        path.chmod(0o600)
        listener.listen()
        while True:
            connection, _ = listener.accept()
            with connection:
                command = connection.recv(100).decode()
                counter += 1
                if command == 'request':
                    result = expect('control', {'mode': 'agent'}, process, counter)
                elif command == 'status':
                    result = expect('status', {}, process, counter)
                    generation = result['payload']['generation']
                elif command == 'off':
                    result = expect('control', {'mode': 'off'}, process, counter)
                elif command == 'read':
                    result = expect('browser_read', {'generation': generation}, process, counter)
                elif command == 'virtual-arm':
                    address = json.loads(subprocess.check_output(['hyprctl', 'activewindow', '-j'], timeout=5))['address']
                    result = expect('input', {'generation': generation, 'window': address,
                                              'actions': [{'type': 'key', 'keys': ['ALT', 'SHIFT', 'Y']}]},
                                    process, counter)
                else:
                    raise ValueError('unknown fixture command')
                connection.sendall(json.dumps(result).encode() + b'\n')


if sys.argv[1:] == ['serve']:
    serve()
else:
    with socket.socket(socket.AF_UNIX) as connection:
        connection.settimeout(15)
        connection.connect(str(path))
        connection.sendall(sys.argv[1].encode())
        print(connection.makefile('r').readline().strip())
