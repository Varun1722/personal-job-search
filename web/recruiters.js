// The recruiters who look for jobs for you: how you stand with each, where to find more, and what gets you interviews.
import { api, attempt, dialog, field, go, h, icon, outside, toast } from './ui.js';
import { S, refresh } from './state.js';
import { added, logoOf, viaOf } from './pipeline.js';

let main;
export function draw(into) {
  main = into;
  const at = main.querySelector('.scroll')?.scrollTop ?? 0;
  main.replaceChildren(h('section', { class: 'page' }, h('header', { class: 'top' }, h('h1', null, 'Recruiters'), h('button', { type: 'button', class: 'plain', onclick: addRecruiter }, icon('plus', 14), 'Add a recruiter')),
    h('div', { class: 'scroll' }, h('div', { class: 'cols' }, h('div', null, yours(), more()), h('div', null, ways(), tips())))));
  main.querySelector('.scroll').scrollTop = at;
}
export const changed = (what) => { if (what === 'rows' || what === 'setup') draw(main); };

const count = (n, one) => `${n} ${one}${n === 1 ? '' : 's'}`;
const keep = (given, name) => attempt(async () => {
  await api('add', { recruiter: true, stage: 'Contacted', ...given });
  await refresh();
  toast(`${name} is on your list. You are reminded to check in after a month.`);
});

function yours() {
  const mine = S.rows.filter((r) => r.recruiter && r.group !== 'closed').sort((a, b) => b.due - a.due || b.updated.localeCompare(a.updated));
  // Agencies you applied through before you put them on this list.
  const tried = S.rows.filter((r) => !r.via && viaOf(r) && !['Found', 'To apply', 'Not interested'].includes(r.stage)), names = [...new Set(tried.map(viaOf))].sort();
  return h('section', { class: 'card rows' }, h('header', null, icon('people'), h('h2', null, 'Your recruiters')), h('p', null, 'They often have jobs that are on no site. Stay in touch: after a month without a word, the pipeline reminds you.'),
    mine.map((r) => {
      const jobs = S.rows.filter((x) => x.via === r.id).length;
      return h('button', { type: 'button', class: 'line', onclick: () => go('pipeline', r.id) }, logoOf(r), h('span', { class: 'two value' }, r.company, h('small', null, [r.contact.name, jobs ? `${count(jobs, 'job')} from them` : 'no job from them yet'].filter(Boolean).join(' · '))),
        h('span', { class: r.due ? 'chip orange' : 'soft small' }, r.next.text), icon('right', 13));
    }),
    names.map((name) => h('div', { class: 'line' }, h('span', { class: 'two value' }, name, h('small', null, `You applied for ${count(tried.filter((r) => viaOf(r) === name).length, 'job')} through them`)), h('button', { type: 'button', class: 'plain', onclick: keep({ company: name }, name) }, 'Add'))),
    !mine.length && !names.length && h('div', { class: 'line soft' }, 'Nobody yet. Join an agency below, or add a recruiter who wrote to you.'));
}

function more() {
  const { countries, roles } = S.setup.form, host = (url) => new URL(url).hostname.replace('www.', ''), here = (name, url) => S.rows.some((r) => r.recruiter && (r.site === host(url) || r.company.toLowerCase() === name.toLowerCase()));
  const all = countries.flatMap((c) => S.setup.agencies[c] ?? []).filter(([name, url]) => !here(name, url));
  const place = countries.map((iso) => S.setup.countries.find((c) => c[1] === iso)[0])[0] ?? '';
  return h('section', { class: 'card rows' }, h('header', null, icon('find'), h('h2', null, 'Agencies you can join')), h('p', null, 'You give them your resume once, and they write to you when a job fits. It costs you nothing: the companies pay them.'),
    all.map(([name, url, about]) => h('div', { class: 'line' }, h('span', { class: 'two value' }, outside(url, name, icon('out', 12)), h('small', null, about)),
      h('button', { type: 'button', class: 'plain', onclick: keep({ company: name, url, site: host(url) }, name) }, 'I joined'))),
    h('div', { class: 'line' }, h('span', { class: 'two value' }, outside(`https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(`${roles[0] ?? 'technology'} recruiter ${place}`)}`, 'Recruiters on LinkedIn', icon('out', 12)), h('small', null, 'Connect with those who fill jobs like yours, and add the ones who answer'))));
}

function ways() {
  const met = S.ways.reduce((n, w) => n + w[2], 0);
  return h('section', { class: 'card' }, h('header', null, icon('fit'), h('h2', null, 'What gets you interviews')),
    S.ways.length ? h('ul', { class: 'state' }, S.ways.map(([name, tried, got]) => h('li', null, h('span', null, name), h('span', { class: got ? null : 'soft' }, `${got} of ${tried}`)))) : h('p', null, 'You see it here once you have applied somewhere.'),
    S.ways.length > 0 && !met && h('p', { class: 'soft small', style: 'margin-top: 10px' }, 'No interview is noted yet. Move an entry to Interview when you get one, and this shows which way works for you.'));
}

const tips = () => h('section', { class: 'card' }, h('header', null, icon('help'), h('h2', null, 'Good to know')), h('ul', { class: 'tips' },
  h('li', null, h('b', null, 'Never pay. '), 'The company pays a recruiter. Someone who asks you for money is not one.'),
  h('li', null, h('b', null, 'Ask for the company’s name '), 'before they send your resume there. If you applied already, or a second agency sends you too, it can cost you the job.'),
  h('li', null, h('b', null, 'Say it once, clearly: '), 'the job you want, your notice period, the pay you expect and where you can work. They search by these.')));

function addRecruiter() {
  dialog({ title: 'Add a recruiter', hint: 'An agency, or someone who fills jobs for companies.', button: 'Add', fields: [field('Agency, or their name', 'company', { required: true, autocomplete: 'off' }),
    h('div', { class: 'pair' }, field('Who you talk to', 'name', { autocomplete: 'off' }), field('Their email', 'email', { type: 'email', autocomplete: 'off' })), field('LinkedIn or website (optional)', 'profile', { placeholder: 'https://' }),
    field('Did you talk already?', 'stage', { options: [['Contacted', 'Yes'], ['To apply', 'No, write a first message']] }), field('Note (optional)', 'notes', { rows: 2 })],
  save: ({ company, stage, notes, ...contact }) => added({ company, stage, notes, contact, recruiter: true }) });
}
