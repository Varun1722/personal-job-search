// The dashboard: every application in one list, and a panel with everything about the one that is open.
import { $, ago, api, attempt, dialog, field, go, h, icon, iconButton, initial, menu, moment, toast } from './ui.js';
import { S, begin, refresh } from './state.js';
import { drawEntry } from './entry.js';

export const COLOR = { Found: 'orange', 'To apply': 'yellow', Applied: 'blue', Contacted: 'purple', Replied: 'green', Interview: 'pink', Offer: 'green', 'No answer': 'gray', Rejected: 'red', 'Not interested': 'gray' };
const GROUPS = [['needs', 'Needs you', 'green'], ['scheduled', 'Scheduled', 'purple'], ['talking', 'Talking', 'green'], ['new', 'New', 'orange'], ['apply', 'To apply', 'yellow'], ['waiting', 'Waiting', 'blue'], ['closed', 'Closed', 'gray']];
const URGENT = ['answer', 'missed', 'interview', 'offer', 'contact', 'follow', 'send', 'remind'];
const COLUMNS = [['company', 'company', 'Company'], ['stage', 'stage', 'Stage'], ['contact', 'person', 'Contact'], ['fit', 'fit', 'Fit'], ['next', 'next', 'Next'], ['updated', 'clock', 'Updated']];
const SHORT = 12;

const view = { tab: 'All', words: '', open: null, folded: new Set(JSON.parse(localStorage.folded ?? '["closed"]')), whole: new Set(), picked: new Set() };
const working = new Map();  // entry -> what is being done for it right now
const unsaved = new Set();  // typed text that still has to be saved
let main, shown = [];

export const row = (id) => S.rows.find((r) => r.id === id);
const bestFirst = (a, b) => (b.source === 'Added by you') - (a.source === 'Added by you') || (b.fit ?? -1) - (a.fit ?? -1) || (b.posted ?? '').localeCompare(a.posted ?? '');
export const readyOnes = () => S.rows.filter((r) => r.next.text === 'Ready to send').sort(bestFirst);
export const isWorking = (id) => working.get(id);

export function draw(into) {
  main = into;
  main.replaceChildren(h('section', { class: 'page' },
    h('header', { class: 'top' }, h('h1', null, 'Pipeline'), h('button', { type: 'button', class: 'ghost small search-age', title: 'Search the job sites again', onclick: attempt(searchAgain) }, icon('again', 14), h('span')),
      h('button', { type: 'button', class: 'plain', onclick: () => addCompany() }, icon('plus', 14), 'Add company')),
    h('div', { class: 'split' },
      h('div', { class: 'list' },
        h('div', { class: 'bar' }, h('div', { class: 'tabs', role: 'tablist', 'aria-label': 'Show' }),
          h('label', { class: 'search' }, icon('find'), h('input', { type: 'search', placeholder: 'Search', 'aria-label': 'Search the pipeline', value: view.words, oninput(e) { view.words = e.target.value; drawList(); } }), h('kbd', { 'aria-hidden': 'true' }, '/'))),
        h('div', { class: 'body' })),
      h('aside', { class: 'panel', 'aria-label': 'The open company', hidden: true }))));
  drawList();
}

export function changed(what) {
  drawTop();
  if (what === 'rows') {
    drawList();
    const now = view.open && row(view.open), panel = $('.panel', main);
    if (now && now.updated !== panel.dataset.updated && !unsaved.size && !panel.contains(document.activeElement)) show(view.open);
  }
  if (what === 'setup') drawList();
}

function drawTop() {
  const { active, what, last } = S.run, age = $('.search-age', main);
  age.disabled = active;
  age.lastChild.textContent = active && what === 'do_search' ? 'Searching' : last?.at ? `Searched ${ago(last.at)}` : 'Search now';
}
async function searchAgain() {
  if (!S.setup.form.roles.length) return document.querySelector('[data-go=find]').click();
  await begin('search', S.setup.form);
  toast('Searching. New jobs appear here when it is done, in 4 to 8 minutes.');
}

// ---------------- the list ----------------

function matching() {
  const words = view.words.toLowerCase().split(/\s+/).filter(Boolean);
  return S.rows.filter((r) => words.every((w) => `${r.company} ${r.role} ${r.contact.name ?? ''} ${r.contact.email ?? ''} ${r.location} ${r.source} ${r.stage}`.toLowerCase().includes(w)));
}

function drawList() {
  const rows = matching(), count = (stage) => rows.filter((r) => r.stage === stage).length, needs = rows.filter((r) => r.due).length;
  drawTop();
  const tabs = [['All', rows.length], ['Needs you', needs], ...[['Scheduled', rows.filter((r) => r.group === 'scheduled').length], ...S.setup.stages.map((s) => [s, count(s)])].filter(([s, n]) => n || s === view.tab)];
  $('.tabs', main).replaceChildren(...tabs.map(([name, n]) => h('button', { type: 'button', role: 'tab', 'aria-selected': String(name === view.tab), class: name === 'Needs you' && n && 'needs',
    onclick() { view.tab = name; view.picked.clear(); drawList(); $('.list', main).scrollTop = 0; } }, name, h('small', null, n))));

  const inTab = rows.filter((r) => view.tab === 'All' || (view.tab === 'Needs you' ? r.due : view.tab === 'Scheduled' ? r.group === 'scheduled' : r.stage === view.tab));
  const groups = ['All', 'Needs you', 'Scheduled'].includes(view.tab) ? GROUPS.map(([g, title, color]) => [g, title, color, inTab.filter((r) => r.group === g)]) : [['one', view.tab, COLOR[view.tab], inTab]];
  const focused = document.activeElement?.closest?.('tr.item')?.dataset.id;
  shown = [];
  const lines = groups.filter((g) => g[3].length).flatMap(([g, title, color, all]) => {
    all.sort((a, b) => (g === 'needs' && URGENT.indexOf(a.next.kind) - URGENT.indexOf(b.next.kind)) || (g === 'scheduled' && a.later.on.localeCompare(b.later.on)) || (g === 'waiting' ? b.updated.localeCompare(a.updated) : bestFirst(a, b)));
    const folded = view.folded.has(g) && !view.words && g !== 'one', some = folded ? [] : g === 'one' || view.whole.has(g) || all.length <= SHORT + 3 ? all : all.slice(0, SHORT);
    shown.push(...some.map((r) => r.id));
    return [h('tr', { class: 'group' }, h('td', null, h('button', { type: 'button', class: 'fold', 'aria-expanded': String(!folded), onclick() { view.folded[folded ? 'delete' : 'add'](g); localStorage.folded = JSON.stringify([...view.folded]); drawList(); } },
      icon('down', 13), h('span', { class: 'chip ' + color }, title), all.length))),
    ...some.map((r, i) => line(r, i === 0, i === some.length - 1)),
    some.length && some.length < all.length && h('tr', { class: 'more' }, h('td', null, h('button', { type: 'button', onclick() { view.whole.add(g); drawList(); } }, `Show all ${all.length}`)))];
  });
  $('.body', main).replaceChildren(lines.length ? h('table', { class: 'grid' + (view.picked.size ? ' picking' : '') },
    h('colgroup', null, COLUMNS.map(([c]) => h('col', { class: 'c-' + c }))),
    h('thead', null, h('tr', null, COLUMNS.map(([c, shape, label]) => h('th', { class: 'c-' + c, scope: 'col' }, h('span', null, icon(shape, 14), label))))),
    h('tbody', null, lines)) : nothing());
  if (focused) $(`tr[data-id="${focused}"] a`, main)?.focus({ preventScroll: true });
  drawBulk();
}

function nothing() {
  if (S.rows.length) return h('div', { class: 'none' }, h('h2', null, view.words ? 'Nothing found' : 'Nothing here'), h('p', null, view.words ? `No entry has “${view.words}”.` : 'Everything in this list is done.'));
  return h('div', { class: 'none' }, h('h2', null, 'Your applications go here'), h('p', null, 'Search the job sites, or add a company you already know.'),
    h('div', { class: 'row' }, h('a', { class: 'main', href: '/?page=find', 'data-go': 'find' }, 'Find jobs'), h('button', { type: 'button', class: 'plain', onclick: () => addCompany() }, 'Add company')),
    !S.setup.sync && h('p', { style: 'margin-top: 28px' }, 'Is your list on another computer? ', h('a', { class: 'link', href: '/?page=settings', 'data-go': 'settings' }, 'Connect Notion'), ' there and here, and it comes over.'));
}

// A job that came through a recruiter says so in the name of its company: "Acme (via Some Agency)".
const VIA = /\s*\(via ([^()]+)\)/, UNNAMED = 'Company not stated';
export const viaOf = (r) => r.company.match(VIA)?.[1] ?? '';
export const clientOf = (r) => r.company.replace(VIA, '').replace(UNNAMED, '').trim();

// A researcher goes by name: several can be at one university. So does the recruiter, as long as nobody says which company it is.
export const titleOf = (r) => (r.paper && r.contact.name) || (!clientOf(r) && viaOf(r) ? `Via ${viaOf(r)}` : r.company);

export function logoOf(r) {
  const box = h('span', { class: 'logo', 'aria-hidden': 'true' }, initial(titleOf(r)));
  if (r.site) { const img = h('img', { src: '/logo?site=' + r.site, alt: '', loading: 'lazy', referrerPolicy: 'no-referrer', onerror: () => img.remove() }); box.append(img); }
  return box;
}

export function fitBars(score) {
  if (score === null) return h('span', { class: 'soft' }, '–');
  return h('span', { class: 'fit' + (score >= 80 ? '' : score >= 55 ? ' mid' : ' low'), role: 'img', 'aria-label': `Fit ${score} of 100` }, h('span', null, [1, 2, 3, 4, 5].map((n) => h('i', { class: n <= Math.round(score / 20) && 'on' }))), score);
}

function line(r, first, last) {
  const doing = working.get(r.id), who = (!r.paper && r.contact.name) || r.contact.email, title = titleOf(r), about = r.paper?.title ?? (r.role || (r.recruiter ? 'Recruiter' : ''));
  return h('tr', { class: `item${first ? ' first' : ''}${last ? ' last' : ''}${r.id === view.open ? ' open' : ''}${view.picked.has(r.id) ? ' picked' : ''}`, 'data-id': r.id,
    onclick(e) { if (e.target.closest('.box') || e.metaKey || e.ctrlKey) return; e.preventDefault(); open(r.id); } },
  h('td', { class: 'c-company' }, h('div', { class: 'who' },
    h('span', { class: 'box' }, h('input', { type: 'checkbox', checked: view.picked.has(r.id), 'aria-label': 'Select ' + title, onclick: (e) => pick(r.id, e.shiftKey) }), logoOf(r)),
    h('a', { href: '/?company=' + r.id, title: [title, about].filter(Boolean).join(', ') }, h('b', { class: 'cut' }, title), h('span', { class: 'cut' }, about)))),
  h('td', { class: 'c-stage' }, h('span', { class: 'chip ' + COLOR[r.stage] }, r.stage)),
  h('td', { class: 'c-contact', title: who }, who ? [h('span', { class: 'face', 'aria-hidden': 'true' }, initial(who)), who] : h('span', { class: 'soft' }, '–')),
  h('td', { class: 'c-fit' }, fitBars(r.fit)),
  h('td', { class: 'c-next', title: r.next.text }, doing ? h('span', { class: 'busy small' }, h('span', { class: 'spin' }), 'Working') : r.due ? h('span', { class: 'chip ' + (r.next.kind === 'answer' ? 'green' : r.next.kind === 'missed' ? 'red' : 'orange') }, r.next.text.split(' at ')[0]) : r.later ? h('span', { class: 'at' }, icon('clock', 13), h('span', null, moment(r.later.on))) : r.next.text),
  h('td', { class: 'c-updated soft', title: new Date(r.updated).toLocaleString('en-GB') }, ago(r.updated)));
}

// ---------------- several at once ----------------

let lastPicked;
function pick(id, range) {
  const on = !view.picked.has(id), from = shown.indexOf(lastPicked), to = shown.indexOf(id);
  for (const x of range && from >= 0 ? shown.slice(Math.min(from, to), Math.max(from, to) + 1) : [id]) view.picked[on ? 'add' : 'delete'](x);
  lastPicked = id;
  drawList();
}
function drawBulk() {
  $('.bulk', main)?.remove();
  const ids = [...view.picked].filter(row);
  if (!ids.length) return;
  const done = (stage) => attempt(async () => { view.picked.clear(); await move(ids, stage); });
  main.append(h('div', { class: 'bulk', role: 'region', 'aria-label': 'Selected entries' }, `${ids.length} selected`,
    h('button', { type: 'button', class: 'ghost', onclick: (e) => menu(e.currentTarget, stages(null, (s) => done(s)())) }, 'Move to', icon('down', 12)),
    h('button', { type: 'button', class: 'ghost', onclick: done('Not interested') }, 'Not interested'),
    S.setup.tracker && h('button', { type: 'button', class: 'ghost', onclick: attempt(async () => { await begin('save', { ids }); view.picked.clear(); drawList(); }) }, 'Copy to my tracker'),
    h('button', { type: 'button', class: 'ghost', 'aria-label': 'Select none', onclick() { view.picked.clear(); drawList(); } }, icon('close', 13))));
}

const stages = (now, act) => S.setup.stages.flatMap((s) => [...(s === 'No answer' ? ['-'] : []), { label: s, dot: COLOR[s], on: s === now, act: () => act(s) }]);

// ---------------- the panel ----------------

export async function open(id, { keep, ...options } = {}) {
  await flush();
  view.open = id && row(id) ? id : null;
  if (!keep) history.replaceState(null, '', view.open ? '/?company=' + id : '/');
  for (const tr of main.querySelectorAll('tr.item')) tr.classList.toggle('open', tr.dataset.id === view.open);
  const panel = $('.panel', main);
  panel.hidden = !view.open;
  if (view.open) await show(id, options);
  else panel.replaceChildren();
}

async function show(id, options) {
  const r = await api('entry?id=' + id).catch((e) => toast(e.message, { bad: true })), panel = $('.panel', main);
  if (!r || view.open !== id || !panel) return;  // another one was opened in the meantime
  const at = shown.indexOf(id), top = panel.dataset.id === id ? $('.inside', panel)?.scrollTop : 0;
  panel.dataset.id = id;
  panel.dataset.updated = r.updated;
  const inside = h('div', { class: 'inside' }, drawEntry({ ...row(id), ...r }, options));
  panel.replaceChildren(h('header', null, iconButton('close', 'Close (Esc)', () => open(null)), h('span', { class: 'grow' }),
    iconButton('up', 'Previous (arrow up)', () => step(-1), { disabled: at <= 0 }), iconButton('down', 'Next (arrow down)', () => step(1), { disabled: at < 0 || at === shown.length - 1 }),
    h('button', { type: 'button', class: 'ghost', onclick: (e) => menu(e.currentTarget, stages(r.stage, attempt((s) => move([id], s)))) }, 'Move to', icon('down', 12))), inside);
  inside.scrollTop = top ?? 0;
}
export const redraw = (id, options) => (view.open === id ? show(id, options) : undefined);

function step(by) {
  const at = shown.indexOf(view.open), to = shown[at < 0 ? 0 : at + by];
  if (!to) return;
  open(to);
  $(`tr[data-id="${to}"]`, main)?.scrollIntoView({ block: 'nearest' });
}

addEventListener('keydown', (e) => {
  if (!main?.querySelector('.list') || $('dialog[open]') || $('.menu') || e.metaKey || e.ctrlKey || e.altKey) return;
  const typing = e.target.matches?.('input:not([type=checkbox]), textarea, select');
  if (e.key === 'Escape') {
    if (typing) e.target.blur();
    else if (view.picked.size) { view.picked.clear(); drawList(); } else if (view.open) open(null);
  } else if (typing) return;
  else if (e.key === '/') { e.preventDefault(); $('.search input', main).focus(); } else if (e.key === 'ArrowDown' || e.key === 'ArrowUp') { e.preventDefault(); step(e.key === 'ArrowDown' ? 1 : -1); }
});

// ---------------- changes ----------------

// Saves while you type, and at once when you go on to something else.
export function autosave(input, id, changes, after) {
  let timer;
  const save = async () => {
    clearTimeout(timer);
    if (!unsaved.delete(save)) return;
    await attempt(() => api('update', { ids: [id], changes: changes() }))();
    after?.();
  };
  input.addEventListener('input', () => { unsaved.add(save); clearTimeout(timer); timer = setTimeout(save, 700); });
  input.addEventListener('change', save);
}
export const flush = () => Promise.all([...unsaved].map((save) => save()));
addEventListener('pagehide', flush);

/** After this one, the next in the list: working through many should take one click each. */
export async function advance(id, act) {
  const at = shown.indexOf(id), next = shown[at + 1] ?? shown[at - 1];
  await flush();
  await act();
  await refresh();
  if (view.open === id) await open(at >= 0 && next && row(next) ? next : null);
}

export async function change(id, changes, message) {
  await flush();
  await api('update', { ids: [id], changes });
  await refresh();
  await redraw(id);
  if (message) toast(message);
}

export async function move(ids, stage, { goOn } = {}) {
  const before = ids.map((id) => { const { stage: was, remind, unread } = row(id); return { id, changes: { stage: was, remind, unread } }; }), name = ids.length === 1 ? row(ids[0]).company : `${ids.length} entries`;
  const act = () => api('update', { ids, changes: { stage } });
  if (goOn) await advance(ids[0], act);
  else { await flush(); await act(); await refresh(); if (ids.includes(view.open)) await redraw(view.open); }
  toast(`${name}: ${stage}`, { label: 'Undo', act: attempt(async () => {
    for (const b of before) await api('update', { ids: [b.id], changes: b.changes });
    await refresh();
    if (goOn) await open(ids[0]); else if (ids.includes(view.open)) await redraw(view.open);
  }) });
}

/** Finds out who to write to, then writes the email if there is an AI to do it. Goes on when you look at something else. */
export async function research(id) {
  const { company, contact: { email: before } } = row(id), { searcher, writer } = S.setup;
  const doing = (text) => { if (text) working.set(id, text); else working.delete(id); if ($('.list', main)) { drawList(); redraw(id); } };
  try {
    doing(searcher ? `${searcher} is looking for ${row(id).recruiter ? 'a recruiter there' : 'someone in HR or a founder'}, and their own address. This takes about two minutes.` : 'Reading their website');
    await api('contact', { id });
    await refresh();
    if (writer && row(id).contact.email && !row(id).written) {
      doing(`${writer} is writing the email`);
      await api('write', { id });
      await refresh();
    }
    const { contact: found, people = [] } = row(id), more = people.filter((p) => p.email).length;
    toast(`${company}: ${!found.email ? `found ${found.name || 'their website'}, but no address` : found.email !== before ? `found ${found.email}` : more ? `${more} more to choose from. Click the name` : 'nobody else found with an address of their own'}`, view.open !== id && { label: 'Open', act: () => open(id) });
  } catch (e) {
    toast(`${company}: ${e.message}`, { bad: true });
  }
  doing(null);
}

export const throughField = (now = '') => {
  const names = [...new Set([now, ...S.rows.filter((r) => r.recruiter && r.group !== 'closed').map((r) => r.company)])].filter(Boolean).sort();
  return names.length > 0 && field('Did a recruiter send it?', 'via', { value: now, options: [['', 'No'], ...names.map((n) => [n, `Yes, ${n}`])] });
};
export const companyField = (value, props) => field('Company', 'company', { value, autocomplete: 'off', ...props });
/** What the form says, with the recruiter in the name of the company. Recruiters often do not say at first which company it is. */
export const named = ({ via, ...given }) => ({ ...given, company: (given.company.trim() || UNNAMED) + (via ? ` (via ${via})` : '') });

export async function added(given) {
  const { id } = await api('add', given);
  await refresh();
  view.words = ''; view.tab = 'All';
  if ($('.list', main)) { draw(main); open(id); } else go('pipeline', id);
  return id;
}

export function addCompany({ company = '', notes = '', via = '' } = {}) {
  dialog({ title: via ? `A job from ${via}` : 'Add a company', hint: via ? 'Leave the company empty if they have not told you yet. Ask before they send your resume there.'
    : `${S.setup.searcher ? `${S.setup.searcher} finds out who to write to and writes the email.` : 'Reads their website for an address to write to.'} It waits in your pipeline, and nothing goes out until you send it.`,
  fields: [companyField(company, { placeholder: via && 'Not told yet' }), h('div', { class: 'pair' }, field('Role' + (via ? '' : ' (optional)'), 'role', { placeholder: 'AI engineer', required: !!via }), field('Website (optional)', 'site', { placeholder: 'example.com' })), throughField(via),
    field('Link to the job (optional)', 'url', { placeholder: 'https://', type: 'url' }), field('Note (optional)', 'notes', { rows: 3, value: notes, placeholder: 'Why you like it, a name you know' })],
  button: 'Add', async save(given) {
    if (!given.company.trim() && !given.via) throw new Error('Which company?');
    const id = await added(named(given));
    if (!given.via && (S.setup.searcher || given.site)) research(id);
  } });
}
