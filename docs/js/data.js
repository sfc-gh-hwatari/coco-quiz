// Loads the plaintext index and decrypts day files on demand. Plaintext stays in memory.
import { decryptEnvelope } from './crypto.js';

async function getJSON(url, init) {
  const res = await fetch(url, init);
  if (!res.ok) throw new Error(`${url}: HTTP ${res.status}`);
  return res.json();
}

export class Repo {
  constructor() {
    this.index = { days: [] };
    this.meta = null;
    this.days = new Map(); // date -> payload
    this.questions = new Map(); // id -> question (with .date)
  }

  async loadIndex() {
    this.index = await getJSON('data/index.json', { cache: 'no-cache' });
    this.index.days = Array.isArray(this.index.days) ? this.index.days : [];
    this.meta = this.index.days.length ? await getJSON('data/crypto.json', { cache: 'no-cache' }) : null;
    return this.index;
  }

  get dates() {
    return this.index.days.map((d) => d.date);
  }

  async loadDay(key, date) {
    if (this.days.has(date)) return this.days.get(date);
    const entry = this.index.days.find((d) => d.date === date);
    if (!entry) return null;
    const envelope = await getJSON(`data/${entry.file}?v=${encodeURIComponent(entry.v)}`);
    const payload = JSON.parse(await decryptEnvelope(key, envelope, date));
    for (const q of payload.questions) {
      q.date = date;
      this.questions.set(q.id, q);
    }
    this.days.set(date, payload);
    return payload;
  }

  async loadDays(key, dates, concurrency = 6) {
    const queue = dates.filter((d) => !this.days.has(d));
    const workers = Array.from({ length: Math.min(concurrency, queue.length) }, async () => {
      while (queue.length) await this.loadDay(key, queue.shift());
    });
    await Promise.all(workers);
  }

  questionsOf(date) {
    return this.days.get(date)?.questions ?? [];
  }
}
