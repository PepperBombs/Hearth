import { h, icon } from './dom.js';
import { iconBtn } from './ui.js';

// There is no backend for Spaces yet. The page says so and shows no made-up rooms.
export function leaveSpaces() {}
export function renderSpaces(view, ctx) {
  view.append(
    h('div', { class: 'head' }, iconBtn('menu', 'Open menu', ctx.openDrawer, { class: 'icon hand' }), h('h1', { tabindex: -1 }, 'Spaces'), h('span', { class: 'badge warn' }, 'Not available yet')),
    h('div', { class: 'scroll' }, h('div', { class: 'spaces-empty' },
      h('section', { class: 'card' }, h('h2', {}, 'Spaces isn’t available yet'),
        h('p', {}, 'Later you’ll be able to open a separate room here for each thing in your life, such as gardening, cooking or a project. So far there is only a design demo, so this page is empty and shows no made-up rooms.')),
      h('section', { class: 'card' }, h('h2', {}, 'What works now'),
        h('div', { class: 'spaces-links' }, h('a', { class: 'btn go1', href: '#/data' }, icon('data', 's'), 'My Data'), h('a', { class: 'btn', href: '#/chat' }, icon('chat', 's'), 'Chat with Ember'))))),
  );
}
