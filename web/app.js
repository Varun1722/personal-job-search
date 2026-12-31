import { $, ago, api, attempt, go, h, icon, iconButton, moment, toast } from './ui.js';
import { S, begin, loadSetup, onChange, poll, refresh } from './state.js';
import * as pipeline from './pipeline.js';
import { readyOnes } from './pipeline.js';
import * as find from './find.js';
import * as recruiters from './recruiters.js';
import * as you from './you.js';
import * as settings from './settings.js';

const PAGES = { pipeline: [pipeline, 'pipeline', 'Pipeline'], find: [find, 'find', 'Find'], recruiters: [recruiters, 'people', 'Recruiters'], you: [you, 'person', 'You'], settings: [settings, 'settings', 'Settings'] };
let page, drawn;

function route() {
  const asked = new URLSearchParams(location.search), name = asked.get('page') in PAGES ? asked.get('page') : 'pipeline';
  if (name !== page) {
    page = name;
    document.title = `${PAGES[name][2]} · Job Finder`;
    PAGES[name][0].draw($('#main'));
    drawSide();
  }
  if (name === 'pipeline') pipeline.open(asked.get('company'), { keep: true });
}
addEventListener('go', ({ detail: { name, company } }) => {
  history.pushState(null, '', name !== 'pipeline' ? '/?page=' + name : company ? '/?company=' + company : '/');
  route();
});
addEventListener('popstate', route);
document.addEventListener('click', (e) => {  // links inside the app change the page without loading it again
  const a = e.target.closest?.('a[data-go]');
  if (a && !e.metaKey && !e.ctrlKey && !e.shiftKey) { e.preventDefault(); go(a.dataset.go); }
});

function drawSide() {
  const { goal, sent, planned, left, ready } = S.today, needs = S.rows.filter((r) => r.due).length, { run, setup } = S;
  const looks = JSON.stringify([page, S.version, { ...run, sync: [run.sync?.error, run.sync?.left, !run.sync?.at] }, setup.you, setup.gmail, setup.sync, new Date().getMinutes()]);
  if (looks === drawn) return;  // so that the keyboard focus is not lost for nothing
  drawn = looks;
  const today = S.rows.filter((r) => r.next.text === 'Ready to send'), scheduled = S.rows.filter((r) => r.later).sort((a, b) => a.later.on.localeCompare(b.later.on));
  const prepares = !run.active && setup.writer && left > 0 && (setup.you.one_line || setup.you.proudest) && (today.some((r) => !r.written || (setup.searcher && r.shared && !r.searched)) || (ready < left && S.rows.some((r) => ['new', 'apply'].includes(r.group))));
  $('#side').replaceChildren(
    h('div', { class: 'brand' }, logo(), h('span', null, 'Job Finder'), iconButton('side', 'Make the sidebar smaller or larger', () => { localStorage.slim = document.body.classList.toggle('slim') ? '1' : ''; })),
    h('nav', { class: 'nav', 'aria-label': 'Pages' }, Object.entries(PAGES).map(([name, [, shape, label]]) =>
      h('a', { href: name === 'pipeline' ? '/' : '/?page=' + name, 'data-go': name, title: label, 'aria-current': name === page && 'page' }, icon(shape, 17), h('span', null, label), name === 'pipeline' && needs > 0 && h('b', { title: `${needs} need you` }, needs)))),
    h('section', { class: 'today', 'aria-label': 'Today' },
      h('div', { class: 'soft' }, 'Today'),
      h('div', { class: 'soft' }, h('span', { class: 'count' }, sent), `of ${goal} sent`),
      h('div', { class: 'bars', 'aria-hidden': 'true' }, Array.from({ length: goal }, (_, i) => h('i', { class: i < sent ? 'sent' : i < sent + planned ? 'planned' : i < sent + planned + ready ? 'ready' : null }))),
      h('div', { class: 'line' }, `${ready} ready to send`, ready > 0 && h('button', { type: 'button', onclick: () => go('pipeline', readyOnes()[0].id) }, 'Review', icon('right', 12))),
      scheduled.length > 0 && h('div', { class: 'line' }, `${scheduled.length} scheduled`, h('button', { type: 'button', title: `The next one goes out ${moment(scheduled[0].later.on)}`, onclick: () => go('pipeline', scheduled[0].id) }, 'Show', icon('right', 12))),
      prepares && h('button', { type: 'button', class: 'plain', title: `For your ${left} best matches, ${setup.writer} finds who to write to and writes the email. You read and send them.`, onclick: attempt(() => begin('prepare')) }, icon('spark', 14), `Write ${left} with AI`),
      run.active ? h('div', { class: 'note' }, h('span', { class: 'spin' }), h('span', null, run.step, run.what === 'do_prepare' && h('button', { type: 'button', class: 'link', onclick: attempt(async () => { await api('stop', {}); toast('Stops after this company'); }) }, ' Stop')))
        : h('div', { class: 'note' }, icon('clock', 14), h('span', null, run.last?.at ? `Searched ${ago(run.last.at)}` : 'No search yet', setup.gmail && h('br'), setup.gmail && (run.inbox?.error ? h('span', { class: 'error' }, run.inbox.error) : `Inbox read ${run.inbox?.at ? ago(run.inbox.at) : 'soon'}`), setup.sync && [h('br'), settings.inNotion()]))),
    h('a', { class: 'mine', href: '/?page=settings', 'data-go': 'settings', title: setup.gmail || 'Connect Gmail' }, icon('mail', 15), h('span', { class: 'cut' }, setup.gmail || 'Connect Gmail')));
}
function logo() {
  const t = document.createElement('template');
  t.innerHTML = '<svg width="19" height="19" viewBox="0 0 20 20" aria-hidden="true"><rect width="20" height="20" rx="6" fill="#1f7a4d"/><path d="m5.5 10.5 3 3 6-7" fill="none" stroke="#fff" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/></svg>';
  return t.content.firstChild;
}

const ENDED = { do_search: () => `${S.run.last.new} new ${S.run.last.new === 1 ? 'job is' : 'jobs are'} in your pipeline`, do_prepare: () => `${S.today.ready} ready to send`, do_bring_in: () => 'Your Notion tracker is in the pipeline', do_save: () => 'Copied to your tracker in Notion' };
onChange((what) => {
  if (!page) return;
  if (what.ended) {
    if (S.run.error) toast(S.run.error, { bad: true });
    else if (ENDED[what.ended]) toast(ENDED[what.ended](), page !== 'pipeline' && { label: 'Show', act: () => go('pipeline') });
  }
  drawSide();
  PAGES[page][0].changed?.(what);
});

if (localStorage.slim) document.body.classList.add('slim');
await Promise.all([loadSetup(), refresh()]).catch((e) => { document.body.replaceChildren(h('p', { class: 'none error' }, e.message)); throw e; });
route();
poll();
