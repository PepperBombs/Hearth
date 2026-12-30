import { $, h, icon } from './dom.js';

let onDismiss = null;
let toastTimer = null;

// The page has one dialog. Focus returns to the opener natively when it closes.
export function sheet(title, ...body) {
  const d = $('#sheet');
  if (d.open) d.close();
  onDismiss = null;
  d.className = '';
  d.textContent = '';
  d.setAttribute('aria-label', title);
  d.append(h('div', { class: 'sheet' }, h('h2', { tabindex: -1 }, title), body));
  d.showModal();
  d.scrollTop = 0;
  $('h2', d).focus({ preventScroll: true });
  return d;
}

// Runs instead of closing when the owner presses Escape or taps outside.
export function whenDismissed(run) { onDismiss = run; }
export function dismissSheet() {
  if (onDismiss) onDismiss();
  else shutSheet();
}

export function shutSheet() {
  onDismiss = null;
  const d = $('#sheet');
  if (d.open) d.close();
  d.replaceChildren(); // nothing read stays behind in a closed dialog
}

export function say(text) {
  const a = $('#live');
  if (!a) return;
  a.textContent = '';
  setTimeout(() => { a.textContent = text; }, 30);
}

export function toast(text, action) {
  const old = $('.toast');
  if (old) old.remove();
  clearTimeout(toastTimer);
  const box = $('#page') || document.body;
  const t = h('div', { class: 'toast', role: 'status' }, h('span', {}, text), action && h('button', { onclick: () => { t.remove(); action(); } }, 'Undo'));
  const arm = () => {
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.remove(), action ? 8000 : 4000);
  };
  for (const e of ['pointerenter', 'focusin']) t.addEventListener(e, () => clearTimeout(toastTimer));
  for (const e of ['pointerleave', 'focusout']) t.addEventListener(e, arm);
  box.append(t);
  say(text);
  arm();
}

export function iconBtn(name, label, run, attrs = {}) {
  return h('button', { class: 'icon', 'aria-label': label, title: label, onclick: run, ...attrs }, icon(name));
}

export const button = (label, run, cls = '', attrs = {}) => h('button', { class: `btn ${cls}`, type: 'button', onclick: run, ...attrs }, label);
export const ends = (...kids) => h('div', { class: 'ends' }, kids);
export const alertBox = (text, ...actions) => h('div', { class: 'chat-error', role: 'alert' }, h('span', { class: 'grow' }, text), actions);

export function errorPanel({ title, detail, code, retry, offline }) {
  return h('div', { class: 'blank error-state', role: 'alert' },
    icon(offline ? 'offline' : 'ask'),
    h('div', {},
      h('strong', {}, title),
      detail && h('p', {}, detail),
      code && h('p', { class: 'code' }, code)),
    retry && h('button', { class: 'btn go1', onclick: retry }, icon('retry', 's'), 'Try again'));
}

export function loadingPanel(text = 'Loading…') {
  return h('div', { class: 'blank loading-state', role: 'status' }, h('div', { class: 'wait', 'aria-hidden': 'true' }, h('i'), h('i'), h('i')), h('p', {}, text));
}
