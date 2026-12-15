// Decryption side of tools/crypto_box.py: PBKDF2-SHA256 -> AES-256-GCM, label bound as AAD.
// Pure functions only, so tests/crypto_compat.mjs can import this module under Node.

export const AAD_PREFIX = 'coco-quiz:v1:';
const CHECK_TEXT = 'coco-quiz-ok';
const encoder = new TextEncoder();
const decoder = new TextDecoder();

export function b64ToBytes(text) {
  const bin = atob(text);
  const out = new Uint8Array(bin.length);
  for (let i = 0; i < bin.length; i += 1) out[i] = bin.charCodeAt(i);
  return out;
}

export function bytesToB64(bytes) {
  let bin = '';
  for (const b of bytes) bin += String.fromCharCode(b);
  return btoa(bin);
}

export function normalizePassphrase(passphrase) {
  return passphrase.normalize('NFKC').trim();
}

export async function deriveRawKey(passphrase, meta) {
  const base = await crypto.subtle.importKey(
    'raw', encoder.encode(normalizePassphrase(passphrase)), 'PBKDF2', false, ['deriveBits'],
  );
  const bits = await crypto.subtle.deriveBits(
    { name: 'PBKDF2', hash: 'SHA-256', salt: b64ToBytes(meta.salt), iterations: meta.iterations },
    base, 256,
  );
  return new Uint8Array(bits);
}

export function importAesKey(raw) {
  return crypto.subtle.importKey('raw', raw, { name: 'AES-GCM' }, false, ['decrypt']);
}

export async function decryptEnvelope(key, envelope, label) {
  const plain = await crypto.subtle.decrypt(
    { name: 'AES-GCM', iv: b64ToBytes(envelope.iv), additionalData: encoder.encode(AAD_PREFIX + label), tagLength: 128 },
    key, b64ToBytes(envelope.ct),
  );
  return decoder.decode(plain);
}

export async function verifyKey(key, meta) {
  try {
    return (await decryptEnvelope(key, meta.check, 'check')) === CHECK_TEXT;
  } catch {
    return false;
  }
}
