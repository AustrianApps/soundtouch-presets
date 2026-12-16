#!/usr/bin/env node
/* Uses the page the way a person does, about 100 times, against a real speaker, and checks what the speaker does.

     cd test && npm install && npx playwright install chromium
     node webapp-stress.mjs http://192.168.1.10:8423 [--count 100] [--seed 1] [--speaker 192.168.1.20] [--headed]

   A real browser taps the preset keys: play, stop, switch, listen a while, several keys in quick succession
   (as when looking for a station by its name), tap and change one's mind, close the browser and open it again.
   What plays is read from the speaker itself (port 8090), so this machine must reach the speaker.

   Expected after every step, within 5 s of the last tap and then for as long as the "listening" lasts:
   - the speaker plays the station of the last tap (or is stopped, when the last tap was on the station that played),
   - without falling back to buffering or to an earlier tap,
   - the page marks that key, shows no error and sent the last tap.

   Runs at volume 0: the speaker is woken on AUX, set to 0, and the run stops should the volume ever differ.
   The volume is left at 0. */
import { chromium } from 'playwright';
import { mkdtempSync, rmSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const args = process.argv.slice(2);
const option = (name, fallback) => {
  const i = args.indexOf('--' + name);
  return i < 0 ? fallback : args.splice(i, 2)[1];
};
const headed = args.includes('--headed') && !!args.splice(args.indexOf('--headed'), 1);
const COUNT = +option('count', 100), SEED = +option('seed', Date.now() % 100000), LIMIT = 5000;
let host = option('speaker', '');
const url = (args[0] || process.env.WEBAPP_URL || '').replace(/\/$/, '');
if (!url) {
  console.error('usage: node webapp-stress.mjs <address of the page> [--count 100] [--seed n] [--speaker ip] [--headed]');
  process.exit(2);
}

let seed = SEED;
const rnd = () => {  // mulberry32: the same seed gives the same run
  let t = seed += 0x6D2B79F5;
  t = Math.imul(t ^ t >>> 15, t | 1);
  t ^= t + Math.imul(t ^ t >>> 7, t | 61);
  return ((t ^ t >>> 14) >>> 0) / 4294967296;
};
const between = (a, b) => a + rnd() * (b - a);
const pick = list => list[Math.floor(rnd() * list.length)];
const sleep = ms => new Promise(r => setTimeout(r, ms));
const secs = ms => (ms / 1000).toFixed(1) + ' s';

// ---------- the speaker: what really plays ----------

const speaker = (path, body) => fetch(`http://${host}:8090${path}`, {
  signal: AbortSignal.timeout(4000),
  ...(body == null ? {} : { method: 'POST', body, headers: { 'Content-Type': 'text/xml' } }),
}).then(r => r.text());
const volume = async () => +/<actualvolume>(\d+)</.exec(await speaker('/volume'))[1];

const keys = new Map();  // preset location -> number
// state: 3 = preset 3 plays, null = nothing plays, anything else is a text saying what is going on
function read(xml) {
  const status = /<playStatus>(\w+)</.exec(xml)?.[1] || /<nowPlaying[^>]*\bsource="([^"]*)"/.exec(xml)?.[1] || '?';
  const preset = keys.get(/<ContentItem[^>]*\blocation="([^"]*)"/.exec(xml)?.[1]) || null;
  if (status === 'PLAY_STATE') return { status, preset, state: preset || 'something else plays' };
  if (status === 'BUFFERING_STATE') return { status, preset, state: `buffering ${preset || '?'}` };
  return { status, preset: null, state: null };
}

const samples = [];
let watching = true, alarm = '';
async function watch() {
  for (let n = 0; watching; n++) {
    try {
      if (n % 4 === 0) {
        const level = await volume();
        if (level !== 0) {
          await speaker('/volume', '<volume>0</volume>');
          alarm = `the volume was ${level} instead of 0`;
        }
      }
      samples.push({ at: Date.now(), ...read(await speaker('/now_playing')) });
    } catch (e) {
      samples.push({ at: Date.now(), preset: null, state: 'speaker does not answer' });
    }
    await sleep(200);
  }
}
const playingNow = () => samples[samples.length - 1].preset;
const show = state => state === null ? 'stopped' : typeof state === 'number' ? `playing ${state}` : state;

function trail(seen, from) {
  const out = [];
  for (const s of seen) if (!out.length || out[out.length - 1].state !== s.state) out.push(s);
  return out.map(s => `+${secs(Math.max(0, s.at - from))} ${show(s.state)}`).join(' → ');
}

// from the last tap on: when did the speaker get to what is wanted, and did it stay there?
function judge(from, until, want) {
  const seen = samples.filter(s => s.at >= from && s.at <= until);
  let i = seen.length;
  while (i > 0 && seen[i - 1].state === want) i--;
  const path = trail(seen, from);
  if (i === seen.length) return { why: `speaker is ${show(seen[i - 1]?.state)}, not ${show(want)}`, path };
  const took = seen[i].at - from, first = seen.find(s => s.state === want).at - from;
  if (took <= LIMIT) return { took, path };
  return { took, path, why: first <= LIMIT ? `got there after ${secs(first)} but did not stay; steady only after ${secs(took)}`
    : `took ${secs(took)}` };
}

// ---------- the browser ----------

const profile = mkdtempSync(join(tmpdir(), 'soundtouch-stress-'));  // kept across "close the browser", like a real one
let context, page;
const sent = [], pageErrors = [];
async function open() {
  context = await chromium.launchPersistentContext(profile, { headless: !headed, viewport: { width: 390, height: 800 } });
  page = context.pages()[0] || await context.newPage();
  page.on('pageerror', e => pageErrors.push(e.message));
  const pending = new Map();
  page.on('request', r => {
    if (r.method() !== 'POST' || !/\/api\/(play\/\d|stop)/.test(r.url())) return;
    pending.set(r, { at: Date.now(), id: +r.url().match(/play\/(\d)/)?.[1] || null });
    sent.push(pending.get(r));
  });
  page.on('response', r => {
    const call = pending.get(r.request());
    if (call) Object.assign(call, { took: Date.now() - call.at, code: r.status() });
  });
  const from = Date.now();
  await page.goto(url, { waitUntil: 'commit' });
  await page.locator('#presets .preset:not(.blank)').first().waitFor({ timeout: 20000 });
  return from;
}
const marked = () => page.evaluate(() =>
  [...document.querySelectorAll('#presets .preset')].findIndex(t => t.classList.contains('playing')) + 1 || null);
const errorShown = () => page.evaluate(() => document.querySelector('#status.error')?.textContent || '');

// a finger, not a script: somewhere on the key, held for a moment
async function tap(id) {
  const box = await page.locator(`#presets .preset:nth-child(${id})`).boundingBox();
  await page.mouse.move(box.x + box.width * between(.25, .75), box.y + box.height * between(.25, .75));
  await page.mouse.down();
  await sleep(between(50, 120));
  await page.mouse.up();
  return Date.now();
}

async function markFollows(from, problems) {
  const want = playingNow();
  let shown;
  do { shown = await marked(); } while (shown !== want && Date.now() - from < LIMIT && (await sleep(100), true));
  if (shown !== want) problems.push(`page marks ${show(shown)} ${secs(Date.now() - from)} after opening, speaker is ${show(want)}`);
  return Date.now() - from;
}

// ---------- the steps ----------

let usable = [], done = 0, number = 0;
const results = [];

function next() {
  const cur = playingNow();
  const other = not => pick(usable.filter(id => id !== not));
  const quick = () => between(250, 800), slow = () => between(1000, 3000), listen = between(5500, 8500);
  const chain = (n, gap) => {
    const taps = [];
    for (let prev = cur; taps.length < n; prev = taps[taps.length - 1].id) taps.push({ id: other(prev), gap: taps.length ? gap() : 0 });
    return taps;
  };
  const kinds = cur
    ? { 'switch': 5, 'stop': 4, 'quick taps': 5, 'quick taps, back to the first': 2, 'changed mind': 2, 'slow taps': 2,
        'close and open': 2, 'open and tap': 1, 'tap and close': 1, 'reload': 1, 'listen': 1 }
    : { 'play': 6, 'quick taps': 3, 'changed mind': 1, 'close and open': 1, 'open and tap': 1 };
  let roll = rnd() * Object.values(kinds).reduce((a, b) => a + b);
  const kind = number ? Object.keys(kinds).find(k => (roll -= kinds[k]) < 0) : 'play';
  switch (kind) {
    case 'play': case 'switch': case 'open and tap': case 'tap and close': return { kind, listen, taps: chain(1) };
    case 'stop': return { kind, listen, taps: [{ id: cur, gap: 0 }] };
    case 'quick taps': return { kind, listen, taps: chain(Math.floor(between(3, 7)), quick) };
    case 'slow taps': return { kind, listen, taps: chain(Math.floor(between(2, 4)), slow) };
    case 'quick taps, back to the first': {
      const a = other(cur), b = pick(usable.filter(id => id !== a && id !== cur));
      return { kind, listen, taps: [a, ...(b ? [b] : []), cur].map((id, i) => ({ id, gap: i ? quick() : 0 })) };
    }
    case 'changed mind': {
      const id = other(cur);
      return { kind, listen, taps: [{ id, gap: 0 }, { id, gap: between(600, 1500) }] };
    }
    case 'listen': return { kind, listen: between(20000, 30000), taps: [] };
    default: return { kind, listen, taps: [] };
  }
}

async function run({ kind, taps, listen }) {
  const problems = [], calls = sent.length, errors = pageErrors.length;
  let want = playingNow(), last = Date.now(), note = '';
  const before = want;

  if (kind === 'close and open' || kind === 'open and tap') {
    await context.close();
    await sleep(between(1000, 4000));
    const from = await open();
    done += 2;
    if (kind === 'close and open') note = `keys and mark after ${secs(await markFollows(from, problems))}`;
    last = Date.now();
  }
  if (kind === 'reload') {
    const from = Date.now();
    await page.reload({ waitUntil: 'commit' });
    await page.locator('#presets .preset:not(.blank)').first().waitFor({ timeout: 20000 });
    done++;
    note = `keys and mark after ${secs(await markFollows(from, problems))}`;
    last = Date.now();
  }
  for (const t of taps) {
    await sleep(t.gap);
    last = await tap(t.id);
    want = want === t.id ? null : t.id;  // a tap on the station that plays stops it
    done++;
  }
  if (kind === 'tap and close') {
    await sleep(300);
    await context.close();
    done++;
  }
  await sleep(Math.max(0, last + listen - Date.now()));
  if (alarm) throw new Error(alarm);

  const verdict = judge(last, Date.now(), want);
  if (verdict.why) problems.push(verdict.why);
  if (kind === 'tap and close') {
    const from = await open();
    done++;
    await markFollows(from, problems);
  } else {
    const shown = await marked();
    if (shown !== want) problems.push(`page marks ${show(shown)}, expected ${show(want)}`);
    const text = await errorShown();
    if (text) problems.push(`page shows: ${text}`);
    if (await page.evaluate(() => document.querySelector('#picker').open)) {
      problems.push('a tap opened the station picker');
      await page.locator('#close').click();  // what the person would do next
      await sleep(500);
    }
  }
  const made = sent.slice(calls);
  // the page may leave out taps that a later one overtook, but never the last
  if (taps.length && made[made.length - 1]?.id !== want) problems.push(`the last tap did not reach the service (${made.length} of ${taps.length} did)`);
  for (const c of made) if (c.code && c.code !== 200) problems.push(`${show(c.id)} was answered with ${c.code}`);
  for (const e of pageErrors.slice(errors)) problems.push(`script error: ${e}`);

  const what = [show(before), ...taps.map(t => t.id)].join(' → ') + ` ⇒ ${show(want)}`;
  const result = { number: ++number, kind, what, want, took: verdict.took, problems, path: verdict.path, moved: taps.length > 0 };
  results.push(result);
  console.log(`${String(number).padStart(3)} [${String(done).padStart(3)}] ${kind}: ${what}  `
    + (problems.length ? `FAILED ${problems.join('; ')}\n          speaker: ${verdict.path}`
      : `ok ${taps.length ? secs(verdict.took) : ''} ${note}`));
}

// ---------- the run ----------

const state = await (await fetch(url + '/api/state')).json();
host ||= state.host;
if (!host) throw new Error('the page knows no speaker');
for (const [, id, location] of (await speaker('/presets')).matchAll(/<preset id="(\d)"[^>]*>\s*<ContentItem[^>]*\blocation="([^"]*)"/g))
  if (!keys.has(location)) keys.set(location, +id);
const health = await (await fetch(url + '/api/check')).json();
usable = state.presets.filter(p => p.url && health[p.id] && !health[p.id].error && [...keys.values()].includes(p.id)).map(p => p.id);
const off = state.presets.filter(p => p.url && !usable.includes(p.id)).map(p => `${p.id} ${p.name} (${health[p.id]?.error || 'not a station of this service'})`);
console.log(`${url} · ${state.speaker} at ${host} · seed ${SEED} · keys ${usable.join(' ')}` + (off.length ? `\nleft out, offline: ${off.join(', ')}` : ''));
if (usable.length < 2) throw new Error('at least two presets with a working station are needed');

if (/source="STANDBY"/.test(await speaker('/now_playing'))) {  // a volume set in standby does not stick
  await speaker('/select', '<ContentItem source="AUX" sourceAccount="AUX"></ContentItem>');
  await sleep(2000);
}
await speaker('/volume', '<volume>0</volume>');
for (let i = 0; await volume() !== 0; i++) {
  if (i > 20) throw new Error('the speaker did not go to volume 0');
  await sleep(250);
}

const watcher = watch();
while (!samples.length) await sleep(50);
let failure = null;
try {
  await open();
  while (done < COUNT) await run(next());
  if (playingNow()) await run({ kind: 'stop', listen: 6000, taps: [{ id: playingNow(), gap: 0 }] });
} catch (e) {
  failure = e;
} finally {
  watching = false;
  await watcher;
  await context?.close().catch(() => {});
  rmSync(profile, { recursive: true, force: true });
}

const failed = results.filter(r => r.problems.length);
const stats = (label, list) => {
  const t = list.map(r => r.took).filter(n => n != null).sort((a, b) => a - b);
  if (t.length) console.log(`${label}: ${t.length} times, median ${secs(t[t.length >> 1])}, slowest ${secs(t[t.length - 1])}`);
};
const answers = sent.map(c => c.took).filter(Boolean).sort((a, b) => a - b);
console.log(`\n${done} interactions in ${results.length} steps, ${results.length - failed.length} ok, ${failed.length} failed (seed ${SEED})`);
stats('until the station plays', results.filter(r => r.moved && r.want));
stats('until it is stopped', results.filter(r => r.moved && !r.want));
if (answers.length) console.log(`the service answered a tap in ${secs(answers[answers.length >> 1])} (median), ${secs(answers[answers.length - 1])} at most`);
for (const r of failed) console.log(`  step ${r.number} ${r.kind}: ${r.what}: ${r.problems.join('; ')}`);
console.log('the speaker is left at volume 0');
if (failure) console.error(`stopped early: ${failure.message}`);
process.exit(failure || failed.length ? 1 : 0);
