// Keeps the derived key on this device. The passphrase itself is never stored.
// Preferred: a non-extractable CryptoKey in IndexedDB. Fallback for browsers that
// cannot store CryptoKey objects: the raw key bytes in localStorage.
import { b64ToBytes, bytesToB64, importAesKey } from './crypto.js';

const DB_NAME = 'cq-keys';
const STORE = 'keys';
const KEY_ID = 'quiz-key';
const LS_RAW = 'cq.key.raw';

function openDb() {
  return new Promise((resolve, reject) => {
    const req = indexedDB.open(DB_NAME, 1);
    req.onupgradeneeded = () => req.result.createObjectStore(STORE);
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

async function withStore(mode, fn) {
  const db = await openDb();
  try {
    return await new Promise((resolve, reject) => {
      const tx = db.transaction(STORE, mode);
      const req = fn(tx.objectStore(STORE));
      tx.oncomplete = () => resolve(req.result);
      tx.onerror = () => reject(tx.error);
      tx.onabort = () => reject(tx.error);
    });
  } finally {
    db.close();
  }
}

export async function saveKey(key, raw) {
  try {
    await withStore('readwrite', (s) => s.put(key, KEY_ID));
    localStorage.removeItem(LS_RAW);
    return 'indexeddb';
  } catch {
    localStorage.setItem(LS_RAW, bytesToB64(raw));
    return 'localstorage';
  }
}

export async function loadKey() {
  try {
    const key = await withStore('readonly', (s) => s.get(KEY_ID));
    if (key) return key;
  } catch {
    // fall through to the localStorage copy
  }
  const raw = localStorage.getItem(LS_RAW);
  return raw ? importAesKey(b64ToBytes(raw)) : null;
}

export async function clearKey() {
  localStorage.removeItem(LS_RAW);
  try {
    await withStore('readwrite', (s) => s.delete(KEY_ID));
  } catch {
    // nothing stored
  }
}
