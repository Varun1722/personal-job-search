// What the app knows about you. Every email is built on it.
import { api, attempt, day, dialog, field, h, icon, iconButton, initial, toast } from './ui.js';
import { S, loadSetup, saveYou } from './state.js';

// [field, title, hint, placeholder, more than one line]
const STEPS = [
  ['role', 'The role you want', 'Like AI engineer, founding engineer or product manager.', 'AI engineer'],
  ['links', 'Your links', 'Your GitHub, LinkedIn or own page. They stand under your name in every email.', 'github.com/you, linkedin.com/in/you'],
  ['one_line', 'You in one line', 'One full sentence, the way you would say it out loud. Every email has it.', 'I build AI features that run in production.', true],
  ['proudest', 'Your proudest work', 'One or two full sentences about something you made, with a number if you have one. Every email has it.', 'I built a search tool that 300 people use every day and that answers in under a second.', true],
  ['matters', 'What matters to you', 'What makes you say yes: the team, the problem, how you work. The AI uses it to pick the right words.', 'A small team, real users, and room to decide things myself.', true],
  ['aim', 'What to ask for', 'It ends every email: “Would you be open to …?”', 'a 15-minute call this week or next'],
];
const QUESTIONS = ['Which number from your work are you proud of? Speed, cost, accuracy, users.', 'What did you make that people still use?', 'Which problem would you like to work on for the next two years?', 'When could you start?'];
let main, whole = false;

export function draw(into) {
  main = into;
  const at = main.querySelector('.scroll')?.scrollTop ?? 0;
  main.replaceChildren(h('section', { class: 'page' }, h('header', { class: 'top' }, h('h1', null, 'You')), h('div', { class: 'scroll' }, h('div', { class: 'cols' },
    h('div', null, nameCard(), aboutCard(), searchCard(), factsCard()), h('div', null, stepsCard(), questionCard(), resumeCard())))));
  main.querySelector('.scroll').scrollTop = at;
}
export const changed = (what) => { if (what === 'setup' && !main.contains(document.activeElement?.closest('input, textarea'))) draw(main); };

const edit = (label, onclick) => h('button', { type: 'button', class: 'link small', onclick }, label);
const step = ([key, title, hint, placeholder, long]) => dialog({ title, hint, fields: [field('', key, { value: S.setup.you[key], placeholder, 'aria-label': title, ...(long && { rows: 4 }) })], save: saveYou });

function nameCard() {
  const me = S.setup.you;
  return h('section', { class: 'card' }, h('div', { class: 'me' }, h('span', { class: 'avatar', 'aria-hidden': 'true' }, initial(me.name || '?')),
    h('div', { class: 'grow' }, h('h2', null, me.name || 'Your name'), h('p', null, me.headline || 'What you work as')),
    h('button', { type: 'button', class: 'plain', onclick: () => dialog({ title: 'Your name', fields: [field('Name', 'name', { value: me.name, autocomplete: 'name' }), field('What you work as', 'headline', { value: me.headline, placeholder: 'AI engineer' })], save: saveYou }) }, 'Edit')),
  S.setup.writer && h('div', { class: 'stand row', style: 'justify-content: flex-end' }, h('button', { type: 'button', class: 'link small row', onclick: readProfile }, icon('again', 13), 'Fill this page in from your resume')));
}

function readProfile() {
  dialog({ title: 'Fill in from your resume', hint: `Open your resume or LinkedIn profile, select everything, copy it and paste it here. ${S.setup.writer} sorts it into the fields of this page. It replaces the text about you and what stands out, and fills in the rest where it is empty.`,
    fields: [field('Text of your resume or profile', 'text', { rows: 9, required: true })], button: 'Read it',
    async save({ text }) { await api('read', { text }); await loadSetup(); toast('Filled in. Read it through: an AI can get things wrong.'); } });
}

function aboutCard() {
  const me = S.setup.you, text = h('p', { class: 'quote' + (whole ? '' : ' short') }, me.summary || 'A few sentences about your work: what you did, where, and what came out of it. The AI picks the facts that fit each company.');
  return h('section', { class: 'card' }, h('header', null, icon('quote'), h('h2', null, 'About you'), edit('Edit', () => dialog({ title: 'About you', hint: 'Only true things: the AI may use any of them.', fields: [field('', 'summary', { value: me.summary, rows: 9, 'aria-label': 'About you' })], save: saveYou }))),
    text, me.summary.length > 330 && h('button', { type: 'button', class: 'link', onclick() { whole = !whole; draw(main); } }, whole ? 'Read less' : 'Read more'),
    h('div', { class: 'stand' }, h('div', { class: 'row small soft' }, h('span', { class: 'grow' }, 'What stands out'), edit('Edit', () => dialog({ title: 'What stands out', hint: 'One fact on each line, best first. The follow-ups use them too.',
      fields: [field('', 'highlights', { value: me.highlights.join('\n'), rows: 7, 'aria-label': 'What stands out', placeholder: 'Built a search tool that 300 people use every day' })], save: ({ highlights }) => saveYou({ highlights: highlights.split('\n') }) }))),
    me.highlights.length ? h('ol', null, me.highlights.map((x, i) => h('li', null, h('b', null, i + 1), h('span', null, x)))) : h('p', { class: 'soft', style: 'margin-top: 10px' }, 'Nothing here yet.')));
}

function searchCard() {
  const f = S.setup.form, names = f.countries.map((iso) => S.setup.countries.find((c) => c[1] === iso)[0]);
  const lines = [['Job titles', f.roles.join(', ')], ['Where', [...f.cities, ...names, f.remote && 'remote'].filter(Boolean).join(', ')], ['Experience and pay', [f.years !== null && f.years !== '' && `${f.years} years`, f.min_salary > 0 && `at least ${f.currency} ${f.min_salary.toLocaleString('en-IN')} a year`].filter(Boolean).join(', ')]];
  return h('section', { class: 'card rows' }, h('header', null, icon('fit'), h('h2', null, 'What you are looking for')), h('p', null, 'The search uses this, and so does the fit of every job.'),
    lines.map(([label, value]) => h('a', { class: 'line', href: '/?page=find', 'data-go': 'find' }, h('span', { class: 'name' }, label), h('span', { class: 'value' + (value ? '' : ' unset') }, value || 'Not set'), icon('right', 13))));
}

function factsCard() {
  const { facts } = S.setup.you;
  const add = () => dialog({ title: 'Add a fact', hint: 'Anything true that could help: a talk you gave, a visa you have, a tool you know well.', fields: [field('', 'fact', { rows: 3, required: true, 'aria-label': 'Fact' })], button: 'Add', save: ({ fact }) => saveYou({ facts: [...facts, fact] }) });
  return h('section', { class: 'card rows' }, h('header', null, icon('file'), h('h2', null, 'More facts'), h('button', { type: 'button', class: 'plain', onclick: add }, 'Add')), h('p', { style: 'margin-bottom: 16px' }, 'The AI reads them before it writes.'),
    h('ul', { class: 'facts-list' }, facts.length ? facts.map((x, i) => h('li', null, h('span', null, x), iconButton('close', 'Remove this fact', attempt(async () => {
      await saveYou({ facts: facts.filter((_, n) => n !== i) });
      toast('Removed', { label: 'Undo', act: attempt(() => saveYou({ facts })) });
    })))) : h('li', { class: 'soft' }, h('span', null, 'No facts yet.'))));
}

function stepsCard() {
  const me = S.setup.you, done = STEPS.filter(([key]) => me[key]).length, share = Math.round(done / STEPS.length * 100);
  const ring = h('div', { class: 'ring', role: 'img', 'aria-label': `${share} percent done` }, `${share}%`), t = document.createElement('template');
  t.innerHTML = `<svg viewBox="0 0 46 46" fill="none" stroke-width="3.5"><circle cx="23" cy="23" r="21" stroke="#ededeb"/><circle cx="23" cy="23" r="21" stroke="#2f6fe6" stroke-linecap="round" pathLength="100" stroke-dasharray="${share || 0.01} 100"/></svg>`;
  ring.append(t.content.firstChild);
  return h('section', { class: 'card' }, h('div', { class: 'row', style: 'gap: 14px' }, ring, h('div', null, h('h2', null, 'Make your emails better'), h('p', { class: 'soft small' }, `${done} of ${STEPS.length} done`))),
    h('div', { class: 'steps' }, STEPS.map((s) => h('button', { type: 'button', class: me[s[0]] && 'done', onclick: () => step(s) }, h('i', null, me[s[0]] && icon('check', 11)), s[1]))));
}

function questionCard() {
  const me = S.setup.you, open = QUESTIONS.filter((q) => !me.asked.includes(q)), q = open[0];
  if (!q) return null;
  const answer = h('textarea', { class: 'quiet', rows: 2, placeholder: 'Your answer', 'aria-label': q, style: 'margin: 12px 0; resize: vertical', oninput() { save.disabled = !answer.value.trim(); } });
  const next = (changes) => attempt(async () => { answer.blur(); await saveYou({ asked: [...me.asked, q], ...changes() }); draw(main); });
  const save = h('button', { type: 'button', class: 'plain', disabled: true, onclick: next(() => ({ facts: [...me.facts, `${q} ${answer.value.trim()}`] })) }, 'Save answer');
  return h('section', { class: 'card' }, h('header', null, icon('help'), h('h2', null, 'A question for you'), h('span', { class: 'soft small' }, `${QUESTIONS.length - open.length + 1} of ${QUESTIONS.length}`)),
    h('div', { style: 'margin-top: 8px; font-size: 13.5px' }, q), answer, h('div', { class: 'row', style: 'justify-content: flex-end' }, h('button', { type: 'button', class: 'ghost small', onclick: next(() => ({})) }, 'Skip'), save));
}

function resumeCard() {
  const { resume } = S.setup.you;
  const choose = h('input', { type: 'file', accept: 'application/pdf', hidden: true, onchange: attempt(async () => {
    const file = choose.files[0];
    if (!file) return;
    if (file.size > 10_000_000) throw new Error('That file is larger than 10 MB.');
    const data = await new Promise((done, failed) => { const r = new FileReader(); r.onload = () => done(r.result.split(',')[1]); r.onerror = () => failed(new Error('Could not read that file.')); r.readAsDataURL(file); });
    await api('resume', { name: file.name, data });
    await loadSetup();
  }) });
  return h('section', { class: 'card' }, choose, h('header', null, icon('file'), h('h2', null, 'Your resume'), h('button', { type: 'button', class: 'plain', onclick: () => choose.click() }, resume ? 'Replace' : 'Choose a PDF')),
    resume ? h('div', { class: 'file' }, h('i', null, 'PDF'), h('div', { class: 'grow' }, h('div', { class: 'cut' }, resume.name), h('div', { class: 'soft small' }, `Added ${day(resume.at, true)}`)),
      iconButton('close', 'Remove it', attempt(async () => { await api('resume', { remove: true }); await loadSetup(); }))) : h('p', null, 'It can go along with emails you send through Gmail.'));
}
