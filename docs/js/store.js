// Progress, daily log and settings in localStorage, plus the Leitner review schedule.
// progress[qid] = { d: question date, b: box 0-6, n: next due date, c: correct, w: wrong, l: last ISO, r: recent "1"/"0" }

const KEYS = { progress: 'cq.progress.v1', log: 'cq.log.v1', settings: 'cq.settings.v1' };
export const INTERVALS = [0, 1, 2, 4, 7, 15, 30]; // days until the next review, by box
const DEFAULT_SETTINGS = { sessionSize: 10, shuffle: true };

function read(key, fallback) {
  try {
    return JSON.parse(localStorage.getItem(key)) ?? fallback;
  } catch {
    return fallback;
  }
}

function write(key, value) {
  localStorage.setItem(key, JSON.stringify(value));
}

let progress = read(KEYS.progress, {});
let log = read(KEYS.log, {});
let settings = { ...DEFAULT_SETTINGS, ...read(KEYS.settings, {}) };

export function localDate(d = new Date()) {
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;
}

export function addDays(date, n) {
  const [y, m, d] = date.split('-').map(Number);
  return localDate(new Date(y, m - 1, d + n));
}

export function daysBetween(from, to) {
  const [a, b] = [from, to].map((s) => {
    const [y, m, d] = s.split('-').map(Number);
    return Date.UTC(y, m - 1, d);
  });
  return Math.round((b - a) / 86400000);
}

export const getProgress = (qid) => progress[qid];
export const allProgress = () => progress;
export const getLog = () => log;
export const getSettings = () => ({ ...settings });

export function setSettings(patch) {
  settings = { ...settings, ...patch };
  write(KEYS.settings, settings);
}

export function record(question, correct) {
  const today = localDate();
  const p = progress[question.id] || { d: question.date, b: 0, c: 0, w: 0, r: '' };
  if (correct) {
    p.b = p.b === 0 ? 2 : Math.min(p.b + 1, INTERVALS.length - 1); // right on first sight skips box 1
    p.c += 1;
  } else {
    p.b = 1;
    p.w += 1;
  }
  p.n = addDays(today, INTERVALS[p.b]);
  p.l = new Date().toISOString();
  p.r = (p.r + (correct ? '1' : '0')).slice(-8);
  progress[question.id] = p;
  write(KEYS.progress, progress);

  const day = log[today] || { a: 0, c: 0 };
  day.a += 1;
  if (correct) day.c += 1;
  log[today] = day;
  write(KEYS.log, log);
  return p;
}

export const isDue = (p, today = localDate()) => Boolean(p && p.b >= 1 && p.n <= today);
export const isWeak = (p) => Boolean(p && p.w > 0 && (p.r.endsWith('0') || p.w >= p.c));
export const isMastered = (p) => Boolean(p && p.b >= INTERVALS.length - 1);

export function streak(today = localDate()) {
  let day = log[today]?.a ? today : addDays(today, -1);
  let count = 0;
  while (log[day]?.a) {
    count += 1;
    day = addDays(day, -1);
  }
  return count;
}

export function exportData() {
  return { app: 'coco-quiz', version: 1, exported_at: new Date().toISOString(), progress, log, settings };
}

export function importData(data) {
  if (!data || data.app !== 'coco-quiz' || typeof data.progress !== 'object' || typeof data.log !== 'object') {
    throw new Error('CoCo 復習クイズのバックアップ形式ではありません');
  }
  for (const [qid, incoming] of Object.entries(data.progress)) {
    const current = progress[qid];
    if (!current || (incoming.l || '') > (current.l || '')) progress[qid] = incoming;
  }
  for (const [day, incoming] of Object.entries(data.log)) {
    const current = log[day] || { a: 0, c: 0 };
    log[day] = { a: Math.max(current.a, incoming.a || 0), c: Math.max(current.c, incoming.c || 0) };
  }
  if (data.settings) settings = { ...DEFAULT_SETTINGS, ...data.settings };
  write(KEYS.progress, progress);
  write(KEYS.log, log);
  write(KEYS.settings, settings);
}

export function resetProgress() {
  progress = {};
  log = {};
  write(KEYS.progress, progress);
  write(KEYS.log, log);
}
