import { $, count, h, icon } from './dom.js';
import { ApiError, abandonReads, errorText, getSession, getStatus, hasToken, login, logout, waitingProposals, whenCoreIsSilent, whenSignedOut } from './api.js';
import { button, dismissSheet, ends, say, sheet, shutSheet, toast } from './ui.js';
import { countsProposals, discardEdit, hasUnsavedEdit, layoutData, leaveData, renderData, resetData, routeData, statusData, waitingData } from './data.js';
import { renderSpaces, leaveSpaces } from './spaces.js';
import { renderChat, leaveChat, resetChat, routeChat, statusChat } from './chat.js';

const THEME_KEY = 'hearth-ui-theme';
const appEl = $('#app');
const pageEl = $('#page');
const viewEl = $('#view');
const sideEl = $('#side');
const pillEl = $('#pill');
const noticeEl = $('#notice');
const sheetEl = $('#sheet');
const phone = matchMedia('(max-width: 759px)');
const darkOS = matchMedia('(prefers-color-scheme: dark)');
const PAGES = {
  data: { title: 'My Data', render: renderData, leave: leaveData, route: routeData, status: statusData, layout: layoutData, waiting: waitingData },
  chat: { title: 'Chat', render: renderChat, leave: leaveChat, route: routeChat, status: statusChat },
  spaces: { title: 'Spaces', render: renderSpaces, leave: leaveSpaces },
};

const state = { theme: loadTheme(), signedIn: false, fixture: false, status: null, online: navigator.onLine !== false, route: null, waiting: 0 };
let shown = ''; // the page on screen; empty while signed out
let drawer = false;
let timer = null;
let asking = false;

function loadTheme() {
  try {
    const t = localStorage.getItem(THEME_KEY);
    return ['auto', 'light', 'dark'].includes(t) ? t : 'auto';
  } catch { return 'auto'; }
}
function saveTheme(t) {
  state.theme = t;
  try { localStorage.setItem(THEME_KEY, t); } catch { /* preference only */ }
  applyTheme();
}
function applyTheme() {
  const theme = state.theme === 'auto' ? (darkOS.matches ? 'dark' : 'light') : state.theme;
  document.documentElement.dataset.theme = theme;
  const meta = $('meta[name=theme-color]');
  if (meta) meta.setAttribute('content', theme === 'dark' ? '#17181B' : '#FFFFFF');
}

// #/data, #/data/proposals (that list), #/data/<id> and #/data/<id>/<version>
function parseRoute() {
  const [at, raw, version] = location.hash.replace(/^#\/?/, '').split('/');
  let id = null;
  try { id = raw ? decodeURIComponent(raw) : null; } catch { /* unreadable address: open the page itself */ }
  if (at === 'data' && raw === 'proposals') return { at, id: null, version: null, list: 'proposal' };
  return PAGES[at] ? { at, id, version: /^[1-9]\d{0,8}$/.test(version || '') ? Number(version) : null } : { at: 'data', id: null, version: null };
}

function nav(hash) {
  if (location.hash !== hash) history.pushState({ inside: true }, '', hash);
  render(true);
}

const ctx = {
  get route() { return state.route; },
  get status() { return state.status; },
  get online() { return state.online; },
  isPhone: () => phone.matches,
  get waiting() { return state.waiting; },
  nav, refreshStatus, openDrawer, toast, checkWaiting, setWaiting,
};

/* ---------- shell ---------- */
const LINKS = [['chat', 'Chat'], ['data', 'My Data'], ['spaces', 'Spaces']];
function renderShell() {
  const at = state.route.at;
  const rail = !phone.matches && innerWidth < 1100;
  appEl.classList.toggle('rail', rail);
  sideEl.replaceChildren(
    h('div', { class: 'brand' }, h('span', {}, 'Hearth')),
    ...LINKS.map(([k, name]) => h('a', { class: 'go', href: `#/${k}`, title: rail ? name : null, 'aria-label': name, 'aria-current': at === k ? 'page' : null }, icon(k), h('span', { class: 'cut' }, name), k === 'spaces' && h('small', { class: 'tag' }, 'Not yet'))),
    waitingLink(rail),
    h('div', { class: 'push' }),
    healthLine(),
    h('button', { class: 'go', type: 'button', 'aria-label': 'Settings', title: rail ? 'Settings' : null, onclick: openSettings }, icon('gear'), h('span', { class: 'cut' }, 'Settings')),
  );
  pillEl.replaceChildren(...[...LINKS.map(([k, name]) => h('a', { href: `#/${k}`, 'aria-current': at === k ? 'page' : null, 'aria-label': name }, icon(k), h('span', { 'aria-hidden': 'true' }, name))), waitingLink(true)].filter(Boolean));
  sideEl.inert = phone.matches && !drawer;
  pageEl.inert = phone.matches && drawer;
  $('#scrim').hidden = !drawer;
}

// Proposals that wait can be seen and opened from every page.
const WAITING = '#/data/proposals';
function waitingLink(short) {
  const n = state.waiting;
  const name = `${count(n, 'proposal')} waiting for you`;
  return n > 0 && h('a', { class: 'go waits', href: WAITING, 'aria-label': name, title: short ? name : null }, icon('proposal'), !short && h('span', { class: 'cut' }, 'Proposals'), h('b', { class: 'num', 'aria-hidden': 'true' }, n > 99 ? '99+' : n));
}
function setWaiting(n) {
  look++; // an older answer still under way does not count any more
  due = counting = false;
  if (n === state.waiting) return;
  if (n > state.waiting && shown) say(`${count(n, 'proposal')} waiting for you`);
  state.waiting = n;
  const at = document.activeElement?.getAttribute?.('href');
  const nav = [sideEl, pillEl].find((e) => e.contains(document.activeElement));
  renderShell();
  if (nav && at) $(`a[href="${at}"]`, nav)?.focus({ preventScroll: true });
  PAGES[shown]?.waiting?.();
}
// Each look is an entry in the activity, so nothing here repeats by itself. The number is read once
// after signing in and after each decision; opening or reloading the list of proposals counts too.
let due = true; // a look that was called for has not succeeded yet
let counting = false;
let look = 0;
async function checkWaiting() {
  due = true;
  if (!state.signedIn || state.status?.core.available === false) return;
  const mine = ++look;
  counting = true;
  try {
    const all = await waitingProposals(true);
    if (mine === look && state.signedIn) setWaiting(all.length);
  } catch { /* the number stays as it was; the page itself says what does not work */ }
  if (mine === look) counting = false;
}
const catchUp = () => { if (due && !counting && !countsProposals()) checkWaiting(); };

// One sentence about what works right now.
function health() {
  const s = state.status;
  if (!state.online) return ['bad', 'You’re offline'];
  if (!s) return ['', 'Checking status'];
  if (s.lost) return ['bad', 'Can’t reach Hearth'];
  if (s.core.available === false) return ['bad', 'Data service isn’t responding'];
  if (s.ember.available === false) return ['warn', 'Ember isn’t running'];
  if (s.model.state === 'loading') return ['warn', 'Model is loading'];
  if (s.model.available === false) return ['warn', 'Model unavailable'];
  return ['ok', 'Everything works'];
}
function healthLine() {
  const [cls, text] = health();
  return h('p', { class: 'label health', title: text }, h('span', { class: `status-dot ${cls}` }), h('span', { class: 'cut' }, text));
}

function renderNotice() {
  $('#fixture').hidden = !state.fixture;
  const [cls, text] = health();
  const show = state.signedIn && cls === 'bad';
  noticeEl.hidden = !show;
  if (show) {
    noticeEl.className = 'notice bad';
    noticeEl.replaceChildren(icon('offline'), h('span', {}, `${text}. ${state.status?.lost || !state.online ? 'You can still read what is open, but you can’t save or approve anything.' : 'Memories and sharing don’t work for now.'}`), h('button', { type: 'button', onclick: refreshStatus }, 'Check again'));
  }
}

function openDrawer() {
  drawer = true;
  appEl.classList.add('drawer');
  renderShell();
  $('a', sideEl)?.focus({ preventScroll: true });
}
function closeDrawer() {
  if (!drawer) return;
  drawer = false;
  appEl.classList.remove('drawer');
  renderShell();
  $('.hand', viewEl)?.focus({ preventScroll: true });
}

/* ---------- status ---------- */
async function refreshStatus() {
  if (!state.signedIn || asking) return;
  asking = true;
  const silent = state.status?.core.available === false;
  try {
    state.status = await getStatus();
    state.fixture = state.status.dev_fixture;
  } catch (e) {
    if (e instanceof ApiError && e.code === 'unauthenticated') return;
    const off = { state: 'unknown', available: null };
    state.status = { lost: true, core: { state: 'unavailable', available: false }, ember: off, model: off };
  } finally { asking = false; }
  if (!state.signedIn) return;
  const line = $('.health', sideEl);
  if (line) line.replaceWith(healthLine());
  renderNotice();
  PAGES[shown]?.status?.();
  if (silent && state.status.core.available) catchUp();
}

/* ---------- signing in ---------- */
function clearPage() {
  clearInterval(timer);
  state.signedIn = false;
  state.status = null;
  state.waiting = 0;
  look++;
  due = true;
  counting = false;
  shown = '';
  drawer = false;
  appEl.classList.remove('drawer');
  resetData();
  resetChat();
  shutSheet();
  $('.toast')?.remove();
  sheetEl.replaceChildren();
  sideEl.replaceChildren();
  pillEl.replaceChildren();
  pageEl.inert = false;
  $('#scrim').hidden = true;
  document.body.classList.add('login-mode');
  document.title = 'Sign in - Hearth';
  viewEl.className = 'view';
  renderNotice();
}

function signIn() {
  state.signedIn = true;
  document.body.classList.remove('login-mode');
  timer = setInterval(() => { if (document.visibilityState === 'visible') refreshStatus(); }, 15000);
  render();
  refreshStatus();
}

function renderLogin(message = '') {
  clearPage();
  const input = h('input', { id: 'login-code', type: 'text', autocomplete: 'off', autocapitalize: 'characters', autocorrect: 'off', spellcheck: 'false', placeholder: 'XXXX-XXXX-XXXX-XXXX-XXXX', 'aria-describedby': 'login-error', maxlength: 60 });
  const err = h('p', { class: 'err', id: 'login-error', role: 'alert' }, message);
  const submit = h('button', { class: 'btn go1', type: 'submit' }, 'Sign in');
  viewEl.replaceChildren(h('div', { class: 'login-wrap' }, h('form', {
    class: 'login-card', onsubmit: async (e) => {
      e.preventDefault();
      const code = input.value.trim();
      if (!code) { err.textContent = 'Enter the sign-in code.'; input.focus(); return; }
      input.value = '';
      err.textContent = '';
      submit.disabled = true;
      submit.textContent = 'Signing in…';
      try {
        const session = await login(code);
        state.fixture = session.devFixture;
        if (!session.authenticated) throw new ApiError('invalid_response');
        signIn();
      } catch (e2) {
        err.textContent = errorText(e2);
        submit.disabled = false;
        submit.textContent = 'Sign in';
        input.focus();
      }
    },
  },
  h('h1', { class: 'brand' }, 'Hearth'),
  h('p', {}, 'Enter the sign-in code shown in the terminal when Hearth started. It works once, within 10 minutes.'),
  h('label', { class: 'field' }, 'Sign-in code', input), err, submit,
  h('p', { class: 'tip' }, 'Refreshing this page keeps you signed in. A new tab needs a new code.'))));
  input.focus();
}

function renderUnreachable(e) {
  clearPage();
  viewEl.replaceChildren(h('div', { class: 'login-wrap' }, h('div', { class: 'login-card' }, h('h1', { class: 'brand' }, 'Hearth'),
    h('p', { role: 'alert' }, errorText(e)), button('Try again', boot, 'go1'))));
}

// So that the page does not say that all is well next to an error. Not again at once, because a
// core that is well after all makes the page load again.
let doubted = 0;
whenCoreIsSilent(() => {
  if (state.status?.core.available === false || Date.now() - doubted < 10000) return;
  doubted = Date.now();
  refreshStatus();
});
whenSignedOut(() => renderLogin('You’ve been signed out. Enter a new sign-in code.'));

/* ---------- pages ---------- */
function render(chosen = false) {
  if (!state.signedIn) return;
  closeDrawer();
  if (sheetEl.open) shutSheet();
  if (!/^#\/(data|chat|spaces)(\/|$)/.test(location.hash)) history.replaceState({}, '', '#/data');
  state.route = parseRoute();
  const { at, id, version, list } = state.route;
  const page = PAGES[at];
  document.title = `${page.title} - Hearth`;
  renderShell();
  renderNotice();
  if (shown === at) { page.route?.(id, version, list, chosen); return; }
  PAGES[shown]?.leave();
  abandonReads();
  shown = at;
  viewEl.className = 'view';
  viewEl.replaceChildren();
  page.render(viewEl, ctx);
  catchUp();
}

// Same-page moves keep the draft in place; anything that would drop it asks first.
function guarded(then) {
  if (!hasUnsavedEdit()) { then(); return; }
  sheet('Your changes aren’t saved', h('p', {}, 'If you leave now, you’ll lose what you just changed.'), ends(button('Keep editing', shutSheet), button('Discard changes', () => { discardEdit(); shutSheet(); then(); }, 'danger')));
}

function openSettings() {
  closeDrawer();
  const s = state.status;
  const names = { ok: 'Working', unavailable: 'Not running', silent: 'Not responding', loading: 'Loading', missing: 'No model file', unknown: 'Unknown' };
  const row = (name, v, more) => h('div', { class: 'settings-row' }, h('span', { class: `status-dot ${v?.available ? 'ok' : v?.available === false ? 'bad' : ''}` }),
    h('span', { class: 'grow' }, name, h('small', {}, [v ? names[v.state] || v.state : 'Checking', more].filter(Boolean).join(', '))));
  sheet('Settings',
    h('fieldset', { class: 'seg' }, h('legend', { class: 'sr' }, 'Appearance'), [['auto', 'System'], ['light', 'Light'], ['dark', 'Dark']].map(([k, label]) => h('label', {}, h('input', { type: 'radio', name: 'theme', value: k, checked: state.theme === k, onchange: () => saveTheme(k) }), label))),
    h('div', { class: 'settings-list' },
      row('Data service (memories and sharing)', s?.core && s.core.state === 'unavailable' ? { ...s.core, state: 'silent' } : s?.core, s?.core.isolated === true ? 'agents are isolated from each other' : s?.core.isolated === false ? 'warning: agents are not isolated from each other' : ''),
      row('Ember', s?.ember), row('Model on this computer', s?.model, s?.model.name)),
    h('p', { class: 'tip' }, 'Signing out signs out every open Hearth tab.'),
    ends(button('Sign out', async () => {
      shutSheet();
      try { await logout(); renderLogin(); } catch (e) {
        if (!(e instanceof ApiError && e.code === 'unauthenticated')) renderLogin('This tab is signed out, but Hearth didn’t confirm it. Other tabs may still be signed in.');
      }
    }, 'danger'), button('Close', shutSheet)));
}

/* ---------- start ---------- */
async function boot() {
  const had = hasToken();
  try {
    const session = await getSession();
    state.fixture = session.devFixture;
    if (session.authenticated) signIn();
    else renderLogin(had ? 'You’ve been signed out. Enter a new sign-in code.' : '');
  } catch (e) {
    renderUnreachable(e); // the token is kept: the session may still be valid
  }
}

applyTheme();
$('#scrim').addEventListener('click', closeDrawer);
sheetEl.addEventListener('cancel', (e) => { e.preventDefault(); dismissSheet(); });
sheetEl.addEventListener('click', (e) => {
  if (e.target !== sheetEl) return;
  const r = sheetEl.getBoundingClientRect();
  if (e.clientY < r.top || e.clientY > r.bottom || e.clientX < r.left || e.clientX > r.right) dismissSheet();
});
document.addEventListener('click', (e) => {
  const a = e.target.closest?.('a[href^="#/"]');
  if (!a || e.ctrlKey || e.metaKey || e.shiftKey || e.button) return;
  e.preventDefault();
  guarded(() => nav(a.getAttribute('href')));
});
let address = location.hash; // where an unsaved edit belongs
addEventListener('popstate', () => {
  if (state.signedIn && hasUnsavedEdit()) {
    history.pushState({ inside: true }, '', address);
    guarded(() => history.back());
  } else render();
});
document.addEventListener('input', () => { address = location.hash; }, true);
addEventListener('beforeunload', (e) => { if (hasUnsavedEdit()) e.preventDefault(); });
for (const kind of ['online', 'offline']) addEventListener(kind, () => { state.online = kind === 'online'; renderNotice(); PAGES[shown]?.status?.(); refreshStatus(); });
// On a phone the keyboard needs the room of the bottom bar.
for (const kind of ['focusin', 'focusout']) document.addEventListener(kind, (e) => { if (e.target.id === 'chat-input') appEl.classList.toggle('typing', kind === 'focusin' && phone.matches); });
darkOS.addEventListener('change', applyTheme);
addEventListener('resize', () => { if (state.signedIn) appEl.classList.toggle('rail', !phone.matches && innerWidth < 1100); });
phone.addEventListener('change', () => { if (state.signedIn) { closeDrawer(); renderShell(); PAGES[shown]?.layout?.(); } });
addEventListener('keydown', (e) => { if (e.key === 'Escape' && !sheetEl.open && !e.isComposing) closeDrawer(); });
boot();
