// CoCo 復習クイズ: hash-routed single page app. All dynamic text goes through esc()/rich().
import { deriveRawKey, importAesKey, verifyKey } from './crypto.js';
import { clearKey, loadKey, saveKey } from './keystore.js';
import { Repo } from './data.js';
import * as store from './store.js';

const APP_VERSION = '1.0.0';
const RECENT_DAYS = 30;
const CATEGORIES = {
  snowflake: { label: 'Snowflake', cls: 'c-snowflake' },
  'snowflake-new': { label: 'Snowflake 新機能', cls: 'c-snownew' },
  aws: { label: 'AWS', cls: 'c-aws' },
  gcp: { label: 'Google Cloud', cls: 'c-gcp' },
  azure: { label: 'Azure', cls: 'c-azure' },
  databricks: { label: 'Databricks', cls: 'c-databricks' },
  other: { label: 'その他', cls: 'c-other' },
};
const ORIGINS = { history: '業務の復習', update: '新機能', review: '再確認' };
const LETTERS = 'ABCDEF';
const WEEKDAYS = '日月火水木金土';

const view = document.getElementById('view');
const titleEl = document.getElementById('title');
const backBtn = document.getElementById('nav-back');
const state = { repo: new Repo(), key: null, ready: false, session: null, result: null, error: null };

// ---------- helpers

const esc = (v) => String(v ?? '').replace(/[&<>"']/g, (c) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;',
})[c]);
const rich = (v) => esc(v).replace(/`([^`\n]+)`/g, '<code>$1</code>').replace(/\n/g, '<br>');
const pct = (num, den) => (den ? Math.round((num / den) * 100) : 0);
const cat = (c) => CATEGORIES[c] || CATEGORIES.other;
const chip = (c) => `<span class="chip ${cat(c).cls}">${esc(cat(c).label)}</span>`;
const stars = (n) => '★'.repeat(n) + '☆'.repeat(Math.max(0, 3 - n));
const allQuestions = () => [...state.repo.questions.values()];
const prog = (q) => store.getProgress(q.id);

function safeUrl(u) {
  try {
    const url = new URL(u);
    return url.protocol === 'https:' ? url.href : null;
  } catch {
    return null;
  }
}

function fmtDate(date) {
  const [y, m, d] = date.split('-').map(Number);
  return `${m}月${d}日（${WEEKDAYS[new Date(y, m - 1, d).getDay()]}）`;
}

function fmtStamp(isoText) {
  if (!isoText) return '-';
  const d = new Date(isoText);
  return `${d.getMonth() + 1}/${d.getDate()} ${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
}

function shuffle(list) {
  const a = [...list];
  for (let i = a.length - 1; i > 0; i -= 1) {
    const j = Math.floor(Math.random() * (i + 1));
    [a[i], a[j]] = [a[j], a[i]];
  }
  return a;
}

function toast(message) {
  const el = document.getElementById('toast');
  el.textContent = message;
  el.hidden = false;
  clearTimeout(toast.timer);
  toast.timer = setTimeout(() => { el.hidden = true; }, 2600);
}

function render(title, html, { back = false, tab = null } = {}) {
  titleEl.textContent = title;
  backBtn.hidden = !back;
  view.innerHTML = html;
  // CSP blocks inline style attributes, so bar widths are applied through the CSSOM.
  view.querySelectorAll('[data-w]').forEach((el) => {
    el.style.width = `${Math.max(0, Math.min(100, Number(el.dataset.w)))}%`;
  });
  document.querySelectorAll('.tabbar a').forEach((a) => a.classList.toggle('active', a.dataset.tab === tab));
  window.scrollTo(0, 0);
}

function on(selector, event, handler) {
  view.querySelectorAll(selector).forEach((el) => el.addEventListener(event, handler));
}

function answerText(q) {
  return q.answer.map((i) => q.choices[i]).join(' / ');
}

function sourcesHtml(q) {
  const items = (q.sources || []).map((s) => {
    const url = safeUrl(s.url);
    return url ? `<li><a href="${esc(url)}" target="_blank" rel="noopener noreferrer">${esc(s.title)}</a></li>` : '';
  }).join('');
  return items ? `<div class="sources"><b>出典</b><ul>${items}</ul></div>` : '';
}

function statusOf(q) {
  const p = prog(q);
  if (!p) return { cls: 'new', label: '未回答' };
  if (store.isDue(p)) return { cls: 'due', label: '復習期限' };
  if (p.r.endsWith('0')) return { cls: 'ng', label: '前回不正解' };
  return { cls: 'ok', label: store.isMastered(p) ? '習得済み' : '正解' };
}

function categoryStats(questions) {
  const stats = {};
  for (const q of questions) {
    const s = (stats[q.category] ||= { total: 0, seen: 0, c: 0, w: 0 });
    const p = prog(q);
    s.total += 1;
    if (p) {
      s.seen += 1;
      s.c += p.c;
      s.w += p.w;
    }
  }
  return Object.keys(CATEGORIES).filter((k) => stats[k]).map((k) => ({ key: k, ...stats[k] }));
}

function categoryTiles(link) {
  return `<div class="cat-grid">${categoryStats(allQuestions()).map((s) => `
    <a class="cat-tile ${cat(s.key).cls}" href="${link(s.key)}">
      <span class="cat-name">${esc(cat(s.key).label)}</span>
      <span class="cat-num">${s.total}<small>問</small></span>
      <span class="cat-sub">正答率 ${s.c + s.w ? `${pct(s.c, s.c + s.w)}%` : '-'}</span>
    </a>`).join('')}</div>`;
}

// ---------- data

async function loadData() {
  const dates = state.repo.dates;
  const wanted = new Set(dates.slice(0, RECENT_DAYS));
  for (const p of Object.values(store.allProgress())) {
    if ((store.isDue(p) || store.isWeak(p)) && dates.includes(p.d)) wanted.add(p.d);
  }
  await state.repo.loadDays(state.key, [...wanted]);
  state.ready = true;
}

async function refreshData() {
  state.repo = new Repo();
  state.ready = false;
  await state.repo.loadIndex();
  if (state.repo.meta && state.key && !(await verifyKey(state.key, state.repo.meta))) {
    await clearKey();
    state.key = null;
  }
  await route();
  toast('最新の問題を確認しました');
}

// ---------- views: gate

function renderLoading(message = '問題を復号しています…') {
  render('CoCo 復習クイズ', `<div class="loading"><div class="spinner" aria-hidden="true"></div><p>${esc(message)}</p></div>`);
}

function renderError() {
  render('エラー', `
    <section class="card">
      <h2>読み込みに失敗しました</h2>
      <p class="muted">${esc(state.error?.message || state.error)}</p>
      <p>電波の良い場所で再読み込みしてください。直らない場合は、設定から鍵をロックしてパスフレーズを入れ直してください。</p>
      <div class="stack">
        <button class="btn primary block" id="reload" type="button">再読み込み</button>
        <a class="btn ghost block" href="#/settings">設定を開く</a>
      </div>
    </section>`);
  on('#reload', 'click', () => location.reload());
}

function renderEmpty() {
  render('CoCo 復習クイズ', `
    <section class="card hero">
      <h2>まだ問題がありません</h2>
      <p>毎朝の自動生成（COCO_QUIZ_DAILY）が最初の問題を公開すると、ここから解けるようになります。</p>
      <button class="btn ghost block" id="refresh" type="button">更新を確認</button>
    </section>`, { tab: 'home' });
  on('#refresh', 'click', () => refreshData().catch(showError));
}

function renderUnlock() {
  render('解錠', `
    <section class="card unlock">
      <h2>問題データを解錠</h2>
      <p>問題は暗号化して公開しています。自動生成に登録したパスフレーズを入力してください。</p>
      <p class="muted">復号用の鍵はこの端末にだけ保存します。パスフレーズ自体は保存しません。</p>
      <form id="unlock-form">
        <input type="text" name="username" value="coco-quiz" autocomplete="username" hidden>
        <label for="pass">パスフレーズ</label>
        <input id="pass" name="password" type="password" autocomplete="current-password" required enterkeyhint="go">
        <button class="btn primary block" id="unlock-btn" type="submit">解錠する</button>
        <p class="error" id="unlock-error" role="alert" hidden></p>
      </form>
    </section>`);
  const form = view.querySelector('#unlock-form');
  form.addEventListener('submit', async (event) => {
    event.preventDefault();
    const btn = view.querySelector('#unlock-btn');
    const err = view.querySelector('#unlock-error');
    btn.disabled = true;
    btn.textContent = '鍵を生成しています…';
    err.hidden = true;
    try {
      const raw = await deriveRawKey(view.querySelector('#pass').value, state.repo.meta);
      const key = await importAesKey(raw);
      if (!(await verifyKey(key, state.repo.meta))) {
        raw.fill(0);
        throw new Error('パスフレーズが違います');
      }
      await saveKey(key, raw);
      raw.fill(0);
      state.key = key;
      await route();
    } catch (e) {
      err.textContent = e.message;
      err.hidden = false;
      btn.disabled = false;
      btn.textContent = '解錠する';
    }
  });
}

// ---------- views: main tabs

function renderHome() {
  const latest = state.repo.dates[0];
  const payload = state.repo.days.get(latest);
  const qs = payload?.questions ?? [];
  const done = qs.filter((q) => prog(q)).length;
  const all = allQuestions();
  const due = all.filter((q) => store.isDue(prog(q))).length;
  const todayLog = store.getLog()[store.localDate()] || { a: 0, c: 0 };
  const label = done === 0 ? '解く' : done < qs.length ? '続きから解く' : 'もう一度解く';
  const summary = (payload?.summary || []).map((s) => `<li>${rich(s)}</li>`).join('');
  render('CoCo 復習クイズ', `
    <section class="card hero">
      <div class="hero-head"><span class="hero-date">${esc(fmtDate(latest))}の問題</span>
        <span class="muted">${done} / ${qs.length} 回答</span></div>
      <div class="progress"><div class="bar" data-w="${pct(done, qs.length)}"></div></div>
      <a class="btn primary block big" href="#/quiz/today/${encodeURIComponent(latest)}">${label}</a>
      <div class="hero-foot muted">最終更新 ${esc(fmtStamp(state.repo.index.updated_at))}
        <button class="link" id="refresh" type="button">更新を確認</button></div>
    </section>
    <section class="grid3">
      <a class="card stat ${due ? 'accent' : ''}" href="#/quiz/review"><b>${due}</b><span>復習期限</span></a>
      <div class="card stat"><b>${store.streak()}</b><span>連続日数</span></div>
      <div class="card stat"><b>${todayLog.a ? `${pct(todayLog.c, todayLog.a)}%` : '-'}</b><span>今日の正答率</span></div>
    </section>
    ${summary ? `<section class="card"><h3>ふりかえり</h3><ul class="summary">${summary}</ul></section>` : ''}
    <section class="card"><h3>カテゴリ別に解く</h3>${categoryTiles((k) => `#/quiz/cat/${encodeURIComponent(k)}`)}</section>`,
  { tab: 'home' });
  on('#refresh', 'click', () => refreshData().catch(showError));
}

function renderReviewHub() {
  const all = allQuestions();
  const due = all.filter((q) => store.isDue(prog(q))).length;
  const weak = all.filter((q) => store.isWeak(prog(q))).length;
  const size = store.getSettings().sessionSize;
  render('復習', `
    <section class="stack">
      <a class="card action ${due ? 'accent' : 'disabled'}" href="${due ? '#/quiz/review' : '#/review'}">
        <b>復習期限が来た問題</b><span>${due} 問</span><small>間隔反復（1・2・4・7・15・30日）で出題</small></a>
      <a class="card action ${weak ? '' : 'disabled'}" href="${weak ? '#/quiz/weak' : '#/review'}">
        <b>苦手な問題</b><span>${weak} 問</span><small>前回まちがえた問題、正解より不正解が多い問題</small></a>
      <a class="card action" href="#/quiz/random"><b>ランダム</b><span>${size} 問</span><small>直近 ${RECENT_DAYS} 日分から</small></a>
    </section>
    <section class="card"><h3>カテゴリ別</h3>${categoryTiles((k) => `#/quiz/cat/${encodeURIComponent(k)}`)}</section>`,
  { tab: 'review' });
}

function renderArchive() {
  const rows = state.repo.index.days.map((d) => {
    const qs = state.repo.questionsOf(d.date);
    const done = qs.filter((q) => prog(q)).length;
    const cats = Object.keys(d.categories || {}).map((c) => chip(c)).join('');
    return `<li><a class="row" href="#/day/${encodeURIComponent(d.date)}">
      <span class="row-main"><b>${esc(fmtDate(d.date))}</b><span class="chips">${cats}</span></span>
      <span class="row-side">${qs.length ? `${done}/${d.count}` : `${d.count}問`}</span></a></li>`;
  }).join('');
  render('アーカイブ', `<section class="card"><ul class="rows">${rows}</ul></section>`, { tab: 'archive' });
}

async function renderDay(date) {
  if (!state.repo.days.has(date)) {
    renderLoading();
    await state.repo.loadDay(state.key, date);
  }
  const payload = state.repo.days.get(date);
  if (!payload) return renderArchive();
  const items = payload.questions.map((q, i) => {
    const s = statusOf(q);
    return `<li class="qitem"><details>
      <summary><span class="badge ${s.cls}">${esc(s.label)}</span>${chip(q.category)}
        <span class="qtitle">${i + 1}. ${esc(q.question)}</span></summary>
      <div class="reveal"><p><b>正解</b> ${rich(answerText(q))}</p><p>${rich(q.explanation)}</p>${sourcesHtml(q)}</div>
    </details></li>`;
  }).join('');
  const summary = (payload.summary || []).map((s) => `<li>${rich(s)}</li>`).join('');
  render(fmtDate(date), `
    <section class="card">
      ${summary ? `<ul class="summary">${summary}</ul>` : ''}
      <a class="btn primary block" href="#/quiz/day/${encodeURIComponent(date)}">この日の問題を解く</a>
    </section>
    <section class="card"><ul class="qlist">${items}</ul><p class="muted small">タップで答えと解説を表示</p></section>`,
  { back: true, tab: 'archive' });
}

function renderStats() {
  const log = store.getLog();
  const today = store.localDate();
  const days = Array.from({ length: 14 }, (_, i) => store.addDays(today, i - 13));
  const peak = Math.max(1, ...days.map((d) => log[d]?.a || 0));
  const totals = Object.values(log).reduce((t, d) => ({ a: t.a + d.a, c: t.c + d.c }), { a: 0, c: 0 });
  const all = allQuestions();
  const bars = days.map((d) => {
    const a = log[d]?.a || 0;
    return `<div class="col" title="${esc(d)}: ${a}問"><div class="colbar" data-h="${pct(a, peak)}"></div><span>${Number(d.slice(8))}</span></div>`;
  }).join('');
  const catRows = categoryStats(all).map((s) => `
    <li><span class="lbl">${esc(cat(s.key).label)}</span>
      <span class="meter"><span class="fill ${cat(s.key).cls}" data-w="${pct(s.c, s.c + s.w)}"></span></span>
      <span class="val">${s.c + s.w ? `${pct(s.c, s.c + s.w)}%` : '-'}</span></li>`).join('');
  const tags = {};
  for (const q of all) {
    const p = prog(q);
    if (!p) continue;
    for (const t of q.tags) {
      const s = (tags[t] ||= { c: 0, w: 0 });
      s.c += p.c;
      s.w += p.w;
    }
  }
  const weakTags = Object.entries(tags).filter(([, s]) => s.c + s.w >= 2 && s.w > 0)
    .sort((a, b) => b[1].w / (b[1].c + b[1].w) - a[1].w / (a[1].c + a[1].w)).slice(0, 8)
    .map(([t, s]) => `<li><span class="lbl">${esc(t)}</span><span class="val">${s.w}/${s.c + s.w} 不正解</span></li>`).join('');
  const boxes = [0, 0, 0, 0, 0, 0, 0];
  for (const q of all) boxes[prog(q)?.b ?? 0] += 1;
  render('統計', `
    <section class="grid3">
      <div class="card stat"><b>${totals.a}</b><span>回答数</span></div>
      <div class="card stat"><b>${totals.a ? `${pct(totals.c, totals.a)}%` : '-'}</b><span>正答率</span></div>
      <div class="card stat"><b>${store.streak()}</b><span>連続日数</span></div>
    </section>
    <section class="card"><h3>直近14日の回答数</h3><div class="cols">${bars}</div></section>
    <section class="card"><h3>カテゴリ別の正答率</h3><ul class="meters">${catRows || '<li class="muted">まだ回答がありません</li>'}</ul></section>
    <section class="card"><h3>苦手なタグ</h3><ul class="meters">${weakTags || '<li class="muted">まだ十分なデータがありません</li>'}</ul></section>
    <section class="card"><h3>習熟度（読み込み済み ${all.length} 問）</h3>
      <ul class="boxes">${['未回答', '1日', '2日', '4日', '7日', '15日', '30日'].map((l, i) => `<li><b>${boxes[i]}</b><span>${l}</span></li>`).join('')}</ul>
      <p class="muted small">正解するたびに次の復習までの間隔が伸び、まちがえると翌日に戻ります。</p></section>`,
  { tab: 'stats' });
  view.querySelectorAll('[data-h]').forEach((el) => { el.style.height = `${Math.max(2, Number(el.dataset.h))}%`; });
}

function renderSettings() {
  const s = store.getSettings();
  const index = state.repo.index;
  render('設定', `
    <section class="card form">
      <h3>出題</h3>
      <label class="field"><span>1回の問題数（復習・カテゴリ・ランダム）</span>
        <select id="size">${[5, 10, 15, 20].map((n) => `<option value="${n}" ${n === s.sessionSize ? 'selected' : ''}>${n} 問</option>`).join('')}</select></label>
      <label class="field check"><input type="checkbox" id="shuffle" ${s.shuffle ? 'checked' : ''}><span>選択肢の順番をシャッフルする</span></label>
    </section>
    <section class="card form">
      <h3>データ</h3>
      <p class="muted">公開日数 ${index.days.length} 日 ・ 最終更新 ${esc(fmtStamp(index.updated_at))}</p>
      <div class="stack">
        <button class="btn ghost block" id="export" type="button">進捗をファイルに書き出す</button>
        <button class="btn ghost block" id="copy" type="button">進捗をクリップボードにコピー</button>
        <label class="field"><span>進捗を読み込む（書き出した JSON を貼り付け）</span>
          <textarea id="import-text" rows="3" placeholder='{"app":"coco-quiz", ...}'></textarea></label>
        <button class="btn ghost block" id="import" type="button">読み込む</button>
      </div>
    </section>
    <section class="card form">
      <h3>セキュリティ</h3>
      <div class="stack">
        <button class="btn ghost block" id="lock" type="button">ロックする（この端末の鍵を削除）</button>
        <button class="btn danger block" id="reset" type="button">進捗をすべて消す</button>
      </div>
      <p class="muted small">バージョン ${APP_VERSION}</p>
    </section>`, { back: true });
  on('#size', 'change', (e) => store.setSettings({ sessionSize: Number(e.target.value) }));
  on('#shuffle', 'change', (e) => store.setSettings({ shuffle: e.target.checked }));
  on('#export', 'click', () => {
    const blob = new Blob([JSON.stringify(store.exportData(), null, 1)], { type: 'application/json' });
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = `coco-quiz-progress-${store.localDate()}.json`;
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 5000);
  });
  on('#copy', 'click', async () => {
    await navigator.clipboard.writeText(JSON.stringify(store.exportData()));
    toast('コピーしました');
  });
  on('#import', 'click', () => {
    try {
      store.importData(JSON.parse(view.querySelector('#import-text').value));
      toast('進捗を読み込みました');
    } catch (e) {
      toast(e.message);
    }
  });
  on('#lock', 'click', async () => {
    await clearKey();
    location.hash = '#/home';
    location.reload();
  });
  on('#reset', 'click', () => {
    if (window.confirm('回答履歴と復習スケジュールをすべて削除します。よろしいですか？')) {
      store.resetProgress();
      toast('進捗を削除しました');
    }
  });
}

// ---------- quiz

function buildSession(kind, arg) {
  const size = store.getSettings().sessionSize;
  const all = allQuestions();
  let items = [];
  let title = '';
  if (kind === 'today' || kind === 'day') {
    const date = arg || state.repo.dates[0];
    const qs = state.repo.questionsOf(date);
    const fresh = qs.filter((q) => !prog(q));
    items = kind === 'today' && fresh.length ? fresh : qs;
    title = `${fmtDate(date)}の問題`;
  } else if (kind === 'review') {
    items = all.filter((q) => store.isDue(prog(q)))
      .sort((a, b) => prog(a).n.localeCompare(prog(b).n) || prog(a).b - prog(b).b).slice(0, size);
    title = '復習';
  } else if (kind === 'weak') {
    items = shuffle(all.filter((q) => store.isWeak(prog(q)))).slice(0, size);
    title = '苦手な問題';
  } else if (kind === 'cat') {
    const rank = (q) => {
      const p = prog(q);
      if (store.isDue(p)) return 0;
      if (!p) return 1;
      return store.isWeak(p) ? 2 : 3;
    };
    items = shuffle(all.filter((q) => q.category === arg)).sort((a, b) => rank(a) - rank(b)).slice(0, size);
    title = cat(arg).label;
  } else if (kind === 'random') {
    items = shuffle(all).slice(0, size);
    title = 'ランダム';
  } else if (kind === 'retry' && state.result) {
    items = state.result.items.filter((r) => !r.correct).map((r) => r.q);
    title = 'まちがえた問題';
  }
  if (!items.length) return null;
  const mix = store.getSettings().shuffle;
  return {
    key: `${kind}/${arg ?? ''}`,
    title,
    idx: 0,
    results: [],
    finished: false,
    answered: false,
    selected: new Set(),
    items: items.map((q) => {
      const order = q.choices.map((_, i) => i);
      return { q, order: mix && q.type !== 'truefalse' ? shuffle(order) : order };
    }),
  };
}

function renderQuiz(kind, arg) {
  const key = `${kind}/${arg ?? ''}`;
  if (!state.session || state.session.key !== key || state.session.finished) {
    const session = buildSession(kind, arg);
    if (!session) {
      render('出題', `<section class="card"><h2>出題できる問題がありません</h2>
        <p class="muted">復習期限が来た問題や苦手な問題は、回答を重ねると増えていきます。</p>
        <a class="btn primary block" href="#/home">ホームへ</a></section>`, { back: true });
      return;
    }
    state.session = session;
  }
  drawQuestion();
}

function drawQuestion() {
  const s = state.session;
  const { q, order } = s.items[s.idx];
  const multi = q.type === 'multi';
  render(s.title, `
    <div class="quiz">
      <div class="progress"><div class="bar" data-w="${pct(s.idx, s.items.length)}"></div></div>
      <div class="qmeta">${chip(q.category)}<span class="chip ghost">${esc(ORIGINS[q.origin] || '')}</span>
        <span class="stars" aria-label="難易度 ${q.difficulty}">${stars(q.difficulty)}</span>
        <span class="count">${s.idx + 1} / ${s.items.length}</span></div>
      <h2 class="qtext">${rich(q.question)}</h2>
      ${multi ? '<p class="hint">複数選択: 当てはまるものをすべて選んでから「回答する」</p>' : ''}
      <ol class="choices">${order.map((ci, pos) => `
        <li><button type="button" class="choice" data-ci="${ci}">
          <span class="letter">${q.type === 'truefalse' ? (ci === 0 ? '○' : '×') : LETTERS[pos]}</span>
          <span class="ctext">${rich(q.choices[ci])}</span></button></li>`).join('')}</ol>
      <div class="actions" id="actions">
        ${multi ? '<button type="button" class="btn primary block" id="submit" disabled>回答する</button>' : ''}
        <button type="button" class="btn ghost block" id="giveup">わからない（答えを見る）</button>
      </div>
      <section id="feedback" class="feedback" hidden></section>
    </div>`, { back: true });
  on('.choice', 'click', (e) => onChoice(Number(e.currentTarget.dataset.ci)));
  on('#giveup', 'click', () => judge([]));
  on('#submit', 'click', () => judge([...s.selected]));
}

function onChoice(ci) {
  const s = state.session;
  if (s.answered) return;
  if (s.items[s.idx].q.type !== 'multi') {
    judge([ci]);
    return;
  }
  if (s.selected.has(ci)) s.selected.delete(ci);
  else s.selected.add(ci);
  view.querySelectorAll('.choice').forEach((b) => b.classList.toggle('selected', s.selected.has(Number(b.dataset.ci))));
  view.querySelector('#submit').disabled = s.selected.size === 0;
}

function nextLabel(p) {
  const days = store.daysBetween(store.localDate(), p.n);
  return days <= 1 ? '明日' : `${days}日後（${fmtDate(p.n)}）`;
}

function judge(chosen) {
  const s = state.session;
  if (s.answered) return;
  s.answered = true;
  const { q, order } = s.items[s.idx];
  const answer = new Set(q.answer);
  const correct = chosen.length === answer.size && chosen.every((c) => answer.has(c));
  const p = store.record(q, correct);
  s.results.push({ q, correct });
  view.querySelectorAll('.choice').forEach((b) => {
    const ci = Number(b.dataset.ci);
    b.disabled = true;
    if (answer.has(ci)) b.classList.add('correct');
    else if (chosen.includes(ci)) b.classList.add('wrong');
  });
  const marks = order.map((ci, pos) => (answer.has(ci) ? (q.type === 'truefalse' ? q.choices[ci] : LETTERS[pos]) : null))
    .filter(Boolean).join('・');
  const last = s.idx === s.items.length - 1;
  const fb = view.querySelector('#feedback');
  fb.className = `feedback ${correct ? 'ok' : 'ng'}`;
  fb.innerHTML = `
    <div class="verdict">${correct ? '正解' : chosen.length ? '不正解' : '答え'}<span class="answer">正解: ${esc(marks)}</span></div>
    <div class="explain">${rich(q.explanation)}</div>
    ${q.context ? `<div class="context"><b>業務との関連</b> ${rich(q.context)}</div>` : ''}
    ${sourcesHtml(q)}
    <div class="srs muted">次の復習: ${esc(nextLabel(p))}</div>
    <button type="button" class="btn primary block" id="next">${last ? '結果を見る' : '次の問題へ'}</button>`;
  fb.hidden = false;
  view.querySelector('#actions').hidden = true;
  view.querySelector('#next').addEventListener('click', nextQuestion);
  fb.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

function nextQuestion() {
  const s = state.session;
  if (s.idx < s.items.length - 1) {
    s.idx += 1;
    s.answered = false;
    s.selected = new Set();
    drawQuestion();
    return;
  }
  s.finished = true;
  state.result = { title: s.title, items: s.results };
  location.hash = '#/result';
}

function renderResult() {
  const r = state.result;
  if (!r) {
    location.hash = '#/home';
    return;
  }
  const ok = r.items.filter((x) => x.correct).length;
  const byCat = {};
  for (const { q, correct } of r.items) {
    const s = (byCat[q.category] ||= { n: 0, ok: 0 });
    s.n += 1;
    if (correct) s.ok += 1;
  }
  const catRows = Object.entries(byCat).map(([k, s]) => `
    <li><span class="lbl">${esc(cat(k).label)}</span>
      <span class="meter"><span class="fill ${cat(k).cls}" data-w="${pct(s.ok, s.n)}"></span></span>
      <span class="val">${s.ok}/${s.n}</span></li>`).join('');
  const list = r.items.map(({ q, correct }) => `
    <li class="qitem"><details><summary><span class="badge ${correct ? 'ok' : 'ng'}">${correct ? '正解' : '不正解'}</span>
      <span class="qtitle">${esc(q.question)}</span></summary>
      <div class="reveal"><p><b>正解</b> ${rich(answerText(q))}</p><p>${rich(q.explanation)}</p>${sourcesHtml(q)}</div>
    </details></li>`).join('');
  const wrong = r.items.length - ok;
  render('結果', `
    <section class="card result">
      <div class="score"><b>${ok}</b><span>/ ${r.items.length}</span></div>
      <p class="muted">${esc(r.title)} ・ 正答率 ${pct(ok, r.items.length)}%</p>
      <ul class="meters">${catRows}</ul>
      <div class="stack">
        ${wrong ? `<a class="btn primary block" href="#/quiz/retry">まちがえた ${wrong} 問をもう一度</a>` : ''}
        <a class="btn ghost block" href="#/home">ホームへ</a>
      </div>
    </section>
    <section class="card"><h3>ふりかえり</h3><ul class="qlist">${list}</ul></section>`);
}

// ---------- routing

function showError(err) {
  state.error = err;
  renderError();
}

async function route() {
  const [name = 'home', ...rest] = location.hash.replace(/^#\/?/, '').split('/');
  const args = rest.map(decodeURIComponent);
  if (name === 'settings') return renderSettings();
  if (state.error) return renderError();
  if (!state.repo.index.days.length) return renderEmpty();
  if (!state.key) return renderUnlock();
  if (!state.ready) {
    renderLoading();
    await loadData();
  }
  switch (name) {
    case 'quiz': return renderQuiz(args[0], args[1]);
    case 'result': return renderResult();
    case 'review': return renderReviewHub();
    case 'archive': return renderArchive();
    case 'day': return renderDay(args[0]);
    case 'stats': return renderStats();
    default: return renderHome();
  }
}

async function boot() {
  if ('serviceWorker' in navigator) navigator.serviceWorker.register('sw.js').catch(() => {});
  backBtn.addEventListener('click', () => {
    if (history.length > 1) history.back();
    else location.hash = '#/home';
  });
  document.getElementById('nav-settings').addEventListener('click', () => { location.hash = '#/settings'; });
  window.addEventListener('hashchange', () => route().catch(showError));
  try {
    await state.repo.loadIndex();
    const key = await loadKey();
    if (key && state.repo.meta) {
      if (await verifyKey(key, state.repo.meta)) state.key = key;
      else await clearKey(); // the passphrase was rotated: ask again
    }
  } catch (err) {
    state.error = err;
  }
  await route().catch(showError);
}

boot();
