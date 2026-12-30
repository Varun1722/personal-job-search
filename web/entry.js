// Everything about one application: what to do now, who to write to, the job, your notes and what happened so far.
import { ago, api, attempt, copy, day, dialog, field, fill, go, grows, h, icon, iconButton, inDays, initial, menu, outside, spinner, toast } from './ui.js';
import { S, refresh } from './state.js';
import { COLOR, advance, autosave, change, flush, isWorking, logoOf, move, open, readyOnes, redraw, research } from './pipeline.js';

const card = (title, ...kids) => h('section', { class: 'card' }, title && h('h3', null, title), ...kids);
const button = (kind, label, onclick, props) => h('button', { type: 'button', class: kind, onclick: attempt(onclick), ...props }, label);
const nameOf = (r) => r.contact.name || r.contact.email || 'them';
const onLinkedIn = (r) => /^https?:\/\/([\w-]+\.)?linkedin\.com\//.test(r.contact.profile);
const reachable = (r) => r.contact.email || onLinkedIn(r);
const GAP = /\[[A-Za-z][^\]\n]{2,}\](?!\()/;  // a part of a draft that only you can write

export function drawEntry(r, { write } = {}) {
  const doing = isWorking(r.id), early = ['Found', 'To apply'].includes(r.stage), closed = r.group === 'closed';
  const writes = !doing && reachable(r) && (write || r.next.kind === 'follow' || (early && !r.skip && !r.sent.length && r.contact.email));
  return [
    h('div', { class: 'title' }, logoOf(r), h('div', { class: 'grow' },
      h('h2', null, r.company, h('span', { class: 'chip ' + COLOR[r.stage] }, r.stage)),
      h('p', null, r.role && h('span', null, r.role), r.site && outside(`https://${r.site}`, r.site, icon('out', 12)), r.url && outside(r.url, 'Job ad', icon('out', 12)), button('link', 'Edit', () => editDetails(r))))),
    doing && card(null, spinner(doing)),
    r.remind && r.stage !== 'Interview' && (r.remind.what || r.next.kind === 'remind') && card(null, h('div', { class: 'row' }, icon('clock'), h('span', { class: 'grow' }, `${r.remind.what || 'Put off until'} ${day(r.remind.on)}`), button('link', 'Change', () => pickDate(r)), button('link', r.remind.what ? 'Done' : 'Bring it back', () => change(r.id, { remind: null })))),
    r.unread ? answerCard(r) : r.stage === 'Interview' ? interviewCard(r) : r.stage === 'Offer' ? offerCard(r) : null,
    writes && mailCard(r),
    r.next.kind === 'contact' && !doing && !writes && contactCard(r),
    early && !doing && !writes && applyCard(r),
    early && writes && r.url && card('Or apply on their site', h('div', { class: 'actions' }, applyButtons(r).slice(0, 2))),
    ['Applied', 'Contacted', 'Replied'].includes(r.stage) && !r.unread && !writes && waitCard(r),
    closed && card(null, h('div', { class: 'row' }, h('span', { class: 'grow soft' }, 'This one is closed.'), button('plain', 'Open it again', () => move([r.id], 'To apply')))),
    !doing && !closed && !r.contact.email && !writes && r.next.kind !== 'contact' && contactCard(r),
    jobCard(r), r.why.length > 0 && card(h('span', null, `Fit: ${r.fit} of 100`), h('ul', { class: 'why' }, r.why.map(([good, text]) => h('li', { class: good === null ? null : good ? 'yes' : 'no' }, icon(good === null ? 'minus' : good ? 'check' : 'close', 13), text)))),
    notesCard(r), historyCard(r),
  ];
}

// ---------------- what to do now ----------------

function applyButtons(r) {
  const applied = button(r.url ? 'plain' : 'main', 'I applied', () => move([r.id], 'Applied', { goOn: true }));
  const link = r.url && h('a', { class: 'main', href: r.url, target: '_blank', rel: 'noopener noreferrer', onclick() { applied.className = 'main'; link.className = 'plain'; } }, 'Open the job', icon('out', 13));
  return [link, applied, laterButton(r), button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true }))];
}
const laterButton = (r, what = '') => iconButton('clock', 'Not now: remind me later', (e) => menu(e.currentTarget, [['Tomorrow', 1], ['In 3 days', 3], ['Next week', 7]].map(([label, n]) => ({ label, act: attempt(() => later(r, inDays(n), what)) })).concat('-', { label: 'Pick a date', act: () => pickDate(r, what) })));
async function later(r, on, what) {
  await advance(r.id, () => api('update', { ids: [r.id], changes: { remind: { on, what } } }));
  toast(`${r.company} comes back on ${day(on)}`, { label: 'Undo', act: attempt(() => change(r.id, { remind: r.remind })) });
}
const pickDate = (r, what = '') => dialog({ title: 'Remind me', fields: [field('On', 'on', { type: 'date', required: true, value: r.remind?.on.slice(0, 10) ?? inDays(7), min: inDays(0) }), field('What for (optional)', 'what', { value: r.remind?.what ?? what, placeholder: 'Ask about the second round' })],
  save: ({ on, what }) => later(r, on, what) });

const applyCard = (r) => card(r.stage === 'Found' ? 'Is this one for you?' : 'Apply', h('p', { class: 'long' }, [r.location, r.pay, r.experience && `${r.experience} years`, r.posted && `posted ${day(r.posted)}`].filter(Boolean).join(' · ') || 'Nothing more is known about this job.'),
  h('div', { class: 'actions' }, applyButtons(r), r.stage === 'Found' && button('ghost', 'Keep for later', () => move([r.id], 'To apply', { goOn: true })), r.skip && reachable(r) && button('ghost', 'Write to ' + nameOf(r), () => redraw(r.id, { write: true }))));

function waitCard(r) {
  const last = r.sent.at(-1), more = reachable(r) && r.sent.length < 3;
  return card(r.next.text, h('p', { class: 'long' }, last ? `You wrote to ${nameOf(r)} ${ago(last.at) === 'now' ? 'just now' : ago(last.at)}.` : r.applied ? `You applied on ${day(r.applied, true)}.` : r.stage === 'Replied' ? 'You answered. Now it is their turn.' : 'You have not noted when you applied.',
    r.sent.length && r.sent.length < 3 && r.next.text.startsWith('Follow up') ? ' If nobody answers, the follow-up is ready for you that day.' : ''),
  h('div', { class: 'actions' }, button('plain', 'They answered', () => change(r.id, { stage: 'Replied', unread: true })), more && button('ghost', last ? 'Write again now' : `Write to ${nameOf(r)}`, () => redraw(r.id, { write: true })), laterButton(r, 'Check back'),
    r.stage !== 'Replied' && button('ghost', 'No answer', () => move([r.id], 'No answer', { goOn: true })), button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))));
}

function answerCard(r) {
  return card(h('span', null, `${nameOf(r)} answered`), r.reply ? h('p', { class: 'long' }, r.reply.text || 'The answer has no text. Open it in Gmail.') : h('p', { class: 'long' }, 'Answer from your own mailbox, then say here how it goes on.'),
    h('div', { class: 'actions' }, r.contact.email && h('a', { class: 'main', href: inGmail(`from:${r.reply?.from ?? r.contact.email}`), target: '_blank', rel: 'noopener noreferrer' }, 'Open in Gmail', icon('out', 13)),
      button('plain', 'I answered', () => change(r.id, { unread: false })), button('ghost', 'Interview agreed', () => interview(r)), button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))));
}

function interviewCard(r) {
  const over = r.next.text === 'How did it go?';
  return card(r.remind ? r.next.text : 'When is the interview?', h('p', { class: 'long' }, over ? 'Say what came out of it, or add the next round.' : r.remind ? 'It moves to the top of your list the day before.' : 'Add the date, and it moves to the top of your list the day before.'),
    h('div', { class: 'actions' }, button(over ? 'plain' : 'main', r.remind ? over ? 'Next round' : 'Change the date' : 'Add the date', () => interview(r)), r.remind && [button('plain', 'I got an offer', () => move([r.id], 'Offer')), button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))]));
}
const interview = (r) => dialog({ title: 'Interview', fields: [field('Day and time', 'on', { type: 'datetime-local', required: true, value: r.stage === 'Interview' ? r.remind?.on : '' })],
  save: ({ on }) => change(r.id, { stage: 'Interview', remind: { on, what: 'Interview' }, unread: false }) });
const offerCard = (r) => card('You have an offer', h('p', { class: 'long' }, 'Well done. Write down the pay and the date you must answer by, in your notes.'), h('div', { class: 'actions' }, laterButton(r), button('ghost', 'I said no', () => move([r.id], 'Not interested', { goOn: true }))));

// ---------------- writing ----------------

const inGmail = (search) => 'https://mail.google.com/mail/u/0/#search/' + encodeURIComponent(search);
const link = (to, text) => `https://mail.google.com/mail/?${new URLSearchParams({ view: 'cm', fs: 1, to, su: text.subject, body: text.body })}`.replaceAll('+', '%20');
const mailto = (to, text) => `mailto:${encodeURIComponent(to)}?subject=${encodeURIComponent(text.subject)}&body=${encodeURIComponent(text.body)}`;

function mailCard(r) {
  const { setup } = S, how = !r.contact.email ? 'linkedin' : setup.gmail ? 'gmail' : 'browser', n = r.sent.length, me = setup.you;
  const ready = readyOnes(), at = ready.findIndex((x) => x.id === r.id);
  const subject = h('input', { id: 'subject', value: r.draft.subject, maxLength: 300 }), body = grows(h('textarea', { value: r.draft.body, 'aria-label': 'The message', spellcheck: true }));
  const text = () => ({ subject: subject.value.trim(), body: body.value.trim() }), count = h('span'), saved = h('span', { role: 'status' });
  const counted = () => {
    const words = body.value.trim().split(/\s+/).filter(Boolean).length;
    count.textContent = how === 'linkedin' ? `${body.value.length} characters, an invitation has room for 200 to 300` : `${words} words${words > 125 && !n ? ', under 125 gets more answers' : ''}`;
  };
  counted(); body.addEventListener('input', counted);
  for (const input of [subject, body]) { autosave(input, r.id, () => ({ draft: text() }), () => { saved.textContent = 'Saved'; }); input.addEventListener('input', () => { saved.textContent = ''; }); }

  let attach = me.attach && !!me.resume;
  const resume = how === 'gmail' && h('button', { type: 'button', class: attach && 'on', 'aria-pressed': String(attach), onclick() {
    if (!me.resume) return go('you');
    attach = !attach; resume.className = attach ? 'on' : ''; resume.ariaPressed = attach; resume.replaceChildren(icon(attach ? 'check' : 'plus', 12), attach ? me.resume.name : 'Attach resume');
  } }, icon(attach ? 'check' : 'plus', 12), attach ? me.resume.name : 'Attach resume');

  const sent = () => advance(r.id, () => api('send', { id: r.id, after: n, how, attach, ...text() }));
  const thanks = () => toast(n ? `Follow-up sent to ${nameOf(r)}` : `Sent to ${nameOf(r)}`);
  const main = button('main', how === 'gmail' ? 'Send' : how === 'linkedin' ? 'Copy and open LinkedIn' : n ? 'Copy and open the thread' : 'Open in Gmail', async () => {
    const gap = (subject.value + body.value).match(GAP);
    if (gap) { body.focus(); throw new Error(`First replace ${gap[0]} with your own words.`); }
    if (how === 'gmail') {
      main.disabled = true; main.textContent = 'Sending';
      try { await sent(); thanks(); } finally { main.disabled = false; main.textContent = 'Send'; }
      return;
    }
    if (how === 'linkedin' || n) navigator.clipboard.writeText(body.value.trim());
    window.open(how === 'linkedin' ? r.contact.profile : n ? inGmail(`in:sent to:${r.contact.email}`) : link(r.contact.email, text()), '_blank', 'noopener');
    asks();
  });
  const foot = h('div', { class: 'actions send' });
  const otherApp = async () => { await flush(); location.href = mailto(r.contact.email, text()); asks(); };
  const usual = () => fill(foot, main, laterButton(r), how === 'browser' && !n && button('ghost', 'Other mail app', otherApp), button('ghost', n ? 'No follow-up' : 'Skip', skip), !n && button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true })));
  const asks = () => fill(foot, h('b', { class: 'grow' }, 'Did you send it?'), button('main', 'Yes, sent', async () => { await sent(); thanks(); }), button('ghost', 'Not yet', usual));
  const skip = async () => {
    await advance(r.id, () => api('update', { ids: [r.id], changes: { skip: true } }));
    toast(n ? `No follow-up to ${nameOf(r)}` : `No email to ${nameOf(r)}`, { label: 'Undo', act: attempt(() => change(r.id, { skip: false })) });
  };
  usual();

  const helper = setup.writer ? h('button', { type: 'button', onclick: attempt(async () => {
    const old = { ...r.draft }, written = r.written;
    await flush();
    helper.disabled = true; helper.lastChild.textContent = `${setup.writer} is writing`;
    try { await api('write', { id: r.id }); } finally { helper.disabled = false; helper.lastChild.textContent = `Write with ${setup.writer}`; }
    await refresh(); await redraw(r.id, { write: true });
    toast('Written. Read it before you send it.', { label: 'Undo', act: attempt(() => change(r.id, { draft: written ? old : null })) });
  }) }, icon('spark', 13), `Write with ${setup.writer}`)
    : h('button', { type: 'button', title: 'Paste it into the AI app you use, then paste its answer here', onclick: attempt(async () => copy((await api('prompt?id=' + r.id)).prompt)) }, icon('spark', 13), 'Copy a prompt for your AI');

  const from = r.contact.from, source = !r.contact.email ? null : /^https?:/.test(from) && URL.canParse(from) ? outside(from, `Printed on ${new URL(from).hostname.replace('www.', '')}`, icon('out', 11)) : from ? `From ${from}` : null;
  return h('section', { class: 'card mail', 'aria-label': 'Message' },
    h('header', null, h('b', null, how === 'linkedin' ? 'LinkedIn message' : n ? `Follow-up ${n} of 2` : 'New message'), h('span', { class: 'row' }, at >= 0 && `${at + 1} of ${ready.length} ready`, iconButton('copy', 'Copy the message', attempt(() => copy([subject.value, body.value].filter(Boolean).join('\n\n')))))),
    h('div', { class: 'line' }, h('span', null, 'From'), setup.gmail && how === 'gmail' ? h('span', { class: 'cut' }, setup.gmail) : how === 'linkedin' ? 'Your LinkedIn' : h('span', null, 'Your own mailbox. ', h('a', { class: 'link', href: '/?page=settings', 'data-go': 'settings' }, 'Connect Gmail'), ' to send from here')),
    h('div', { class: 'line' }, h('span', null, 'To'), h('div', { class: 'address grow' }, h('span', { class: 'to' }, h('span', { class: 'face', 'aria-hidden': 'true' }, initial(nameOf(r))), h('span', { class: 'cut' }, nameOf(r))), h('span', { class: 'soft small' }, r.contact.name && r.contact.email)), button('link small', 'Edit', () => editContact(r))),
    how !== 'linkedin' && h('div', { class: 'line' }, h('label', { htmlFor: 'subject' }, 'Subject'), subject),
    body,
    r.wrote_before && !n && h('p', { class: 'warn' }, `You already wrote to this address on ${day(r.wrote_before.at)}, about ${[r.wrote_before.role, r.wrote_before.company].filter(Boolean).join(' at ')}. `, button(null, 'Open it', () => open(r.wrote_before.id))),
    r.contact.email && r.contact.checked === false && h('p', { class: 'warn' }, 'The AI named this address, but this app could not see it on the page. Look yourself first. ', button(null, 'It is right', () => change(r.id, { contact: { ...r.contact, checked: true } }))),
    h('div', { class: 'under' }, helper, resume, source, h('span', { class: 'grow' }), saved, count),
    foot);
}

// ---------------- who to write to ----------------

function contactCard(r) {
  const c = r.contact, { searcher } = S.setup, people = `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(`${r.company} ${c.name || 'founder'}`)}`;
  const looks = searcher || r.site;
  return card(h('span', null, 'Who to write to'),
    c.name || c.profile ? h('p', { class: 'long' }, [c.name, c.role].filter(Boolean).join(', '), c.profile && [' ', outside(c.profile, 'Profile', icon('out', 12))]) : h('p', { class: 'long' }, c.bad ? `The email to ${c.bad} came back. That address does not work.` : 'Nobody yet. With a name and an address you can write to them directly.'),
    h('div', { class: 'actions' }, looks && !(r.searched && !c.bad) && button('plain', searcher ? c.name ? 'Find the address' : 'Find someone' : `Look on ${r.site}`, () => { research(r.id); }, { title: searcher ? `${searcher} searches the web, about a minute. Only an address that is printed on a page is used.` : null }),
      onLinkedIn(r) && button('plain', 'Write on LinkedIn', () => redraw(r.id, { write: true })), button(looks || onLinkedIn(r) ? 'ghost' : 'plain', c.name ? 'Edit' : 'Add someone you know', () => editContact(r)), !onLinkedIn(r) && h('a', { class: 'ghost', href: people, target: '_blank', rel: 'noopener noreferrer' }, 'Look on LinkedIn', icon('out', 12))),
    r.searched && !c.email && h('p', { class: 'soft small' }, 'Already searched: no address is printed anywhere we looked.'));
}
const editContact = (r) => dialog({ title: 'Who to write to', hint: 'Only use an address they give out themselves.', fields: [h('div', { class: 'pair' }, field('Name', 'name', { value: r.contact.name ?? '' }), field('What they do', 'role', { value: r.contact.role ?? '', placeholder: 'Founder' })),
  field('Email', 'email', { type: 'email', value: r.contact.email ?? '' }), field('LinkedIn or other profile', 'profile', { value: r.contact.profile ?? '', placeholder: 'https://' })],
async save(given) {
  const same = given.email === (r.contact.email ?? '');
  await change(r.id, { contact: { ...given, from: same ? r.contact.from : 'you', checked: same ? r.contact.checked : true } });
} });

// ---------------- the rest ----------------

function jobCard(r) {
  const facts = [['Place', r.location], ['Pay', r.pay], ['Experience', r.experience && `${r.experience} years`], ['Posted', r.posted && day(r.posted, true)], ['Found on', r.source], ['Check', r.hints], ['Applied', r.applied && day(r.applied, true)],
    ['Contact', r.contact.email && [r.contact.name, r.contact.role].filter(Boolean).join(', ')], ['Paper', r.paper && outside(r.paper.url, r.paper.title)]].filter(([, v]) => v);
  const about = r.about && h('p', { class: 'long short' }, r.about);
  return (facts.length || about || r.same_company.length) ? card(r.paper ? 'The person' : r.role ? 'The job' : 'The company', h('dl', { class: 'facts' }, facts.flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
    about, about && r.about.length > 330 && button('link small', 'Show all', (e) => { e.target.textContent = about.classList.toggle('short') ? 'Show all' : 'Show less'; }),
    r.same_company.length > 0 && h('p', { class: 'soft small' }, `Also at ${r.company}: `, r.same_company.flatMap((o, i) => [i > 0 && ', ', button('link', `${o.role || 'the company'} (${o.stage})`, () => open(o.id))]))) : null;
}

const editDetails = (r) => dialog({ title: 'Edit', fields: [h('div', { class: 'pair' }, field('Company', 'company', { value: r.company, required: true }), field('Role', 'role', { value: r.role })), field('Website', 'site', { value: r.site, placeholder: 'example.com' }),
  field('Link to the job', 'url', { value: r.url, placeholder: 'https://' }), h('div', { class: 'pair' }, field('Place', 'location', { value: r.location }), field('Pay', 'pay', { value: r.pay }))], save: (given) => change(r.id, given) });

function notesCard(r) {
  const notes = grows(h('textarea', { class: 'notes', value: r.notes, 'aria-label': 'Notes', placeholder: 'Anything to remember. The AI reads it too when it writes.' }));
  autosave(notes, r.id, () => ({ notes: notes.value }));
  return card('Notes', notes);
}

function historyCard(r) {
  const events = [...r.log.filter((l) => !/^(Wrote to|Follow-up)/.test(l.what)).map((l) => [l.at, h('li', null, h('span', null, l.what), h('time', { dateTime: l.at, title: l.at.replace('T', ' ') }, day(l.at)))]),
    ...r.sent.map((s, i) => [s.at, h('li', null, h('details', null, h('summary', null, h('span', null, `${i ? `Follow-up ${i}` : 'Wrote'} to ${s.to || nameOf(r)}`), h('time', { dateTime: s.at }, day(s.at))), h('div', { class: 'long' }, s.subject && `${s.subject}\n\n`, s.body)))])];
  return card('What happened', h('ul', { class: 'log' }, events.sort((a, b) => b[0].localeCompare(a[0])).map((e) => e[1])));
}
