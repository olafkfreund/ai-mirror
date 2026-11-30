import assert from 'node:assert/strict';
import { mkdtemp, readdir, readFile, rm } from 'node:fs/promises';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { setTimeout as delay } from 'node:timers/promises';
import { Client, specTypeSchemas } from '@modelcontextprotocol/client';
import { StdioClientTransport } from '@modelcontextprotocol/client/stdio';

const server = resolve(process.argv[2]);
for (const [mode, legacyOnly, era] of [
  ['legacy', false, 'legacy'],
  ['auto', false, 'modern'],
  ['auto', true, 'legacy'],
]) {
  const runtime = await mkdtemp(join(tmpdir(), 'ai-mirror-mcp-'));
  const transport = new StdioClientTransport({
    command: 'python3',
    args: [server, runtime, ...(legacyOnly ? ['legacy-only'] : [])],
    stderr: 'pipe',
  });
  const client = new Client({ name: 'ai-mirror-stdio-test', version: '1.0.0' }, {
    versionNegotiation: { mode },
  });
  const errors = [];
  let stderr = '';
  transport.stderr.on('data', (chunk) => { stderr += chunk; });
  client.onerror = (error) => errors.push(error);
  try {
    await client.connect(transport);
    assert.equal(client.getProtocolEra(), era);
    assert.equal(client.getServerVersion()?.name, 'ai-mirror');
    const { tools } = await client.listTools();
    assert.ok(tools.some(({ name, inputSchema }) => name === 'wait' && inputSchema.type === 'object'));
    const screenshot = await client.callTool({ name: 'screenshot' });
    assert.deepEqual(screenshot.content.map(({ type }) => type), ['text', 'image']);
    assert.equal(JSON.parse(screenshot.content[0].text).output, 'fixture');
    assert.equal(screenshot.content[1].mimeType, 'image/png');
    const invalid = await client.callTool({ name: 'wait', arguments: {} });
    assert.equal(invalid.isError, true);
    await assert.rejects(client.request({ method: 'not/a/method' }, specTypeSchemas.EmptyResult),
                         { code: -32601 });

    const abort = new AbortController();
    const blocked = assert.rejects(client.callTool(
      { name: 'wait', arguments: { layer: 'block' } },
      { signal: abort.signal, timeout: 3000 },
    ), /AbortError/);
    const log = join(runtime, 'effects.log');
    const deadline = Date.now() + 3000;
    let effects = '';
    do {
      effects = await readFile(log, 'utf8').catch((error) => {
        if (error.code === 'ENOENT') return '';
        throw error;
      });
      if (!effects.includes('block\n')) await delay(10);
    } while (!effects.includes('block\n') && Date.now() < deadline);
    assert.match(effects, /block\n/);
    abort.abort();
    await blocked;
    const afterCancel = await client.callTool(
      { name: 'wait', arguments: { layer: 'after' } },
      { timeout: 3000 },
    );
    assert.deepEqual(JSON.parse(afterCancel.content[0].text), { layer: 'after' });
    assert.match(await readFile(log, 'utf8'), /block\ncancelled\n/);
    await client.close();
    assert.deepEqual(await readdir(join(runtime, 'ai-mirror', 'mcp.d')), []);
    assert.deepEqual(errors, []);
    assert.equal(stderr, '');
    console.log(`SDK 2.4.0: ${era}${legacyOnly ? ' via fallback' : ''}`);
  } finally {
    await client.close();
    await rm(runtime, { recursive: true, force: true });
  }
}
