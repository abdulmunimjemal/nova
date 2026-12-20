/* Nova's home page. One Nova walks down the page; each scene tells it where to stand and what to do. */
(() => {
'use strict';
const $ = (id) => document.getElementById(id), all = (q, el = document) => [...el.querySelectorAll(q)];
const clamp = (x, a = 0, b = 1) => Math.max(a, Math.min(b, x)), lerp = (a, b, t) => a + (b - a) * t, smooth = (t) => t * t * (3 - 2 * t);
const still = matchMedia('(prefers-reduced-motion: reduce)').matches;
const box = $('nova'), say = $('say'), scenes = all('[data-scene]').map((el) => ({ el, name: el.dataset.scene, slot: el.querySelector('.slot') }));
window.novaStill = still;

// ---- a clock that stands still while nobody is looking, and scripts that can be stopped at any word
let clock = 0, paused = false, run = 0, waiting = [], level = 0, speaking = 0, active = null;
const wait = (ms) => { const mine = run; return new Promise((ok, no) => waiting.push({ at: clock + ms, ok: () => mine === run ? ok() : no('stopped') })); };
const start = (fn) => { run++; waiting = []; quiet(); fn().catch((e) => { if (e !== 'stopped') throw e; }); };
const mood = (state) => window.nova.apply({ state });
const quiet = () => { say.classList.remove('on'); speaking = 0; };
async function tell(text, ms = 1700) { say.firstChild.textContent = text; say.classList.add('on'); mood('speaking'); speaking = 1; await wait(Math.min(ms, 500 + text.length * 45)); speaking = 0; await wait(ms * .5); }
async function type(el, text, ms = 24) { for (let i = 1; i <= text.length; i++) { el.textContent = text.slice(0, i); await wait(ms); } }
async function count(from, to, ms, show) { for (let t = 0; t <= ms; t += 30) { show(Math.round(lerp(from, to, smooth(t / ms)))); await wait(30); } show(to); }

// ---- sparks: the only thing that flies between your words, Nova and the apps
const STAR = '<svg viewBox="-6 -6 12 12"><path d="M0-5.6C.9-1.6 1.6-.9 5.6 0 1.6.9.9 1.6 0 5.6-.9 1.6-1.6.9-5.6 0-1.6-.9-.9-1.6 0-5.6Z"/></svg>';
const mid = (el) => { const r = el.getBoundingClientRect(); return [r.left + r.width / 2 + scrollX, r.top + r.height / 2 + scrollY]; };
let at = [0, 0], size = 1;
function spark(from, to, big = 1, ms = 520) {
  if (still) return;
  const b = document.createElement('div'); b.className = 'bit'; b.innerHTML = STAR; document.body.append(b);
  const mx = (from[0] + to[0]) / 2, my = Math.min(from[1], to[1]) - 60, n = 14, path = [];
  for (let i = 0; i <= n; i++) { const t = i / n, u = 1 - t; path.push({ transform: `translate(${u * u * from[0] + 2 * u * t * mx + t * t * to[0] - 8}px, ${u * u * from[1] + 2 * u * t * my + t * t * to[1] - 8}px) scale(${big * (1.6 - Math.abs(t - .5))}) rotate(${t * 260}deg)`, opacity: i === n ? 0 : 1 }); }
  b.animate(path, { duration: ms, easing: 'cubic-bezier(.4,0,.5,1)' }).onfinish = () => b.remove();
}
const burst = (p, n = 12, far = 190) => { for (let i = 0; i < n; i++) { const a = i / n * 6.283 + .3; spark(p, [p[0] + Math.cos(a) * far, p[1] + Math.sin(a) * far * .8], 1.2, 620 + i % 3 * 120); } };

// ---- the purple hand in the app windows
const hand = $('hand'), desk = $('desk'); let hx = 0, hy = 300;
async function reach(el, ms = 420, dx = .5, dy = .6) {
  let x = el.offsetWidth * dx, y = el.offsetHeight * dy; for (let e = el; e && e !== desk; e = e.offsetParent) { x += e.offsetLeft; y += e.offsetTop; }
  hand.style.opacity = 1;
  hand.animate([{ transform: `translate(${hx}px,${hy}px)` }, { transform: `translate(${x}px,${y}px)` }], { duration: ms, easing: 'cubic-bezier(.3,.1,.2,1)', fill: 'forwards' });
  hx = x; hy = y; await wait(ms);
}
const press = () => { hand.animate([{ scale: 1 }, { scale: .78 }, { scale: 1 }], 220); };
const show = (name) => { all('.win').forEach((w) => w.classList.toggle('on', w.dataset.win === name)); if (!name) hand.style.opacity = 0; };

// ---- the hero: a sentence is spoken, and the work happens between its words
const heard = $('heard'), ev = $('ev'), mail = document.querySelector('.mail');
const reset = () => {
  heard.textContent = ''; show(''); ev.style.setProperty('--d', 0); ev.style.setProperty('--h', 1.75); ev.lastChild.textContent = '12:00'; ev.classList.remove('held');
  $('reply').textContent = ''; $('sent').textContent = 'Draft'; $('send').textContent = 'Send'; mail.classList.remove('sent'); $('row').classList.remove('on'); $('rowname').textContent = $('rowsum').textContent = ''; $('total').textContent = '1,180'; $('total').classList.remove('up');
  $('disc').classList.remove('on'); $('eq').classList.remove('on'); $('ring').style.strokeDashoffset = 1; $('left').textContent = '10:00';
};
const REPLY = "Hi Maya, I've moved our call to Thursday at two. See you then!";
const ASK = {
  call: { words: 'Move my call with Maya to Thursday at two, and tell her.', does: {
    call: () => { show('call'); mail.classList.remove('on'); mood('acting'); return reach(ev, 500); },
    Maya: async () => { press(); ev.classList.add('held'); },
    Thursday: async () => { ev.style.setProperty('--d', 1); await reach(ev, 620); },
    'two,': async () => { ev.style.setProperty('--h', 1.9); ev.lastChild.textContent = '14:00'; await wait(300); ev.classList.remove('held'); },
    'her.': async () => { mail.classList.add('on'); await type($('reply'), REPLY, 15); } },
    end: async () => { await reach($('send'), 420); press(); $('send').classList.add('down'); await wait(150); $('send').classList.remove('down'); mail.classList.add('sent'); $('sent').textContent = $('send').textContent = 'Sent'; burst(at, 10); await tell("Done. Maya knows."); } },
  budget: { words: 'Add internet, sixty, to my budget. What does that make?', does: {
    'internet,': async () => { show('budget'); mood('acting'); await reach($('row'), 520, .3); press(); $('row').classList.add('on'); await type($('rowname'), 'Internet', 35); },
    'sixty,': async () => { await reach($('rowsum'), 260, 0); await type($('rowsum'), '60', 90); },
    'that': async () => { $('total').classList.add('up'); await reach($('total'), 380, .5, .9); await count(1180, 1240, 600, (n) => { $('total').textContent = n.toLocaleString('en-US'); }); } },
    end: async () => { burst(at, 10); await tell('1,240 a month now.'); } },
  calm: { words: 'Play something calm, and tell me when my tea is ready in ten minutes.', does: {
    'calm,': async () => { show('calm'); document.querySelector('.timer').classList.remove('on'); mood('acting'); await reach($('disc'), 480); press(); $('disc').classList.add('on'); $('eq').classList.add('on'); },
    tea: async () => { document.querySelector('.timer').classList.add('on'); },
    'ten': async () => { await count(0, 100, 500, (n) => { $('ring').style.strokeDashoffset = 1 - n / 100; }); } },
    end: async () => { await tell("Enjoy. I'll call you."); await count(600, 592, 1600, (n) => { $('left').textContent = `${Math.floor(n / 60)}:${String(n % 60).padStart(2, '0')}`; $('ring').style.strokeDashoffset = 1 - n / 600; }); } },
  dark: { words: 'Make this page dark.', does: {}, end: async () => { mood('acting'); await wait(350); flip(); await wait(700); await tell(isDark() ? 'Lights off.' : 'Lights on.'); } },
};
const isDark = () => getComputedStyle(document.documentElement).colorScheme === 'dark' || (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
const darkChip = document.querySelector('[data-ask=dark]');
const nameChip = () => { const s = `Make this page ${isDark() ? 'light' : 'dark'}`; darkChip.textContent = s; ASK.dark.words = s + '.'; };
const keep = (to) => { const dark = to === 'dark';      // as the help pages keep it
  try { localStorage.setItem(PALETTE, JSON.stringify({ index: +dark, color: { media: `(prefers-color-scheme: ${to})`, scheme: dark ? 'slate' : 'default', primary: 'custom', accent: 'custom' } })); } catch { /* private window */ } };
function flip() {
  const to = isDark() ? 'light' : 'dark', set = () => { document.documentElement.dataset.theme = to; keep(to); paint(); };
  if (still || !document.startViewTransition) return set();
  const x = at[0] - scrollX, y = at[1] - scrollY, r = Math.hypot(Math.max(x, innerWidth - x), Math.max(y, innerHeight - y));
  document.startViewTransition(set).ready.then(() => document.documentElement.animate({ clipPath: [`circle(0 at ${x}px ${y}px)`, `circle(${r}px at ${x}px ${y}px)`] }, { duration: 900, easing: 'cubic-bezier(.5,0,.2,1)', pseudoElement: '::view-transition-new(root)' }));
}
async function ask(name) {
  const a = ASK[name]; reset(); if (name === 'dark') nameChip();
  all('[data-ask]').forEach((b) => b.classList.toggle('on', b.dataset.ask === name));
  heard.innerHTML = a.words.split(' ').map((w) => `<i>${w}</i>`).join(' ');
  mood('listening'); await wait(450);
  let work = Promise.resolve();
  for (const w of heard.children) {
    speaking = 2; w.classList.add('on'); await wait(150 + w.textContent.length * 26);
    const job = a.does[w.textContent];
    if (job) { w.classList.add('hit'); spark(mid(w), at); work = work.then(() => job()); work.catch(() => {}); }
  }
  speaking = 0; await work; await wait(150); await a.end(); await wait(1500); quiet();
}
async function hero(first) { const order = ['call', 'budget', 'calm']; for (let i = Math.max(0, order.indexOf(first)); ; i++) { if (first === 'dark') { await ask('dark'); first = ''; i = -1; } else await ask(order[i % 3]); } }

// ---- it starts before you finish: Nova rides on the moment that is being spoken
const LINE = [['Open my calendar,', .03, .2], ['go to Thursday,', .25, .41], ['and move the call with Maya', .46, .7], ['to two.', .73, .83]];
const DOES = [['Opens Calendar', .17, .36], ['Shows Thursday', .38, .6], ['Moves the call', .68, .92]];
const strip = $('strip'), bars = [], NS = 'http://www.w3.org/2000/svg';
for (let i = 0; i < 110; i++) { const x = i / 110, w = LINE.find((l) => x >= l[1] && x <= l[2]), h = w ? 18 + 40 * Math.abs(Math.sin(i * 1.7) * Math.cos(i * .6 + 1)) : 4, r = document.createElementNS(NS, 'rect'); for (const [k, v] of Object.entries({ x: `${x * 100}%`, y: `${50 - h / 1.28}%`, width: '.45%', height: `${h * 1.56}%`, rx: 3 })) r.setAttribute(k, v); $('wave').append(r); bars.push(r); }
$('you').insertAdjacentHTML('beforeend', LINE.map((l) => `<b style="left:${l[1] * 100}%">${l[0]}</b>`).join(''));
$('does').innerHTML = DOES.map((d) => `<div style="left:${d[1] * 100}%;width:${(d[2] - d[1]) * 100}%"><span>${d[0]}</span></div>`).join('');
function ride(p) {
  const w = strip.offsetWidth, view = strip.parentElement.offsetWidth, x = p * w;
  $('rider').style.transform = $('head').style.transform = `translateX(${x}px)`; strip.style.transform = `translateX(${-clamp(x - view * .5, 0, w - view)}px)`;
  bars.forEach((b, i) => b.classList.toggle('on', i / 110 <= p)); all('b', $('you')).forEach((b, i) => b.classList.toggle('on', p >= LINE[i][1]));
  all('div', $('does')).forEach((d, i) => { d.classList.toggle('on', p >= DOES[i][1]); d.style.clipPath = `inset(0 ${(1 - clamp((p - DOES[i][1]) / (DOES[i][2] - DOES[i][1]))) * 100}% 0 0 round 1.7rem)`; });
}
async function early() {
  for (;;) {
    quiet(); mood('listening'); let acting = false;
    for (let t = 0; t <= 6800; t += 16) { const p = .03 + .9 * t / 6800; ride(p); speaking = LINE.some((l) => p >= l[1] && p <= l[2]) ? 2 : 0; if (!acting && p > DOES[0][1]) { acting = true; mood('acting'); } await wait(16); }
    burst(at, 8, 120); await tell('Done.', 1600); await wait(2200);
  }
}

// ---- your tools go round Nova, in front of it and behind it
const I = { mail: 'M3 6h18v12H3zM3 7l9 7 9-7', cal: 'M4 6h16v14H4zM4 10h16M8 3v4M16 3v4', chat: 'M4 5h16v11H10l-4 4v-4H4z', page: 'M6 3h9l4 4v14H6zM9 12h7M9 16h7', tick: 'M4 12l5 5L20 6', code: 'M8 7l-5 5 5 5M16 7l5 5-5 5', file: 'M3 6h7l2 3h9v10H3z', book: 'M5 4h14v16H5zM9 4v16' };
const TOOLS = [['Gmail', 'mail', 'Anything new from Alex?'], ['Jira', 'tick', 'What is open on my Jira?'], ['Slack', 'chat', 'Who mentioned me today?'], ['Calendar', 'cal', 'When am I free?'], ['GitHub', 'code', 'Which reviews wait for me?'], ['Notion', 'page', 'Find the launch notes.'], ['Drive', 'file', 'Open the signed contract.'], ['Confluence', 'book', 'Who wrote the guide?']];
$('orbit').insertAdjacentHTML('beforeend', TOOLS.map((t) => `<div class="tool"><svg viewBox="0 0 24 24"><path d="${I[t[1]]}"/></svg>${t[0]}</div>`).join(''));
const tools = all('.tool'); let turn = .4, pull = -1, pulled = 0;
function orbit(dt) {
  turn += dt * .00022; const w = $('orbit').offsetWidth, h = $('orbit').offsetHeight; pulled = lerp(pulled, pull >= 0 ? 1 : 0, 1 - Math.pow(.004, dt / 1000));
  tools.forEach((el, i) => {
    const a = turn + i / TOOLS.length * 6.283, z = Math.sin(a), narrow = w < 700; let x = Math.cos(a) * w * (narrow ? .36 : .45), y = z * h * (narrow ? .43 : .39), s = .84 + .24 * z;
    if (i === pull) { x = lerp(x, w * (narrow ? .27 : .17), pulled); y = lerp(y, h * -.2, pulled); s = lerp(s, 1.2, pulled); }
    el.style.zIndex = i === pull ? 18 : z > 0 ? 12 : 4; el.style.opacity = i === pull ? 1 : (.55 + .45 * clamp(z + .6)) * (z > .2 && Math.abs(x) < 190 ? 1 - .8 * pulled : 1); el.style.transform = `translate(-50%,-50%) translate(${x}px,${y}px) scale(${s})`;
  });
}
async function toolbox() { for (let i = 0; ; i = (i + 3) % TOOLS.length) { pull = -1; tools.forEach((t) => t.classList.remove('on')); mood('thinking'); await wait(1100); pull = i; pulled = 0; tools[i].classList.add('on'); mood('speaking'); speaking = 1; say.firstChild.textContent = `“${TOOLS[i][2]}”`; say.classList.add('on'); await wait(2700); spark(mid(tools[i]), at); quiet(); await wait(350); } }

// ---- a call: Nova looks over the window and hands you the answer
const tile = (who) => all('.tile').forEach((t) => t.classList.toggle('talk', t.dataset.who === who)), line = (t) => { $('sub').textContent = t; $('sub').classList.toggle('on', !!t); };
async function meeting() { for (;;) {
  $('hint').classList.remove('on'); tile(''); line(''); mood('listening'); await wait(900);
  tile('Alex'); speaking = 2; line('The landing page is live, and the numbers look good.'); await wait(2500); speaking = 0; tile('Maya'); line('Great. Sam, how long for the payment page?'); speaking = 2; await wait(1500);
  mood('thinking'); await wait(700); speaking = 0; mood('waking'); $('hint').classList.add('on'); spark(at, mid($('hint'))); await wait(1600); tile('You'); line('About three days.'); await wait(5200);
} }
async function asleep() { mood('sleeping'); for (;;) await wait(1e6); }
async function wake() { mood('waking'); burst(at, 14, 230); await wait(700); await tell("Hi! What do you need?", 2600); mood('listening'); await wait(2600); quiet(); await tell('Back to my nap.', 1800); quiet(); await asleep(); }
async function welcome() { mood('listening'); await wait(700); await tell("I'll take it from here.", 2600); quiet(); mood('listening'); for (;;) await wait(1e6); }
const PLAY = { hero: () => hero('call'), early, tools: toolbox, calls: meeting, sleep: asleep, install: welcome };

// ---- the voice: lines that run into Nova while somebody speaks
const cv = $('voice'), cx = cv.getContext('2d'); let ink = '#6250de', cw = 0, ch = 0, heat = 0;
function paint() { ink = getComputedStyle(document.documentElement).getPropertyValue('--accent') && getComputedStyle(document.querySelector('.hero .btn')).backgroundColor; nameChip(); }
function wave(t) {
  const r = Math.min(devicePixelRatio || 1, 2); if (cw !== cv.clientWidth || ch !== cv.clientHeight) { cw = cv.clientWidth; ch = cv.clientHeight; cv.width = cw * r; cv.height = ch * r; }
  heat = lerp(heat, speaking === 2 ? .35 + level : .06, .12); cx.setTransform(r, 0, 0, r, 0, 0); cx.clearRect(0, 0, cw, ch); cx.strokeStyle = ink; cx.lineCap = 'round';
  const [nx, ny] = at, top = cv.getBoundingClientRect().top + scrollY, y0 = ny - top, end = Math.min(nx, cw / 2);
  for (let k = 0; k < 7; k++) {
    cx.beginPath(); cx.globalAlpha = (.5 - k * .06) * (.35 + heat); cx.lineWidth = k ? 1.5 : 3;
    for (let x = 0; x <= cw; x += 6) { const d = Math.abs(x - end) / (cw / 2), gate = Math.pow(Math.sin(Math.min(1, d) * Math.PI), 1.3), dir = x < end ? -1 : -1; const y = y0 + gate * heat * ch * .24 * (1 - k * .11) * Math.sin(x * .0105 + dir * t * .005 + k * .55) * Math.cos(x * .0037 + k * .3 - t * .0017); x ? cx.lineTo(x, y) : cx.moveTo(x, y); }
    cx.stroke();
  }
}

// ---- Nova's place: in its scene it stands still on the page, between two scenes it hops
let cur = null;
function place() {
  // Nova leaves halfway between two places; near the end of the page the line it looks from sinks, so the last place is reached
  const spot = (s) => { const r = s.slot.getBoundingClientRect(); return [r.left + r.width / 2 + scrollX, r.top + r.height / 2 + scrollY, r.width]; };
  const spots = scenes.map(spot), left = document.documentElement.scrollHeight - innerHeight - scrollY, m = scrollY + innerHeight * (.5 + .3 * clamp(1 - left / (innerHeight * .4)));
  const gone = (i) => (spots[i][1] + spots[i + 1][1]) / 2 + innerHeight * .1;
  let i = 0; while (i < scenes.length - 1 && m > gone(i)) i++;
  const here = scenes[i], next = scenes[i + 1];
  let p = spots[i], t = 0;
  if (next) { const span = innerHeight * .2; t = smooth(clamp((m - gone(i)) / span + 1)); if (t > 0) { const q = spots[i + 1], hop = Math.sin(t * Math.PI); p = [lerp(p[0], q[0], t) + hop * innerWidth * (i % 2 ? -.2 : .24), lerp(p[1], q[1], t), lerp(p[2], q[2], t) * (1 - .38 * hop)]; } }
  at = [p[0], p[1]]; size = p[2] * (220 / 72) / 900;
  box.style.transform = `translate(${p[0] - 450}px, ${p[1] - 270}px) scale(${size})`; say.style.transform = `translate(${clamp(p[0], 150, innerWidth - 150)}px, ${p[1] + p[2] * .58}px)`;
  const now = t > .5 ? next : here; if (now !== cur) { cur = now; document.body.dataset.now = now.name; if (!still) start(PLAY[now.name]); else mood(now.name === 'sleep' ? 'sleeping' : 'speaking'); }
}
let last = 0;
function tick(ts) {
  const dt = Math.min(50, ts - last || 16); last = ts;
  const talk = speaking && !paused ? .35 + .65 * Math.abs(Math.sin(ts * .011) * Math.sin(ts * .0047 + 1)) : 0; level = lerp(level, talk, .25); window.nova.apply({ level }); box.style.setProperty('--v', level.toFixed(2));
  place(); if (cur.name === 'hero' && !paused) wave(ts); if (cur.name === 'tools' || scenes[2].el.getBoundingClientRect().top < innerHeight) orbit(paused ? 0 : dt);
  // last, after place(): a script that place() just stopped must not be woken once more
  if (!paused && !document.hidden) { clock += dt; const due = waiting.filter((w) => w.at <= clock); waiting = waiting.filter((w) => w.at > clock); due.forEach((w) => w.ok()); }
  requestAnimationFrame(tick);
}

all('[data-ask]').forEach((b) => b.addEventListener('click', () => { paused = false; document.body.classList.remove('stopped'); if (still) { if (b.dataset.ask === 'dark') flip(); else final(b.dataset.ask); } else start(() => hero(b.dataset.ask)); }));
$('pause').addEventListener('click', () => { paused = !paused; document.body.classList.toggle('stopped', paused); $('pause').setAttribute('aria-label', paused ? 'Play the animation' : 'Pause the animation'); });
$('wake').addEventListener('click', () => still ? mood('listening') : start(wake));
let copied = 0;
$('copy').addEventListener('click', async () => { const code = document.querySelector('.cmd code');
  try { await navigator.clipboard.writeText(code.textContent); } catch { getSelection().selectAllChildren(code); return; }      // copying is not allowed here: it is marked, ready for Command C
  $('copy').textContent = 'Copied'; if (!still) start(async () => { mood('waking'); burst(at, 14, 230); await tell('See you in a minute!', 2600); quiet(); mood('listening'); }); clearTimeout(copied); copied = setTimeout(() => { $('copy').textContent = 'Copy'; }, 2500); });
box.addEventListener('click', () => { if (!still) { burst(at, 12, 200); mood('waking'); } });
addEventListener('pointermove', (e) => { if (['listening', 'speaking'].includes(window.nova.state)) window.nova.apply({ look: [clamp((e.clientX - at[0] + scrollX) / 420, -1, 1), clamp((e.clientY - at[1] + scrollY) / 320, -1, 1)] }); }, { passive: true });
matchMedia('(prefers-color-scheme: dark)').addEventListener('change', paint);
$('eq').innerHTML = Array.from({ length: 16 }, (_, i) => `<i style="--h:${(.35 + .65 * Math.abs(Math.sin(i * 1.9))).toFixed(2)};--t:${380 + i * 97 % 420}ms"></i>`).join('');
// without motion: every scene as it looks when the work is done
function final(name) { reset(); show(name); heard.innerHTML = ASK[name].words.split(' ').map((w) => `<i class="on">${w}</i>`).join(' '); ev.style.setProperty('--d', 1); ev.style.setProperty('--h', 1.9); ev.lastChild.textContent = '14:00'; $('reply').textContent = REPLY; $('sent').textContent = $('send').textContent = 'Sent'; mail.classList.add('sent'); $('row').classList.add('on'); $('rowname').textContent = 'Internet'; $('rowsum').textContent = '60'; $('total').textContent = '1,240'; $('ring').style.strokeDashoffset = 0; }
paint(); reset(); ride(.03);
if (still) { final('call'); ride(.93); $('hint').classList.add('on'); orbit(16); const lay = () => { place(); wave(0); }; addEventListener('scroll', lay, { passive: true }); addEventListener('resize', lay); document.fonts.ready.then(lay); lay(); }
else requestAnimationFrame(tick);
})();
