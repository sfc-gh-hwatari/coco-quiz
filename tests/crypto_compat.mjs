// Python encrypts, the browser module decrypts: run with `node tests/crypto_compat.mjs`.
import assert from 'node:assert/strict';
import { execFileSync } from 'node:child_process';
import { mkdtempSync, readFileSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join, dirname } from 'node:path';
import { fileURLToPath } from 'node:url';
import { decryptEnvelope, deriveRawKey, importAesKey, verifyKey } from '../docs/js/crypto.js';

const here = dirname(fileURLToPath(import.meta.url));
const dir = mkdtempSync(join(tmpdir(), 'cq-compat-'));
try {
  execFileSync('python3', [join(here, 'make_compat_fixture.py'), dir], { stdio: 'inherit' });
  const meta = JSON.parse(readFileSync(join(dir, 'crypto.json'), 'utf8'));
  const envelope = JSON.parse(readFileSync(join(dir, 'sample.json.enc'), 'utf8'));
  const expected = JSON.parse(readFileSync(join(dir, 'expected.json'), 'utf8'));

  const key = await importAesKey(await deriveRawKey(expected.passphrase, meta));
  assert.equal(await verifyKey(key, meta), true, 'check envelope should verify');
  assert.equal(await decryptEnvelope(key, envelope, '2026-01-02'), expected.text);
  await assert.rejects(decryptEnvelope(key, envelope, '2026-01-03'), 'label is bound as AAD');

  const wrong = await importAesKey(await deriveRawKey('wrong passphrase entirely', meta));
  assert.equal(await verifyKey(wrong, meta), false, 'wrong passphrase must not verify');
  console.log('crypto_compat: OK (Python AES-GCM envelopes decrypt with WebCrypto)');
} finally {
  rmSync(dir, { recursive: true, force: true });
}
