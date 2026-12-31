// DOM helpers. User, model and server text is only ever inserted through text nodes.
export const $ = (q, el = document) => el.querySelector(q);
export const $$ = (q, el = document) => [...el.querySelectorAll(q)];

export function fill(el, attrs, kids) {
  for (const [k, x] of Object.entries(attrs || {})) {
    if (x == null || x === false) continue;
    if (k.startsWith('on')) el.addEventListener(k.slice(2), x);
    else if (k === 'value') el.value = x;
    else if (k === 'checked') el.checked = Boolean(x);
    else el.setAttribute(k, x === true ? '' : x);
  }
  for (const kid of (kids || []).flat(6)) {
    if (kid != null && kid !== false && kid !== '') el.append(kid);
  }
  return el;
}

export const h = (tag, attrs, ...kids) => fill(document.createElement(tag), attrs, kids);
export const v = (tag, attrs, ...kids) => fill(document.createElementNS('http://www.w3.org/2000/svg', tag), attrs, kids);

const PAGE = 'M7 3.5h6.500L18.500 8.500V19A1.500 1.500 0 0 1 17 20.500H7A1.500 1.500 0 0 1 5.500 19V5A1.500 1.500 0 0 1 7 3.500ZM13.500 3.500V7A1.500 1.500 0 0 0 15 8.500h3.500';
export const ICON = {
  chat: 'M12 4.500c4.700 0 8.500 3.100 8.500 7.200s-3.800 7.200-8.500 7.200c-1.100 0-2.100-.2-3.100-.5L4.700 20l1-3.500c-1.400-1.300-2.200-3-2.200-4.800 0-4.100 3.800-7.200 8.500-7.200Z',
  data: 'M4 9l1.700-3.700A1.500 1.500 0 0 1 7.100 4.500h9.800a1.500 1.500 0 0 1 1.400.8L20 9v9a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 18ZM4 9h16M9.500 13h5',
  spaces: 'M5.500 4.500h4a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1ZM5.500 13.500h4a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1ZM14.500 13.500h4a1 1 0 0 1 1 1v4a1 1 0 0 1-1 1h-4a1 1 0 0 1-1-1v-4a1 1 0 0 1 1-1ZM13.300 7.500a3.200 3.200 0 1 0 6.400 0 3.200 3.200 0 1 0-6.400 0Z',
  menu: 'M5 9h14M5 15h14',
  side: 'M5.500 5h13A1.500 1.500 0 0 1 20 6.500v11a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 17.500v-11A1.500 1.500 0 0 1 5.500 5ZM9.500 5v14',
  find: 'M11 17.500a6.500 6.500 0 1 0 0-13 6.500 6.500 0 0 0 0 13ZM19.500 19.500l-3.900-3.900',
  filter: 'M4.500 8h8M17 8h2.500M4.500 16H7M11.500 16h8M14.700 10.200a2.200 2.200 0 1 0 0-4.400 2.200 2.200 0 0 0 0 4.400ZM9.300 18.200a2.200 2.200 0 1 0 0-4.400 2.200 2.200 0 0 0 0 4.400Z',
  close: 'M7 7l10 10M17 7 7 17',
  back: 'M14.500 5.500 8 12l6.500 6.500',
  more: 'M6 12h.01M12 12h.01M18 12h.01',
  check: 'M5.500 12.500l4.200 4.200L18.500 8',
  plus: 'M12 5.500v13M5.500 12h13',
  up: 'M12 18.500v-13M6.500 11 12 5.500 17.500 11',
  sort: 'M8 5.500v13M8 18.500l-3-3M8 18.500l3-3M16 18.500v-13M16 5.500l-3 3M16 5.500l3 3',
  pin: 'M9 4.500h6l-.6 5.200 2.600 3.300H7l2.600-3.300ZM12 13v6.500',
  trash: 'M5 7h14M9.500 7V5.500a1 1 0 0 1 1-1h3a1 1 0 0 1 1 1V7M7 7l.8 11.100a1.500 1.500 0 0 0 1.500 1.400h5.400a1.500 1.500 0 0 0 1.500-1.400L17 7M10.500 11v5M13.500 11v5',
  edit: 'M5 19l.9-3.800L15.700 5.400a1.600 1.600 0 0 1 2.300 0l.6.6a1.600 1.600 0 0 1 0 2.300L8.800 18.100ZM13.800 7.300l2.900 2.900',
  save: 'M12 4.500v10M8 11l4 4 4-4M5 16v1.500A1.500 1.500 0 0 0 6.500 19h11a1.500 1.500 0 0 0 1.500-1.500V16',
  pause: 'M9 6.500v11M15 6.500v11',
  play: 'M8.500 6l9 6-9 6Z',
  open: 'M8 16.500 16.500 8M9.500 7.500h7.500V15',
  select: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM8.700 12.200l2.300 2.300 4.300-4.600',
  gear: 'M4.500 7h9M17.500 7h2M4.500 12h2M10.500 12h9M4.500 17h7M15.500 17h4M15.500 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM8.500 14a2 2 0 1 0 0-4 2 2 0 0 0 0 4ZM13.500 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4Z',
  hearth: 'M3 5.500h18M5 5.500v14h14v-14M9 19.500V15a3 3 0 0 1 6 0v4.500',
  proposal: 'M4 13.500h4.500l1.500 2.500h4l1.500-2.500H20M6.500 5.500h11l2.500 8V18a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 18v-4.500Z',
  agent: 'M8 9.500h8a2 2 0 0 1 2 2v5a2 2 0 0 1-2 2H8a2 2 0 0 1-2-2v-5a2 2 0 0 1 2-2ZM12 9.500V6.200M12 6.200a1.300 1.300 0 1 0 0-2.600 1.300 1.300 0 0 0 0 2.600ZM9.800 13.300v1.200M14.200 13.300v1.200M3.700 12.700v2.600M20.300 12.700v2.600',
  shared: 'M9.500 11.500a3 3 0 1 0 0-6 3 3 0 0 0 0 6ZM4 18.500c.4-2.800 2.600-4.500 5.500-4.500s5.100 1.700 5.500 4.500M15.500 5.800a3 3 0 0 1 0 5.400M17.300 14.400c1.500.7 2.400 2.200 2.700 4.100',
  ask: 'M12 20a8 8 0 1 0 0-16 8 8 0 0 0 0 16ZM9.800 10a2.300 2.300 0 1 1 3.400 2c-.8.4-1.2.9-1.2 1.700M12 16.300v.01',
  memory: 'M7.500 4.500h9A1.500 1.500 0 0 1 18 6v13.500l-6-4-6 4V6a1.500 1.500 0 0 1 1.500-1.500Z',
  decision: 'M12 20v-7M12 13c0-3.500-5.500-2.500-5.500-7M12 13c0-3.500 5.500-2.500 5.500-7M4 8.300 6.500 5.500 9 8.300M15 8.300l2.500-2.800L20 8.300',
  grant: 'M8 16.500a4.500 4.500 0 1 0 0-9 4.500 4.500 0 0 0 0 9ZM12.500 12h8M17.500 12v3.500M20.500 12v2.500',
  access: 'M2.500 12S6 5.800 12 5.800 21.500 12 21.500 12 18 18.200 12 18.200 2.500 12 2.500 12ZM12 14.700a2.700 2.700 0 1 0 0-5.400 2.700 2.700 0 0 0 0 5.400Z',
  folder: 'M4 7a1.500 1.500 0 0 1 1.500-1.500h4l2 2.500h7A1.500 1.500 0 0 1 20 9.500v8a1.500 1.500 0 0 1-1.500 1.500h-13A1.500 1.500 0 0 1 4 17.500Z',
  calendar: 'M6 5.500h9A1.500 1.500 0 0 1 19.500 7v11a1.500 1.500 0 0 1-1.500 1.500H6A1.500 1.500 0 0 1 4.500 18V7A1.500 1.500 0 0 1 6 5.500ZM4.500 10h15M8.500 3.500v3.500M15.500 3.500v3.500',
  txt: PAGE + 'M8.500 12h7M8.500 14.800h7M8.500 17.500h4',
  md: PAGE + 'M10.500 11.500l-1 6M14.500 11.500l-1 6M8.700 13.400h6.800M8.500 15.700h6.800',
  csv: PAGE + 'M8.500 11.500h7v6h-7ZM8.500 14.500h7M12 11.500v6',
  pdf: PAGE + 'M8.500 11.500h7v3.200h-7ZM8.500 17.500h7',
  file: PAGE,
  offline: 'M4 4l16 16M8.700 15.300a4.700 4.700 0 0 1 2.100-1.300M12 9.500c2.200 0 4.200.8 5.700 2.200M5.200 8.900A10 10 0 0 1 12 6.500c2.700 0 5.200 1 7.100 2.700M12 18.800v.01',
  retry: 'M19 12a7 7 0 1 1-2.100-5M19 4.500V9h-4.500',
  lock: 'M7 10.500h10A1.500 1.500 0 0 1 18.500 12v6.500A1.500 1.500 0 0 1 17 20H7a1.500 1.500 0 0 1-1.500-1.500V12A1.500 1.500 0 0 1 7 10.500ZM8 10.500V7.800a4 4 0 0 1 8 0v2.700',
};

export const icon = (name, cls = '') => v('svg', { class: `i ${name === 'more' ? 'more ' : ''}${cls}`, viewBox: '0 0 24 24', 'aria-hidden': 'true' }, v('path', { d: ICON[name] || ICON.file }));

/* ===== dates and counts: English wording, in the owner's own time zone ===== */
// An agent chooses some of these times, and the server accepts forms a browser cannot read. Such a
// value is shown as it is: a page that failed on it would hide the owner's own controls.
const readable = (t) => !Number.isNaN(+new Date(t));
const shape = (options) => { const f = new Intl.DateTimeFormat('en-US', options); return (t) => f.format(new Date(t)).replace(/\u202f/g, '\u00a0'); };
export const clock = shape({ hour: 'numeric', minute: '2-digit' });
const day = shape({ month: 'short', day: 'numeric' });
const dayOfYear = shape({ month: 'short', day: 'numeric', year: 'numeric' });
export const monthName = shape({ month: 'long' });
const midnight = (t) => new Date(t).setHours(0, 0, 0, 0);
export const daysAgo = (t) => Math.round((midnight(Date.now()) - midnight(t)) / 864e5);
export const thisYear = (t) => new Date(t).getFullYear() === new Date().getFullYear();
const NEAR = { 0: 'today', 1: 'yesterday', [-1]: 'tomorrow' };
const capital = (s) => s.charAt(0).toUpperCase() + s.slice(1);
const dated = (t) => (thisYear(t) ? day : dayOfYear)(t);
// Inside a sentence: "today at 6:14 PM", "on Dec 28 at 6:14 PM".
export const when = (t) => { const near = NEAR[daysAgo(t)]; return !t ? '' : !readable(t) ? String(t) : `${near || `on ${dated(t)}`} at ${clock(t)}`; };
// On its own: "Today at 6:14 PM", "Dec 28 at 6:14 PM".
export const full = (t) => (t && !readable(t) ? String(t) : capital(when(t).replace(/^on /, '')));
// Short, for lists.
export const brief = (t) => (!t ? '' : !readable(t) ? String(t) : daysAgo(t) === 0 ? clock(t) : daysAgo(t) === 1 ? 'Yesterday' : dated(t));
const number = new Intl.NumberFormat('en-US');
export const count = (n, one, many = `${one}s`) => `${number.format(n)} ${n === 1 ? one : many}`;

// Characters that cannot be seen and can reorder, hide or smuggle text: shown as a code instead.
// Marks that Arabic, Hebrew, Indian scripts and emoji need stay as they are.
const HIDDEN = /[\u0000-\u0008\u000b\u000c\u000e-\u001f\u007f-\u009f\u00ad\u200b\u2028-\u202e\u2060-\u206f\ufeff\ufff9-\ufffb\u{e0000}-\u{e007f}]/gu;
export const visible = (s) => String(s ?? '').replace(/\r\n?/g, '\n').replace(HIDDEN, (c) => `[U+${c.codePointAt(0).toString(16).toUpperCase().padStart(4, '0')}]`);
export const hasHidden = (...texts) => texts.some((s) => String(s ?? '').search(HIDDEN) >= 0);

// Whole words for scripts with spaces, single characters for Chinese, Japanese and Korean.
const pieces = (s) => s.match(/[\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}]|(?:(?![\p{Script=Han}\p{Script=Hiragana}\p{Script=Katakana}\p{Script=Hangul}])[\p{L}\p{M}\p{N}’'])+|[^]/gu) || [];
/* Minimal diff. Returns a list of { op: 'same'|'ins'|'del', text }, or null if it would take longer than `most`. */
export function diffParts(a, b, most = Infinity) {
  let A = pieces(a), B = pieces(b);
  let from = 0, end = 0;
  while (from < A.length && from < B.length && A[from] === B[from]) from++;
  while (end < A.length - from && end < B.length - from && A[A.length - 1 - end] === B[B.length - 1 - end]) end++;
  const before = A.slice(0, from), after = A.slice(A.length - end);
  A = A.slice(from, A.length - end);
  B = B.slice(from, B.length - end);
  if (A.length * B.length > most) return null;
  const L = Array.from({ length: A.length + 1 }, () => new Uint16Array(B.length + 1));
  for (let i = A.length - 1; i >= 0; i--) {
    for (let j = B.length - 1; j >= 0; j--) {
      L[i][j] = A[i] === B[j] ? L[i + 1][j + 1] + 1 : Math.max(L[i + 1][j], L[i][j + 1]);
    }
  }
  const out = [];
  const add = (op, c) => {
    const p = out[out.length - 1];
    if (p && p.op === op) p.text += c; else out.push({ op, text: c });
  };
  before.forEach((c) => add('same', c));
  let i = 0, j = 0;
  while (i < A.length || j < B.length) {
    if (i < A.length && j < B.length && A[i] === B[j]) { add('same', A[i++]); j++; }
    else if (i < A.length && (j >= B.length || L[i + 1][j] >= L[i][j + 1])) add('del', A[i++]);
    else add('ins', B[j++]);
  }
  after.forEach((c) => add('same', c));
  return out;
}

export function highlight(text, terms) {
  const source = String(text ?? '');
  const q = (terms || []).map((w) => w.toLowerCase()).filter(Boolean);
  if (!q.length) return [source];
  const low = source.toLowerCase();
  if (low.length !== source.length) return [source];
  const out = [];
  let i = 0;
  while (i < source.length) {
    let at = -1, len = 0;
    for (const w of q) {
      const p = low.indexOf(w, i);
      if (p >= 0 && (at < 0 || p < at || (p === at && w.length > len))) { at = p; len = w.length; }
    }
    if (at < 0) break;
    if (at > i) out.push(source.slice(i, at));
    out.push(h('mark', {}, source.slice(at, at + len)));
    i = at + len;
  }
  if (i < source.length) out.push(source.slice(i));
  return out;
}
