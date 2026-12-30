// The small pieces every page is built from.

export const $ = (selector, inside = document) => inside.querySelector(selector);
export const go = (name, company) => dispatchEvent(new CustomEvent('go', { detail: { name, company } }));

export async function api(path, body) {
  let r;
  try {
    // An update still arrives when you close the page right after typing.
    r = await fetch('/api/' + path, body && { method: 'POST', headers: { 'Content-Type': 'application/json' }, body: JSON.stringify(body), keepalive: path === 'update' });
  } catch {
    throw new Error('Job Finder is not running. Start it again with ./start.sh');
  }
  const d = await r.json();
  if (!r.ok) throw new Error(d.error);
  return d;
}

// Text always goes in as text, never as HTML: much of it comes from other people's job ads.
export function h(tag, props, ...kids) {
  const el = document.createElement(tag);
  for (const [k, v] of Object.entries(props ?? {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k === 'class') el.className = v;
    else if (k in el) el[k] = v;
    else el.setAttribute(k, v);
  }
  el.append(...real(kids));
  return el;
}
const real = (kids) => kids.flat(9).filter((x) => x !== null && x !== undefined && x !== false);
export const fill = (el, ...kids) => { el.replaceChildren(...real(kids)); return el; };

const SHAPES = {
  pipeline: '<rect x="2" y="2" width="5" height="5" rx="1.4"/><rect x="9" y="2" width="5" height="5" rx="1.4"/><rect x="2" y="9" width="5" height="5" rx="1.4"/><rect x="9" y="9" width="5" height="5" rx="1.4"/>',
  find: '<circle cx="7" cy="7" r="4.6"/><path d="m10.5 10.5 3.3 3.3"/>',
  person: '<circle cx="8" cy="5" r="2.7"/><path d="M2.8 14c.4-3 2.5-4.6 5.2-4.6s4.8 1.6 5.2 4.6"/>',
  people: '<circle cx="6" cy="5.3" r="2.4"/><path d="M1.7 13.5c.3-2.7 2.1-4.1 4.3-4.1s4 1.4 4.3 4.1M10.6 3.2a2.3 2.3 0 0 1 0 4.2M11.9 9.8c1.3.6 2.1 1.8 2.4 3.7"/>',
  settings: '<path d="M2 5h6.2M11.8 5H14M2 11h2.2M7.8 11H14"/><circle cx="10" cy="5" r="1.8"/><circle cx="6" cy="11" r="1.8"/>',
  side: '<rect x="2" y="2.5" width="12" height="11" rx="2.4"/><path d="M6.3 2.5v11"/>',
  company: '<path d="M3 14V3.3c0-.5.3-.8.8-.8h4.4c.5 0 .8.3.8.8V14M9 6.5h3.2c.5 0 .8.3.8.8V14M1.8 14h12.4M5 5.5h2M5 8h2M5 10.5h2"/>',
  stage: '<path d="M3.5 14V2.5M3.5 3h8.7l-1.7 2.8 1.7 2.8H3.5"/>',
  fit: '<circle cx="8" cy="8" r="6"/><circle cx="8" cy="8" r="2.6"/>',
  next: '<path d="M2.5 8h11M9.5 4l4 4-4 4"/>',
  clock: '<circle cx="8" cy="8" r="6"/><path d="M8 4.8V8l2 1.5"/>',
  close: '<path d="m3.5 3.5 9 9M12.5 3.5l-9 9"/>',
  up: '<path d="M3.5 10 8 5.5l4.5 4.5"/>', down: '<path d="M3.5 6 8 10.5 12.5 6"/>', right: '<path d="M6 3.5 10.5 8 6 12.5"/>',
  plus: '<path d="M8 3v10M3 8h10"/>', minus: '<path d="M3 8h10"/>',
  again: '<path d="M13.3 9.2A5.5 5.5 0 1 1 12 4.2M12.4 1.8v2.7H9.7"/>',
  mail: '<rect x="2" y="3.5" width="12" height="9" rx="1.9"/><path d="m2.6 5 5.4 3.9L13.4 5"/>',
  copy: '<rect x="5.5" y="5.5" width="8" height="8" rx="1.9"/><path d="M3.8 10.5c-.8 0-1.3-.6-1.3-1.3V3.8c0-.8.5-1.3 1.3-1.3h5.4c.7 0 1.3.5 1.3 1.3"/>',
  out: '<path d="M5 11l6-6M6.2 5H11v4.8"/>',
  check: '<path d="m3.5 8.5 3 3 6-7"/>',
  file: '<path d="M4 2.5h5L12.5 6v7c0 .3-.2.5-.5.5H4c-.3 0-.5-.2-.5-.5V3c0-.3.2-.5.5-.5ZM9 2.5V6h3.5M5.8 9h4.4M5.8 11.2h3"/>',
  spark: '<path d="M8 2.2 9.6 6.4 13.8 8 9.6 9.6 8 13.8 6.4 9.6 2.2 8l4.2-1.6Z"/>',
  send: '<path d="M14 2 7 9M14 2 9.7 14 7 9 2 6.3Z"/>',
  quote: '<path d="M6.5 4.5C4.3 5.2 3 6.9 3 9.2V11h3.5V7.8H4.8M13 4.5c-2.2.7-3.5 2.4-3.5 4.7V11H13V7.8h-1.7"/>',
  help: '<circle cx="8" cy="8" r="6"/><path d="M6.3 6.4c.1-1 .8-1.6 1.8-1.6s1.7.6 1.7 1.5c0 1.2-1.7 1.3-1.7 2.5M8 11.2v.1"/>',
  key: '<circle cx="5.2" cy="10.8" r="2.7"/><path d="m7.2 8.8 6-6M11 5l1.8 1.8"/>',
};
export function icon(name, size = 16) {
  const t = document.createElement('template');
  t.innerHTML = `<svg width="${size}" height="${size}" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true">${SHAPES[name]}</svg>`;
  return t.content.firstChild;
}

export const outside = (href, ...kids) => h('a', { href, target: '_blank', rel: 'noopener noreferrer', class: 'link' }, ...kids);
export const iconButton = (name, label, onclick, props) => h('button', { type: 'button', class: 'icon', title: label, 'aria-label': label, onclick, ...props }, icon(name));
export const spinner = (text) => h('div', { class: 'busy', role: 'status' }, h('span', { class: 'spin' }), text);

export function ago(at) {
  const minutes = (Date.now() - new Date(at)) / 60000;
  if (minutes < 1) return 'now';
  if (minutes < 60) return `${Math.floor(minutes)}m ago`;
  if (minutes < 60 * 24) return `${Math.floor(minutes / 60)}h ago`;
  return minutes < 60 * 24 * 30 ? `${Math.floor(minutes / 60 / 24)}d ago` : day(at);
}
/** The year is only left out when it is this one. Only then the list has room for the weekday. */
const date = (at, more) => new Date(at).toLocaleDateString('en-GB', { day: 'numeric', month: 'short', ...(at.startsWith(new Date().getFullYear()) ? more : { year: 'numeric' }) });
export const day = (at, year) => date(at.length === 10 ? at + 'T00:00' : at, year && { year: 'numeric' });
const local = (d) => new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);  // as a date field writes it: 2026-05-04T08:00
export const rightNow = () => local(new Date());
export const inDays = (n) => { const d = new Date(); d.setDate(d.getDate() + n); return local(d).slice(0, 10); };
/** "Mon 4 May, 8:00 AM", or "tomorrow, 8:00 AM" when it need not be exact. */
export const moment = (at, exact) => `${(!exact && { [inDays(0)]: 'today', [inDays(1)]: 'tomorrow' }[at.slice(0, 10)]) || date(at, { weekday: 'short' })}, ${new Date(at).toLocaleTimeString('en-US', { hour: 'numeric', minute: '2-digit' })}`;

export function toast(text, { bad, label, act } = {}) {
  const box = h('div', { class: bad && 'bad' }, text, label && h('button', { type: 'button', onclick() { box.remove(); act(); } }, label));
  $('#toast').append(box);
  setTimeout(() => box.remove(), bad || label ? 8000 : 3500);
}
// For a click that asks the server something: shows what went wrong instead of losing it.
export const attempt = (work) => async (...args) => { try { return await work(...args); } catch (e) { toast(e.message, { bad: true }); } };

export function menu(button, items, note) {
  const words = (text) => ' ' + text.toLowerCase().replace(/[-(]/g, ' ').trim();
  const find = items.length > 20 && h('input', { type: 'search', placeholder: 'Type to find', 'aria-label': 'Type to find', oninput() { for (const b of box.querySelectorAll('button')) b.hidden = !words(b.textContent).includes(words(find.value)); } });
  const box = h('div', { class: 'menu', popover: 'auto', role: find ? 'dialog' : 'menu', 'aria-label': find && button.textContent }, find, items.map((i) => i === '-' ? h('hr')
    : h('button', { type: 'button', role: !find && 'menuitem', onclick() { box.hidePopover(); i.act(); } }, i.dot && h('span', { class: 'dot ' + i.dot }), i.below ? h('span', { class: 'two' }, i.label, h('small', null, i.below)) : i.label, i.hint && h('small', null, i.hint), i.on && icon('check', 14))), note && h('p', { onclick(e) { if (e.target.closest('button')) box.hidePopover(); } }, note));
  document.body.append(box);
  box.addEventListener('toggle', (e) => { if (e.newState === 'closed') { box.remove(); button.focus(); } });
  box.addEventListener('keydown', (e) => {
    const all = [...box.querySelectorAll('button:not([hidden])')], at = all.indexOf(document.activeElement);
    if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); e.stopPropagation(); all.at((at + (e.key === 'ArrowDown' ? 1 : at < 0 ? 0 : -1)) % all.length)?.focus(); }
    if (e.key === 'Enter' && find && at < 0 && find.value.trim()) { e.preventDefault(); all[0]?.click(); }  // else the same key press opens it again
  });
  box.showPopover();
  const b = button.getBoundingClientRect(), m = box.getBoundingClientRect();
  box.style.left = Math.max(8, Math.min(b.left, innerWidth - m.width - 8)) + 'px';
  box.style.top = (b.bottom + m.height + 6 > innerHeight ? Math.max(8, b.top - m.height - 4) : b.bottom + 4) + 'px';
  if (find) Object.assign(box.style, { width: m.width + 'px', height: m.height + 'px' });  // so that it stays put while you type
  (find || $('button', box)).focus();
}

export const field = (label, name, { rows, options, hint, ...props } = {}) => h('label', { class: 'field' }, label,
  options ? h('select', { name, ...props }, options.map(([value, text]) => h('option', { value, selected: value === props.value }, text)))
    : rows ? h('textarea', { name, rows, ...props }) : h('input', { name, ...props }), hint && h('small', null, hint));

// A small window with a form. `save` gets the values; when it throws, the message shows and the window stays open.
export function dialog({ title, hint, fields = [], button = 'Save', save }) {
  const error = h('p', { class: 'error', role: 'alert', hidden: true }), main = h('button', { class: 'main' }, button);
  const form = h('form', {
    async onsubmit(e) {
      e.preventDefault(); main.disabled = true; error.hidden = true;
      try { await save(Object.fromEntries(new FormData(form))); box.close(); } catch (x) { error.textContent = x.message; error.hidden = false; }
      main.disabled = false;
    },
  }, fields, error, h('footer', null, h('button', { type: 'button', class: 'ghost', onclick: () => box.close() }, 'Cancel'), main));
  const box = h('dialog', { 'aria-label': title, onclose() { box.remove(); } }, iconButton('close', 'Close', () => box.close(), { class: 'icon close' }), h('h2', null, title), hint && h('p', null, hint), form);
  let down;  // close on a click beside the window, but not when text was selected from inside to outside
  box.onpointerdown = (e) => { down = e.target; };
  box.onclick = (e) => { if (e.target === box && down === box) { const r = box.getBoundingClientRect(); if (e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom) box.close(); } };
  document.body.append(box);
  box.showModal();
  $('input, textarea, select', form)?.focus();
  return box;
}

export function grows(area) {
  const fit = () => { area.style.height = 'auto'; area.style.height = area.scrollHeight + 'px'; };
  area.addEventListener('input', fit);
  requestAnimationFrame(fit);
  return Object.assign(area, { fit });
}

/** A research paper: the link to it, what this person did on it, and a copy that is free to read. */
export const paper = ({ title, url, pdf, date, role }) => h('div', { class: 'paper' }, outside(url, title, icon('out', 12)),
  role && h('p', null, `${role[0].toUpperCase()}${role.slice(1)}, ${date.slice(0, 4)}`, pdf && [' · ', outside(pdf, 'Free PDF')]));

export async function copy(text) {
  await navigator.clipboard.writeText(text);
  toast('Copied');
}

export const initial = (name) => (name.match(/[\p{L}\p{N}]/u)?.[0] ?? '?').toUpperCase();
