// How your emails read, what is connected, and how much a day.
import { $, ago, api, attempt, dialog, field, fill, h, icon, outside, toast } from './ui.js';
import { S, begin, loadSetup, refresh, saveYou } from './state.js';

let main;
export function draw(into) {
  main = into;
  const at = main.querySelector('.scroll')?.scrollTop ?? 0;
  main.replaceChildren(h('section', { class: 'page' }, h('header', { class: 'top' }, h('h1', null, 'Settings')), h('div', { class: 'scroll' }, h('div', { class: 'cols' },
    h('div', null, emails(), byKey(), notion(), keys(), data()), h('div', null, gmail(), goal())))));
  main.querySelector('.scroll').scrollTop = at;
}
export function changed(what) {
  if (what === 'setup' || what.ended) return draw(main);
  const at = $('#in-notion', main);
  if (at) fill(at, inNotion());
}

const line = (label, value, onclick, unset) => h('button', { type: 'button', class: 'line', onclick }, h('span', { class: 'name' }, label), h('span', { class: 'value' + (unset ? ' unset' : '') }, value), icon('right', 13));
const toggle = (label, key, text) => h('label', { class: 'line' }, h('span', { class: 'name' }, label), h('span', { class: 'value' }, text), h('input', { type: 'checkbox', class: 'toggle', checked: S.setup.you[key], onchange: attempt((e) => saveYou({ [key]: e.target.checked })) }));

function emails() {
  const { you: me, ais, writer } = S.setup, first = Object.values(ais)[0];
  return h('section', { class: 'card rows' }, h('header', null, icon('mail'), h('h2', null, 'Your emails')), h('p', null, 'How every email reads that is written here.'),
    line('Signed with', me.sign_off || me.name || 'Your name', () => dialog({ title: 'Signed with', hint: 'It stands at the end of every email. Your links come below it.', fields: [field('', 'sign_off', { value: me.sign_off, placeholder: me.name || 'Your name', rows: 2, 'aria-label': 'Signed with' })], save: saveYou })),
    h('label', { class: 'line' }, h('span', { class: 'name' }, 'Who writes them'), h('span', { class: 'value' }, first ? h('select', { onchange: attempt((e) => saveYou({ ai: e.target.value })) },
      [['auto', `Choose for me (${first})`], ...Object.entries(ais), ['none', 'No AI: a plain draft from my own facts']].map(([v, t]) => h('option', { value: v, selected: v === me.ai }, t))) : 'A plain draft from your own facts. An AI can write them, with Claude Code, Codex or Antigravity on this computer or with an API key.')),
    writer && line('How they should sound', me.style || 'Short, plain, one question at the end', () => dialog({ title: 'How they should sound', hint: `${writer} follows this on top of its own rules.`, fields: [field('', 'style', { value: me.style, rows: 4, 'aria-label': 'How they should sound', placeholder: 'A little informal. Always mention that I can start right away.' })], save: saveYou }), !me.style),
    toggle('Attach your resume', 'attach', me.resume ? me.resume.name : 'Add it on the You page first'),
    toggle('Follow-ups', 'follow_ups', 'Ready for you after 4 days, and once more 8 days later. They stop when someone answers.'));
}

const APIS = [['openai', 'OpenAI', 'https://platform.openai.com/api-keys'], ['anthropic', 'Claude', 'https://platform.claude.com/settings/keys'], ['gemini', 'Gemini', 'https://aistudio.google.com/api-keys']];
function byKey() {
  const { connected, models } = S.setup;
  return h('section', { class: 'card rows' }, h('header', null, icon('spark'), h('h2', null, 'AI with an API key')), h('p', null, 'Optional. For when Claude Code, Codex or Antigravity is not on this computer.'),
    APIS.map(([ai, name, url]) => {
      const key = `${ai}_key`, model = `${ai}_model`, [usual, chosen] = models[ai], here = connected[key];
      return line(name, here ? 'Connected' : ai === 'gemini' ? 'Writes your emails. There is a free plan' : 'Finds people and writes your emails. You pay for what you use', () => {
        const box = dialog({ title: name, button: 'Connect', hint: ai === 'gemini' ? 'It writes your emails, but does not look for people: Google does not let a program collect what its search finds. With a free key, Google may read and use what you send, and asks you not to send personal details that way. With a paid key it does not.'
          : 'You pay for what you use: a cent or two for an email, and roughly 10 to 50 cents for finding someone at a company, because the AI reads many pages. You can set a monthly limit where you get the key.', fields: [
          field('API key', key, { type: 'password', autocomplete: 'off', required: !here, placeholder: here ? 'Saved. Leave empty to keep it.' : '' }), field('Model (optional)', model, { value: chosen, placeholder: usual, autocomplete: 'off' }),
          h('p', { class: 'small soft' }, 'Get a key at ', outside(url, new URL(url).hostname, icon('out', 11)), here && [' · ', h('button', { type: 'button', class: 'link small', onclick: attempt(async () => { await api('connect', { forget: [key, model] }); await loadSetup(); box.close(); toast('Forgotten'); }) }, 'Forget this key')])],
        async save(given) { await api('connect', given); await loadSetup(); toast(`${S.setup.writer} writes your emails now`); } });
      }, !here);
    }));
}

/** How far your list and the one in Notion are the same. The sidebar shows it too. */
export function inNotion() {
  const { at, error, left } = S.run.sync ?? {};
  return error ? h('span', { class: 'error' }, error) : left ? `Sending to Notion, ${left} left` : at ? `Synced with Notion ${ago(at)}` : 'Connecting to Notion';
}
function notion() {
  const { connected: c, sync, tracker } = S.setup, busy = S.run.active, saved = c.notion_token ? 'Saved. Leave empty to keep it.' : '';
  const token = (hint) => [h('ol', { class: 'tips' }, h('li', null, '1. Open ', outside('https://www.notion.so/developers/tokens', 'notion.so/developers/tokens', icon('out', 11)), ' and make a new token.'), h('li', null, '2. Allow it the Notion API, and let it last a year.'), h('li', null, '3. Copy it into this box.')),
    field('Notion token', 'notion_token', { type: 'password', required: !saved, placeholder: saved, autocomplete: 'off', hint })];
  const share = () => dialog({ title: 'One list on all your computers', hint: 'Job Finder makes a private table in your Notion and keeps your list the same there. Do this once on each computer, always with the same Notion.', button: 'Connect',
    fields: token('Your companies, contacts, emails, notes and search settings go into that table. Your resume, passwords and keys stay on this computer.'),
    async save(given) { const { came } = await api('sync', given); await Promise.all([loadSetup(), refresh()]); toast(came ? `${came} ${came === 1 ? 'entry' : 'entries'} came in from Notion` : 'Connected. Your list goes to Notion now'); } });
  return h('section', { class: 'card rows' }, h('header', null, icon('pipeline'), h('h2', null, 'Notion'), sync && h('span', { class: 'badge' }, 'Connected')), h('p', null, 'Optional. One list on all your computers, through a private table in your own Notion.'),
    sync ? [h('a', { class: 'line', href: sync, target: '_blank', rel: 'noopener noreferrer' }, h('span', { class: 'name' }, 'Your list'), h('span', { class: 'value', id: 'in-notion' }, inNotion()), icon('out', 13)), line('Token', 'Saved. Notion lets it last a year at most', share)]
      : line('One list everywhere', 'Connect', share, true),
    line('A tracker you have', tracker ? 'Connected. New jobs can be copied there too' : 'Bring in a table that you made in Notion yourself', () => dialog({ title: 'Your own tracker', hint: 'The table stays yours: this app only adds rows to it.', fields: [saved ? null : token(),
      field('Link to the table', 'notion_database', { required: !tracker, placeholder: tracker ? 'Saved. Leave empty to keep it.' : 'https://www.notion.so/', autocomplete: 'off' })], button: 'Connect',
    async save(given) { const { tracker: name } = await api('connect', given); await loadSetup(); toast(name ? `Connected to “${name}”` : 'Saved'); } }), !tracker),
    tracker && h('button', { type: 'button', class: 'line', disabled: busy, onclick: attempt(async () => { await begin('bring'); draw(main); }) }, h('span', { class: 'name' }, 'Bring it in'), h('span', { class: 'value' }, busy ? S.run.step || 'Something is running' : 'Copy every row of your tracker into the pipeline'), icon('right', 13)),
    c.notion_token && h('button', { type: 'button', class: 'line', onclick: attempt(async () => { await api('sync', { forget: true }); await loadSetup(); }) }, h('span', { class: 'name' }, 'Disconnect'), h('span', { class: 'value soft' }, 'Forget the token. Your list stays here and in Notion')));
}

const SITES = [['People’s own addresses', ['emailfinder_key'], 'Email Finder Verifier key', 'https://my.emailfinderverifier.com/sign-up', 'Free. Finds and confirms the address of up to 10,000 people'], ['Google Jobs', ['serpapi_key'], 'SerpApi key', 'https://serpapi.com/users/sign_up', '250 free searches a month'], ['Exa', ['exa_key'], 'Exa key', 'https://dashboard.exa.ai/api-keys', '$10 of free credit a month, about 200 searches of one role in one country'],
  ['Adzuna', ['adzuna_id', 'adzuna_key'], 'App id', 'https://developer.adzuna.com/signup', 'Free'], ['OpenAlex, for researchers', ['openalex_key'], 'OpenAlex key', 'https://openalex.org/settings/api', 'Free. About 100 searches a day work without it']];
function keys() {
  const c = S.setup.connected;
  return h('section', { class: 'card rows' }, h('header', null, icon('key'), h('h2', null, 'Find more')), h('p', null, 'Optional. These need a key of your own.'),
    SITES.map(([name, fields, label, url, what]) => line(name, c[fields[0]] ? 'Connected' : what, () => dialog({ title: name, hint: what + '.', button: 'Connect', fields: [
      fields.map((f, i) => field(i ? 'App key' : label, f, { type: f === 'adzuna_id' ? 'text' : 'password', autocomplete: 'off', placeholder: c[f] ? 'Saved. Leave empty to keep it.' : '' })), h('p', { class: 'small soft' }, 'Get it at ', outside(url, new URL(url).hostname, icon('out', 11)))],
    async save(given) { await api('connect', given); await loadSetup(); toast('Saved'); } }), !c[fields[0]])));
}

const data = () => h('section', { class: 'card' }, h('header', null, icon('file'), h('h2', null, 'Your data')), h('p', null, `Everything is in the data folder of this app, on this computer${S.setup.sync ? '. Your list and search settings are in your Notion too' : ' only'}. The pipeline is one file, pipeline.json, and data/backup keeps a copy for each day of the week.`));

function gmail() {
  const { gmail: address } = S.setup, { inbox } = S.run;
  if (!address) return h('section', { class: 'card' }, h('header', null, icon('mail'), h('h2', null, 'Gmail')), h('p', { style: 'margin-bottom: 14px' }, 'Send with one click, keep follow-ups in the same thread, and see here when someone answers. Without it, emails open in Gmail and you send them there.'),
    h('button', { type: 'button', class: 'plain', style: 'width: 100%', onclick: connectGmail }, 'Connect Gmail'));
  return h('section', { class: 'card' }, h('header', null, icon('mail'), h('h2', null, 'Gmail'), h('span', { class: 'badge' }, 'Connected')), h('p', null, `Your emails go out from ${address}, and answers arrive there.`),
    h('label', { class: 'row small soft', style: 'margin: 12px 0 0 25px' }, h('span', { class: 'grow' }, 'Also add new people who write to you about a job or an interview'), h('input', { type: 'checkbox', class: 'toggle', checked: S.setup.you.letters, onchange: attempt((e) => saveYou({ letters: e.target.checked })) })),
    h('p', { class: inbox?.error ? 'small error' : 'small soft', style: 'margin: 8px 0 0 25px' }, inbox?.error || (inbox?.at ? `Inbox read ${ago(inbox.at)}, and every 15 minutes.` : 'The inbox is read every 15 minutes.')),
    h('div', { class: 'row', style: 'margin: 12px 0 0 16px' }, h('button', { type: 'button', class: 'ghost small', onclick: attempt(async (e) => { e.target.textContent = 'Looking'; try { const { answered } = await api('answers', {}); await refresh(); toast(answered ? `${answered} wrote to you` : 'Nothing new'); } finally { draw(main); } }) }, 'Look now'),
      h('button', { type: 'button', class: 'ghost small', onclick: attempt(async () => { await api('gmail', { forget: true }); await loadSetup(); }) }, 'Disconnect')));
}
const connectGmail = () => dialog({ title: 'Connect Gmail', hint: 'Google makes a separate password for this app, called an app password. You can delete it at any time, and this app never sees your normal one.', fields: [
  h('ol', { class: 'tips' }, h('li', null, '1. Turn on ', outside('https://myaccount.google.com/signinoptions/twosv', '2-Step Verification', icon('out', 11)), ' if it is off.'), h('li', null, '2. Open ', outside('https://myaccount.google.com/apppasswords', 'App passwords', icon('out', 11)), ', type “Job Finder” and press Create.'), h('li', null, '3. Copy the 16 letters into the second box.')),
  field('Your Gmail address', 'address', { type: 'email', required: true, autocomplete: 'email' }), field('App password', 'password', { type: 'password', required: true, autocomplete: 'off', hint: 'It is saved in the data folder on this computer. Nothing is sent now.' })], button: 'Connect',
async save(given) { await api('gmail', given); await loadSetup(); toast('Gmail is connected'); } });

function goal() {
  const n = S.setup.you.goal, set = (to) => attempt(() => saveYou({ goal: to }));
  return h('section', { class: 'card' }, h('header', null, icon('send'), h('h2', null, 'New ones a day')), h('div', { class: 'row', style: 'justify-content: space-between; margin-top: 8px' }, h('span', { class: 'big' }, n),
    h('div', { class: 'stepper' }, h('button', { type: 'button', 'aria-label': 'One less', disabled: n <= 1, onclick: set(n - 1) }, '−'), h('button', { type: 'button', 'aria-label': 'One more', disabled: n >= 20, onclick: set(n + 1) }, '+'))),
  h('div', { class: 'dots', 'aria-hidden': 'true' }, Array.from({ length: n }, () => h('i'))), h('p', { class: 'soft small' }, 'Applications and first emails. Follow-ups do not count. That many of the best emails are put on top each day.'));
}
