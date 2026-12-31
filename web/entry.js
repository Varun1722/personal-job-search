// Everything about one application: what to do now, who to write to, the job, your notes and what happened so far.
import { ago, api, attempt, copy, day, dialog, field, fill, go, grows, h, icon, iconButton, inDays, initial, menu, moment, outside, paper, rightNow, spinner, toast } from './ui.js';
import { S, refresh } from './state.js';
import { COLOR, addCompany, advance, autosave, change, clientOf, companyField, flush, isWorking, logoOf, move, named, open, readyOnes, redraw, research, throughField, titleOf, viaOf } from './pipeline.js';

const card = (title, ...kids) => h('section', { class: 'card' }, title && h('h3', null, title), ...kids);
const button = (kind, label, onclick, props) => h('button', { type: 'button', class: kind, onclick: attempt(onclick), ...props }, label);
const nameOf = (r) => r.contact.name || r.contact.email || 'them';
const onLinkedIn = (r) => /^https?:\/\/([\w-]+\.)?linkedin\.com\//.test(r.contact.profile);
const reachable = (r) => r.contact.email || onLinkedIn(r);
const others = (r) => (r.people ?? []).filter((p) => reachable({ contact: p }));  // who else there is to write to
const known = (p) => [p.role, p.name && (p.email || 'On LinkedIn'), p.email && p.checked === false && 'not confirmed'].filter(Boolean).join(' · ') || 'Shared inbox';
const writeTo = attempt((r, p) => change(r.id, { contact: p, people: [...r.people.filter((x) => x !== p), r.contact] }));
const GAP = /\[[A-Za-z][^\]\n]{2,}\](?!\()/;  // a part of a draft that only you can write

export function drawEntry(r, { write } = {}) {
  const doing = isWorking(r.id), early = ['Found', 'To apply'].includes(r.stage), closed = r.group === 'closed';
  const writes = !doing && reachable(r) && (write || r.later || r.missed || r.next.kind === 'follow' || (early && !r.skip && !r.sent.length && r.contact.email));
  const mail = writes && mailCard(r), theirs = r.paper && paperCard(r, mail ? async () => mail.show((await api('entry?id=' + r.id)).draft) : null), read = mail && isOpen(r);
  return [
    h('div', { class: 'title' }, logoOf(r), h('div', { class: 'grow' },
      h('h2', null, titleOf(r), h('span', { class: 'chip ' + COLOR[r.stage] }, r.stage)),
      h('p', null, titleOf(r) !== r.company && h('span', null, r.company), r.role && h('span', null, r.role), r.site && outside(`https://${r.site}`, r.site, icon('out', 12)), r.url && outside(r.url, r.recruiter ? 'Their page' : 'Job ad', icon('out', 12)), button('link', 'Edit', () => editDetails(r)),
        !r.role && !r.paper && button('link', r.recruiter ? 'Not a recruiter' : 'Is a recruiter', () => change(r.id, { recruiter: !r.recruiter }))))),
    doing && card(null, spinner(doing)),
    r.remind && r.stage !== 'Interview' && (r.remind.what || r.next.kind === 'remind') && card(null, h('div', { class: 'row' }, icon('clock'), h('span', { class: 'grow' }, `${r.remind.what || 'Put off until'} ${day(r.remind.on)}`), button('link', 'Change', () => pickDate(r)), button('link', r.remind.what ? 'Done' : 'Bring it back', () => change(r.id, { remind: null })))),
    r.unread ? answerCard(r) : r.stage === 'Interview' ? interviewCard(r) : r.stage === 'Offer' ? offerCard(r) : null,
    read && theirs, mail,
    r.next.kind === 'contact' && !doing && !writes && contactCard(r),
    early && !doing && !writes && (r.recruiter ? joinCard(r) : applyCard(r)),
    early && writes && r.url && !r.recruiter && card('Or apply on their site', h('div', { class: 'actions' }, applyButtons(r).slice(0, 2))),
    ['Applied', 'Contacted', 'Replied'].includes(r.stage) && !r.unread && !writes && (r.recruiter ? touchCard(r) : waitCard(r)),
    r.recruiter && theirJobs(r),
    closed && card(null, h('div', { class: 'row' }, h('span', { class: 'grow soft' }, 'This one is closed.'), button('plain', 'Open it again', () => move([r.id], 'To apply')))),
    !doing && !closed && !r.contact.email && !writes && r.next.kind !== 'contact' && contactCard(r),
    !read && theirs, jobCard(r), r.why.length > 0 && card(h('span', null, `Fit: ${r.fit} of 100`), h('ul', { class: 'why' }, r.why.map(([good, text]) => h('li', { class: good === null ? null : good ? 'yes' : 'no' }, icon(good === null ? 'minus' : good ? 'check' : 'close', 13), text)))),
    notesCard(r), historyCard(r),
  ];
}

// ---------------- what to do now ----------------

function applyButtons(r) {
  const applied = button(r.url ? 'plain' : 'main', 'I applied', () => move([r.id], 'Applied', { goOn: true }));
  const link = r.url && h('a', { class: 'main', href: r.url, target: '_blank', rel: 'noopener noreferrer', onclick() { applied.className = 'main'; link.className = 'plain'; } }, 'Open the job', icon('out', 13));
  return [link, applied, laterButton(r), button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true }))];
}
const laterButton = (r, what = '') => iconButton('clock', 'Not now: remind me later', (e) => menu(e.currentTarget, [['Tomorrow', 1], ['In 3 days', 3], ['Next week', 7]].map(([label, n]) => ({ label, act: attempt(() => putOff(r, inDays(n), what)) })).concat('-', { label: 'Pick a date', act: () => pickDate(r, what) })));
async function putOff(r, on, what) {
  await advance(r.id, () => api('update', { ids: [r.id], changes: { remind: { on, what } } }));
  toast(`${r.company} comes back on ${day(on)}`, { label: 'Undo', act: attempt(() => change(r.id, { remind: r.remind })) });
}
const pickDate = (r, what = '') => dialog({ title: 'Remind me', fields: [field('On', 'on', { type: 'date', required: true, value: r.remind?.on.slice(0, 10) ?? inDays(7), min: inDays(0) }), field('What for (optional)', 'what', { value: r.remind?.what ?? what, placeholder: 'Ask about the second round' })],
  save: ({ on, what }) => putOff(r, on, what) });

const applyCard = (r) => card(r.stage === 'Found' ? 'Is this one for you?' : 'Apply', h('p', { class: 'long' }, [r.location, r.pay, r.experience && `${r.experience} years`, r.posted && `posted ${day(r.posted)}`].filter(Boolean).join(' · ') || 'Nothing more is known about this job.'),
  h('div', { class: 'actions' }, applyButtons(r), r.stage === 'Found' && button('ghost', 'Keep for later', () => move([r.id], 'To apply', { goOn: true })), r.skip && reachable(r) && button('ghost', 'Write to ' + nameOf(r), () => redraw(r.id, { write: true }))));

const joinCard = (r) => card('Get in touch', h('p', { class: 'long' }, 'Give them your resume on their site, or write to someone there.'),
  h('div', { class: 'actions' }, r.url && h('a', { class: 'main', href: r.url, target: '_blank', rel: 'noopener noreferrer' }, 'Open their page', icon('out', 13)), button(r.url ? 'plain' : 'main', 'We are in touch', () => move([r.id], 'Contacted')), laterButton(r), button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true }))));

function touchCard(r) {
  const last = [r.reply && [r.reply.at, 'They wrote to you'], r.sent.length && [r.sent.at(-1).at, `You wrote to ${nameOf(r)}`]].filter(Boolean).sort().at(-1);
  return card(r.next.text, h('p', { class: 'long' }, last ? `${last[1]} ${ago(last[0]) === 'now' ? 'just now' : ago(last[0])}. ` : '', 'After a month without a word, a short “I am still looking” puts you back on top of their list.'),
    h('div', { class: 'actions' }, reachable(r) && button('plain', `Write to ${nameOf(r)}`, () => redraw(r.id, { write: true })), button(reachable(r) ? 'ghost' : 'plain', 'We talked', () => putOff(r, inDays(30), '')), button('ghost', 'They answered', () => change(r.id, { stage: 'Replied', unread: true })),
      button('ghost', 'Interview agreed', () => interview(r)), button('ghost', 'Stop', () => move([r.id], 'Not interested', { goOn: true }))));
}

function theirJobs(r) {
  const jobs = S.rows.filter((x) => x.via === r.id);
  return card(h('span', null, 'Jobs from them'), jobs.length > 0 && h('ul', { class: 'log' }, jobs.map((x) => h('li', null, button('link', [x.role, clientOf(x)].filter(Boolean).join(', ') || 'A job', () => open(x.id)), h('span', { class: 'chip ' + COLOR[x.stage] }, x.stage)))),
    h('div', { class: 'actions' }, button('plain', 'Add a job from them', () => addCompany({ via: r.company }))));
}

function waitCard(r) {
  const last = r.sent.at(-1), more = reachable(r) && r.sent.length < (r.paper ? 2 : 3);
  return card(r.next.text, h('p', { class: 'long' }, last ? `You wrote to ${nameOf(r)} ${ago(last.at) === 'now' ? 'just now' : ago(last.at)}.` : r.applied ? `You applied on ${day(r.applied, true)}.` : r.stage === 'Replied' ? 'You answered. Now it is their turn.' : 'You have not noted when you applied.',
    r.sent.length && r.sent.length < 3 && r.next.text.startsWith('Follow up') ? ' If nobody answers, the follow-up is ready for you that day.' : ''),
  h('div', { class: 'actions' }, button('plain', 'They answered', () => change(r.id, { stage: 'Replied', unread: true })), more && button('ghost', last ? 'Write again now' : `Write to ${nameOf(r)}`, () => redraw(r.id, { write: true })), laterButton(r, 'Check back'),
    r.stage !== 'Replied' && button('ghost', 'No answer', () => move([r.id], 'No answer', { goOn: true })), button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))));
}

function answerCard(r) {
  const from = r.reply?.from ?? r.contact.email, invited = r.stage === 'Interview' && r.remind;
  return card(h('span', null, invited ? `Invited for ${moment(r.remind.on)}` : `${r.contact.name || from || r.company} ${r.sent.length || r.applied ? 'answered' : 'wrote to you'}`),
    r.reply ? h('p', { class: 'long' }, r.reply.text || 'The email has no text. Open it in Gmail.') : h('p', { class: 'long' }, 'Answer from your own mailbox, then say here how it goes on.'),
    h('div', { class: 'actions' }, from && h('a', { class: 'main', href: inGmail(`from:${from}`), target: '_blank', rel: 'noopener noreferrer' }, 'Open in Gmail', icon('out', 13)),
      button('plain', 'I answered', () => change(r.id, { unread: false })), button('ghost', invited ? 'Change the date' : 'Interview agreed', () => interview(r)), r.recruiter ? button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true })) : button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))));
}

function interviewCard(r) {
  const over = r.next.text === 'How did it go?';
  return card(r.remind ? r.next.text : 'When is the interview?', h('p', { class: 'long' }, over ? 'Say what came out of it, or add the next round.' : r.remind ? 'It moves to the top of your list the day before.' : 'Add the date, and it moves to the top of your list the day before.'),
    h('div', { class: 'actions' }, button(over ? 'plain' : 'main', r.remind ? over ? 'Next round' : 'Change the date' : 'Add the date', () => interview(r)), r.remind && [button('plain', 'I got an offer', () => move([r.id], 'Offer')), r.recruiter ? button('ghost', 'Over, stay in touch', () => move([r.id], 'Contacted')) : button('ghost', 'Rejected', () => move([r.id], 'Rejected', { goOn: true }))]));
}
const interview = (r) => dialog({ title: 'Interview', fields: [field('Day and time', 'on', { type: 'datetime-local', required: true, value: r.stage === 'Interview' ? r.remind?.on : '' })],
  save: ({ on }) => change(r.id, { stage: 'Interview', remind: { on, what: 'Interview' }, unread: false }) });
const offerCard = (r) => card('You have an offer', h('p', { class: 'long' }, 'Well done. Write down the pay and the date you must answer by, in your notes.'), h('div', { class: 'actions' }, laterButton(r), button('ghost', 'I said no', () => move([r.id], 'Not interested', { goOn: true }))));

// ---------------- writing ----------------

const isOpen = (r) => !r.sent.length && !r.later;  // the first email can still become a different one

// What the email to a researcher is built from: their paper, what you found interesting in it, and your own ideas. `retell` shows them in the email while you type.
function paperCard(r, retell) {
  const all = r.papers ?? [], now = all.find((x) => x.url === r.paper.url) ?? r.paper, more = all.filter((x) => x !== now);
  const box = (name, label, placeholder) => {
    const area = grows(h('textarea', { class: 'notes', value: r[name] ?? '', placeholder }));
    autosave(area, r.id, () => ({ [name]: area.value }), retell);
    return h('label', { class: 'field' }, label, area);
  };
  const instead = async (x) => {
    await change(r.id, { paper: x, about: x.about, draft: null });
    toast('The email is about this paper now', { label: 'Undo', act: attempt(() => change(r.id, { paper: r.paper, about: r.about, draft: r.written ? r.draft : null })) });
  };
  return card(isOpen(r) ? 'Read it first' : 'Their paper', paper(now), r.about && long(r.about),
    more.length > 0 && h('details', null, h('summary', null, `${more.length} more by them`), more.map((x) => h('div', { class: 'row' }, h('div', { class: 'grow' }, paper(x)), isOpen(r) && button('ghost small', 'Write about this', () => instead(x))))),
    box('liked', 'What did you find interesting in it?', 'I liked that you …'), box('ideas', 'Your own ideas or questions', 'I wonder if it also works for … In my own project I …'),
    isOpen(r) && h('p', { class: 'soft small' }, !r.written ? 'The email is built from these two. Write them the way you would say them.' : S.setup.writer && `After a change here, press “Write with ${S.setup.writer}” again.`));
}

const inGmail = (search) => 'https://mail.google.com/mail/u/0/#search/' + encodeURIComponent(search);
const link = (to, text) => `https://mail.google.com/mail/?${new URLSearchParams({ view: 'cm', fs: 1, to, su: text.subject, body: text.body })}`.replaceAll('+', '%20');
const mailto = (to, text) => `mailto:${encodeURIComponent(to)}?subject=${encodeURIComponent(text.subject)}&body=${encodeURIComponent(text.body)}`;

// Good times to send, as in Gmail: 8 in the morning and 1 in the afternoon. The one you picked last comes first.
function goodTimes() {
  const now = new Date(), hour = now.getHours(), monday = (8 - now.getDay()) % 7 || 7, morning = (n) => `${inDays(n)}T08:00`, afternoon = (n) => `${inDays(n)}T13:00`;
  const times = [hour < 7 && ['This morning', morning(0)], hour < 12 && ['This afternoon', afternoon(0)], ['Tomorrow morning', morning(1)], ['Tomorrow afternoon', afternoon(1)],
    [new Date(morning(2)).toLocaleDateString('en-GB', { weekday: 'long' }) + ' morning', morning(2)], monday > 2 && ['Monday morning', morning(monday)]].filter(Boolean);
  const last = localStorage.sendAt;
  return last > rightNow() && !times.some(([, on]) => on === last) ? [['Same time as before', last], ...times] : times;
}

function mailCard(r) {
  const { setup } = S, how = !r.contact.email ? 'linkedin' : setup.gmail ? 'gmail' : 'browser', n = r.sent.length, me = setup.you, { later } = r;
  const ready = readyOnes(), at = ready.findIndex((x) => x.id === r.id);
  // A scheduled email cannot be changed here: what goes out is what you saw when you scheduled it.
  const subject = h('input', { id: 'subject', value: r.draft.subject, maxLength: 300, readOnly: !!later }), body = grows(h('textarea', { value: r.draft.body, 'aria-label': 'The message', spellcheck: true, readOnly: !!later }));
  const text = () => ({ subject: subject.value.trim(), body: body.value.trim() }), count = h('span'), saved = h('span', { role: 'status' }), most = r.paper ? 150 : 125;
  const counted = () => {
    const words = body.value.trim().split(/\s+/).filter(Boolean).length;
    count.textContent = how === 'linkedin' ? `${body.value.length} characters, an invitation has room for 200 to 300` : `${words} words${words > most && !n ? `, under ${most} gets more answers` : ''}`;
  };
  counted(); body.addEventListener('input', counted);
  for (const input of [subject, body]) { autosave(input, r.id, () => ({ draft: text() }), () => { saved.textContent = 'Saved'; }); input.addEventListener('input', () => { saved.textContent = ''; }); }

  let attach = later ? later.attach : me.attach && !!me.resume && !r.paper;  // with a resume, a question about a paper reads like an application
  const resume = how === 'gmail' && (!later || attach) && h('button', { type: 'button', class: attach && 'on', disabled: !!later, 'aria-pressed': String(attach), onclick() {
    if (!me.resume) return go('you');
    attach = !attach; resume.className = attach ? 'on' : ''; resume.ariaPressed = attach; resume.replaceChildren(icon(attach ? 'check' : 'plus', 12), attach ? me.resume.name : 'Attach resume');
  } }, icon(attach ? 'check' : 'plus', 12), attach ? me.resume?.name ?? 'Your resume' : 'Attach resume');

  const complete = () => {
    const gap = (subject.value + body.value).match(GAP);
    if (gap) { body.focus(); throw new Error(`First replace ${gap[0]} with your own words.`); }
  };
  const sent = (by) => advance(r.id, () => api('send', { id: r.id, after: n, how: by, attach, ...text() }));
  const thanks = () => toast(n && !r.recruiter ? `Follow-up sent to ${nameOf(r)}` : `Sent to ${nameOf(r)}`);
  const label = how === 'gmail' ? later ? 'Send now' : 'Send' : how === 'linkedin' ? 'Copy and open LinkedIn' : n ? 'Copy and open the thread' : 'Open in Gmail';
  const main = button(later ? 'ghost' : 'main', label, async () => {
    complete();
    if (how !== 'gmail') return elsewhere();
    main.disabled = true; main.textContent = 'Sending';
    try { await sent('gmail'); thanks(); } finally { main.disabled = false; main.textContent = label; }
  });
  const elsewhere = () => {
    if (how === 'linkedin' || n) navigator.clipboard.writeText(body.value.trim());
    window.open(how === 'linkedin' ? r.contact.profile : n ? inGmail(`in:sent to:${r.contact.email}`) : link(r.contact.email, text()), '_blank', 'noopener');
    if (how === 'gmail') toast(`In Gmail, use the arrow beside Send${attach ? ', and add your resume there: a link cannot carry it' : ''}`);
    asks();
  };
  const foot = h('div', { class: 'actions send' });
  const otherApp = async () => { await flush(); location.href = mailto(r.contact.email, text()); asks(); };
  const usual = () => (later ? fill(foot, button('plain', 'Change the time', times), button('ghost', 'Cancel and edit', unplan), main)
    : fill(foot, main, how === 'gmail' ? button('plain', [icon('clock', 15), 'Schedule'], times, { title: 'Schedule send' }) : laterButton(r), how === 'browser' && !n && button('ghost', 'Other mail app', otherApp),
      r.recruiter && r.stage !== 'To apply' ? button('ghost', 'Not now', () => putOff(r, inDays(30), '')) : button('ghost', n ? 'No follow-up' : 'Skip', skip), !n && button('ghost', 'Not interested', () => move([r.id], 'Not interested', { goOn: true }))));
  const asks = () => fill(foot, h('b', { class: 'grow' }, how === 'gmail' ? 'Did you schedule it in Gmail?' : 'Did you send it?'), button('main', how === 'gmail' ? 'Yes' : 'Yes, sent', async () => { await sent(how === 'linkedin' ? how : 'browser'); if (how === 'gmail') toast('Noted. Gmail sends it'); else thanks(); }), button('ghost', 'Not yet', usual));

  const times = (e) => {
    complete();
    const pick = () => dialog({ title: 'Schedule send', hint: 'The time is your own. For a company abroad, think of their morning.', button: 'Schedule send', save: ({ on }) => plan(on),
      fields: [field('Date and time', 'on', { type: 'datetime-local', required: true, min: rightNow(), value: later?.on ?? `${inDays(1)}T08:00` })] });
    menu(e.currentTarget, [...goodTimes().map(([name, on]) => ({ label: name, hint: moment(on, true), act: attempt(() => plan(on)) })), { label: 'Pick date and time', act: pick },
      ...(later ? [] : ['-', { label: 'Remind me instead', act: () => pickDate(r) }])],
    ['Goes out from this computer, so leave it on with Job Finder running. ', !later && button('link', 'Off then? Schedule it in Gmail', elsewhere)]);
  };
  const plan = async (on) => {
    const act = () => api('schedule', { id: r.id, after: n, on, attach, ...text() });
    if (later) { await act(); await refresh(); await redraw(r.id); } else await advance(r.id, act);
    localStorage.sendAt = on;
    toast(`Goes out to ${nameOf(r)} ${moment(on)}`, !later && { label: 'Undo', act: attempt(unplan) });
  };
  const unplan = async () => {
    await api('schedule', { id: r.id, on: '' });
    await refresh(); await open(r.id, { write: true });
  };
  const skip = async () => {
    await advance(r.id, () => api('update', { ids: [r.id], changes: { skip: true } }));
    toast(n ? `No follow-up to ${nameOf(r)}` : `No email to ${nameOf(r)}`, { label: 'Undo', act: attempt(() => change(r.id, { skip: false })) });
  };
  usual();

  const helper = later ? null : setup.writer ? h('button', { type: 'button', onclick: attempt(async () => {
    const old = { ...r.draft }, written = r.written;
    await flush();
    helper.disabled = true; helper.lastChild.textContent = `${setup.writer} is writing`;
    try { await api('write', { id: r.id }); } finally { helper.disabled = false; helper.lastChild.textContent = `Write with ${setup.writer}`; }
    await refresh(); await redraw(r.id, { write: true });
    toast('Written. Read it before you send it.', { label: 'Undo', act: attempt(() => change(r.id, { draft: written ? old : null })) });
  }) }, icon('spark', 13), `Write with ${setup.writer}`)
    : h('button', { type: 'button', title: 'Paste it into the AI app you use, then paste its answer here', onclick: attempt(async () => copy((await api('prompt?id=' + r.id)).prompt)) }, icon('spark', 13), 'Copy a prompt for your AI');

  // Who it goes to, how sure the address is, and who else there is.
  const first = !later && !n, look = first && setup.searcher && !r.paper && clientOf(r) && (() => { research(r.id); });
  const choices = first ? [...others(r).map((p) => ({ label: p.name || p.email, below: known(p), act: () => writeTo(r, p) })), look && { label: 'Search for someone else', act: look }].filter(Boolean) : [];
  const face = [h('span', { class: 'face', 'aria-hidden': 'true' }, initial(nameOf(r))), h('span', { class: 'cut' }, nameOf(r))];
  const to = choices.length ? h('button', { type: 'button', class: 'to', title: 'Write to someone else there', 'aria-haspopup': 'menu', onclick: (e) => menu(e.currentTarget, choices) }, face, icon('down', 11)) : h('span', { class: 'to' }, face);
  const about = [r.contact.role, how !== 'linkedin' && r.contact.note, r.shared && (r.contact.name ? `This inbox is shared, so it may not reach ${r.contact.name}.` : 'This inbox is shared.')].filter(Boolean);
  const doubt = r.contact.checked === false, check = (doubt || /takes every name/.test(r.contact.note)) && button(null, 'Copy and check on Allegrow', () => {
    navigator.clipboard.writeText(r.contact.email);
    window.open('https://www.allegrow.co/email-verifier', '_blank', 'noopener');
  }, { title: 'A free checker that can often tell. It only lets people in, so this app cannot ask it for you.' });
  const from = r.contact.from, source = !r.contact.email ? null : /^https?:/.test(from) && URL.canParse(from) ? outside(from, `${r.contact.checked === false ? 'Said to be' : 'Printed'} on ${new URL(from).hostname.replace('www.', '')}`, icon('out', 11)) : from ? `From ${from}` : null;
  const show = (draft) => { subject.value = draft.subject; body.value = draft.body; body.fit(); counted(); };
  return Object.assign(h('section', { class: 'card mail', 'aria-label': 'Message' },
    h('header', null, h('b', { class: 'at' }, later ? [icon('clock', 14), `Goes out ${moment(later.on)}`] : how === 'linkedin' ? 'LinkedIn message' : n ? r.paper ? 'Reminder' : r.recruiter ? 'Check-in' : `Follow-up ${n} of 2` : 'New message'), h('span', { class: 'row' }, at >= 0 && `${at + 1} of ${ready.length} ready`, iconButton('copy', 'Copy the message', attempt(() => copy([subject.value, body.value].filter(Boolean).join('\n\n')))))),
    r.missed && h('p', { class: 'warn' }, r.missed),
    h('div', { class: 'line' }, h('span', null, 'From'), setup.gmail && how === 'gmail' ? h('span', { class: 'cut' }, setup.gmail) : how === 'linkedin' ? 'Your LinkedIn' : h('span', null, 'Your own mailbox. ', h('a', { class: 'link', href: '/?page=settings', 'data-go': 'settings' }, 'Connect Gmail'), ' to send or schedule from here')),
    h('div', { class: 'line' }, h('span', null, 'To'), h('div', { class: 'address grow' }, to, h('span', { class: 'soft small' }, r.contact.name && r.contact.email),
      about.length > 0 && h('p', { class: 'soft' }, about.join(' · '), r.shared && look && !r.searched && [' ', h('button', { type: 'button', onclick: look }, 'Find a direct address')], !doubt && check && [' ', check])), !later && button('link small', 'Edit', () => editContact(r))),
    how !== 'linkedin' && h('div', { class: 'line' }, h('label', { htmlFor: 'subject' }, 'Subject'), subject),
    body,
    r.wrote_before && !n && !later && h('p', { class: 'warn' }, `${r.wrote_before.planned ? 'An email to this address goes out' : 'You already wrote to this address'} on ${day(r.wrote_before.at)}, about ${[r.wrote_before.role, r.wrote_before.company].filter(Boolean).join(' at ')}. `, button(null, 'Open it', () => open(r.wrote_before.id))),
    r.contact.email && doubt && !later && h('p', { class: 'warn' }, r.contact.from ? 'The AI named this address, but this app could not see it on the page. Look yourself first. ' : 'This app could not confirm this address, so it may not exist. ', check, ' · ', button(null, 'It is right', () => change(r.id, { contact: { ...r.contact, checked: true, from: r.contact.from || 'you', note: '' } }))),
    h('div', { class: 'under' }, helper, resume, source, h('span', { class: 'grow' }), saved, count),
    later && h('p', { class: 'warn soft' }, `It goes out from ${(later.by ?? setup.computer) === setup.computer ? 'this computer, so leave it on' : 'your other computer, where you scheduled it, so leave that one on'} with Job Finder running. If it is off then, the email goes out when it is back. If that is hours later, it waits here for you.`),
    foot), { show });
}

// ---------------- who to write to ----------------

function contactCard(r) {
  const c = r.contact, { searcher } = S.setup, firm = clientOf(r), whom = firm ? `${firm} ${c.name || (r.recruiter ? 'recruiter' : 'founder')}` : viaOf(r) && `${viaOf(r)} recruiter`;
  const people = whom && `https://www.linkedin.com/search/results/people/?keywords=${encodeURIComponent(whom)}`, looks = r.site || (firm && searcher);
  return card(h('span', null, 'Who to write to'),
    (c.name || c.profile) && h('p', { class: 'long' }, [c.name, c.role].filter(Boolean).join(', '), c.profile && [' ', outside(c.profile, 'Profile', icon('out', 12))]),
    c.bad ? h('p', { class: 'long' }, `The email to ${c.bad} came back. That address does not work.`) : !(c.name || c.profile) && h('p', { class: 'long' }, 'Nobody yet. With a name and an address you can write to them directly.'),
    others(r).map((p) => h('div', { class: 'row other' }, h('span', { class: 'two grow' }, p.name || p.email, h('small', null, known(p))), button('plain', 'Write', () => writeTo(r, p), { 'aria-label': `Write to ${p.name || p.email}` }))),
    h('div', { class: 'actions' }, looks && button(r.searched ? 'ghost' : 'plain', r.searched ? 'Search again' : searcher ? c.name ? 'Find the address' : 'Find someone' : `Look on ${r.site}`, () => { research(r.id); }, { title: searcher ? `${searcher} looks for the address of ${r.recruiter ? 'a recruiter there' : 'someone in HR or a founder'}. This takes about two minutes.` : null }),
      onLinkedIn(r) && button('plain', 'Write on LinkedIn', () => redraw(r.id, { write: true })), button(looks || onLinkedIn(r) ? 'ghost' : 'plain', c.name ? 'Edit' : 'Add someone you know', () => editContact(r)), people && !onLinkedIn(r) && h('a', { class: 'ghost', href: people, target: '_blank', rel: 'noopener noreferrer' }, 'Look on LinkedIn', icon('out', 12))),
    r.searched && !c.bad && !others(r).some((p) => p.email) && h('p', { class: 'soft small' }, 'Already searched: nobody there has an address that we could find or confirm.'));
}
const editContact = (r) => dialog({ title: 'Who to write to', hint: 'Only use an address they give out themselves.', fields: [h('div', { class: 'pair' }, field('Name', 'name', { value: r.contact.name ?? '' }), field('What they do', 'role', { value: r.contact.role ?? '', placeholder: 'Founder' })),
  field('Email', 'email', { type: 'email', value: r.contact.email ?? '' }), field('LinkedIn or other profile', 'profile', { value: r.contact.profile ?? '', placeholder: 'https://' })],
async save(given) {
  const same = given.email === (r.contact.email ?? '');
  await change(r.id, { contact: { ...given, from: same ? r.contact.from : 'you', note: same ? r.contact.note : '', checked: same ? r.contact.checked : true } });
} });

// ---------------- the rest ----------------

function long(text) {
  const all = h('p', { class: 'long short' }, text.split(/(https?:\/\/[^\s<>"')\]]*[^\s<>"')\].,;:!?])/).map((x, i) => i % 2 ? outside(x, x) : x));
  return [all, text.length > 330 && button('link small', 'Show all', (e) => { e.target.textContent = all.classList.toggle('short') ? 'Show all' : 'Show less'; })];
}

function jobCard(r) {
  const via = viaOf(r), same = r.same_company.every((o) => o.company === r.company);
  const facts = [['Through', r.via ? button('link', via, () => open(r.via)) : via], ['Place', r.location], ['Pay', r.pay], ['Experience', r.experience && `${r.experience} years`], ['Posted', r.posted && day(r.posted, true)], ['Found on', r.source], ['Check', r.hints], ['Applied', r.applied && day(r.applied, true)]].filter(([, v]) => v);
  const about = r.about && !r.paper && long(r.about);
  return (facts.length || about || r.same_company.length) ? card(r.paper ? 'The person' : r.role ? 'The job' : r.recruiter ? 'The recruiter' : 'The company', h('dl', { class: 'facts' }, facts.flatMap(([k, v]) => [h('dt', null, k), h('dd', null, v)])),
    about,
    r.same_company.length > 0 && h('p', { class: 'soft small' }, same ? `Also at ${r.company}: ` : 'Perhaps the same job, or the same company: ', r.same_company.flatMap((o, i) => [i > 0 && ', ', button('link', `${o.role || 'the company'}${same ? '' : ` at ${o.company}`} (${o.stage})`, () => open(o.id))]))) : null;
}

const editDetails = (r) => dialog({ title: 'Edit', fields: [h('div', { class: 'pair' }, companyField(clientOf(r)), field('Role', 'role', { value: r.role })), !r.recruiter && !r.paper && throughField(viaOf(r)), field('Website', 'site', { value: r.site, placeholder: 'example.com' }),
  field(r.recruiter ? 'Their page' : 'Link to the job', 'url', { value: r.url, placeholder: 'https://' }), h('div', { class: 'pair' }, field('Place', 'location', { value: r.location }), field('Pay', 'pay', { value: r.pay }))], save: (given) => change(r.id, named(given)) });

function notesCard(r) {
  const notes = grows(h('textarea', { class: 'notes', value: r.notes, 'aria-label': 'Notes', placeholder: 'Anything to remember. The AI reads it too when it writes.' }));
  autosave(notes, r.id, () => ({ notes: notes.value }));
  return card('Notes', notes);
}

function historyCard(r) {
  const events = [...r.log.filter((l) => !/^(Wrote to|Follow-up)/.test(l.what)).map((l) => [l.at, h('li', null, h('span', null, l.what), h('time', { dateTime: l.at, title: l.at.replace('T', ' ') }, day(l.at)))]),
    ...r.sent.map((s, i) => [s.at, h('li', null, h('details', null, h('summary', null, h('span', null, `${i && !r.recruiter ? `Follow-up ${i}` : 'Wrote'} to ${s.to || nameOf(r)}`), h('time', { dateTime: s.at }, day(s.at))), h('div', { class: 'long' }, s.subject && `${s.subject}\n\n`, s.body)))])];
  return card('What happened', h('ul', { class: 'log' }, events.sort((a, b) => b[0].localeCompare(a[0])).map((e) => e[1])));
}
