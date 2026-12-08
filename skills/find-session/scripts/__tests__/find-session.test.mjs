import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import { fileURLToPath } from 'node:url';
import { spawnSync } from './spawn-fixture.mjs';
const script = fileURLToPath(new URL('../../find-session.sh', import.meta.url));
const user = text => ({ type: 'user', promptSource: 'user', timestamp: new Date().toISOString(), cwd: '/old', message: { content: [{ type: 'text', text }] } });
function fixture(t) {
  const root = fs.mkdtempSync(path.join(os.tmpdir(), 'session-search-'));
  t.after(() => fs.rmSync(root, { recursive: true, force: true }));
  return { write(name, rows) { const file = path.join(root, 'project', name + '.jsonl'); fs.mkdirSync(path.dirname(file), { recursive: true }); fs.writeFileSync(file, typeof rows === 'string' ? rows : rows.map(x => JSON.stringify(x)).join('\n') + '\n'); return file; }, run: (...args) => spawnSync('bash', [script, ...args], { encoding: 'utf8', env: { ...process.env, CLAUDE_PROJECTS_DIR: root } }) };
}
test('AND rejects term only in tool result', t => { const f = fixture(t); f.write('false-positive', [user('fatura'), { ...user(''), promptSource: null, message: { content: [{ type: 'tool_result', content: 'Turnstile' }] } }]); const r = f.run('fatura', 'Turnstile'); assert.equal(r.status, 0, r.stderr); assert.doesNotMatch(r.stdout, /━━━/); });
test('AND accepts terms in separate human messages and last metadata cwd', t => { const f = fixture(t); f.write('real', [user('fatura'), user('Turnstile'), { type: 'system', cwd: '/new/worktrees/topic', timestamp: new Date().toISOString() }]); const r = f.run('fatura', 'Turnstile'); assert.equal(r.status, 0, r.stderr); assert.match(r.stdout, /━━━ real/); assert.match(r.stdout, /cd \/new\/worktrees\/topic/); });
// Yerel gerçek transkriptin yapısı: isSidechain=true, promptSource yok, content string. Metin sentetik.
test('--all includes real sidechain fixture', t => { const f = fixture(t); f.write('parent/subagents/agent-x', [{ ...user(''), isSidechain: true, promptSource: null, message: { content: 'sertifika yenileme' } }]); assert.doesNotMatch(f.run('sertifika').stdout, /━━━/); const r = f.run('sertifika', '--all'); assert.equal(r.status, 0, r.stderr); assert.match(r.stdout, /━━━ agent-x/); });
test('parse error reports path and incomplete status while keeping valid hits', t => { const f = fixture(t); const bad = f.write('bad', '{broken'); f.write('good', [user('fatura')]); const r = f.run('fatura'); assert.equal(r.status, 4, r.stderr); assert.ok(r.stderr.includes(bad)); assert.match(r.stdout, /━━━ good/); });
test('--deep expands assistant text only', t => { const f = fixture(t); f.write('assistant', [{ ...user('özel terim'), type: 'assistant' }]); assert.doesNotMatch(f.run('özel').stdout, /━━━/); assert.match(f.run('özel', '--deep').stdout, /━━━ assistant/); });
test('Turkish i-family and literal punctuation', t => { const f = fixture(t); f.write('turkish', [user('İŞLEM foo.bar')]); const r = f.run('ışlem', 'foo.bar'); assert.equal(r.status, 0, r.stderr); assert.match(r.stdout, /━━━ turkish/); });
test('argument values validated', t => { const f = fixture(t); for (const args of [['term', '--days'], ['term', '--context', '0'], ['term', '--limit', '-2']]) assert.equal(f.run(...args).status, 2); });
