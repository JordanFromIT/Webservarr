// What a news post's push reached, on the News page (pages/news.js, run for
// real in happy-dom with the page's own markup and the real editor):
//  * admins get one line on each published post, in every state the server
//    sends (app/routers/news.py _push_summary); drafts have none;
//  * members and signed-out visitors never see it, whatever the data holds;
//  * "sending…" becomes the result by itself, through the page's list read,
//    and only that line is rewritten;
//  * the editor's note about the push is there only before a first publish.
//
// Run: node app/tests/js/news_push.mjs (npm run test:js; CI js-checks).
import { readFileSync } from 'node:fs';
import { dirname, join } from 'node:path';
import { fileURLToPath } from 'node:url';
import { Window } from 'happy-dom';

const here = dirname(fileURLToPath(import.meta.url));
const STATIC = join(here, '../../static');
const read = (rel) => readFileSync(join(STATIC, rel), 'utf8');
const PAGE = read('news.html');
const MODULE = await import('data:text/javascript;base64,' + Buffer.from(read('js/pages/news.js')).toString('base64'));
const auth = read('js/auth.js');
const at = auth.indexOf('function escapeHtml(');
const ESCAPE = auth.slice(at, auth.indexOf('\n}\n', at) + 3);

let failed = 0;
let total = 0;
let current = '';
function check(what, ok, info) {
  total += 1;
  if (!ok) {
    failed += 1;
    console.error(`FAIL ${current}: ${what}` + (info === undefined ? '' : ` (${JSON.stringify(info)})`));
  }
}
const settle = () => new Promise((r) => setTimeout(r, 5));

const NOTE = 'Publishing sends a push notification to everyone who turned on news notifications.';
const result = (people, targeted, succeeded) => ({ sent_at: '2026-12-20T10:00:00Z', people, targeted, succeeded, failed: targeted - succeeded });
const WHEN = new Date(Date.now() - 60000).toISOString();
const post = (id, push, more) => Object.assign({ id, title: 'Post ' + id, author_name: 'Sam', content_html: '<p>Words</p>', content: '<p>Words</p>',
  created_at: WHEN, published: true, published_at: WHEN, pinned: false, push }, more);

/* A visit to /news. answer(url) gives each read's JSON (or throws). */
async function visit(answer, isAdmin = true) {
  const w = new Window({ url: 'https://ws.test/news' });
  const d = w.document;
  d.body.innerHTML = PAGE.match(/<div id="wsPage"[\s\S]*?(?=<\/main>)/)[0];
  const reads = [];
  const polls = [];
  const ctl = new AbortController();
  w.matchMedia = () => ({ matches: false, addEventListener() {}, removeEventListener() {} });
  w.Element.prototype.scrollIntoView = () => {};
  const WS = {
    getJSON: async (url) => { reads.push(url); return JSON.parse(JSON.stringify(await answer(url))); },
    swr: async (key, fetcher, render) => { let p; try { p = await fetcher(); } catch (e) { return null; } render(p); return p; },
    arrive: (key, fn) => fn(),
    setHTML: (el, html) => { el.innerHTML = html; },
    poll: (fn, ms) => { const p = { fn, ms, on: true }; polls.push(p); return () => { p.on = false; }; },
    clearPageCache() {}, dropCache() {}, leaveTo() {}
  };
  w.WS = WS;
  new Function('window', 'document', read('js/ui.js'))(w, d);
  Object.assign(globalThis, { window: w, document: d, WS, WSUI: w.WSUI, DOMParser: w.DOMParser, getTimeAgo: () => 'just now' });
  globalThis.escapeHtml = new Function('document', ESCAPE + 'return escapeHtml;')(d);
  globalThis.NewsEditor = w.NewsEditor = new Function('window', 'document', read('js/news-editor.js') + '\nreturn NewsEditor;')(w, d);
  const log = console.error;
  if (answer.fails) console.error = () => {};
  await MODULE.mount({ root: d.getElementById('wsPage'), signal: ctl.signal, setTimeout: () => 0, data: { user: isAdmin === null ? null : { is_admin: isAdmin } } });
  console.error = log;
  const t = {
    d, reads, polls, ctl,
    lines: () => Array.from(d.querySelectorAll('[data-push]')),
    line: (i) => { const p = d.getElementById('newsArchive').children[i].querySelector('[data-push]'); return p ? p.lastChild.textContent : null; },
    glyph: (i) => d.getElementById('newsArchive').children[i].querySelector('[data-push] .material-symbols-outlined').textContent,
    live: () => polls.filter((p) => p.on),
    tick: async () => { for (const p of polls) if (p.on) p.fn(); await settle(); },
    close: () => { ctl.abort(); w.happyDOM.abort(); }
  };
  return t;
}
async function scenario(name, fn) {
  current = name;
  try { await fn(); } catch (e) { check('threw: ' + (e && e.stack || e), false); }
}

const STATES = [
  ['delivered to all', result(5, 7, 7), 'Push: 7 devices, 7 delivered, 0 failed', 'notifications'],
  ['one device', result(1, 1, 1), 'Push: 1 device, 1 delivered, 0 failed', 'notifications'],
  ['some failed', result(6, 9, 7), 'Push: 9 devices, 7 delivered, 2 failed', 'warning'],
  ['all failed', result(1, 1, 0), 'Push: 1 device, 0 delivered, 1 failed', 'warning'],
  ['nobody has news on', result(0, 0, 0), 'Push: no one has news notifications on', 'notifications_none'],
  ['people told, no device', result(3, 0, 0), 'Push: reached no devices', 'notifications_none'],
  ['pending', { pending: true }, 'Push: sending…', 'schedule'],
  ['older', { tracked: false }, 'Sent before push results were recorded', 'history']
];

await scenario('every state, for an admin', async () => {
  const posts = STATES.map(([, push], i) => post(i + 1, push));
  const t = await visit(() => posts);
  STATES.forEach(([name, , words, glyph], i) => {
    check(name, t.line(i) === words && t.glyph(i) === glyph, [t.line(i), t.glyph(i)]);
  });
  check('one line a post, right above Edit, Pin and Delete', t.lines().length === STATES.length &&
    t.lines().every((p) => p.nextElementSibling.querySelector('[data-news-action="edit"]')));
  check('only a failure is coloured, on its icon and its words', t.lines().filter((p) => /status-warn/.test(p.innerHTML)).length === 2 &&
    t.lines()[2].querySelector('.text-status-warn-text').textContent === '2 failed');
  check('how many people is never shown', !t.lines().some((p) => /people|person/.test(p.textContent)));
  t.close();
});

await scenario('drafts have no line, one published before included', async () => {
  const t = await visit(() => [post(1, null, { published: false, published_at: null }), post(2, result(5, 7, 7), { published: false }), post(3, { pending: true }, { published: false }), post(4, null)]);
  check('none, and nothing to wait for', t.lines().length === 0 && t.polls.length === 0);
  check('their tools are there', t.d.querySelectorAll('[data-news-action="edit"]').length === 4);
  t.close();
});

await scenario('members and signed-out visitors never see it', async () => {
  for (const who of [false, null]) {
    // Even if the data ever held it; the server leaves it out for them.
    const t = await visit(() => STATES.map(([, push], i) => post(i + 1, push)), who);
    check('no line, no poll', t.lines().length === 0 && t.polls.length === 0 && !/Push|push results/.test(t.d.getElementById('newsArchive').textContent), who);
    check('they do not ask for drafts either', !/published_only/.test(t.reads[0]));
    t.d.getElementById('newsNewPost').click();
    check('no editor, no note', !t.d.getElementById('newsPublishNote'));
    t.close();
  }
  check('the skeleton\'s room for it is the admins\'', (PAGE.match(/<p class="ws-admin-only mt-2 text-label leading-5">/g) || []).length === 3);
});

await scenario('sending becomes the result by itself', async () => {
  let posts = [post(1, { pending: true }), post(2, result(5, 7, 7))];
  const t = await visit(() => posts);
  check('it is watched, every 10 s', t.live().length === 1 && t.live()[0].ms === 10000);
  const card = t.d.getElementById('newsArchive').children[0];
  card.querySelector('[data-news-toggle]').click();
  await t.tick();
  check('still sending: the same words, still watched', t.line(0) === 'Push: sending…' && t.live().length === 1);
  const line = card.querySelector('[data-push]');
  check('a change to it is announced', line.getAttribute('role') === 'status');
  posts = [post(1, result(6, 9, 7)), post(2, result(5, 8, 8))];
  await t.tick();
  check('the result is in', t.line(0) === 'Push: 9 devices, 7 delivered, 2 failed' && t.glyph(0) === 'warning', t.line(0));
  check('the same line and card, still open', t.d.contains(line) && !card.querySelector('[data-news-body]').classList.contains('hidden'));
  check('nothing else was redrawn', t.line(1) === 'Push: 7 devices, 7 delivered, 0 failed');
  check('and it is no longer watched', t.live().length === 0);
  check('it read the page\'s own list, nothing else', t.reads.length === 3 && new Set(t.reads).size === 1, t.reads);
  t.close();
});

await scenario('a failed read keeps trying; a post deleted or unpublished meanwhile; giving up', async () => {
  let posts = [post(1, { pending: true })];
  let down = false;
  const t = await visit(() => { if (down) throw new Error('HTTP 503'); return posts; });
  down = true;
  await t.tick();
  check('a failure says nothing and stays watched', t.line(0) === 'Push: sending…' && t.live().length === 1);
  down = false;
  posts = [post(1, { pending: true }, { published: false })];
  await t.tick();
  check('unpublished: the line goes', t.lines().length === 0 && t.live().length === 0);
  t.close();
  const s = await visit(() => [post(1, { pending: true })]);
  for (let i = 0; i < 40; i++) await s.tick();
  check('never a result: it stops after six minutes', s.live().length === 0 && s.reads.length === 37, s.reads.length);
  s.close();
});

await scenario('a pending post on an older page, and a list redrawn mid-read', async () => {
  const all = Array.from({ length: 25 }, (_, i) => post(i + 1, i === 22 ? { pending: true } : { tracked: false }));
  const t = await visit((url) => { const o = +/offset=(\d+)/.exec(url)[1]; return all.slice(o, o + 21); });
  check('nothing pending on the first page', t.polls.length === 0);
  t.d.getElementById('newsLoadMore').click();
  await settle();
  check('Load older posts brings one: watched', t.live().length === 1 && t.line(22) === 'Push: sending…');
  all[22] = post(23, result(1, 1, 1));
  await t.tick();
  check('its own page is read, the list stays as long', /offset=20/.test(t.reads[t.reads.length - 1]) && t.line(22) === 'Push: 1 device, 1 delivered, 0 failed' &&
    t.d.getElementById('newsArchive').children.length === 25);
  t.close();
});

await scenario('the editor\'s note: only before a first publish', async () => {
  const one = { 1: post(1, null, { published: false, published_at: null }), 2: post(2, result(5, 7, 7)), 3: post(3, result(5, 7, 7), { published: false }) };
  const t = await visit((url) => (/\/api\/news\/\d+$/.test(url) ? one[+/(\d+)$/.exec(url)[1]] : Object.values(one)));
  const note = () => t.d.getElementById('newsPublishNote');
  const button = () => Array.from(t.d.querySelectorAll('#newsEditor button')).find((b) => /Publish|Save changes/.test(b.textContent) && !/Unpublish/.test(b.textContent));
  t.d.getElementById('newsNewPost').click();
  check('a new post: said, and tied to Publish', !!note() && note().textContent === NOTE && button().getAttribute('aria-describedby') === 'newsPublishNote');
  const edit = async (id) => { t.d.querySelector(`[data-news-action="edit"][data-id="${id}"]`).click(); await settle(); };
  await edit(1);
  check('a draft never published: said', !!note());
  await edit(2);
  check('a published post: not said', !note() && !button().hasAttribute('aria-describedby') && /Save changes/.test(button().textContent));
  await edit(3);
  check('a draft published before: not said, publishing it again sends nothing', !note() && /Publish/.test(button().textContent));
  check('the text style\'s arrow has room of its own', /\bpr-8\b/.test(t.d.querySelector('#newsEditor select').className) && !/\bpx-/.test(t.d.querySelector('#newsEditor select').className));
  t.close();
});

console.log(`news_push: ${total - failed}/${total} passed`);
process.exit(failed ? 1 : 0);
