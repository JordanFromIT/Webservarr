/**
 * WebServarr, Insights (page module)
 *
 * /insights, for admins only: the server sends anyone else away, and every
 * /api/admin/insights route answers 401 or 403 to them
 * (docs/superpowers/specs/2026-10-10-insights-design.md, section 7). Reading
 * and listening across everyone, laid out as three questions under one
 * period:
 *
 *   Now (no period)   Right now, read again every 30 s while the page is
 *                     visible, and Audiobook access: a quiet strip when
 *                     everyone can listen, moved above Right now and opened
 *                     up when Plex leaves someone without the library. Its
 *                     "Check again" asks Plex afresh (refresh=1).
 *   The period        One control for everything under it, remembered in
 *                     this browser (localStorage, a convenience: the page
 *                     works without it). 30 days without a choice.
 *   People            Everyone, most time in the period first (top-users),
 *                     with when they were last here and what they are on
 *                     (people, read once a visit). A row opens the person.
 *   Listening and     Time in the period as stacked bars with its totals
 *   reading           (history; its own media and person filters), active
 *                     people and pages read (trends), time of day (habits).
 *   Books             Most played (top-played; its own person filter), then
 *                     Abandoned, Finish rate, Never opened (books) and
 *                     Requested then read (habits), one at a time.
 *
 * The skeletons hold each block's box. On a later visit in the same document
 * they take the shape the page had last time (lastShape): how tall each block
 * was, and whether Audiobook access led the page.
 *
 * Each block loads on its own, so one that fails, or whose source is down,
 * never takes the others with it. A source that is down is said once, above
 * everything. A period's answers are kept for a minute, so going back to a
 * period asks nothing, and a change of period never asks for what does not
 * follow it (Right now, Audiobook access, people).
 *
 * Every read goes through readLive, on the page's signal. Markup is built with
 * textContent only. Time in Plex apps is called an estimate wherever it shows,
 * and drawn hatched (.ins-est, insights.html) wherever it is a mark.
 * The page has no blue primary button (at most one per view, and this page
 * needs none): its buttons are all the neutral kind.
 *
 * A soft-navigation page (spec 4.2): everything runs from mount(ctx), and every
 * listener, fetch and timer ends with ctx.signal.
 */
const NOW_EVERY_MS = 30 * 1000;
const MOUNT_WAIT_MS = 1500;
const API = '/api/admin/insights/';

const FOCUS = 'focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-focus';
const NEUTRAL = 'ws-lift inline-flex h-10 items-center rounded-[10px] border border-frosted-blue/15 px-4 text-[15px] font-semibold text-frosted-blue hover:bg-frosted-blue/[0.07] ' + FOCUS;
// Focus drawn inside the box, for rows in a column that clips what overflows it.
const FOCUS_IN = 'focus-visible:outline focus-visible:outline-2 focus-visible:-outline-offset-2 focus-visible:outline-focus';
const MUTED = 'text-[15px] leading-6 text-frosted-blue/70';
// Every block sits on the site's frosted surface (theme.css .ws-frost): a
// section's body under its heading, or a card among cards in a grid.
const CARD = 'ws-frost min-w-0 rounded-card border p-4 sm:p-6';
const PANEL = 'ws-frost mt-4 rounded-card border p-4 sm:p-6';
const SMALL = 'text-[13px] leading-5 text-frosted-blue/70';
const H3 = 'text-[17px] font-semibold text-frosted-blue';
const ROW = 'flex w-full min-w-0 items-start gap-3 rounded-xl px-3 py-2 -mx-3 text-left transition-colors hover:bg-frosted-blue/[0.07] ' + FOCUS;
// Plex app time, drawn as a mark: hatched, never a plain lighter fill alone.
const EST = 'ins-est';
// One bar's parts, top to bottom: the Plex estimate over the web player.
const LISTEN_PARTS = [['plex_ms', EST], ['web_ms', 'bg-frosted-blue']];
// A person's weeks: Kavita's measure of their reading on top of their listening.
const WEEK_PARTS = [['kavita_ms', 'bg-media-book']].concat(LISTEN_PARTS);
const WHAT = {
  listening: 'listening', plex: 'listening in a Plex app', reading: 'reading',
  visit: 'opening Books', request: 'asking for a book'
};
// The page's one period, the last 7 days included.
const PERIODS = ['7d', '30d', '90d', '1y', 'all'];
const SPAN_WORDS = { '7d': 'in the last 7 days', '30d': 'in the last 30 days', '90d': 'in the last 90 days',
  '1y': 'in the last year', all: 'yet' };
const MEDIA = ['all', 'web', 'plex', 'ebook'];
// The filters' choices, as each one's list says them (the markup says the first one chosen).
const MEDIA_CHOICES = [['all', 'All media'], ['web', 'Audiobooks on the site'], ['plex', 'Audiobooks in Plex apps'], ['ebook', 'Ebooks']];
const EVERYONE = [['', 'All users']];
// A filter's list: a popover from MENU_WIDE up, a bottom sheet below, as the
// Books sort is (pages/books.js openSort), on the theme's .ws-pop and .ws-sheet.
const MENU_WIDE = '(min-width: 640px)';
const MENU_CLOSE_MS = 160;         // theme.css .ws-pop's 140ms close, and a frame
const TYPEAHEAD_MS = 500;          // letters typed within this of each other are one search
const OPTION = 'flex min-h-12 sm:min-h-10 cursor-pointer items-center gap-3 rounded-[10px] px-3 text-[15px] text-frosted-blue';
// Never opened: this many show until the rest are asked for.
const NEVER_SHOWN = 10;
// The three kinds of time, bottom to top in a history bar: how each is drawn
// as a mark (.ins-site, the hatched estimate, the book colour) and how each is
// said.
const KINDS = [
  { field: 'web_ms', media: 'web', mark: 'ins-site', label: 'Audiobooks (site)', short: 'Site', said: 'on the site' },
  { field: 'plex_ms', media: 'plex', mark: EST, label: 'Audiobooks (Plex app)', short: 'Plex apps',
    said: 'in Plex apps (an estimate)', estimate: true },
  // Kavita's own measure of reading (its kavita_ms keys), never the site's.
  { field: 'kavita_ms', media: 'ebook', mark: 'bg-media-book', label: 'Ebooks (Kavita’s count)', short: 'Ebooks',
    said: 'reading ebooks, by Kavita’s count' }
];
// The history's y axis steps up in the first of these (in minutes) that needs
// four lines or fewer.
const STEPS = [5, 10, 15, 30, 60, 120, 180, 360, 720, 1440, 2880, 4320, 10080, 20160, 43200];
const PERIOD_KEY = 'webservarr:insights:period';
// A period's answer is kept this long in the page: going back to a period asks nothing.
const KEPT_MS = 60 * 1000;
// People: this many rows until the rest are asked for (fewer on a phone).
const PEOPLE_SHOWN = 6;
const PEOPLE_SHOWN_NARROW = 4;
// Most played: each list's top this many until the rest are asked for.
const PLAYED_SHOWN = 5;
// Abandoned, Finish rate and Requested then read show this many, as Never opened does.
const LIST_SHOWN = 10;
// The page's width steps (the @container queries in insights.html and below).
const WIDE = 920;
const MID = 560;
// A choice among a few, one pressed (the period's look): Most played's lists on a phone.
// Each is as wide as its label needs, and they share what is left.
const SEG = 'ws-lift h-9 flex-auto whitespace-nowrap rounded-[9px] px-0.5 text-[13px] font-semibold text-frosted-blue/80 aria-pressed:bg-frosted-blue/15 aria-pressed:text-frosted-blue ' + FOCUS;
// A tab (docs/ui-kit.md, Tabs): the same box, its chosen one marked by aria-selected.
const TAB = 'inline-flex h-9 shrink-0 items-center gap-2 rounded-[9px] px-3 text-[14px] font-semibold text-frosted-blue/80 hover:bg-frosted-blue/[0.07] aria-selected:bg-frosted-blue/15 aria-selected:text-frosted-blue ' + FOCUS_IN;
// How much of the tab beside the chosen one stays in sight (showTab).
const TAB_PEEK = 32;
// How a tab came to be chosen (drawBooks).
const AS_BUILT = 0;
const BY_CLICK = 1;
const BY_KEY = 2;
// A count that opens its list (Audiobook access, when all is well).
const FOLD = 'flex min-h-10 items-center gap-2 rounded-[10px] bg-frosted-blue/[0.05] px-3 text-[15px] text-frosted-blue';
// A list of books or people in two columns from WIDE.
const TWO = 'grid divide-y divide-frosted-blue/10 @[920px]:grid-cols-2 @[920px]:gap-x-10 @[920px]:divide-y-0';
const DAYS = ['Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday', 'Sunday'];
const DAY_SHORT = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
// Audiobook access: each list shows this many people until the rest are asked
// for, so the section keeps its skeleton's height whatever the numbers.
const ACCESS_SHOWN = 3;
// The drawn states that are Plex's answer about shares: a later "Check again"
// that Plex doesn't answer keeps them rather than drawing "couldn't be checked".
const SHARE_ANSWERS = ['missing', 'clear', 'nobody', 'no_library'];
const AGAIN_FAILED = 'Plex couldn’t be checked again just now. Try again in a minute.';
const LINK = 'inline-flex min-h-6 items-center rounded-[10px] px-1 text-[13px] font-semibold text-frosted-blue/70 underline underline-offset-2 hover:text-frosted-blue ' + FOCUS;
// The heatmap's five steps, none to most; the key under it shows the same five.
const HEAT = ['bg-frosted-blue/[0.04]', 'bg-frosted-blue/20', 'bg-frosted-blue/40', 'bg-frosted-blue/65', 'bg-frosted-blue'];

function isAbort(e) { return !!e && e.name === 'AbortError'; }

function el(tag, cls, words) {
  const n = document.createElement(tag);
  if (cls) n.className = cls;
  if (words !== undefined && words !== null) n.textContent = words;
  return n;
}

function icon(name, cls) {
  const s = el('span', 'material-symbols-outlined' + (cls ? ' ' + cls : ''), name);
  s.setAttribute('aria-hidden', 'true');
  return s;
}

function num(n) { return typeof n === 'number' && isFinite(n) && n > 0 ? n : 0; }

function text(v) { return typeof v === 'string' ? v : ''; }

/** A time in words: "45 min", "3 hr", "12 hr 30 min"; a few seconds is "under 1 min", not "0 min". */
function duration(ms) {
  const minutes = Math.round(num(ms) / 60000);
  if (!minutes && num(ms)) return 'under 1 min';
  if (minutes < 60) return minutes + ' min';
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return hours.toLocaleString() + ' hr' + (rest ? ' ' + rest + ' min' : '');
}

/** A day ("2026-10-11") or a moment (ISO with a zone) as the approved design
    writes it, day first in every browser: "11 Oct 2026". */
function dayLabel(iso) {
  const s = text(iso);
  let d = null;
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (m) d = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
  else if (s) d = new Date(s);
  if (!d || !isFinite(d.getTime())) return '';
  try {
    return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short', year: 'numeric' });
  } catch (e) {
    return s.slice(0, 10);
  }
}

/** A day or a moment as a Date: a bare day in this browser's calendar, a
    moment without a zone as UTC (the server's naive times are UTC). */
function dateOf(iso) {
  const s = text(iso);
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(s);
  if (m) return new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
  if (!s) return null;
  const d = new Date(/T\d{2}:\d{2}(:\d{2}(\.\d+)?)?$/.test(s) ? s + 'Z' : s);
  return isFinite(d.getTime()) ? d : null;
}

/** A day short, as the access lists say it: "12 Nov", with its year when it is not this year. */
function shortDay(iso, now) {
  const d = dateOf(iso);
  if (!d) return '';
  const opts = { day: 'numeric', month: 'short' };
  if (d.getFullYear() !== new Date(now).getFullYear()) opts.year = 'numeric';
  try {
    return d.toLocaleDateString('en-GB', opts);
  } catch (e) {
    return text(iso).slice(0, 10);
  }
}

/** The machine-readable day for a <time>: "2026-11-12" in this browser's calendar. */
function isoDay(iso) {
  const d = dateOf(iso);
  if (!d) return '';
  const two = function (n) { return (n < 10 ? '0' : '') + n; };
  return d.getFullYear() + '-' + two(d.getMonth() + 1) + '-' + two(d.getDate());
}

/** How long ago, in words:"just now", "5 min ago", "3 hr ago", "yesterday", "4 days ago", else the day. */
function ago(iso, now) {
  const t = Date.parse(text(iso));
  if (!isFinite(t)) return '';
  const minutes = Math.max(0, Math.round((now - t) / 60000));
  if (minutes < 1) return 'just now';
  if (minutes < 60) return minutes + ' min ago';
  const hours = Math.round(minutes / 60);
  if (hours < 24) return hours + ' hr ago';
  const days = Math.round(hours / 24);
  if (days < 30) return days === 1 ? 'yesterday' : days + ' days ago';
  return dayLabel(iso);
}

/** The browser's own time zone (an IANA name), or nothing. */
function timeZone() {
  try {
    const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
    return typeof tz === 'string' && tz.length <= 64 ? tz : '';
  } catch (e) {
    return '';
  }
}

// What the page looked like the last time it was drawn in this document:
// { step, lead, h: { section: px } }. A later visit's skeletons take this
// shape before anything is on screen. Only a later visit in the same document:
// the first one (a full load, or the first soft navigation here) fetches this
// module while its skeletons are already painted, and resizing them then
// would itself move the page.
let lastShape = null;

function clear(node) {
  while (node.firstChild) node.removeChild(node.firstChild);
}

/** The period this browser chose last time; 30 days without one (or without storage). */
function storedPeriod() {
  try {
    const p = window.localStorage.getItem(PERIOD_KEY);
    return PERIODS.indexOf(p) === -1 ? '30d' : p;
  } catch (e) {
    return '30d';              // storage blocked (a private window): the default
  }
}

function storePeriod(p) {
  try {
    window.localStorage.setItem(PERIOD_KEY, p);
  } catch (e) {
    // Storage blocked: the choice lasts this visit only, which is all a convenience owes.
  }
}

/** A bucket's start in words, day first as the rest of the page: a day,
    "Week of 5 Oct 2026", or "October 2026". */
function bucketLabel(start, unit) {
  if (unit === 'week') return 'Week of ' + dayLabel(start);
  if (unit !== 'month') return dayLabel(start);
  const m = /^(\d{4})-(\d{2})/.exec(text(start));
  if (!m) return '';
  try {
    return new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, 1).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' });
  } catch (e) {
    return m[0];
  }
}

function people(n) { return num(n).toLocaleString() + (num(n) === 1 ? ' person' : ' people'); }

/** A count of something in words: "1 play", "12 plays". */
function count(n, word) { return num(n).toLocaleString() + ' ' + word + (num(n) === 1 ? '' : 's'); }

/** A long time as Plex's cards say it: "1 day, 15 hr"; under a day, as duration says it. */
function total(ms) {
  const minutes = Math.round(num(ms) / 60000);
  if (minutes < 24 * 60) return duration(ms);
  const days = Math.floor(minutes / 1440);
  const hours = Math.floor((minutes % 1440) / 60);
  return days.toLocaleString() + (days === 1 ? ' day' : ' days') + (hours ? ', ' + hours + ' hr' : '');
}

/** An axis label: "45 min", "6 hr", "1.5 hr", "2 days". */
function tick(ms) {
  const minutes = Math.round(ms / 60000);
  if (minutes < 60) return minutes + ' min';
  if (minutes < 48 * 60) return Math.round(minutes / 6) / 10 + ' hr';
  return Math.round(minutes / 144) / 10 + ' days';
}

/** The history's scale for its tallest bar: [the top of the axis, its step]. */
function scale(most) {
  const minutes = STEPS.find(function (m) { return most / (m * 60000) <= 4; });
  const step = minutes ? minutes * 60000 : Math.ceil(most / 4 / 86400000) * 86400000;
  return [Math.max(step, Math.ceil(most / step) * step), step];
}

/** A bar's name under the history: "Sat 10" for a day, "5 Oct" for the week
    that starts then, "Oct" for a month (with its year on the first and on January). */
function axisLabel(start, unit, first) {
  const m = /^(\d{4})-(\d{2})-(\d{2})$/.exec(text(start));
  if (!m) return '';
  const d = new Date(parseInt(m[1], 10), parseInt(m[2], 10) - 1, parseInt(m[3], 10));
  try {
    if (unit === 'day') return d.toLocaleDateString('en-GB', { weekday: 'short', day: 'numeric' });
    if (unit === 'week') return d.toLocaleDateString('en-GB', { day: 'numeric', month: 'short' });
    return d.toLocaleDateString('en-GB', first || d.getMonth() === 0 ? { month: 'short', year: 'numeric' } : { month: 'short' });
  } catch (e) {
    return m[0];
  }
}

/** One of five palette hues for a person's letter circle, the same one each visit. */
function hue(key) {
  let h = 0;
  for (let i = 0; i < key.length; i++) h = (h * 31 + key.charCodeAt(i)) % 9973;
  return 'ins-hue-' + (h % 5);
}

/** A cover address this page may load: only the Books pages' own, on this origin. */
function coverOf(url) {
  return /^\/api\/books\/\d+\/cover(\?v=\d+)?$/.test(text(url)) ? url : '';
}

function hourLabel(h) { return (h < 10 ? '0' : '') + h + ':00'; }

function clamp(n, low, high) { return Math.max(low, Math.min(high, n)); }

function motionOff() {
  return typeof window.matchMedia === 'function' && window.matchMedia('(prefers-reduced-motion: reduce)').matches;
}

export async function mount(ctx) {
  const root = ctx.root;
  const signal = ctx.signal;
  const $ = function (id) { return root.querySelector('#' + id); };
  const tz = timeZone();
  const state = {
    gen: {}, nowJSON: '', opener: null, detailGen: 0, period: storedPeriod(),
    history: { media: 'all', person: '', data: null }, played: { person: '', list: 'audiobooks' },
    people: null, habits: { status: 'loading', data: null }, booksTab: 'abandoned',
    down: {}, kept: {}, open: {}
  };

  function quiet(err) { return signal.aborted || isAbort(err); }

  /** Every read of the page, from the server, on the page's signal. */
  function readLive(url) {
    return WS.getJSON(url, { signal: signal });
  }

  /** A period's answer, kept for KEPT_MS of this visit, so a period chosen
      again asks nothing. Never kept: a read that failed, or an answer with a
      source down (the server does not keep those either). */
  function readKept(url) {
    const hit = state.kept[url];
    if (hit && Date.now() - hit.at < KEPT_MS) return hit.read;
    const read = readLive(url);
    const drop = function () { if (state.kept[url] && state.kept[url].read === read) delete state.kept[url]; };
    state.kept[url] = { at: Date.now(), read: read };
    read.then(function (data) {
      if (data && Array.isArray(data.unavailable) && data.unavailable.length) drop();
    }, drop);
    return read;
  }

  function withZone(url) {
    return tz ? url + (url.indexOf('?') === -1 ? '?' : '&') + 'tz=' + encodeURIComponent(tz) : url;
  }

  // ---- The page's shape, kept from the last visit in this document ----

  const grid = $('insNotices').parentNode;
  const shape = lastShape || {};
  const again = lastShape !== null;
  lastShape = shape;

  /** The page's width step: a height kept at one step says nothing at another. */
  function step() {
    const w = grid.clientWidth || 0;
    return w >= WIDE ? 'wide' : w >= MID ? 'mid' : 'narrow';
  }

  /** Audiobook access leads the page (above Right now) when someone can't
      listen, and follows it when all is well. The section itself is moved,
      so the order on screen is the order Tab and a screen reader follow. */
  function placeAccess(first) {
    const top = $('insTop');
    const access = $('insAccess');
    const leads = top.firstElementChild === access;
    if (first && !leads) top.insertBefore(access, top.firstElementChild);
    else if (!first && leads) top.appendChild(access);
  }

  /** Before any answer, on a later visit in this document (the module is
      already here, so this runs before the new page is painted): each
      skeleton takes the height its block had last time at this width, and
      Audiobook access the place it had. */
  function holdShape() {
    if (!again) return;
    if (shape.lead === 'access') placeAccess(true);
    const kept = shape.step === step() && shape.h ? shape.h : {};
    Object.keys(kept).forEach(function (id) {
      const h = num(kept[id]);
      const body = $(id) ? $(id).querySelector('[data-ins-body]') : null;
      if (!h || !body || body.children.length !== 1) return;
      body.firstElementChild.style.height = Math.round(h) + 'px';
    });
  }

  /** After a block is drawn: its height, and who leads, for the next visit (lastShape). */
  function keepShape(sectionId) {
    const body = $(sectionId).querySelector('[data-ins-body]');
    const h = body ? num(body.offsetHeight) : 0;
    const now = step();
    if (shape.step !== now || !shape.h) { shape.step = now; shape.h = {}; }
    if (h) shape.h[sectionId] = h;
    shape.lead = $('insTop').firstElementChild === $('insAccess') ? 'access' : 'now';
  }

  holdShape();

  // ---- Sections ----

  /** A section's body (its skeleton, or what an earlier load drew) becomes `node`. */
  function setBody(sectionId, node) {
    const section = $(sectionId);
    const old = section.querySelector('[data-ins-body]');
    // What a redraw would take with it: the keyboard's focus, when it is in
    // the old body, and the control an open dialog gives focus back to.
    const held = old.contains(document.activeElement) ? document.activeElement : null;
    const heldAt = held ? placeOf(held, old) : null;
    const opened = !!state.opener && old.contains(state.opener);
    const openerAt = opened ? placeOf(state.opener, old) : null;
    node.setAttribute('data-ins-body', '');
    old.replaceWith(node);
    section.setAttribute('aria-busy', 'false');
    if (opened) state.opener = sameIn(node, openerAt);
    if (held) sameIn(node, heldAt).focus({ preventScroll: true });
  }

  /** Where a control sits in a block, in a form a redraw keeps: its own id
      or key (the person, the book, the tab, the list a button opens), inside
      the list or tab that holds it. Null for one that has no such name. */
  function placeOf(at, body) {
    const plain = /^[\w:.-]*$/;
    const said = function (name) {
      const v = at.getAttribute(name);
      return v !== null && plain.test(v) ? '[' + name + '="' + v + '"]' : null;
    };
    const own = (at.id && plain.test(at.id) ? '#' + at.id : null) || said('data-ins-person') || said('data-ins-book') ||
      said('data-ins-access-fold') || said('data-ins-access-check') || said('data-ins-access-who') || said('data-ins-half') ||
      said('aria-controls') || (at.tagName === 'BUTTON' && at.closest('[data-ins-failed]') ? '[data-ins-failed] button' : null);
    if (!own) return null;
    for (let p = at.parentElement; p && p !== body; p = p.parentElement) {
      if (p.id && plain.test(p.id)) return '#' + p.id + ' ' + own;
    }
    return own;
  }

  /** The same control in a redrawn body: the same person, book or tab. When
      it is gone, or put away behind "Show all" or another tab, the body
      itself (which then takes focus), so focus never falls to the page. */
  function sameIn(node, place) {
    const same = place ? node.querySelector(place) : null;
    if (same && !same.closest('[role="tabpanel"].hidden, .\\!hidden')) return same;
    node.tabIndex = -1;
    return node;
  }

  function noteLine(words, source) {
    const p = el('p', 'flex items-start gap-2 ' + MUTED);
    p.setAttribute('data-ins-unavailable', source);
    p.appendChild(icon('cloud_off', 'mt-1 text-base'));
    p.appendChild(el('span', 'min-w-0', words));
    return p;
  }

  /** The lines saying a source could not be read, drawn in place of nothing
      else: in the person and book dialog, which is its own answer. */
  function unavailableLines(list) {
    const missing = Array.isArray(list) ? list : [];
    const box = el('div', 'mb-3 space-y-1');
    if (missing.indexOf('plex') !== -1) {
      box.appendChild(noteLine('Plex isn’t answering, so listening in Plex apps is missing here.', 'plex'));
    }
    if (missing.indexOf('kavita') !== -1) {
      box.appendChild(noteLine('Kavita didn’t answer the last nightly read, so reading may be a day behind.', 'kavita'));
    }
    return box.firstChild ? box : null;
  }

  /** On the page a source that is down is said once, above everything
      (#insNotices), whichever blocks' answers named it. */
  function sourcesDown(sectionId, list) {
    state.down[sectionId] = Array.isArray(list) ? list : [];
    const missing = [];
    Object.keys(state.down).forEach(function (id) {
      state.down[id].forEach(function (s) { if (missing.indexOf(s) === -1) missing.push(s); });
    });
    const box = $('insNotices');
    const said = ['plex', 'kavita'].filter(function (s) { return missing.indexOf(s) !== -1; });
    if ((box.getAttribute('data-ins-down') || '') === said.join(',')) return;
    box.setAttribute('data-ins-down', said.join(','));
    clear(box);
    const lines = unavailableLines(said);
    if (lines) Array.prototype.slice.call(lines.children).forEach(function (line) { box.appendChild(line); });
  }

  function failed(retry) {
    const box = el('div', 'mt-4');
    box.setAttribute('data-ins-failed', '');
    box.appendChild(el('p', MUTED, 'This part couldn’t load.'));
    const again = el('button', NEUTRAL + ' mt-3', 'Try again');
    again.type = 'button';
    again.addEventListener('click', retry, { signal: signal });
    box.appendChild(again);
    return box;
  }

  /** Nothing to show: what this part will show, and since when it has been recorded. */
  function emptyLine(words, since) {
    const box = el('div', 'mt-3 first:mt-0');
    box.setAttribute('data-ins-empty', '');
    box.appendChild(el('p', MUTED, words));
    const day = dayLabel(since);
    if (day) box.appendChild(el('p', SMALL, 'Tracking started on ' + day + '.'));
    return box;
  }

  /** One section's read (an address, or a function that reads): the answer
      replaces its body in one write, in the page's top-down order
      (WS.arrive); a failure replaces it with Try again. `placed` runs once
      the drawn body is on the page (for what needs its size). */
  function load(sectionId, arriveKey, url, draw, placed) {
    const gen = (state.gen[sectionId] || 0) + 1;
    state.gen[sectionId] = gen;
    function current() { return !signal.aborted && gen === state.gen[sectionId]; }
    const read = typeof url === 'function' ? url() : readLive(url);
    return read.then(function (data) {
      if (!current()) return;
      WS.arrive(arriveKey, function () {
        if (!current()) return;
        setBody(sectionId, draw(data && typeof data === 'object' ? data : {}));
        if (placed) placed();
        keepShape(sectionId);
      });
    }, function (err) {
      if (quiet(err) || !current()) return;
      WS.arrive(arriveKey, function () {
        if (!current()) return;
        sourcesDown(sectionId, []);
        setBody(sectionId, failed(function () { load(sectionId, arriveKey, url, draw, placed); }));
      });
    });
  }

  /** A list that shows its first `shown`; the rest come with "Show all N",
      and stay open across a redraw (state.open[key]). */
  function more(list, shown, key, hook) {
    const items = Array.prototype.slice.call(list.children).filter(function (li) { return !li.hasAttribute('aria-hidden'); });
    if (items.length <= shown) return null;
    if (!list.id) list.id = 'insList-' + key;
    const all = 'Show all ' + items.length.toLocaleString();
    const b = el('button', NEUTRAL + ' mt-3');
    b.type = 'button';
    b.setAttribute('aria-controls', list.id);
    if (hook) b.setAttribute(hook, '');
    function show() {
      const open = state.open[key] === true;
      // !hidden: a row that is a grid from WIDE (People) still goes.
      items.forEach(function (li, i) { li.classList.toggle('!hidden', i >= shown && !open); });
      b.setAttribute('aria-expanded', String(open));
      b.textContent = open ? 'Show fewer' : all;
    }
    b.addEventListener('click', function () { state.open[key] = state.open[key] !== true; show(); }, { signal: signal });
    show();
    return b;
  }

  // ---- Right now ----

  function nowJSON(data) {
    return JSON.stringify([data.listening, data.reading, data.unavailable]);
  }

  function nowItem(item, audio) {
    const li = el('li', 'flex min-w-0 items-start gap-3 rounded-inner bg-frosted-blue/[0.05] px-3 py-3');
    li.setAttribute('data-ins-now', audio ? 'listening' : 'reading');
    li.appendChild(icon(audio ? 'headphones' : 'menu_book', 'mt-0.5 text-xl text-frosted-blue/70'));
    const body = el('div', 'min-w-0 flex-1');
    body.appendChild(el('p', 'break-words text-[15px] font-semibold text-frosted-blue', text(item.name)));
    body.appendChild(el('p', 'break-words text-[15px] leading-6 text-frosted-blue', text(item.title)));
    const bits = [];
    if (audio) bits.push(item.state === 'playing' ? 'Playing' : 'Paused');
    if (item.where === 'plex') bits.push('in ' + (text(item.device) || 'a Plex app'));
    else bits.push(audio ? 'in the web player' : 'in the reader');
    if (typeof item.page === 'number') bits.push('page ' + item.page.toLocaleString());
    if (typeof item.percent === 'number') bits.push(item.percent + '% through');
    body.appendChild(el('p', SMALL, bits.join(' · ')));
    li.appendChild(body);
    return li;
  }

  function drawNow(data) {
    state.nowJSON = nowJSON(data);
    sourcesDown('insNow', data.unavailable);
    const box = el('div', PANEL);
    const listening = Array.isArray(data.listening) ? data.listening.filter(Boolean) : [];
    const reading = Array.isArray(data.reading) ? data.reading.filter(Boolean) : [];
    const many = listening.length + reading.length;
    // How many people, beside the heading (someone listening and reading is one
    // person, two lines): the number for the eye, the words for a screen reader.
    const who = {};
    listening.concat(reading).forEach(function (item, i) { who[text(item.key) || 'line ' + i] = true; });
    const heads = Object.keys(who).length;
    const count = $('insNowCount');
    clear(count);
    count.classList.toggle('hidden', !many);
    count.classList.toggle('inline-flex', !!many);
    if (many) {
      const n = el('span', '', heads.toLocaleString());
      n.setAttribute('aria-hidden', 'true');
      count.appendChild(n);
      count.appendChild(el('span', 'sr-only', people(heads)));
    }
    if (!many) {
      box.appendChild(emptyLine('No one is listening or reading right now.'));
      return box;
    }
    const list = el('ul', 'grid gap-2 @[560px]:grid-cols-2 @[920px]:grid-cols-3');
    listening.forEach(function (item) { list.appendChild(nowItem(item, true)); });
    reading.forEach(function (item) { list.appendChild(nowItem(item, false)); });
    box.appendChild(list);
    return box;
  }

  /** The 30 s refresh: drawn again only when the answer changed. A missed
      refresh keeps what is on screen; the next one tries again. */
  function refreshNow() {
    return readLive(API + 'now').then(function (data) {
      const fresh = data && typeof data === 'object' ? data : {};
      if (signal.aborted || nowJSON(fresh) === state.nowJSON) return;
      setBody('insNow', drawNow(fresh));
      keepShape('insNow');
    }, function (err) {
      if (!quiet(err) && window.console) console.info('Insights: Right now was not refreshed', err && err.message);
    });
  }

  // ---- Audiobook access ----

  /** A line of words with days in it: strings as text, { at } as a <time>. */
  function phrase(cls, parts, now, tag) {
    const p = el(tag || 'p', cls);
    parts.forEach(function (part) {
      if (typeof part === 'string') {
        p.appendChild(document.createTextNode(part));
        return;
      }
      const t = el('time', '', shortDay(part.at, now));
      const day = isoDay(part.at);
      if (day) t.setAttribute('datetime', day);
      p.appendChild(t);
    });
    return p;
  }

  function initial(name) { return (Array.from(text(name).trim())[0] || '?').toUpperCase(); }

  function letterCircle(key, name, cls) {
    const c = el('span', 'inline-flex shrink-0 items-center justify-center rounded-full font-semibold text-frosted-blue ' + cls + ' ' + hue(text(key)), initial(name));
    c.setAttribute('aria-hidden', 'true');
    return c;
  }

  /** One person in an access list: their letter circle, name and lines. */
  function accessRow(p, lines) {
    const li = el('li', 'flex items-start gap-3 py-3');
    li.setAttribute('data-ins-access-person', text(p.key));
    li.appendChild(letterCircle(p.key, p.name, 'size-9 text-[15px]'));
    const body = el('div', 'min-w-0 flex-1');
    body.appendChild(el('p', 'break-words text-[15px] font-semibold text-frosted-blue', text(p.name) || 'Someone'));
    lines.forEach(function (l) { if (l) body.appendChild(l); });
    li.appendChild(body);
    return li;
  }

  /** A list of people, the first ACCESS_SHOWN shown, the rest behind "Show all N". */
  function accessList(box, id, items, row) {
    const list = el('ul', 'mt-2 divide-y divide-frosted-blue/10');
    list.id = id;
    items.forEach(function (p, i) {
      const li = row(p);
      if (i >= ACCESS_SHOWN) li.classList.add('hidden');
      list.appendChild(li);
    });
    box.appendChild(list);
    if (items.length <= ACCESS_SHOWN) return;
    const all = 'Show all ' + items.length.toLocaleString();
    const more = el('button', NEUTRAL + ' mt-2', all);
    more.type = 'button';
    more.setAttribute('aria-expanded', 'false');
    more.setAttribute('aria-controls', id);
    more.addEventListener('click', function () {
      const open = more.getAttribute('aria-expanded') !== 'true';
      Array.prototype.slice.call(list.children, ACCESS_SHOWN).forEach(function (li) { li.classList.toggle('hidden', !open); });
      more.setAttribute('aria-expanded', String(open));
      more.textContent = open ? 'Show fewer' : all;
    }, { signal: signal });
    box.appendChild(more);
  }

  function checkButton(cls) {
    const b = el('button', cls, 'Check again');
    b.type = 'button';
    b.setAttribute('data-ins-access-check', '');
    b.addEventListener('click', function () { checkAccess(b); }, { signal: signal });
    return b;
  }

  /** "Checked 4 min ago · Check again": top right of the first block, or under the strip's words. */
  function checkedLine(share, now, cls) {
    const p = el('p', 'flex flex-wrap items-center gap-1 ' + SMALL + (cls ? ' ' + cls : ''));
    const said = ago(share.checked_at, now);
    if (said) {
      p.appendChild(document.createTextNode('Checked ' + said));
      const dot = el('span', '', '·');
      dot.setAttribute('aria-hidden', 'true');
      p.appendChild(dot);
    }
    p.appendChild(checkButton(LINK));
    return p;
  }

  /** The heading line with its light: the dot beside the words, never colour alone. */
  function lightHead(light, cls, words) {
    const p = el('p', 'flex items-start gap-2 text-[17px] font-semibold ' + cls);
    const dot = el('span', 'ws-light ' + light + ' mt-2');
    dot.setAttribute('aria-hidden', 'true');
    p.appendChild(dot);
    p.appendChild(words);
    return p;
  }

  function settingsLink() {
    const a = el('a', NEUTRAL + ' mt-3', 'Open Settings');
    a.href = '/settings#integrations';
    return a;
  }

  /** The first block, from Plex's share list: who can't open audiobooks, or
      that everyone can. In the strip (all is well) the check line sits under
      the words, the two counts beside them. */
  function accessHead(box, data, share, now, strip) {
    if (data.section_configured !== true || share.state === 'off') {
      const off = el('div', 'min-w-0');
      off.setAttribute('data-ins-access-state', 'off');
      off.appendChild(lightHead('ws-light-off', 'text-frosted-blue', el('span', 'min-w-0', 'Audiobook player is off')));
      off.appendChild(el('p', 'mt-1 max-w-[65ch] ' + MUTED, 'No audiobook library is picked, so no one can listen on the site. ' +
        'Pick one in Settings, under Integrations, on the Plex card.'));
      off.appendChild(settingsLink());
      box.appendChild(off);
      return;
    }
    if (share.state === 'unavailable' || typeof share.state !== 'string') {
      const down = el('div', 'min-w-0');
      down.setAttribute('data-ins-access-state', 'unavailable');
      down.appendChild(noteLine('Plex couldn’t be checked right now, so this can’t say who is missing the audiobook library.', 'plex'));
      down.appendChild(checkButton(NEUTRAL + ' mt-3'));
      box.appendChild(down);
      return;
    }
    const top = el('div', strip ? 'min-w-0' : 'flex flex-wrap items-start justify-between gap-x-6 gap-y-2');
    const words = el('div', 'min-w-0');
    top.appendChild(words);
    top.appendChild(checkedLine(share, now, strip ? 'mt-1' : ''));
    box.appendChild(top);
    if (share.state === 'no_library') {
      words.setAttribute('data-ins-access-state', 'no_library');
      words.appendChild(lightHead('ws-light-warn', 'text-status-warn-text', el('span', 'min-w-0', 'The audiobook library isn’t on your Plex any more')));
      words.appendChild(el('p', 'mt-1 max-w-[65ch] ' + MUTED, 'The library picked in Settings wasn’t found on your Plex server, so no one can listen on the site. ' +
        'Pick it again in Settings, under Integrations, on the Plex card.'));
      words.appendChild(settingsLink());
      return;
    }
    const totalN = num(share.total);
    const missing = (Array.isArray(share.missing) ? share.missing : []).filter(function (m) { return m && typeof m === 'object'; });
    const unknown = num(share.unknown);
    if (missing.length) {
      words.setAttribute('data-ins-access-state', 'missing');
      const said = el('span', 'min-w-0');
      said.appendChild(el('span', 'tabular-nums', missing.length.toLocaleString() + ' of ' + Math.max(totalN, missing.length).toLocaleString()));
      said.appendChild(document.createTextNode((Math.max(totalN, missing.length) === 1 ? ' person' : ' people') + ' on your Plex can’t open audiobooks'));
      words.appendChild(lightHead('ws-light-warn', 'text-status-warn-text', said));
      words.appendChild(el('p', 'mt-1 max-w-[65ch] ' + MUTED, 'Plex hasn’t given them the audiobook library, so the site turns them away when they press play. ' +
        'In Plex, add the library for each of them under Manage Library Access, then check again.'));
    } else if (!totalN && !unknown) {
      words.setAttribute('data-ins-access-state', 'nobody');
      words.appendChild(el('p', H3, 'No one else is on your Plex yet'));
      words.appendChild(el('p', 'mt-1 max-w-[65ch] ' + MUTED, 'When you share your Plex with someone, this checks that they can open audiobooks.'));
    } else {
      words.setAttribute('data-ins-access-state', 'clear');
      words.appendChild(el('p', H3, unknown ? 'Everyone Plex answered for can open audiobooks' : 'Everyone on your Plex can open audiobooks'));
      // Only the people Plex answered for: the rest are the "didn't say" line below.
      const known = Math.max(totalN - unknown, 0);
      if (known) {
        words.appendChild(el('p', 'mt-1 max-w-[65ch] ' + MUTED, known > 1 ? 'All ' + known.toLocaleString() + ' people have the audiobook library in Plex.'
          : unknown ? '1 person has the audiobook library in Plex.' : 'The 1 person on your Plex has the audiobook library.'));
      }
    }
    if (unknown) {
      words.appendChild(el('p', 'mt-1 ' + SMALL, 'Plex didn’t say for ' + unknown.toLocaleString() + (unknown === 1 ? ' more person.' : ' more people.')));
    }
    if (!missing.length) return;
    // The names, folded: "Show who" opens them under the words.
    const names = el('ul', 'mt-1 flex flex-wrap gap-2 hidden');
    names.id = 'insAccessNames';
    names.setAttribute('data-ins-access-missing', '');
    missing.forEach(function (m) {
      const name = text(m.name) || text(m.username) || 'Someone';
      const li = el('li', 'flex min-w-0 max-w-full items-center gap-2 rounded-full bg-frosted-blue/[0.05] py-1 pl-1 pr-3');
      li.appendChild(letterCircle(m.key, name, 'size-8 text-[13px]'));
      li.appendChild(el('span', 'min-w-0 break-words text-[15px] text-frosted-blue', name));
      names.appendChild(li);
    });
    const toggle = el('button', 'mt-2 -ml-2 inline-flex h-10 items-center gap-1 rounded-[10px] px-2 text-[15px] font-semibold text-frosted-blue/70 hover:text-frosted-blue ' + FOCUS);
    toggle.type = 'button';
    toggle.setAttribute('aria-expanded', 'false');
    toggle.setAttribute('aria-controls', names.id);
    toggle.setAttribute('data-ins-access-who', '');
    const said = el('span', '', 'Show who');
    const chevron = icon('expand_more', 'text-xl');
    toggle.appendChild(said);
    toggle.appendChild(chevron);
    toggle.addEventListener('click', function () {
      const open = toggle.getAttribute('aria-expanded') !== 'true';
      names.classList.toggle('hidden', !open);
      toggle.setAttribute('aria-expanded', String(open));
      said.textContent = open ? 'Hide names' : 'Show who';
      chevron.textContent = open ? 'expand_less' : 'expand_more';
    }, { signal: signal });
    box.appendChild(toggle);
    box.appendChild(names);
  }

  function refusalRow(r, now) {
    const n = num(r.count);
    const lines = [];
    if (n === 1 && shortDay(r.last_seen || r.first_seen, now)) {
      lines.push(phrase(SMALL + ' tabular-nums', ['Once, on ', { at: r.last_seen || r.first_seen }], now));
    } else {
      const parts = [];
      if (shortDay(r.first_seen, now)) parts.push('First ', { at: r.first_seen });
      if (shortDay(r.last_seen, now)) parts.push(parts.length ? ', last ' : 'Last ', { at: r.last_seen });
      if (n) parts.push((parts.length ? ', ' : '') + n.toLocaleString() + ' times');
      if (parts.length) lines.push(phrase(SMALL + ' tabular-nums', parts, now));
    }
    if (shortDay(r.granted_at, now)) {
      // Fixed in Plex and let in since: the green light, with its words.
      const ok = el('p', 'mt-1 flex items-center gap-2 text-[13px] leading-5 text-status-ok-text');
      ok.setAttribute('data-ins-access-granted', '');
      const dot = el('span', 'ws-light ws-light-ok');
      dot.setAttribute('aria-hidden', 'true');
      ok.appendChild(dot);
      ok.appendChild(phrase('', ['Can listen now, since ', { at: r.granted_at }], now, 'span'));
      lines.push(ok);
    }
    return accessRow(r, lines);
  }

  function listenerRow(p, now) {
    const parts = [];
    if (shortDay(p.first, now)) parts.push('First ', { at: p.first });
    if (shortDay(p.last, now)) parts.push(parts.length ? ', last ' : 'Last ', { at: p.last });
    return accessRow(p, [parts.length ? phrase(SMALL + ' tabular-nums', parts, now) : null]);
  }

  /** Whether the answer asks for attention: Plex leaves someone without the
      audiobook library, or the library is gone. Then the section leads the
      page with its lists open; otherwise it is one quiet strip. */
  function accessWide(data, share) {
    if (data.section_configured !== true || share.state === 'off') return false;
    if (share.state === 'no_library') return true;
    if (share.state === 'unavailable' || typeof share.state !== 'string') return false;
    return (Array.isArray(share.missing) ? share.missing : []).some(function (m) { return m && typeof m === 'object'; });
  }

  function drawAccess(data) {
    const now = Date.now();
    const box = el('div', PANEL);
    const share = data.share && typeof data.share === 'object' ? data.share : {};
    const wide = accessWide(data, share);
    box.setAttribute('data-ins-access-layout', wide ? 'wide' : 'strip');
    // The strip: the words on the left, the two counts on the right.
    const words = wide ? box : el('div', 'min-w-0 flex-1 basis-[24rem]');
    const folds = wide ? null : el('div', 'flex w-full flex-col gap-2 @[560px]:w-auto @[560px]:flex-row @[560px]:flex-wrap');
    if (!wide) {
      const strip = el('div', 'flex flex-wrap items-center justify-between gap-x-8 gap-y-4');
      strip.appendChild(words);
      strip.appendChild(folds);
      box.appendChild(strip);
    }
    accessHead(words, data, share, now, !wide);
    // A failed "Check again" says so here; what was drawn stays. Screen
    // readers hear it from the section's own live line (#insAccessLive).
    const note = el('p', 'mt-2 empty:hidden ' + SMALL);
    note.setAttribute('data-ins-access-note', '');
    words.appendChild(note);

    const cols = el('div', 'mt-6 grid gap-x-8 gap-y-6 border-t border-frosted-blue/10 pt-6 @[920px]:grid-cols-2');
    const away = el('div', 'min-w-0');
    away.id = 'insAccessAway';
    away.setAttribute('data-ins-access-refusals', '');
    away.appendChild(el('h3', H3, 'Turned away'));
    const refusals = (Array.isArray(data.refusals) ? data.refusals : []).filter(function (r) { return r && typeof r === 'object'; });
    if (refusals.length) {
      away.appendChild(el('p', SMALL, 'People the site stopped when they pressed play.'));
      accessList(away, 'insAccessRefusals', refusals, function (r) { return refusalRow(r, now); });
    } else {
      away.appendChild(el('p', 'mt-1 ' + MUTED, 'No one has been turned away.'));
    }
    cols.appendChild(away);

    const heard = el('div', 'min-w-0');
    heard.id = 'insAccessHeard';
    heard.setAttribute('data-ins-access-listeners', '');
    heard.appendChild(el('h3', H3, 'Listened on the site'));
    const ls = data.listeners && typeof data.listeners === 'object' ? data.listeners : {};
    const listeners = (Array.isArray(ls.people) ? ls.people : []).filter(function (p) { return p && typeof p === 'object'; });
    const many = Math.max(num(ls.count), listeners.length);
    if (many) {
      const off = data.section_configured !== true || share.state === 'off';
      const line = el('p', SMALL);
      line.appendChild(el('span', 'font-semibold text-frosted-blue tabular-nums', people(many)));
      line.appendChild(document.createTextNode(off ? ' played an audiobook in the web player before it was turned off.'
        : (many === 1 ? ' has' : ' have') + ' played an audiobook in the web player.'));
      heard.appendChild(line);
      accessList(heard, 'insAccessListeners', listeners, function (p) { return listenerRow(p, now); });
    } else {
      heard.appendChild(el('p', 'mt-1 ' + MUTED, 'No one has played an audiobook in the web player yet.'));
    }
    cols.appendChild(heard);
    box.appendChild(cols);

    if (!wide) {
      // All is well: each list is behind its count, and opens under the strip.
      const shown = function () {
        const any = [away, heard].some(function (b) { return !b.classList.contains('hidden'); });
        cols.classList.toggle('hidden', !any);
      };
      const fold = function (block, name, title, n, none) {
        block.classList.add('hidden');
        if (!n) {
          const p = el('p', FOLD);
          p.setAttribute('data-ins-access-fold', name);
          p.appendChild(el('span', 'font-semibold', title));
          p.appendChild(el('span', 'ml-auto text-frosted-blue/70', none));
          folds.appendChild(p);
          return;
        }
        const b = el('button', FOLD + ' pr-2 text-left transition-colors hover:bg-frosted-blue/10 ' + FOCUS);
        b.type = 'button';
        b.setAttribute('data-ins-access-fold', name);
        b.setAttribute('aria-controls', block.id);
        b.appendChild(el('span', 'font-semibold', title));
        const tail = el('span', 'ml-auto inline-flex items-center gap-1 tabular-nums text-frosted-blue/70', people(n));
        const chevron = icon('expand_more', 'text-xl');
        tail.appendChild(chevron);
        b.appendChild(tail);
        const show = function () {
          const open = state.open[name] === true;
          block.classList.toggle('hidden', !open);
          b.setAttribute('aria-expanded', String(open));
          chevron.textContent = open ? 'expand_less' : 'expand_more';
          shown();
        };
        b.addEventListener('click', function () { state.open[name] = state.open[name] !== true; show(); }, { signal: signal });
        show();
        folds.appendChild(b);
      };
      fold(away, 'refusals', 'Turned away', refusals.length, 'No one');
      fold(heard, 'listeners', 'Listened on the site', many, 'No one yet');
      shown();
    }
    placeAccess(wide);
    return box;
  }


  /** What a finished "Check again" found, in one short line for the live region. */
  function accessResult(body, share) {
    const drawn = body.querySelector('[data-ins-access-state]');
    const said = drawn ? drawn.getAttribute('data-ins-access-state') : '';
    if (said === 'missing') {
      const n = (Array.isArray(share.missing) ? share.missing : []).filter(function (m) { return m && typeof m === 'object'; }).length;
      return 'Checked just now: ' + (n === 1 ? '1 person can’t' : n.toLocaleString() + ' people can’t') + ' open audiobooks';
    }
    if (said === 'clear') {
      return num(share.unknown) ? 'Checked just now: everyone Plex answered for can open audiobooks'
        : 'Checked just now: everyone on your Plex can open audiobooks';
    }
    if (said === 'nobody') return 'Checked just now: no one else is on your Plex yet';
    if (said === 'no_library') return 'Checked just now: the audiobook library isn’t on your Plex any more';
    if (said === 'off') return 'Checked just now: the audiobook player is off';
    return AGAIN_FAILED;
  }

  /** "Check again": Plex asked afresh (refresh=1), through the page's one read.
      A failure, or Plex not answering this time, keeps what is drawn and says
      so under it. The result is read out from #insAccessLive, which sits
      outside the redrawn body so it is always in the page. */
  function checkAccess(btn) {
    if (btn.getAttribute('aria-disabled') === 'true') return;
    const gen = (state.gen.insAccess || 0) + 1;
    state.gen.insAccess = gen;
    const section = $('insAccess');
    const live = $('insAccessLive');
    btn.setAttribute('aria-disabled', 'true');
    btn.classList.add('opacity-60');
    section.setAttribute('aria-busy', 'true');
    const note = section.querySelector('[data-ins-access-note]');
    if (note) note.textContent = '';
    if (live) live.textContent = '';
    function kept() {
      section.setAttribute('aria-busy', 'false');
      btn.removeAttribute('aria-disabled');
      btn.classList.remove('opacity-60');
      if (note) note.textContent = AGAIN_FAILED;
      if (live) live.textContent = AGAIN_FAILED;
    }
    return readLive(API + 'audiobook-access?refresh=1').then(function (data) {
      if (signal.aborted || gen !== state.gen.insAccess) return;
      const answer = data && typeof data === 'object' ? data : {};
      const share = answer.share && typeof answer.share === 'object' ? answer.share : {};
      // Plex didn't answer this time: an answer already drawn is still the best one.
      const down = answer.section_configured === true && (share.state === 'unavailable' || typeof share.state !== 'string');
      const drawn = section.querySelector('[data-ins-access-state]');
      if (down && drawn && SHARE_ANSWERS.indexOf(drawn.getAttribute('data-ins-access-state')) !== -1) {
        kept();
        return;
      }
      // Focus follows the button only if it is still there: the old button, or
      // nothing because the old button went away. Never pulled from elsewhere.
      const at = document.activeElement;
      const refocus = at === btn || ((!at || at === document.body) && !btn.isConnected);
      const body = drawAccess(answer);
      setBody('insAccess', body);
      keepShape('insAccess');
      if (live) live.textContent = down ? AGAIN_FAILED : accessResult(body, share);
      const again = section.querySelector('[data-ins-access-check]');
      if (refocus && again) again.focus({ preventScroll: true });
    }, function (err) {
      if (quiet(err) || gen !== state.gen.insAccess) return;
      kept();
    });
  }

  // ---- People ----

  /** Everyone, by name, in the person filters of the history and Most played.
      A filter whose person is no longer listed goes back to everyone. */
  function fillPeople(list) {
    const sorted = list.slice().sort(function (a, b) { return text(a.name).localeCompare(text(b.name)); });
    const choices = EVERYONE.concat(sorted.map(function (p) { return [p.key, text(p.name)]; }));
    root.querySelectorAll('[data-ins-people]').forEach(function (btn) {
      const f = filters[btn.id];
      if (!f) return;
      f.choices = choices;
      const kept = choices.some(function (c) { return c[0] === f.value; });
      if (kept) showChoice(f);
      else {
        f.value = '';
        showChoice(f);
        f.choose('');
      }
    });
  }

  function swatch(mark) {
    const s = el('span', 'inline-block size-2.5 shrink-0 rounded-sm ' + mark);
    s.setAttribute('aria-hidden', 'true');
    return s;
  }

  /** Their plex.tv picture (served from this origin by the avatar route), over
      a letter circle that stays when there is none or it does not load. */
  function avatar(key, name, pictured) {
    const box = el('span', 'relative inline-flex size-9 shrink-0 items-center justify-center overflow-hidden rounded-full text-[15px] font-semibold text-frosted-blue ' + hue(key));
    box.setAttribute('aria-hidden', 'true');
    box.appendChild(el('span', '', initial(name)));
    if (pictured === true) {
      const img = el('img', 'absolute inset-0 size-full object-cover');
      img.alt = '';
      img.width = 36;
      img.height = 36;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.addEventListener('error', function () { img.remove(); }, { signal: signal });
      img.src = API + 'avatar?key=' + encodeURIComponent(key);
      box.appendChild(img);
    }
    return box;
  }

  // A person's row. Narrow: one stack. From MID: who and what they are on
  // beside their time. From WIDE: the columns of the table (the row takes the
  // list's own columns, grid-cols-subgrid, so every row lines up with its head).
  const PEOPLE_COLS = 'grid grid-cols-1 @[920px]:grid-cols-[minmax(0,1.25fr)_minmax(0,1.15fr)_repeat(3,minmax(0,.62fr))_minmax(0,1.5fr)_20px] @[920px]:gap-x-6';
  const PERSON = 'grid w-[calc(100%+1.5rem)] min-w-0 grid-cols-[minmax(0,1fr)_20px] gap-x-3 gap-y-2 rounded-xl px-3 py-3 -mx-3 text-left transition-colors hover:bg-frosted-blue/[0.07] ' +
    '@[560px]:grid-cols-[minmax(0,1fr)_minmax(0,1fr)_20px] @[560px]:gap-x-6 ' +
    '@[920px]:col-span-full @[920px]:w-auto @[920px]:grid-cols-subgrid @[920px]:items-center ' + FOCUS;
  const KIND = 'flex min-w-0 flex-col text-[13px] leading-5 tabular-nums @[920px]:block @[920px]:text-right @[920px]:text-[15px] @[920px]:leading-6';

  /** Everyone, most time in the period first (top-users), then the people
      with nothing in it; each with when they were last here and what they
      are on (people). `data` is { people, top }: the two answers. */
  function drawPeople(data) {
    const box = el('div', PANEL);
    // Either answer can be missing (its read failed): the other is still drawn.
    const everyone = data.people && typeof data.people === 'object' ? data.people : null;
    const top = data.top && typeof data.top === 'object' ? data.top : null;
    const down = [].concat(everyone && Array.isArray(everyone.unavailable) ? everyone.unavailable : [],
      top && Array.isArray(top.unavailable) ? top.unavailable : []);
    sourcesDown('insPeople', down);
    // Plex app time that could not be read is never said to be nothing.
    const plexDown = !!top && Array.isArray(top.unavailable) && top.unavailable.indexOf('plex') !== -1;
    const known = (everyone && Array.isArray(everyone.people) ? everyone.people : []).filter(function (p) {
      return p && typeof p.key === 'string';
    });
    // The person filters are everyone's names, whether or not the period's time was read.
    if (everyone) fillPeople(known);
    const byKey = {};
    known.forEach(function (p) { byKey[p.key] = p; });
    const rows = [];
    const listed = {};
    (top && Array.isArray(top.people) ? top.people : []).forEach(function (t) {
      if (!t || typeof t.key !== 'string' || listed[t.key]) return;
      listed[t.key] = true;
      rows.push({ key: t.key, name: text(t.name) || text((byKey[t.key] || {}).name), time: t, who: byKey[t.key] || null });
    });
    known.forEach(function (p) {
      if (listed[p.key]) return;
      listed[p.key] = true;
      rows.push({ key: p.key, name: text(p.name), time: null, who: p });
    });
    if (!everyone || !top) {
      // The half that did not load, said in place, with its own way to ask again.
      const half = el('div', 'mb-4 flex flex-wrap items-center gap-x-4 gap-y-2');
      half.appendChild(el('p', 'min-w-0 flex-1 basis-[18rem] ' + MUTED, top
        ? 'When people were last here, and what they are on, couldn’t load. Their time is below.'
        : 'People’s time ' + (SPAN_WORDS[state.period] === 'yet' ? 'so far' : SPAN_WORDS[state.period]) + ' couldn’t load. Everyone is still listed below.'));
      const again = el('button', NEUTRAL, 'Try again');
      again.type = 'button';
      again.setAttribute('data-ins-half', top ? 'people' : 'time');
      again.addEventListener('click', function () { busy('insPeople'); loadPeople(); }, { signal: signal });
      half.appendChild(again);
      box.appendChild(half);
    }
    if (!rows.length) {
      box.appendChild(emptyLine('No one has listened or read yet.'));
      return box;
    }
    const now = Date.now();
    const most = rows.reduce(function (m, r) { return Math.max(m, r.time ? num(r.time.total_ms) : 0); }, 0);
    const list = el('ul', PEOPLE_COLS);
    list.id = 'insPeopleList';

    // The table's head, from WIDE only; each row says its own figures in words for a screen reader.
    const head = el('li', 'hidden pb-2 text-[13px] leading-5 text-frosted-blue/70 @[920px]:col-span-full @[920px]:grid @[920px]:grid-cols-subgrid @[920px]:items-end');
    head.setAttribute('aria-hidden', 'true');
    head.setAttribute('data-ins-people-head', '');
    head.appendChild(el('span', '', 'Person'));
    head.appendChild(el('span', '', 'Time and sessions'));
    KINDS.forEach(function (k) {
      const name = el('span', 'inline-flex items-center justify-end gap-1.5');
      name.appendChild(swatch(k.mark));
      name.appendChild(el('span', '', k.short));
      head.appendChild(name);
    });
    head.appendChild(el('span', '', 'Reading or listening to'));
    head.appendChild(el('span', ''));
    list.appendChild(head);

    rows.forEach(function (r, i) {
      // A rule between people; from WIDE also under the head.
      const li = el('li', (i ? 'border-t' : '@[920px]:border-t') + ' border-frosted-blue/10 @[920px]:col-span-full @[920px]:grid @[920px]:grid-cols-subgrid');
      const open = el('button', PERSON);
      open.type = 'button';
      open.setAttribute('data-ins-person', r.key);

      const who = el('span', 'col-start-1 flex min-w-0 items-center gap-3 @[920px]:col-auto');
      who.appendChild(avatar(r.key, r.name, (!!r.time && r.time.avatar === true) || (!!r.who && r.who.avatar === true)));
      const named = el('span', 'block min-w-0 flex-1');
      named.appendChild(el('span', 'block break-words text-[15px] font-semibold text-frosted-blue', r.name));
      if (r.who) {
        named.appendChild(el('span', 'block ' + SMALL, r.who.last_active
          ? 'Last active ' + ago(r.who.last_active, now) + (WHAT[r.who.last_what] ? ', ' + WHAT[r.who.last_what] : '') : 'Not active yet'));
      }
      who.appendChild(named);
      open.appendChild(who);

      const time = el('span', 'col-start-1 block min-w-0 @[560px]:col-start-2 @[560px]:row-start-1 @[920px]:col-auto @[920px]:row-auto');
      time.setAttribute('data-ins-time', '');
      const all = r.time ? num(r.time.total_ms) : 0;
      const sessions = r.time ? num(r.time.sessions) : 0;
      if (all) {
        const figures = el('span', 'flex flex-wrap items-baseline gap-x-2');
        figures.appendChild(el('span', 'text-[17px] font-semibold tabular-nums text-frosted-blue', total(all)));
        figures.appendChild(el('span', SMALL + ' tabular-nums', count(r.time.sessions, 'session')));
        time.appendChild(figures);
        // Their time against the most anyone has, split into its three kinds.
        const track = el('span', 'mt-1.5 flex h-2 overflow-hidden rounded-full bg-frosted-blue/[0.06]');
        track.setAttribute('aria-hidden', 'true');
        const fill = el('span', 'flex h-full min-w-1 gap-[2px]');
        fill.style.width = Math.max(3, Math.round(all / most * 100)) + '%';
        KINDS.forEach(function (k) {
          const ms = num(r.time[k.field]);
          if (!ms) return;
          const part = el('span', 'block h-full min-w-[2px] basis-0 ' + k.mark);
          part.style.flexGrow = String(ms);
          fill.appendChild(part);
        });
        track.appendChild(fill);
        time.appendChild(track);
      } else if (sessions) {
        // A day of reading Kavita kept no minutes for: sessions, and no time to show.
        const figures = el('span', 'flex flex-wrap items-baseline gap-x-2');
        figures.appendChild(el('span', 'text-[17px] font-semibold tabular-nums text-frosted-blue', count(sessions, 'session')));
        figures.appendChild(el('span', SMALL, 'no time kept for ' + (sessions === 1 ? 'it' : 'them')));
        time.appendChild(figures);
      } else {
        time.appendChild(el('span', 'block ' + SMALL, !top ? 'Couldn’t load'
          : plexDown ? 'Plex app time couldn’t be read' : 'Nothing ' + (SPAN_WORDS[state.period] || 'in this period')));
      }
      open.appendChild(time);

      // Without the period's answer there are no figures: the three stay as columns from WIDE, empty.
      const kinds = el('span', (top ? 'grid' : 'hidden') + ' col-start-1 grid-cols-3 gap-2 @[560px]:col-start-2 @[560px]:row-start-2 @[920px]:contents');
      KINDS.forEach(function (k) {
        const ms = r.time ? num(r.time[k.field]) : 0;
        // Time that could not be read is unknown, never 0 min.
        const unknown = !top || (plexDown && k.media === 'plex');
        const cell = el('span', KIND + (ms && !unknown ? ' text-frosted-blue' : ' text-frosted-blue/60'));
        cell.setAttribute('data-ins-kind', k.media);
        const name = el('span', 'inline-flex items-center gap-1.5 text-frosted-blue/70 @[920px]:sr-only');
        name.appendChild(swatch(k.mark));
        name.appendChild(el('span', '', k.short));
        if (k.estimate) name.appendChild(el('span', 'sr-only', ', an estimate'));
        cell.appendChild(name);
        cell.appendChild(el('span', '', !top ? '' : unknown ? 'Unknown' : duration(ms)));
        kinds.appendChild(cell);
      });
      open.appendChild(kinds);

      const on = el('span', 'col-start-1 flex min-w-0 flex-wrap gap-x-4 gap-y-0.5 @[560px]:row-start-2 @[920px]:col-auto @[920px]:row-auto');
      const current = r.who && Array.isArray(r.who.current) ? r.who.current.filter(Boolean) : [];
      current.forEach(function (c) {
        const how = typeof c.percent === 'number' ? c.percent + '%' : (c.where === 'plex' ? 'in a Plex app' : '');
        // One line from WIDE, two at most below: the title gives way (its full
        // words stay in the row for a screen reader), how they are on it never
        // does. Below WIDE that goes under a long title; its dot then falls in
        // the row's pulled-out margin and is clipped, so no line starts with one.
        const b = el('span', 'block min-w-0 max-w-full overflow-hidden text-[13px] leading-5 text-frosted-blue/85');
        b.setAttribute('data-ins-current', '');
        const line = el('span', '-ml-3 flex flex-wrap @[920px]:flex-nowrap');
        const title = el('span', 'min-w-0 max-w-full truncate pl-3', text(c.title));
        title.title = text(c.title);
        line.appendChild(title);
        if (how) {
          const tail = el('span', 'relative shrink-0 pl-3 text-frosted-blue/60');
          tail.appendChild(el('span', 'absolute left-0 whitespace-pre', ' · '));
          tail.appendChild(document.createTextNode(how));
          line.appendChild(tail);
        }
        b.appendChild(line);
        on.appendChild(b);
      });
      open.appendChild(on);
      open.appendChild(icon('chevron_right', 'col-start-2 row-start-1 self-center text-xl text-frosted-blue/50 ' +
        '@[560px]:col-start-3 @[560px]:row-span-2 @[920px]:col-auto @[920px]:row-auto @[920px]:row-span-1'));
      open.addEventListener('click', function () { openPerson(r.key, r.name, open); }, { signal: signal });
      li.appendChild(open);
      list.appendChild(li);
    });
    box.appendChild(list);
    const rest = more(list, step() === 'narrow' ? PEOPLE_SHOWN_NARROW : PEOPLE_SHOWN, 'people', 'data-ins-people-more');
    if (rest) box.appendChild(rest);
    box.appendChild(el('p', 'mt-4 ' + SMALL, 'Plex app time is an estimate: each track counts at its length, or until the person’s next track when that came sooner. Ebook time is the reading Kavita measured. A session is a book on a day, or a day of reading.'));
    return box;
  }

  // ---- Listening and reading history ----

  /** The history: a stacked bar a day, week or month on an axis of time, the
      legend and the period's totals under it as one block. The media filter
      only redraws what was read (state.history.data). */
  function historyBody(data) {
    const box = el('div', 'flex h-full flex-col');
    box.setAttribute('data-ins-history', '');
    const unit = text(data.bucket);
    const buckets = Array.isArray(data.buckets) ? data.buckets.filter(Boolean) : [];
    const kinds = KINDS.filter(function (k) { return state.history.media === 'all' || k.media === state.history.media; });
    const sum = function (b) { return kinds.reduce(function (t, k) { return t + num(b[k.field]); }, 0); };
    const most = buckets.reduce(function (m, b) { return Math.max(m, sum(b)); }, 0);
    const ebookShown = kinds.some(function (k) { return k.media === 'ebook'; });
    if (!most) {
      box.appendChild(el('p', MUTED, 'Nothing ' + (SPAN_WORDS[state.period] || 'in this period') + '.'));
      if (ebookShown && data.reading === false) box.appendChild(el('p', SMALL + ' mt-1', 'Ebook time shows here once reading in Kavita is recorded.'));
      return box;
    }
    const s = scale(most);
    const top = s[0];
    // The plot takes what the card has: its neighbours decide the card's height from WIDE.
    const plot = el('div', 'relative min-h-56 flex-1 sm:min-h-64');
    for (let v = 0; v <= top; v += s[1]) {
      const line = el('div', 'absolute inset-x-0 h-0');
      line.setAttribute('aria-hidden', 'true');
      line.style.bottom = (v / top * 100) + '%';
      line.appendChild(el('span', 'absolute left-0 w-12 -translate-y-1/2 text-right text-[12px] tabular-nums text-frosted-blue/60', v ? tick(v) : '0'));
      line.appendChild(el('span', 'absolute left-14 right-0 border-t ' + (v ? 'border-frosted-blue/10' : 'border-frosted-blue/25')));
      plot.appendChild(line);
    }
    const ROWCLS = 'flex justify-around gap-1 px-1 sm:gap-4 sm:px-2 lg:gap-6';
    const COL = 'min-w-0 max-w-[160px] flex-1';
    const bars = el('ol', 'absolute inset-y-0 left-14 right-0 items-end ' + ROWCLS);
    bars.setAttribute('data-ins-bars', '');
    bars.setAttribute('aria-label', unit === 'day' ? 'Each day' : unit === 'week' ? 'Each week' : 'Each month');
    const parts = kinds.slice().reverse().map(function (k) { return [k.field, k.mark]; });
    const wide = Math.ceil(buckets.length / 12);
    const narrow = Math.ceil(buckets.length / 6);
    const names = el('div', 'ml-14 mt-2 ' + ROWCLS);
    names.setAttribute('aria-hidden', 'true');
    buckets.forEach(function (b, i) {
      const said = bucketLabel(b.start, unit) + ': ' + kinds.map(function (k) { return duration(b[k.field]) + ' ' + k.said; }).join(', ');
      const li = el('li', 'flex h-full flex-col justify-end ' + COL);
      li.title = said;
      li.appendChild(el('span', 'sr-only', said));
      stack(li, parts, b, top);
      bars.appendChild(li);
      const shown = i % wide === 0 ? (i % narrow === 0 ? '' : ' max-sm:invisible') : ' invisible';
      names.appendChild(el('span', 'truncate text-center text-[12px] text-frosted-blue/70 ' + COL + shown, axisLabel(b.start, unit, i === 0)));
    });
    plot.appendChild(bars);
    box.appendChild(plot);
    box.appendChild(names);

    // The legend and the period's totals are one block: each kind's mark, name
    // and time under one bar split by their share, then all of it together.
    const totals = data.totals && typeof data.totals === 'object' ? data.totals : {};
    const foot = el('div', 'mt-5');
    const split = el('div', 'flex h-3 gap-[2px] overflow-hidden rounded-full');
    split.setAttribute('aria-hidden', 'true');
    split.setAttribute('data-ins-split', '');
    const key = el('ul', 'mt-3 space-y-1');
    key.setAttribute('data-ins-legend', '');
    let all = 0;
    kinds.forEach(function (k) {
      const ms = num(totals[k.field]);
      all += ms;
      if (ms) {
        const part = el('span', 'block h-full min-w-[2px] basis-0 ' + k.mark);
        part.style.flexGrow = String(ms);
        split.appendChild(part);
      }
      const item = el('li', 'flex items-baseline gap-2');
      const mark = swatch(k.mark);
      mark.classList.add('self-center');
      item.appendChild(mark);
      item.appendChild(el('span', 'min-w-0 ' + SMALL, k.label + (k.estimate ? ', an estimate' : '')));
      item.appendChild(el('span', 'ml-auto shrink-0 text-[15px] font-semibold tabular-nums text-frosted-blue', duration(ms)));
      key.appendChild(item);
    });
    if (all) foot.appendChild(split);
    foot.appendChild(key);
    if (kinds.length > 1) {
      const sums = el('p', 'mt-1 flex items-baseline justify-between gap-4 border-t border-frosted-blue/10 pt-1');
      sums.setAttribute('data-ins-totals-line', '');
      sums.appendChild(el('span', SMALL, 'All together'));
      sums.appendChild(el('span', 'text-[15px] font-semibold tabular-nums text-frosted-blue', total(all)));
      foot.appendChild(sums);
    }
    box.appendChild(foot);
    const notes = [unit === 'week' ? 'Each bar is a week, Monday first, in your time zone.'
      : unit === 'day' ? 'Each bar is a day, in your time zone.' : 'Each bar is a month, in your time zone.'];
    if (ebookShown) notes.push(data.reading === false ? 'Ebook time shows here once reading in Kavita is recorded.' : 'Ebook time is the reading Kavita measured, by its day.');
    box.appendChild(el('p', 'mt-2 ' + SMALL, notes.join(' ')));
    return box;
  }

  function drawHistory(data) {
    sourcesDown('insHistory', data.unavailable);
    state.history.data = data;
    return historyBody(data);
  }

  // ---- Most played ----

  /** A cover (or, for an author, a round stand-in) beside a row; the book icon
      stays when there is no cover or it does not load. */
  function thumb(url, round) {
    const box = el('span', 'relative flex shrink-0 items-center justify-center overflow-hidden bg-frosted-blue/10 ' +
      (round ? 'size-12 rounded-full' : 'h-[60px] w-10 rounded-[4px]'));
    box.setAttribute('aria-hidden', 'true');
    box.appendChild(icon(round ? 'person' : 'menu_book', 'text-[20px] text-frosted-blue/45'));
    const src = coverOf(url);
    if (src && !round) {
      const img = el('img', 'absolute inset-0 size-full object-cover');
      img.alt = '';
      img.width = 40;
      img.height = 60;
      img.loading = 'lazy';
      img.decoding = 'async';
      img.addEventListener('error', function () { img.remove(); }, { signal: signal });
      img.src = src;
      box.appendChild(img);
    }
    return box;
  }


  /** One ranked row: a button that opens the book when it is a library book, else plain. */
  function playedRow(title, lines, art, bookId) {
    const li = el('li', 'min-w-0');
    const isBook = typeof bookId === 'number';
    const holder = el(isBook ? 'button' : 'div', 'flex min-w-0 items-center gap-3 py-2 text-left' +
      (isBook ? ' -mx-2 w-[calc(100%+1rem)] rounded-[10px] px-2 transition-colors hover:bg-frosted-blue/[0.07] ' + FOCUS_IN : ' w-full'));
    holder.appendChild(art);
    const words = el('span', 'block min-w-0 flex-1');
    words.appendChild(el('span', 'line-clamp-2 break-words text-[15px] font-semibold leading-5 text-frosted-blue', title));
    lines.filter(Boolean).forEach(function (line) {
      words.appendChild(el('span', 'block truncate text-[13px] leading-5 text-frosted-blue/70', line));
    });
    holder.appendChild(words);
    if (isBook) {
      holder.type = 'button';
      holder.setAttribute('data-ins-book', String(bookId));
      holder.addEventListener('click', function () { openBook(bookId, title, holder); }, { signal: signal });
    }
    li.appendChild(holder);
    return li;
  }

  function playsAndReads(item) {
    return [num(item.plays) ? count(item.plays, 'play') : '', num(item.reads) ? count(item.reads, 'read') : '']
      .filter(Boolean).join(', ');
  }

  /** Most played: four lists. Side by side from WIDE, two a row from MID; on a
      phone one at a time, chosen from a row of four (state.played.list). Each
      shows its top PLAYED_SHOWN until "Show all" opens the four together, so
      they stay level. */
  function drawTopPlayed(data) {
    sourcesDown('insTopPlayed', data.unavailable);
    const box = el('div', '');
    const list = function (rows, field) {
      return (Array.isArray(rows) ? rows : []).filter(function (r) { return r && text(r[field]); });
    };
    const audio = list(data.audiobooks, 'title');
    const cols = [
      ['audiobooks', 'Audiobooks', audio.map(function (b) {
        return playedRow(text(b.title), [count(b.plays, 'play') + (num(b.listened_ms) ? ', ' + duration(b.listened_ms) : ''),
          count(b.people, 'user')], thumb(b.cover_url), b.book_id);
      })],
      ['ebooks', 'Ebooks', list(data.ebooks, 'title').map(function (b) {
        return playedRow(text(b.title), [count(b.reads, 'read'), num(b.finished).toLocaleString() + ' finished'],
          thumb(b.cover_url), b.book_id);
      })],
      ['authors', 'Authors', list(data.authors, 'name').map(function (a) {
        return playedRow(text(a.name), [playsAndReads(a), count(a.people, 'user')], thumb('', true), null);
      })],
      ['series', 'Series', list(data.series, 'name').map(function (a) {
        return playedRow(text(a.name), [playsAndReads(a), count(a.people, 'user')], thumb(a.cover_url), null);
      })]
    ];
    if (!cols.some(function (c) { return c[0] === state.played.list; })) state.played.list = 'audiobooks';

    const pick = el('div', 'mb-2 flex gap-0.5 rounded-[12px] border border-frosted-blue/15 p-1 @[560px]:hidden');
    pick.setAttribute('role', 'group');
    pick.setAttribute('aria-label', 'Most played: which list');
    pick.setAttribute('data-ins-played-pick', '');
    const grid = el('div', 'grid grid-cols-1 @[560px]:grid-cols-2 @[560px]:gap-8 @[920px]:grid-cols-4 @[920px]:gap-0');
    const sections = [];
    const buttons = [];
    let rest = null;
    function show() {
      cols.forEach(function (c, i) {
        const on = c[0] === state.played.list;
        // Below MID only the chosen list shows; from MID all four do.
        sections[i].classList.toggle('hidden', !on);
        sections[i].classList.toggle('@[560px]:block', !on);
        buttons[i].setAttribute('aria-pressed', String(on));
        // "Show all" opens the four together, so from MID it is there when any
        // is long. Below MID it belongs to the one list on show: there only
        // when that list has more to show, never under a short or empty one.
        if (on && rest) {
          const short = c[2].length <= PLAYED_SHOWN;
          rest.classList.toggle('hidden', short);
          rest.classList.toggle('@[560px]:inline-flex', short);
        }
      });
    }
    const lists = [];
    cols.forEach(function (c) {
      const col = el('section', 'min-w-0 @[920px]:border-l @[920px]:border-frosted-blue/10 @[920px]:px-6 @[920px]:first:border-l-0 @[920px]:first:pl-0 @[920px]:last:pr-0');
      col.id = 'insPlayed-' + c[0];
      col.setAttribute('data-ins-played', c[0]);
      col.setAttribute('aria-label', c[1]);
      col.appendChild(el('h3', 'mb-2 hidden text-[17px] font-semibold text-frosted-blue @[560px]:block', c[1]));
      if (c[2].length) {
        const ol = el('ol', 'divide-y divide-frosted-blue/10');
        c[2].forEach(function (row) { ol.appendChild(row); });
        lists.push(ol);
        col.appendChild(ol);
      } else {
        col.appendChild(el('p', MUTED + ' py-1', 'Nothing in this period.'));
      }
      sections.push(col);
      grid.appendChild(col);
      const b = el('button', SEG, c[1]);
      b.type = 'button';
      b.setAttribute('aria-controls', col.id);
      b.addEventListener('click', function () { state.played.list = c[0]; show(); }, { signal: signal });
      buttons.push(b);
      pick.appendChild(b);
    });
    show();
    box.appendChild(pick);
    box.appendChild(grid);

    const longest = lists.reduce(function (m, ol) { return Math.max(m, ol.children.length); }, 0);
    if (longest > PLAYED_SHOWN) {
      rest = el('button', NEUTRAL + ' mt-3');
      rest.type = 'button';
      rest.setAttribute('data-ins-played-more', '');
      const fold = function () {
        const open = state.open.played === true;
        lists.forEach(function (ol) {
          Array.prototype.forEach.call(ol.children, function (li, i) { li.classList.toggle('hidden', i >= PLAYED_SHOWN && !open); });
        });
        rest.setAttribute('aria-expanded', String(open));
        rest.textContent = open ? 'Show fewer' : 'Show all';
      };
      rest.addEventListener('click', function () { state.open.played = state.open.played !== true; fold(); }, { signal: signal });
      fold();
      show();
      box.appendChild(rest);
    }
    const words = ['A play is one person listening to a book on a day; a read is one person reading an ebook in the period.'];
    if (audio.some(function (b) { return num(b.plex_ms); })) words.push('Times include listening in Plex apps, which is an estimate.');
    box.appendChild(el('p', 'mt-4 ' + SMALL, words.join(' ')));
    return box;
  }

  // ---- The detail dialog ----

  const dialog = $('insDetail');

  function giveFocusBack() {
    const opener = state.opener;
    state.opener = null;
    if (opener && opener.isConnected && typeof opener.focus === 'function') opener.focus();
  }

  function closeDetail() {
    state.detailGen += 1;                  // a late answer draws nothing
    if (typeof dialog.close === 'function' && dialog.open) dialog.close();
    else dialog.removeAttribute('open');
    giveFocusBack();
  }

  const closeButton = dialog.querySelector('[data-ins-close]');
  closeButton.addEventListener('click', closeDetail, { signal: signal });
  // Escape (the browser closes the dialog itself) gives focus back the same way.
  // Leaving the page swaps #wsPage out, dialog and all, which takes it off the
  // top layer; a late answer then draws nothing (state.detailGen, signal).
  // The browser delivers the event as a task of its own, so a dialog opened
  // again before it lands is the new one's: that one is left alone.
  dialog.addEventListener('close', function () {
    if (dialog.hasAttribute('open')) return;
    state.detailGen += 1;
    giveFocusBack();
  }, { signal: signal });
  // A click on the dim area around the box (from sm up) lands on the dialog
  // itself, never on its content, and closes it.
  dialog.addEventListener('click', function (e) { if (e.target === dialog) closeDetail(); }, { signal: signal });

  function openDetail(title, url, draw, opener) {
    state.detailGen += 1;
    const gen = state.detailGen;
    if (opener) state.opener = opener;   // a book opened from a person keeps the row that opened the person
    $('insDetailTitle').textContent = title;
    const body = $('insDetailBody');
    // A book opened from inside the dialog: the button that had focus is about
    // to go, so focus moves to Close rather than falling out to the page.
    if (body.contains(document.activeElement)) closeButton.focus();
    clear(body);
    body.appendChild(el('div', 'skel h-40 rounded-xl'));
    if (!dialog.hasAttribute('open')) {
      if (typeof dialog.showModal === 'function') dialog.showModal();
      else dialog.setAttribute('open', '');
    }
    readLive(url).then(function (data) {
      if (signal.aborted || gen !== state.detailGen) return;
      const answer = data && typeof data === 'object' ? data : {};
      $('insDetailTitle').textContent = text(answer.name) || text(answer.title) || title;
      clear(body);
      body.appendChild(draw(answer));
    }, function (err) {
      if (quiet(err) || gen !== state.detailGen) return;
      clear(body);
      body.appendChild(el('p', MUTED, err && err.status === 404 ? 'That person or book isn’t here any more.'
        : 'This part couldn’t load.'));
    });
  }

  // Plex's history has no place in a book: a start from Plex app time alone is an estimate.
  function fromPlex(count) {
    return num(count) ? ' (' + num(count) + ' from Plex app time, an estimate)' : '';
  }

  /** One figure: what it is, then the number (shown above its words). */
  function figure(value, label) {
    const dl = el('dl', 'flex flex-col-reverse');
    dl.appendChild(el('dt', 'mt-1 ' + SMALL, label));
    dl.appendChild(el('dd', 'text-[24px] font-extrabold leading-[1.1] tracking-[-0.02em] tabular-nums text-frosted-blue', value));
    return dl;
  }

  function bar(ms, most, cls) {
    const b = el('span', 'ins-bar block w-full ' + cls);
    b.setAttribute('aria-hidden', 'true');
    b.style.height = ms && most ? Math.max(2, Math.round(ms / most * 100)) + '%' : '0';
    return b;
  }

  /** One bar's parts (pairs of field and class), top to bottom: only the parts
      with time, a 2px gap between them, 4px round corners on the top one. */
  function stack(li, parts, row, most) {
    const shown = parts.filter(function (p) { return num(row[p[0]]) > 0; });
    shown.forEach(function (p, i) {
      li.appendChild(bar(num(row[p[0]]), most, p[1] + (i === 0 ? ' rounded-t-[4px]' : '') + (i < shown.length - 1 ? ' mb-[2px]' : '')));
    });
  }

  /** The tallest value, on a faint line at the chart's top (its dashed edge). */
  function peak(words) {
    const p = el('p', 'mt-3 tabular-nums ' + SMALL, words);
    p.setAttribute('aria-hidden', 'true');
    p.setAttribute('data-ins-peak', '');
    return p;
  }

  /** The first and last bucket under a chart, so the bars have a time scale. */
  function ends(first, last) {
    const row = el('div', 'mt-2 flex justify-between gap-4 ' + SMALL);
    row.setAttribute('aria-hidden', 'true');
    row.appendChild(el('span', '', first));
    row.appendChild(el('span', '', last));
    return row;
  }

  function legend(reading) {
    const p = el('p', 'mt-2 flex flex-wrap gap-x-4 gap-y-1 ' + SMALL);
    p.setAttribute('aria-hidden', 'true');
    const keys = [['bg-frosted-blue', 'Web player'], [EST, 'Plex apps (an estimate)']];
    if (reading) keys.push(['bg-media-book', 'Ebooks (Kavita’s count)']);
    keys.forEach(function (k) {
      const item = el('span', 'inline-flex items-center gap-1.5');
      item.appendChild(el('span', 'inline-block size-2.5 rounded-sm ' + k[0]));
      item.appendChild(el('span', '', k[1]));
      p.appendChild(item);
    });
    return p;
  }

  /** 12 weeks of bars, web, Plex apps and Kavita's reading stacked; each week said in words. */
  function weeklyBars(weeks) {
    const section = el('section', 'mt-8');
    section.setAttribute('data-ins-weekly', '');
    section.appendChild(el('h3', H3, 'Each week'));
    const most = weeks.reduce(function (m, w) { return Math.max(m, num(w.web_ms) + num(w.plex_ms) + num(w.kavita_ms)); }, 0);
    const reading = weeks.some(function (w) { return num(w.kavita_ms); });
    if (!most) {
      section.appendChild(el('p', MUTED + ' mt-1', 'Nothing in the last 12 weeks.'));
      return section;
    }
    section.appendChild(peak(duration(most)));
    const list = el('ol', 'mt-1 grid h-32 grid-cols-12 items-end gap-1 border-y border-frosted-blue/10 sm:gap-2');
    list.style.borderTopStyle = 'dashed';
    weeks.forEach(function (w) {
      const web = num(w.web_ms);
      const plex = num(w.plex_ms);
      const words = 'Week of ' + dayLabel(w.week) + ': ' + duration(web) +
        (plex ? ', and ' + duration(plex) + ' in Plex apps (an estimate)' : '') +
        (num(w.kavita_ms) ? ', and ' + duration(w.kavita_ms) + ' reading ebooks (Kavita’s count)' : '');
      const li = el('li', 'flex h-full min-w-0 flex-col justify-end');
      li.title = words;
      li.appendChild(el('span', 'sr-only', words));
      stack(li, WEEK_PARTS, w, most);
      list.appendChild(li);
    });
    section.appendChild(list);
    section.appendChild(ends('Week of ' + dayLabel(weeks[0].week), 'Week of ' + dayLabel(weeks[weeks.length - 1].week)));
    section.appendChild(legend(reading));
    return section;
  }

  function bookLine(b, now) {
    const bits = [];
    if (text(b.author)) bits.push(b.author);
    bits.push(b.finished ? 'Finished' : (typeof b.percent === 'number' ? b.percent + '% through' : 'Started'));
    const time = num(b.listened_ms) + num(b.plex_ms);
    if (time) bits.push(duration(time) + ' listened' + (num(b.plex_ms) ? ' (the Plex part an estimate)' : ''));
    if (b.last_at) bits.push(ago(b.last_at, now));
    return bits.join(' · ');
  }

  function bookList(books) {
    const section = el('section', 'mt-8');
    section.appendChild(el('h3', H3, 'Books'));
    if (!books.length) {
      section.appendChild(el('p', MUTED + ' mt-1', 'No books yet.'));
      return section;
    }
    const now = Date.now();
    const list = el('ul', 'mt-2 divide-y divide-frosted-blue/10');
    books.forEach(function (b) {
      // No opener: Close then gives focus back to the person's row in People.
      const li = bookItem(b.book_id, text(b.title), bookLine(b, now), 'data-ins-detail-book', false);
      li.setAttribute('data-ins-book-row', '');
      list.appendChild(li);
    });
    section.appendChild(list);
    return section;
  }

  function requestList(items, tracking) {
    const section = el('section', 'mt-8');
    section.appendChild(el('h3', H3, 'Requests'));
    if (!items.length) {
      section.appendChild(emptyLine('No book requests.', tracking && tracking.requests));
      return section;
    }
    const list = el('ul', 'mt-2 space-y-2');
    items.forEach(function (r) {
      const li = el('li', 'min-w-0');
      li.appendChild(el('p', 'break-words text-[15px] text-frosted-blue', text(r.title)));
      const how = r.book_id === null || r.book_id === undefined ? 'not in the library yet'
        : (r.started_at ? 'started ' + dayLabel(r.started_at) : 'not started');
      li.appendChild(el('p', SMALL, 'Asked ' + dayLabel(r.requested_at) + ' · ' + how + ' (matched by title)'));
      list.appendChild(li);
    });
    section.appendChild(list);
    return section;
  }

  function drawPerson(data) {
    const box = el('div', '');
    const lines = unavailableLines(data.unavailable);
    if (lines) box.appendChild(lines);
    const t = data.totals && typeof data.totals === 'object' ? data.totals : {};
    const row = el('div', 'grid grid-cols-2 gap-x-8 gap-y-4 sm:flex sm:flex-wrap sm:gap-x-12');
    row.setAttribute('data-ins-totals', '');
    row.appendChild(figure(duration(t.listened_ms), 'In the web player'));
    if (num(t.plex_ms)) row.appendChild(figure(duration(t.plex_ms), 'In Plex apps (an estimate)'));
    if (num(t.kavita_ms)) row.appendChild(figure(duration(t.kavita_ms), 'Reading ebooks, Kavita’s count'));
    const finished = num(t.finished);
    row.appendChild(figure(finished.toLocaleString(), finished === 1 ? 'Book finished' : 'Books finished'));
    if (typeof t.pages_read === 'number') row.appendChild(figure(t.pages_read.toLocaleString(), 'Pages read, by Kavita’s count'));
    box.appendChild(row);
    box.appendChild(weeklyBars(Array.isArray(data.weekly) ? data.weekly.filter(Boolean) : []));
    box.appendChild(bookList(Array.isArray(data.books) ? data.books.filter(Boolean) : []));
    box.appendChild(requestList(Array.isArray(data.requests) ? data.requests.filter(Boolean) : [], data.tracking));
    return box;
  }

  function openPerson(key, name, opener) {
    openDetail(name, withZone(API + 'person?key=' + encodeURIComponent(key)), drawPerson, opener);
  }

  // ---- Charts and lists shared by the blocks ----

  /** A bar chart over time: its tallest value on the dashed top edge, a bar a
      bucket (each said in words), the first and last bucket under it. */
  function barChart(hook, title, buckets, unit, parts, words, peakWords, heightCls) {
    const section = el('section', 'min-w-0');
    section.setAttribute(hook, '');
    section.appendChild(el('h3', H3, title));
    const most = buckets.reduce(function (m, b) {
      return Math.max(m, parts.reduce(function (sum, p) { return sum + num(b[p[0]]); }, 0));
    }, 0);
    if (!most) {
      section.appendChild(el('p', MUTED + ' mt-1', 'Nothing in this period.'));
      return section;
    }
    section.appendChild(peak(peakWords(most)));
    const list = el('ol', 'mt-1 flex ' + heightCls + ' items-end gap-px border-y border-frosted-blue/10 sm:gap-1');
    list.style.borderTopStyle = 'dashed';
    buckets.forEach(function (b) {
      const said = words(b);
      const li = el('li', 'flex h-full min-w-0 flex-1 flex-col justify-end');
      li.title = said;
      li.appendChild(el('span', 'sr-only', said));
      stack(li, parts, b, most);
      list.appendChild(li);
    });
    section.appendChild(list);
    const first = buckets[0];
    const last = buckets[buckets.length - 1];
    section.appendChild(ends(bucketLabel(first.start || first.week, unit), bucketLabel(last.start || last.week, unit)));
    return section;
  }

  /** A book in a list: a button that opens it when it is a library book, else
      plain words. An opener of false keeps whatever opened the dialog already. */
  function bookItem(bookId, title, line, hook, opener) {
    const li = el('li', 'min-w-0 py-1');
    const isBook = typeof bookId === 'number';
    const holder = isBook ? el('button', ROW) : el('div', 'w-full min-w-0 px-3 py-2 -mx-3');
    const words = el('span', 'block min-w-0 flex-1');
    words.appendChild(el('span', 'block break-words text-[15px] font-semibold text-frosted-blue', title));
    words.appendChild(el('span', 'block break-words ' + SMALL, line));
    holder.appendChild(words);
    if (isBook) {
      holder.type = 'button';
      holder.setAttribute(hook || 'data-ins-book', String(bookId));
      holder.appendChild(icon('chevron_right', 'mt-0.5 text-xl text-frosted-blue/50'));
      holder.addEventListener('click', function () {
        openBook(bookId, title, opener === false ? null : holder);
      }, { signal: signal });
    }
    li.appendChild(holder);
    return li;
  }

  // ---- Active people and pages read ----

  /** Active people a week and pages read, two cards: stacked beside the
      history from WIDE, side by side from MID. Hours listened is the history
      (the same period), and the top books, authors and series are Most played. */
  function drawTrends(data) {
    sourcesDown('insTrends', data.unavailable);
    const unit = text(data.bucket);
    const buckets = Array.isArray(data.buckets) ? data.buckets.filter(Boolean) : [];
    // With no pages to draw, that card is only as tall as its words (SHORT);
    // from WIDE the people take the rest, so the column stays the history's height.
    const SHORT = ' @[560px]:self-start @[920px]:self-auto';
    const anyPages = buckets.some(function (b) { return num(b.pages); });
    const box = el('div', 'grid h-full grid-cols-1 gap-4 @[560px]:grid-cols-2 @[920px]:grid-cols-1 @[920px]:gap-6' +
      (anyPages ? '' : ' @[920px]:grid-rows-[minmax(0,1fr)_auto]'));
    const tracking = data.tracking || {};
    // Each card's bars take the room its neighbour leaves it.
    const BARS = 'min-h-24 flex-1 basis-24';
    const active = Array.isArray(data.active) ? data.active.filter(Boolean) : [];
    const who = barChart('data-ins-active', 'Active people each week', active, 'week', [['people', 'bg-frosted-blue/70']], function (w) {
      return 'Week of ' + dayLabel(w.week) + ': ' + people(w.people);
    }, people, BARS);
    // Side by side (MID), the pair keeps one height whether or not there are pages.
    who.className = CARD + ' flex flex-col' + (active.some(function (w) { return num(w.people); })
      ? ' @[560px]:min-h-[280px] @[920px]:min-h-0' : '');
    box.appendChild(who);
    if (!buckets.length || buckets.every(function (b) { return b.pages === null || b.pages === undefined; })) {
      const pages = el('section', CARD + SHORT);
      pages.setAttribute('data-ins-pages', '');
      pages.appendChild(el('h3', H3, 'Pages read'));
      pages.appendChild(emptyLine('Pages read show here once reading in Kavita is recorded.', tracking.reading));
      box.appendChild(pages);
    } else {
      const pages = barChart('data-ins-pages', 'Pages read', buckets, unit, [['pages', 'bg-media-book']], function (b) {
        return bucketLabel(b.start, unit) + ': ' + num(b.pages).toLocaleString() + ' pages';
      }, function (most) { return most.toLocaleString() + ' pages'; }, BARS);
      pages.className = CARD + ' flex flex-col' + (anyPages ? '' : SHORT);
      if (anyPages) pages.appendChild(el('p', 'mt-1 ' + SMALL, 'By Kavita’s count; across days without a read, an estimate.'));
      box.appendChild(pages);
    }
    return box;
  }

  // ---- Books: abandoned, finish rate, never opened, requested then read ----

  /** The books a request led to, in the tab that Habits' answer fills: it is
      read with Time of day (habits), so it says so while that loads or when
      it failed, and Try again reads both. */
  function fillRequested(into, counter) {
    const pane = into || root.querySelector('[data-ins-requested]');
    if (!pane) return;
    clear(pane);
    const tab = counter || root.querySelector('#insBooksTab-requested [data-ins-tab-count]');
    if (tab) tab.textContent = '';
    if (state.habits.status === 'failed') {
      const box = failed(function () { busy('insHeat'); loadHeat(); });
      box.classList.remove('mt-4');
      pane.appendChild(box);
      return;
    }
    if (state.habits.status !== 'ok') {
      const wait = el('div', 'skel h-24 rounded-inner');
      wait.setAttribute('aria-hidden', 'true');
      pane.appendChild(wait);
      return;
    }
    const data = state.habits.data;
    const req = data.requested && typeof data.requested === 'object' ? data.requested : {};
    const items = Array.isArray(req.items) ? req.items.filter(Boolean) : [];
    if (tab) tab.textContent = num(req.total).toLocaleString();
    showTab();                   // its count made the last tab wider
    if (!num(req.total)) {
      pane.appendChild(emptyLine('No book requests in this period.', (data.tracking || {}).requests));
      return;
    }
    pane.appendChild(el('p', SMALL, num(req.read) + ' of ' + num(req.total) +
      (num(req.total) === 1 ? ' requested book was' : ' requested books were') +
      ' started by the person who asked (matched by title).'));
    const list = el('ul', 'mt-2 ' + TWO);
    items.forEach(function (r) {
      const how = r.book_id === null || r.book_id === undefined ? 'not in the library yet'
        : (r.started_at ? 'started ' + dayLabel(r.started_at) : 'not started');
      list.appendChild(bookItem(r.book_id, text(r.title), text(r.name) + ' · asked ' + dayLabel(r.requested_at) + ' · ' + how));
    });
    pane.appendChild(list);
    const rest = more(list, LIST_SHOWN, 'requested');
    if (rest) pane.appendChild(rest);
  }

  /** On a phone the row of tabs scrolls sideways: the chosen one comes fully
      into it, with an edge of the tab beside it, so the row still says there
      is more. Only the row moves, never the page. */
  function showTab() {
    const tab = root.querySelector('#insBooks [role="tab"][aria-selected="true"]');
    if (!tab) return;
    const row = tab.parentNode;
    const box = row.getBoundingClientRect();
    const at = tab.getBoundingClientRect();
    const before = at.left - TAB_PEEK - box.left;
    const after = at.right + TAB_PEEK - box.right;
    if (before < 0) row.scrollLeft += before;
    else if (after > 0) row.scrollLeft += after;
  }

  /** Four lists, one at a time (tabs, docs/ui-kit.md): each tab says how many
      it holds, so a list with nothing in it costs no room. The arrows, Home
      and End move between tabs; the chosen one stays across a redraw. */
  function drawBooks(data) {
    sourcesDown('insBooks', data.unavailable);
    const box = el('div', '');
    const now = Date.now();

    const gone = el('div', '');
    gone.setAttribute('data-ins-abandoned', '');
    gone.appendChild(el('p', SMALL, 'Unfinished and untouched for 30 days or more, whatever the period.'));
    const abandoned = Array.isArray(data.abandoned) ? data.abandoned.filter(Boolean) : [];
    if (!abandoned.length) {
      gone.appendChild(el('p', MUTED + ' mt-2', 'Nothing abandoned.'));
    } else {
      const list = el('ul', 'mt-2 ' + TWO);
      abandoned.forEach(function (a) {
        const bits = [text(a.name)];
        if (typeof a.percent === 'number') bits.push(a.percent + '%');
        if (text(a.chapter)) bits.push('stopped in ' + a.chapter);
        const when = ago(a.last_at, now);
        if (when) bits.push('last touched ' + when);
        list.appendChild(bookItem(a.book_id, text(a.title), bits.join(' · ')));
      });
      gone.appendChild(list);
      const rest = more(list, LIST_SHOWN, 'abandoned');
      if (rest) gone.appendChild(rest);
    }

    const fin = el('div', '');
    fin.setAttribute('data-ins-finish', '');
    fin.appendChild(el('p', SMALL, 'Books two or more people started in this period.'));
    const finish = Array.isArray(data.finish) ? data.finish.filter(Boolean) : [];
    if (!finish.length) {
      fin.appendChild(el('p', MUTED + ' mt-2', 'No book has two starters in this period.'));
    } else {
      const list = el('ul', 'mt-2 ' + TWO);
      finish.forEach(function (f) {
        let words = num(f.started) + ' started' + fromPlex(f.started_plex) + ' · ' + num(f.finished) + ' finished · ' + num(f.rate) + '%';
        if (f.drop_off && text(f.drop_off.chapter)) {
          words += ' · most who stopped, stopped in ' + f.drop_off.chapter + ' (' + people(f.drop_off.people) + ')';
        }
        list.appendChild(bookItem(f.book_id, text(f.title), words));
      });
      fin.appendChild(list);
      const rest = more(list, LIST_SHOWN, 'finish');
      if (rest) fin.appendChild(rest);
    }

    // Never opened: the whole library, not the period, so it says so; the
    // newest NEVER_SHOWN show until the rest are asked for.
    const never = el('div', '');
    never.setAttribute('data-ins-never', '');
    const nv = data.never_opened && typeof data.never_opened === 'object' ? data.never_opened : {};
    const unopened = num(nv.count);
    never.appendChild(el('p', SMALL, 'Books in the library that nobody has played or opened yet, on the site, in Plex apps or in the reader. ' +
      'Over all time, not only the period above.'));
    const items = Array.isArray(nv.items) ? nv.items.filter(Boolean) : [];
    if (!unopened) {
      never.appendChild(el('p', MUTED + ' mt-2', 'Every book has been opened at least once.'));
    } else {
      const said = unopened.toLocaleString() + (unopened === 1 ? ' book, ' : ' books, ') + 'newest first' +
        (unopened > items.length ? '. The newest ' + items.length.toLocaleString() + ' are listed.' : '.');
      const sum = el('p', 'mt-1 ' + SMALL, said);
      sum.setAttribute('data-ins-never-count', '');
      never.appendChild(sum);
    }
    if (items.length) {
      const list = el('ul', 'mt-2 ' + TWO);
      list.id = 'insNeverList';
      items.forEach(function (b) {
        list.appendChild(bookItem(b.book_id, text(b.title), [text(b.author), b.added_at ? 'added ' + dayLabel(b.added_at) : '']
          .filter(Boolean).join(' · ')));
      });
      never.appendChild(list);
      const rest = more(list, NEVER_SHOWN, 'never', 'data-ins-never-more');
      if (rest) never.appendChild(rest);
    }

    const asked = el('div', '');
    asked.setAttribute('data-ins-requested', '');

    // How many there are, which can be more than the answer lists.
    const goneN = Math.max(num(data.abandoned_count), abandoned.length);
    const finN = Math.max(num(data.finish_count), finish.length);
    const listed = function (pane, all, shown, which) {
      if (all <= shown) return;
      const p = el('p', 'mt-1 ' + SMALL, all.toLocaleString() + ' in all. The ' + shown.toLocaleString() + ' ' + which + ' are listed.');
      p.setAttribute('data-ins-listed', '');
      pane.insertBefore(p, pane.children[1] || null);
    };
    listed(gone, goneN, abandoned.length, 'touched most recently');
    listed(fin, finN, finish.length, 'with the most starters');
    const tabs = [
      ['abandoned', 'Abandoned', goneN.toLocaleString(), gone],
      ['finish', 'Finish rate', finN.toLocaleString(), fin],
      ['never', 'Never opened', unopened.toLocaleString(), never],
      ['requested', 'Requested then read', '', asked]
    ];
    if (!tabs.some(function (t) { return t[0] === state.booksTab; })) state.booksTab = 'abandoned';
    const bar = el('div', 'flex w-fit max-w-full gap-1 overflow-x-auto rounded-[12px] border border-frosted-blue/15 p-1 ws-hide-scrollbar');
    bar.setAttribute('role', 'tablist');
    bar.setAttribute('aria-label', 'How books are doing');
    const buttons = [];
    // how: AS_BUILT (as the block is drawn), BY_CLICK or BY_KEY (which also moves the focus).
    function choose(id, how) {
      state.booksTab = id;
      tabs.forEach(function (t, i) {
        const on = t[0] === id;
        buttons[i].setAttribute('aria-selected', String(on));
        buttons[i].tabIndex = on ? 0 : -1;
        t[3].classList.toggle('hidden', !on);
        if (!on || how === AS_BUILT) return;
        if (how === BY_KEY) buttons[i].focus();
      });
      if (how !== AS_BUILT) showTab();
    }
    tabs.forEach(function (t, i) {
      const b = el('button', TAB);
      b.type = 'button';
      b.id = 'insBooksTab-' + t[0];
      b.setAttribute('role', 'tab');
      b.setAttribute('aria-controls', 'insBooksPane-' + t[0]);
      b.appendChild(el('span', '', t[1]));
      const n = el('span', 'font-normal tabular-nums text-frosted-blue/70 empty:hidden', t[2]);
      n.setAttribute('data-ins-tab-count', '');
      b.appendChild(n);
      b.addEventListener('click', function () { choose(t[0], BY_CLICK); }, { signal: signal });
      b.addEventListener('keydown', function (e) {
        const to = e.key === 'ArrowRight' ? i + 1 : e.key === 'ArrowLeft' ? i - 1 : e.key === 'Home' ? 0 : e.key === 'End' ? tabs.length - 1 : null;
        if (to === null || e.altKey || e.ctrlKey || e.metaKey) return;
        e.preventDefault();
        choose(tabs[(to + tabs.length) % tabs.length][0], BY_KEY);
      }, { signal: signal });
      buttons.push(b);
      bar.appendChild(b);
      t[3].id = 'insBooksPane-' + t[0];
      t[3].setAttribute('role', 'tabpanel');
      t[3].setAttribute('aria-labelledby', b.id);
      t[3].classList.add('mt-4');
    });
    box.appendChild(bar);
    tabs.forEach(function (t) { box.appendChild(t[3]); });
    choose(state.booksTab, AS_BUILT);
    // The fourth tab is Habits' answer, as far as it has come.
    fillRequested(asked, buttons[3].querySelector('[data-ins-tab-count]'));
    return box;
  }

  // ---- Time of day ----

  function heatmap(rows) {
    const section = el('div', '');
    section.setAttribute('data-ins-heatmap', '');
    const grid = DAYS.map(function (_d, i) {
      const row = Array.isArray(rows) && Array.isArray(rows[i]) ? rows[i] : [];
      const hours = [];
      for (let h = 0; h < 24; h++) hours.push(num(row[h]));
      return hours;
    });
    let most = 0;
    let busiest = null;
    grid.forEach(function (hours, d) {
      hours.forEach(function (ms, h) { if (ms > most) { most = ms; busiest = [d, h]; } });
    });
    const line = el('p', SMALL, busiest ? 'Busiest: ' + DAYS[busiest[0]] + ', ' + hourLabel(busiest[1]) : 'No listening in this period.');
    line.setAttribute('data-ins-busiest', '');
    section.appendChild(line);
    if (!busiest) return section;
    const wrap = el('div', 'mt-3 max-w-full');
    const table = el('table', 'w-full table-fixed border-separate border-spacing-[2px]');
    table.appendChild(el('caption', 'sr-only', 'Listening by day and hour, in your time zone. The Plex app part is an estimate.'));
    const head = el('thead', '');
    const hr = el('tr', '');
    hr.appendChild(el('th', 'w-9', ''));
    for (let h = 0; h < 24; h++) {
      const th = el('th', 'p-0 text-center text-[12px] font-normal text-frosted-blue/60', h % 6 === 0 ? String(h) : '');
      th.setAttribute('scope', 'col');
      th.setAttribute('aria-label', hourLabel(h));
      hr.appendChild(th);
    }
    head.appendChild(hr);
    table.appendChild(head);
    const body = el('tbody', '');
    grid.forEach(function (hours, d) {
      const tr = el('tr', '');
      const th = el('th', 'pr-1 text-left text-[12px] font-normal text-frosted-blue/70', DAY_SHORT[d]);
      th.setAttribute('scope', 'row');
      th.setAttribute('aria-label', DAYS[d]);
      tr.appendChild(th);
      hours.forEach(function (ms, h) {
        const level = ms ? Math.min(4, Math.ceil(ms / most * 4)) : 0;
        const td = el('td', 'h-4 rounded-[3px] p-0 sm:h-5 ' + HEAT[level]);
        const said = DAYS[d] + ', ' + hourLabel(h) + ': ' + (ms ? duration(ms) : 'nothing');
        td.title = said;
        td.appendChild(el('span', 'sr-only', said));
        tr.appendChild(td);
      });
      body.appendChild(tr);
    });
    table.appendChild(body);
    wrap.appendChild(table);
    // In sight, not only in the caption: the estimate rule covers every figure that includes Plex.
    const foot = el('div', 'mt-2 flex flex-wrap items-center justify-between gap-x-6 gap-y-2 ' + SMALL);
    foot.appendChild(el('span', 'min-w-0', 'In your time zone. Plex app listening in it is an estimate.'));
    const key = el('span', 'inline-flex items-center gap-1');
    key.setAttribute('aria-hidden', 'true');
    key.setAttribute('data-ins-key', '');
    key.appendChild(el('span', 'mr-1', 'Less'));
    HEAT.forEach(function (c) { key.appendChild(el('span', 'inline-block size-3 rounded-[3px] ' + c)); });
    key.appendChild(el('span', 'ml-1', 'More'));
    foot.appendChild(key);
    wrap.appendChild(foot);
    section.appendChild(wrap);
    return section;
  }

  /** Time of day (habits). The same answer fills Books' fourth tab. */
  function drawHeat(data) {
    sourcesDown('insHeat', data.unavailable);
    state.habits = { status: 'ok', data: data };
    fillRequested();
    return heatmap(data.heatmap);
  }

  // ---- One book ----

  function drawBook(data) {
    const box = el('div', '');
    const lines = unavailableLines(data.unavailable);
    if (lines) box.appendChild(lines);
    const meta = [text(data.author), text(data.series)].filter(Boolean).join(' · ');
    if (meta) box.appendChild(el('p', MUTED, meta));
    const t = data.totals && typeof data.totals === 'object' ? data.totals : {};
    const row = el('div', 'mt-4 grid grid-cols-2 gap-x-8 gap-y-4 sm:flex sm:flex-wrap sm:gap-x-12');
    row.setAttribute('data-ins-totals', '');
    row.appendChild(figure(num(t.started).toLocaleString(), 'Started' + fromPlex(t.started_plex)));
    row.appendChild(figure(num(t.finished).toLocaleString(), 'Finished'));
    row.appendChild(figure(num(t.rate) + '%', 'Finish rate' + (num(t.started_plex) ? ' (an estimate)' : '')));
    row.appendChild(figure(duration(t.listened_ms), 'In the web player'));
    if (num(t.plex_ms)) row.appendChild(figure(duration(t.plex_ms), 'In Plex apps (an estimate)'));
    box.appendChild(row);
    if (data.drop_off && text(data.drop_off.chapter)) {
      box.appendChild(el('p', MUTED + ' mt-4', 'Most who stopped, stopped in ' + data.drop_off.chapter + ' (' + people(data.drop_off.people) + ').'));
    }
    const now = Date.now();
    const who = el('section', 'mt-8');
    who.appendChild(el('h3', H3, 'People'));
    const listed = Array.isArray(data.people) ? data.people.filter(Boolean) : [];
    if (!listed.length) {
      who.appendChild(el('p', MUTED + ' mt-1', 'No one has started it yet.'));
    } else {
      const list = el('ul', 'mt-2 divide-y divide-frosted-blue/10');
      listed.forEach(function (p) {
        const li = el('li', 'min-w-0 py-2');
        li.appendChild(el('p', 'break-words text-[15px] font-semibold text-frosted-blue', text(p.name)));
        li.appendChild(el('p', 'break-words ' + SMALL, bookLine(p, now)));
        list.appendChild(li);
      });
      who.appendChild(list);
    }
    box.appendChild(who);
    const asked = Array.isArray(data.requested_by) ? data.requested_by.filter(Boolean) : [];
    if (asked.length) {
      const req = el('section', 'mt-8');
      req.appendChild(el('h3', H3, 'Requested by'));
      const list = el('ul', 'mt-2 space-y-1');
      asked.forEach(function (r) {
        list.appendChild(el('li', SMALL, text(r.name) + ' · asked ' + dayLabel(r.requested_at) + ' (matched by title)'));
      });
      req.appendChild(list);
      box.appendChild(req);
    }
    return box;
  }

  function openBook(bookId, title, opener) {
    openDetail(title, API + 'book/' + encodeURIComponent(String(bookId)), drawBook, opener);
  }

  // ---- The period, and what follows it ----

  function showPeriod() {
    root.querySelectorAll('[data-period]').forEach(function (b) {
      b.setAttribute('aria-pressed', String(b.getAttribute('data-period') === state.period));
    });
  }

  function whose(person) { return person ? '&person=' + encodeURIComponent(person) : ''; }
  function busy(id) { $(id).setAttribute('aria-busy', 'true'); }
  function period() { return encodeURIComponent(state.period); }

  /** Everyone, read once a visit: it does not follow the period. Not kept,
      so the next load asks again: a read that failed, and an answer with a
      source down (kept, it would say "Plex isn't answering" for the whole visit). */
  function everyone() {
    if (!state.people) {
      const read = readLive(API + 'people');
      const drop = function () { if (state.people === read) state.people = null; };
      state.people = read;
      read.then(function (data) {
        if (data && Array.isArray(data.unavailable) && data.unavailable.length) drop();
      }, drop);
    }
    return state.people;
  }

  /** People is two reads: everyone, and their time in the period. Either one
      alone is still drawn (with a line for the other); only both failing is
      the block's "couldn't load". */
  function loadPeople() {
    return load('insPeople', 'ins-people', function () {
      const half = function (read) {
        return read.then(function (data) {
          return data && typeof data === 'object' ? data : {};
        }, function (err) {
          if (quiet(err)) throw err;
          return null;
        });
      };
      return Promise.all([half(everyone()), half(readKept(withZone(API + 'top-users?period=' + period())))]).then(function (both) {
        if (!both[0] && !both[1]) throw new Error('People: neither read answered');
        return { people: both[0], top: both[1] };
      });
    }, drawPeople);
  }

  function loadHistory() {
    state.history.data = null;
    const url = withZone(API + 'history?period=' + period() + whose(state.history.person));
    return load('insHistory', 'ins-history', function () { return readKept(url); }, drawHistory);
  }

  function loadTrends() {
    const url = withZone(API + 'trends?period=' + period());
    return load('insTrends', 'ins-trends', function () { return readKept(url); }, drawTrends);
  }

  function loadHeat() {
    const url = withZone(API + 'habits?period=' + period());
    state.habits = { status: 'loading', data: null };
    fillRequested();
    return load('insHeat', 'ins-heat', function () {
      // This load's turn (load counts it just before it reads): an answer or a
      // failure of an earlier period's read says nothing about this one's tab.
      const turn = state.gen.insHeat;
      return readKept(url).then(null, function (err) {
        if (!quiet(err) && turn === state.gen.insHeat) {
          state.habits = { status: 'failed', data: null };
          fillRequested();
        }
        throw err;
      });
    }, drawHeat);
  }

  function loadPlayed() {
    const url = withZone(API + 'top-played?period=' + period() + whose(state.played.person));
    return load('insTopPlayed', 'ins-top-played', function () { return readKept(url); }, drawTopPlayed);
  }

  function loadBooks() {
    const url = API + 'books?period=' + period();
    return load('insBooks', 'ins-books', function () { return readKept(url); }, drawBooks, showTab);
  }

  const FOLLOWS = ['insPeople', 'insHistory', 'insTrends', 'insHeat', 'insTopPlayed', 'insBooks'];

  /** Everything under the period bar. Right now, Audiobook access and the
      list of everyone do not follow the period and are never asked again
      for it; an answer already kept for this period is not asked for either. */
  function loadPeriodSections() {
    return Promise.all([loadPeople(), loadHistory(), loadTrends(), loadHeat(), loadPlayed(), loadBooks()]);
  }

  root.querySelectorAll('[data-period]').forEach(function (b) {
    b.addEventListener('click', function () {
      const p = b.getAttribute('data-period');
      if (PERIODS.indexOf(p) === -1 || p === state.period) return;
      state.period = p;
      storePeriod(p);
      showPeriod();
      FOLLOWS.forEach(busy);
      loadPeriodSections();
    }, { signal: signal });
  });
  showPeriod();

  // Keyboard focus is never left under the period bar (it stays at the top
  // while the page scrolls): a control that takes it behind the bar is scrolled clear.
  root.addEventListener('focusin', function (e) {
    const bar = $('insPeriodBar');
    const at = e.target;
    if (!bar || !at || bar.contains(at) || dialog.contains(at) || typeof at.getBoundingClientRect !== 'function') return;
    // Only focus that came by the keyboard: a click just under the bar also
    // focuses its target, and scrolling then would move it from under the pointer.
    let keyed = false;
    try {
      keyed = at.matches(':focus-visible');
    } catch (err) {
      keyed = false;           // a browser without :focus-visible: leave the page where it is
    }
    if (!keyed) return;
    const b = bar.getBoundingClientRect();
    const r = at.getBoundingClientRect();
    if (!r.height || r.top >= b.bottom || r.bottom <= b.top) return;
    const by = r.top - b.bottom - 8;
    const box = bar.closest('[data-ins-scroll]');
    const scrolls = box && box.scrollHeight > box.clientHeight && typeof box.scrollBy === 'function';
    if (scrolls) box.scrollBy(0, by);
    else if (typeof window.scrollBy === 'function') window.scrollBy(0, by);
  }, { signal: signal });

  // ---- The filters: a button that opens a list of its choices ----

  const filters = {};
  let menu = null;

  /** The button says the choice in use. */
  function showChoice(f) {
    const found = f.choices.find(function (c) { return c[0] === f.value; }) || f.choices[0];
    $(f.btn.id + 'Value').textContent = found ? found[1] : '';
    f.btn.setAttribute('data-value', f.value);
  }

  /** A filter: its button, its choices, then what a new choice does. */
  function filter(id, choices, choose, then) {
    const btn = $(id);
    const f = {
      btn: btn, choices: choices, value: btn.getAttribute('data-value') || '',
      choose: function (v) { choose(v); then(); }
    };
    filters[id] = f;
    showChoice(f);
    btn.addEventListener('click', function () { openMenu(f); }, { signal: signal });
    btn.addEventListener('keydown', function (e) {
      if ((e.key === 'ArrowDown' || e.key === 'ArrowUp') && !e.altKey) { e.preventDefault(); openMenu(f); }
    }, { signal: signal });
  }

  function wide() {
    return typeof window.matchMedia === 'function' && window.matchMedia(MENU_WIDE).matches;
  }

  /**
   * A filter's list (a listbox): the choice in use is marked with a check and
   * starts highlighted; the arrows, Home and End move the highlight, letters
   * jump to a choice, Enter or Space picks, Escape (WSUI.modal) and Tab close
   * it, and the focus goes back to the button. From MENU_WIDE up it is a
   * small popover under the button; below, a bottom sheet titled as the filter.
   */
  function openMenu(f) {
    const btn = f.btn;
    if (menu) {
      const same = menu.btn === btn;
      menu.close();
      if (same) return;
    }
    const isWide = wide();
    const ends = new AbortController();
    const listId = btn.id + 'List';
    const labelId = btn.id + 'Label';

    let overlay, panel;
    const list = el('ul', 'group/menu focus:outline-none ' + (isWide ? 'p-2' : 'pb-2'));
    list.id = listId;
    list.setAttribute('role', 'listbox');
    list.setAttribute('aria-labelledby', labelId);
    list.tabIndex = 0;
    if (isWide) {
      overlay = el('div', 'fixed inset-0 z-[95]');
      overlay.setAttribute('data-pop-layer', '');
      panel = el('div', 'ws-pop ws-frost absolute overflow-y-auto overscroll-contain rounded-2xl border custom-scrollbar');
      panel.appendChild(list);
    } else {
      overlay = el('div', 'ws-sheet z-[95]');
      overlay.appendChild(el('div', 'ws-sheet-scrim'));
      panel = el('div', 'ws-sheet-panel ws-frost focus:outline-none');
      const head = el('div', 'ws-sheet-head');
      const grip = el('span', 'ws-sheet-grip');
      grip.setAttribute('aria-hidden', 'true');
      head.appendChild(grip);
      // The sheet's title: the filter's name after its section's ("History: period" is Period).
      const named = ($(labelId).textContent || '').split(': ').pop();
      const title = el('h2', 'ws-sheet-title', named.charAt(0).toUpperCase() + named.slice(1));
      title.id = listId + '-title';
      head.appendChild(title);
      const close = el('button', 'ws-sheet-close');
      close.type = 'button';
      close.setAttribute('aria-label', 'Close');
      close.appendChild(icon('close', 'text-[24px]'));
      close.addEventListener('click', function () { menu.close(); }, { signal: ends.signal });
      head.appendChild(close);
      panel.appendChild(head);
      panel.setAttribute('aria-labelledby', title.id);
      panel.appendChild(list);
    }
    overlay.appendChild(panel);
    overlay.setAttribute('data-ins-menu', btn.id);

    const shown = f.choices.map(function (c, n) {
      const picked = c[0] === f.value;
      const li = el('li', OPTION + (picked ? ' font-semibold' : ''));
      li.id = listId + '-' + n;
      li.setAttribute('role', 'option');
      li.setAttribute('aria-selected', picked ? 'true' : 'false');
      li.setAttribute('data-value', c[0]);
      li.appendChild(icon('check', 'shrink-0 text-[20px] ' + (picked ? 'text-frosted-blue' : 'invisible')));
      li.appendChild(el('span', 'min-w-0 flex-1 truncate', c[1]));
      list.appendChild(li);
      return { value: c[0], words: c[1].toLowerCase(), node: li };
    });
    let active = -1;
    function setActive(i) {
      active = clamp(i, 0, shown.length - 1);
      shown.forEach(function (o, n) {
        // The highlight, and a ring on it while the list has the keyboard's focus.
        o.node.classList.toggle('bg-frosted-blue/10', n === active);
        o.node.classList.toggle('group-focus-visible/menu:outline', n === active);
        o.node.classList.toggle('group-focus-visible/menu:outline-2', n === active);
        o.node.classList.toggle('group-focus-visible/menu:-outline-offset-2', n === active);
        o.node.classList.toggle('group-focus-visible/menu:outline-focus', n === active);
        o.node.classList.toggle('hover:bg-frosted-blue/[0.07]', n !== active);
      });
      list.setAttribute('aria-activedescendant', shown[active].node.id);
      const node = shown[active].node;
      if (typeof node.scrollIntoView === 'function') node.scrollIntoView({ block: 'nearest' });
    }

    function pick(i) {
      const o = shown[i];
      if (!o) return;
      // Chosen before the list goes, so the button already says it when the focus lands back on it.
      const changed = o.value !== f.value;
      f.value = o.value;
      showChoice(f);
      menu.close();
      if (changed) f.choose(o.value);
    }

    let typed = '';
    let typedAt = 0;
    list.addEventListener('keydown', function (e) {
      if (e.isComposing) return;
      if (e.key === 'ArrowDown') { e.preventDefault(); setActive(active + 1); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); setActive(active - 1); }
      else if (e.key === 'Home' || e.key === 'PageUp') { e.preventDefault(); setActive(0); }
      else if (e.key === 'End' || e.key === 'PageDown') { e.preventDefault(); setActive(shown.length - 1); }
      else if (e.key === 'Enter' || e.key === ' ') { e.preventDefault(); pick(active); }
      else if (e.key === 'Tab' && isWide) { menu.close(); }
      else if (e.key.length === 1 && !e.ctrlKey && !e.metaKey && !e.altKey) {
        // Type-ahead: the next choice starting with what was typed; the same letter again moves on.
        const now = Date.now();
        typed = now - typedAt > TYPEAHEAD_MS ? e.key.toLowerCase() : typed + e.key.toLowerCase();
        typedAt = now;
        const same = typed.split('').every(function (c) { return c === typed[0]; });
        const want = same ? typed[0] : typed;
        for (let step = same ? 1 : 0; step <= shown.length; step++) {
          const n = (active + step) % shown.length;
          if (shown[n].words.indexOf(want) === 0) { setActive(n); break; }
        }
      }
    }, { signal: ends.signal });
    list.addEventListener('click', function (e) {
      const li = e.target && e.target.closest ? e.target.closest('[role="option"]') : null;
      if (li) pick(shown.map(function (o) { return o.node; }).indexOf(li));
    }, { signal: ends.signal });
    overlay.addEventListener('click', function (e) {
      if (e.target === overlay || (e.target.classList && e.target.classList.contains('ws-sheet-scrim'))) menu.close();
    }, { signal: ends.signal });

    let handle = null;
    let gone = false;
    function teardown() {
      if (gone) return;
      gone = true;
      ends.abort();
      btn.setAttribute('aria-expanded', 'false');
      btn.removeAttribute('aria-controls');
      if (menu && menu.overlay === overlay) menu = null;
      // A list on its way out is no longer the filter's, even while it fades.
      overlay.removeAttribute('data-ins-menu');
      if (overlay.contains(document.activeElement)) btn.focus({ preventScroll: true });
      const remove = function () { if (overlay.parentNode) overlay.parentNode.removeChild(overlay); };
      if (motionOff()) { remove(); return; }
      overlay.inert = true;
      if (isWide) panel.classList.remove('is-open');
      else {
        overlay.classList.remove('is-open');
        overlay.classList.add('is-closing');
      }
      window.setTimeout(remove, MENU_CLOSE_MS);
    }
    menu = {
      btn: btn,
      overlay: overlay,
      close: function () { if (handle) handle.close(); else teardown(); }
    };

    document.body.appendChild(overlay);
    if (isWide) {
      placeMenu(panel, btn);
      void panel.offsetWidth;
      panel.classList.add('is-open');
    } else {
      void panel.offsetWidth;
      overlay.classList.add('is-open');
    }
    btn.setAttribute('aria-expanded', 'true');
    btn.setAttribute('aria-controls', listId);
    signal.addEventListener('abort', function () { if (menu) menu.close(); }, { once: true, signal: ends.signal });
    if (window.WSUI && typeof window.WSUI.modal === 'function') {
      // The stack hands focus back to whatever had it as the list opened. Safari
      // never focuses a clicked button, so the button takes it first.
      if (document.activeElement !== btn) btn.focus({ preventScroll: true });
      handle = window.WSUI.modal(overlay, { box: panel, initial: list, onClose: teardown });
      // The shared stack gives Escape, the focus kept inside and handed back, and
      // the router's close before it leaves. A popover is the list itself, not a
      // dialog around one; the phone's sheet is a dialog titled as the filter.
      if (isWide) { panel.removeAttribute('role'); panel.removeAttribute('aria-modal'); }
    } else {
      list.focus();
      overlay.addEventListener('keydown', function (e) {
        if (e.key === 'Escape' && !e.isComposing) { e.preventDefault(); menu.close(); }
      }, { signal: ends.signal });
    }
    setActive(Math.max(0, shown.findIndex(function (o) { return o.value === f.value; })));
  }

  /** A filter's popover under its button, on the button's side of the window; above it when there is more room there. */
  function placeMenu(panel, btn) {
    const r = btn.getBoundingClientRect();
    const w = Math.min(Math.max(224, r.width), window.innerWidth - 32);
    const left = r.left + r.width / 2 > window.innerWidth / 2 ? r.right - w : r.left;
    panel.style.left = clamp(left, 16, Math.max(16, window.innerWidth - w - 16)) + 'px';
    panel.style.width = w + 'px';
    const below = window.innerHeight - r.bottom - 24;
    const above = r.top - 24;
    if (below >= 160 || below >= above) {
      panel.style.top = (r.bottom + 8) + 'px';
      panel.style.maxHeight = Math.min(448, below) + 'px';
    } else {
      panel.style.bottom = (window.innerHeight - r.top + 8) + 'px';
      panel.style.maxHeight = Math.min(448, above) + 'px';
    }
  }

  // Each choice is checked again before it is used: a media from its list, a person by the shape of a key.
  function oneOf(allowed, v, fallback) { return allowed.indexOf(v) === -1 ? fallback : v; }
  function personKey(v) { return /^[0-9a-f]{24}$/.test(v) ? v : ''; }
  filter('insHistoryPerson', EVERYONE, function (v) { state.history.person = personKey(v); },
    function () { busy('insHistory'); loadHistory(); });
  // What the history shows is drawn again from what was read; nothing is asked for.
  filter('insHistoryMedia', MEDIA_CHOICES, function (v) { state.history.media = oneOf(MEDIA, v, 'all'); }, function () {
    if (state.history.data) setBody('insHistory', historyBody(state.history.data));
  });
  filter('insTopPlayedPerson', EVERYONE, function (v) { state.played.person = personKey(v); },
    function () { busy('insTopPlayed'); loadPlayed(); });

  // ---- Boot ----

  const first = Promise.all([
    load('insNow', 'ins-now', API + 'now', drawNow),
    load('insAccess', 'ins-access', API + 'audiobook-access', drawAccess),
    loadPeriodSections()
  ]);
  ctx.poll(function () {
    if (document.visibilityState !== 'hidden') refreshNow();
  }, NOW_EVERY_MS);
  // The page is on screen (or its skeletons, which have its shape) before
  // mount resolves, so Back and Forward restore the scroll onto it.
  await Promise.race([
    first,
    new Promise(function (resolve) { ctx.setTimeout(resolve, MOUNT_WAIT_MS); })
  ]);
}
