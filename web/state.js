// What every page knows, and how it stays fresh.
import { api } from './ui.js';

export const S = { setup: null, rows: [], ways: [], today: { goal: 10, sent: 0, planned: 0, left: 10, ready: 0 }, version: '', run: { active: false, inbox: {}, last: {} } };
const listeners = [];
export const onChange = (listener) => listeners.push(listener);
const tell = (what) => listeners.forEach((l) => l(what));

export async function loadSetup() {
  S.setup = await api('setup');
  tell('setup');
}

export async function refresh() {
  const d = await api('pipeline?since=' + S.version);
  if (d.same) return;
  Object.assign(S, d);
  tell('rows');
}

let timer;
export async function poll() {
  clearTimeout(timer);
  if (!document.hidden) {
    try {
      const before = S.run;
      S.run = await api('run');
      await refresh();
      tell('run');
      if (before.active && !S.run.active) tell({ ended: before.what });
    } catch { /* the next look tells whether it is back */ }
  }
  timer = setTimeout(poll, S.run.active ? 1500 : 6000);
}
document.addEventListener('visibilitychange', () => { if (!document.hidden) poll(); });

export async function begin(path, body = {}) {
  await api(path, body);
  S.run = { ...S.run, active: true, step: 'Starting' };
  poll();
}

export async function saveYou(changes) {
  await api('you', changes);
  await Promise.all([loadSetup(), refresh()]);
}
