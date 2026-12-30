/* Nova's first-run setup. Plain JS, no build step, no network beyond the local server (/api/setup).
   The steps and their rules live in novakit/setup/flow.py; this page only draws them. */
(() => {
  'use strict';

  const $ = (id) => document.getElementById(id);
  const qs = new URLSearchParams(location.search);
  const SHOT = qs.get('shot') === '1';
  const reduced = window.matchMedia && matchMedia('(prefers-reduced-motion: reduce)').matches;
  const S = { token: null, v: null, showModels: false, list: null, poll: null, url: '' };

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else if (k === 'html') el.innerHTML = v;            // only used with fixed strings below
      else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
      else if (k === 'style') el.style.cssText = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  const svg = (path, vb = '0 0 20 20') => {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    s.setAttribute('viewBox', vb); s.setAttribute('aria-hidden', 'true');
    s.innerHTML = path;
    return s;
  };
  const ICON = {
    play: '<path d="M7 5.2v9.6L15 10z" fill="currentColor"/>',
    check: '<path d="m5.5 10.4 3 3 6-6.6" fill="none" stroke="currentColor" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>',
    link: '<path d="M8.4 11.6a3 3 0 0 0 4.2 0l2.6-2.6a3 3 0 0 0-4.2-4.2l-.9.9M11.6 8.4a3 3 0 0 0-4.2 0L4.8 11a3 3 0 0 0 4.2 4.2l.9-.9" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    mic: '<rect x="7.4" y="2.8" width="5.2" height="9" rx="2.6" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M4.8 9.6a5.2 5.2 0 0 0 10.4 0M10 14.8v2.4" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round"/>',
    lock: '<rect x="4.5" y="9" width="11" height="8" rx="2" fill="none" stroke="currentColor" stroke-width="1.7"/><path d="M7 9V6.5a3 3 0 0 1 6 0V9" fill="none" stroke="currentColor" stroke-width="1.7"/>',
    screen: '<rect x="2.8" y="4" width="14.4" height="9.6" rx="1.6" fill="none" stroke="currentColor" stroke-width="1.6"/><path d="M7.5 16.5h5" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"/>',
    hand: '<path d="M7 10V4.8a1.3 1.3 0 0 1 2.6 0V9m0-1.4V3.8a1.3 1.3 0 0 1 2.6 0V9m0-3.6a1.3 1.3 0 0 1 2.6 0v5.4c0 3.3-2.3 5.8-5.4 5.8-2 0-3.3-1-4.4-2.8L3.4 11a1.3 1.3 0 0 1 2.2-1.3L7 11.6" fill="none" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" stroke-linejoin="round"/>',
  };

  // ------------------------------------------------------------------ api
  async function api(path, body) {
    const init = { method: body === undefined ? 'GET' : 'POST', headers: { 'X-Nova-Token': S.token || '' } };
    if (body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(body); }
    const res = await fetch('/api/' + path, init);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (res.status === 401) { $('locked').hidden = false; throw new Error('locked'); }
    if (!res.ok) throw new Error((data && data.error) || 'Something went wrong.');
    return data;
  }
  let toastTimer = null;
  function toast(msg, bad) {
    const t = $('toast');
    t.textContent = msg; t.classList.toggle('bad', !!bad); t.classList.add('show');
    clearTimeout(toastTimer); toastTimer = setTimeout(() => t.classList.remove('show'), bad ? 4200 : 2200);
  }

  // ------------------------------------------------------------------ sound and voice
  let actx = null;
  function tone(notes) {
    if (SHOT || !S.v || S.v.sound === false) return;
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      let t = actx.currentTime + 0.01;
      for (const [f, d] of notes) {
        const o = actx.createOscillator(), g = actx.createGain();
        o.type = 'sine'; o.frequency.value = f;
        g.gain.setValueAtTime(0, t); g.gain.linearRampToValueAtTime(0.07, t + 0.015); g.gain.exponentialRampToValueAtTime(0.0008, t + d);
        o.connect(g).connect(actx.destination); o.start(t); o.stop(t + d + 0.02);
        t += d * 0.7;
      }
    } catch (e) { /* no sound is fine */ }
  }
  const SOUND = {
    step: () => tone([[660, 0.12]]),
    good: () => tone([[660, 0.14], [990, 0.22]]),
    bad: () => tone([[440, 0.18], [311, 0.3]]),
    party: () => tone([[523, 0.14], [659, 0.14], [784, 0.14], [1047, 0.4]]),
  };
  function speak(text) {
    if (SHOT || !text || !S.v || S.v.sound === false || !window.speechSynthesis) return;
    try { speechSynthesis.cancel(); speechSynthesis.speak(new SpeechSynthesisUtterance(text)); } catch (e) { /* fine */ }
  }

  // A short line in the voice picked, recorded with Nova's own voice (scripts/voice_samples.py), so it plays
  // while the download still runs. Web Audio: an <audio> element would need ranged requests.
  let sample = null;
  async function hear(voice) {
    try {
      actx = actx || new (window.AudioContext || window.webkitAudioContext)();
      const clip = await actx.decodeAudioData(await (await fetch(`voices/${voice}.m4a`)).arrayBuffer());
      if (sample) sample.stop();
      sample = actx.createBufferSource();
      sample.buffer = clip; sample.connect(actx.destination); sample.start();
    } catch (e) { toast('The sample could not be played.', true); }
  }

  // ------------------------------------------------------------------ the mascot's look
  // The page draws the mascot in violet; the chosen colour's shade of each violet comes from Nova
  // (novakit/settings/drawing.py shades).
  const TIPS = [['star', 'Star'], ['heart', 'Heart'], ['dot', 'Dot'], ['none', 'None']];
  const TIP_PATHS = {
    star: 'M36 4.2c.5 2.2.9 2.6 3.2 3.2-2.3.5-2.7.9-3.2 3.2-.5-2.3-.9-2.7-3.2-3.2 2.3-.6 2.7-1 3.2-3.2Z',
    heart: 'M36 10.6C34.3 9.3 32.9 8.1 32.9 6.8C32.9 4.9 35.3 4.6 36 6.2C36.7 4.6 39.1 4.9 39.1 6.8C39.1 8.1 37.7 9.3 36 10.6Z',
    dot: 'M36 5.2a2.2 2.2 0 1 0 0 4.4a2.2 2.2 0 1 0 0-4.4Z',
    none: '',
  };
  // Everything of the drawing that follows the colour; cheeks, the tip and its light stay as they are.
  const THEMED = [['#sBody stop', 'stop-color'], ['.m-antenna', 'stroke'], ['.m-hand', 'stroke'], ['.m-eyes', 'fill'],
    ['.m-happy', 'stroke'], ['.m-worry', 'stroke'], ['.m-mouth', 'stroke'], ['.m-grin', 'fill'], ['.m-frown', 'stroke']];
  // The shades of a colour, once they are here: a colour of the user's own is asked for, and painted when it comes.
  function shadesOf(colour) {
    const known = S.shades || (S.shades = { ...S.v.look.shades });
    if (!(colour in known)) {
      known[colour] = null;
      api('shades?colour=' + encodeURIComponent(colour)).then((got) => { known[colour] = got; paintMascot(); },
        (e) => { delete known[colour]; toast(e.message, true); });
    }
    return known[colour];
  }
  const hexOf = (look, name) => (look.colours.find((c) => c.id === name) || {}).hex || name;
  // The avatar's face for each of the mascot's moods.
  const FACE = { happy: 'happy', cheer: 'laughing', puzzled: 'curious', think: 'thinking', alarm: 'worried', hello: 'happy' };
  async function loadAvatar() {
    try { S.avatar = await api('avatar'); } catch (e) { toast(e.message, true); return; }
    if (S.v) show(S.v);
  }
  function paintAvatar(m, look) {
    const wanted = look.style === 'avatar';
    if (wanted && !S.avatar && !S.loading) S.loading = loadAvatar().finally(() => { S.loading = null; });
    const on = wanted && !!S.avatar;
    m.classList.toggle('avatar', on);
    const old = m.querySelector('.su-avatar');
    if (old) old.remove();
    if (on) m.append(NovaAvatar.node(S.avatar, look.avatar, FACE[S.mood] || 'neutral', { class: 'su-avatar' }));
  }
  function paintMascot() {
    const look = S.look || (S.v && S.v.look);
    if (!look) return;
    const m = $('mascot');
    paintAvatar(m, look);
    // A problem looks the same in every colour: the red is made from violet.
    const shades = m.classList.contains('alarm') ? {} : shadesOf(look.colour);
    if (shades) {
      const shade = (violet) => shades[violet] || violet;
      for (const [selector, attr] of THEMED) {
        for (const el of m.querySelectorAll(selector)) {
          const key = 'was' + attr.replace('-', '');
          el.dataset[key] = el.dataset[key] || el.getAttribute(attr);
          el.setAttribute(attr, shade(el.dataset[key]));
        }
      }
      m.querySelector('svg').style.setProperty('--shadow', shade('#6250de'));
    }
    m.querySelector('.m-star').setAttribute('d', TIP_PATHS[look.tip]);
    m.querySelector('.m-glow').style.display = look.tip === 'none' ? 'none' : '';
    for (const c of m.querySelectorAll('.m-cheek')) c.style.display = look.cheeks ? '' : 'none';
    m.dataset.tip = look.tip;
  }

  const TABS = ['Face', 'Hair', 'Extras', 'Clothes'];
  const draft = (v) => S.look || (S.look = { ...v.look, avatar: { ...v.look.avatar } });
  const radio = (on, cls, text, onclick, extra = {}) => h('button', { class: cls + (on ? ' on' : ''), type: 'button', role: 'radio',
    'aria-checked': on ? 'true' : 'false', text, onclick, ...extra });

  // One row of the builder per part: colours as dots, shapes as small drawings of the avatar wearing them.
  function avatarRows(look) {
    const cat = S.avatar;
    if (!cat) return [h('div', { class: 'su-item' }, h('small', { text: 'Loading...' }))];
    const tab = S.tab || TABS[0];
    const wear = (slot, id) => { Object.assign(look, { avatar: { ...look.avatar, [slot]: id }, follows: false, dressed: true }); show(S.v); };
    const tabs = h('div', { class: 'su-item su-tabs', role: 'tablist' }, TABS.map((name) => h('button', { class: 'su-tip' + (tab === name ? ' on' : ''),
      type: 'button', role: 'tab', 'aria-selected': tab === name ? 'true' : 'false', text: name, onclick: () => { S.tab = name; show(S.v); } })),
    h('span', { class: 'grow' }), h('button', { class: 'su-btn soft small', type: 'button', text: 'Surprise me', onclick: surprise }));
    const rows = cat.parts.slots.filter((s) => s.tab === tab).map((slot) => {
      const picks = slot.palette ? Object.entries(cat.parts.palettes[slot.palette]) : Object.entries(slot.options);
      const control = slot.palette
        ? h('div', { class: 'su-swatches', role: 'radiogroup', 'aria-label': slot.name }, picks.map(([id, p]) =>
          radio(look.avatar[slot.id] === id, 'su-swatch', null, () => wear(slot.id, id), { 'aria-label': p.name, title: p.name, style: `--c:${p.hex}` })))
        : h('div', { class: 'su-parts', role: 'radiogroup', 'aria-label': slot.name }, picks.map(([id, o]) => {
          const b = radio(look.avatar[slot.id] === id, 'su-part', null, () => wear(slot.id, id), { title: o.name });
          b.append(NovaAvatar.node(cat, { ...look.avatar, [slot.id]: id }, 'neutral', { halo: false }), h('small', { text: o.name }));
          return b;
        }));
      return h('div', { class: 'su-item su-slot' }, h('b', { text: slot.name }), control);
    });
    return [tabs, ...rows];
  }
  async function surprise() {
    try {
      const got = await api('avatar');
      const look = draft(S.v);
      look.style = got.surprise['mascot.style'];
      look.avatar = Object.fromEntries(Object.entries(got.surprise).filter(([k]) => k.startsWith('mascot.avatar.'))
        .map(([k, value]) => [k.split('.').pop(), value]));
      Object.assign(look, { follows: false, dressed: true });
      show(S.v);
    } catch (e) { toast(e.message, true); }
  }

  // The voice: one card each; picking one says a sample, and an avatar nobody dressed changes with it.
  function voiceRow(look) {
    const pick = (voice) => {
      look.voice = voice.id;
      if (look.follows) look.avatar = { ...voice.avatar };
      hear(voice.id);
      show(S.v);
    };
    return h('div', { class: 'su-item su-slot' }, h('b', { text: 'Voice' }),
      h('div', { class: 'su-voices', role: 'radiogroup', 'aria-label': 'Voice' }, look.voices.map((voice) => {
        const b = radio(look.voice === voice.id, 'su-voice', null, () => pick(voice));
        b.append(h('span', { class: 'play', 'aria-hidden': 'true' }, svg(ICON.play)),
          h('span', null, h('b', { text: voice.name }), h('small', { text: voice.range === 'high' ? 'Higher' : 'Lower' })));
        return b;
      })));
  }
  // How to refer to Nova. Until one is picked it follows the voice, shown here as picked.
  function pronounRow(look) {
    const on = look.pronouns === 'auto' ? look.voices.find((x) => x.id === look.voice).pronouns : look.pronouns;
    return h('div', { class: 'su-item su-pronouns' }, h('div', { class: 'grow' }, h('b', { text: 'Call Nova' })),
      h('div', { class: 'su-tips', role: 'radiogroup', 'aria-label': 'Call Nova' }, look.pronoun_choices.map((c) =>
        radio(on === c.id, 'su-tip', c.name, () => { Object.assign(look, { pronouns: c.id, named: true }); show(S.v); }))));
  }
  function lookPicker(v) {
    const look = draft(v);
    const pick = (change) => { Object.assign(look, change); show(S.v); };
    const named = look.colours.some((c) => c.id === look.colour);
    const swatch = (on, colour, label, onclick) => h('button', { class: 'su-swatch' + (on ? ' on' : ''), type: 'button', role: 'radio',
      'aria-checked': on ? 'true' : 'false', 'aria-label': label, title: label, style: `--c:${colour}`, onclick });
    const own = h('input', { type: 'color', value: hexOf(look, look.colour), 'aria-label': 'Your own colour', title: 'Your own colour',
      oninput: (e) => { look.colour = e.target.value; paintMascot(); }, onchange: () => show(S.v) });
    const row = (title, control) => h('div', { class: 'su-item' }, h('div', { class: 'grow' }, h('b', { text: title })), control);
    const style = h('div', { class: 'su-item su-style', role: 'radiogroup', 'aria-label': 'Face' },
      [['mascot', 'Mascot'], ['avatar', 'Avatar']].map(([id, name]) => radio(look.style === id, 'su-tip', name, () => pick({ style: id }))));
    const match = look.follows ? null : h('p', { class: 'su-note su-item' }, h('button', { class: 'su-link small', type: 'button',
      text: 'Match the avatar to the voice', onclick: () => pick({ follows: true, dressed: false,
        avatar: { ...look.voices.find((x) => x.id === look.voice).avatar } }) }));
    if (look.style === 'avatar') return h('div', { class: 'su-items su-look' }, voiceRow(look), pronounRow(look), style, avatarRows(look), match);
    return h('div', { class: 'su-items su-look' }, voiceRow(look), pronounRow(look), style,
      row('Colour', h('div', { class: 'su-swatches', role: 'radiogroup', 'aria-label': 'Colour' },
        look.colours.map((c) => swatch(look.colour === c.id, c.hex, c.name, () => pick({ colour: c.id }))),
        h('label', { class: 'su-swatch own' + (named ? '' : ' on'), style: named ? null : `--c:${look.colour}` }, own))),
      row('Antenna tip', h('div', { class: 'su-tips', role: 'radiogroup', 'aria-label': 'Antenna tip' },
        TIPS.map(([id, name]) => h('button', { class: 'su-tip' + (look.tip === id ? ' on' : ''), type: 'button', role: 'radio',
          'aria-checked': look.tip === id ? 'true' : 'false', text: name, onclick: () => pick({ tip: id }) })))),
      row('Pink cheeks', h('button', { class: 'switch' + (look.cheeks ? ' on' : ''), type: 'button', role: 'switch',
        'aria-checked': look.cheeks ? 'true' : 'false', 'aria-label': 'Pink cheeks', onclick: () => pick({ cheeks: !look.cheeks }) })));
  }

  // ------------------------------------------------------------------ mascot
  function mascot(mood, say, red) {
    const m = $('mascot');
    S.mood = mood;
    m.className = 'su-mascot ' + (mood || '');
    paintMascot();
    const b = $('bubble');
    b.textContent = say || '';
    b.classList.toggle('show', !!say);
    b.classList.toggle('red', !!red);
  }
  const MOOD = { ok: 'happy', warn: 'puzzled', red: 'alarm' };

  // ------------------------------------------------------------------ pieces
  const btn = (text, onclick, cls = 'su-btn', extra = {}) => h('button', { class: cls, type: 'button', text, onclick, ...extra });
  const LOGOS = { anthropic: 'Anthropic', gemini: 'Google Gemini', openrouter: 'OpenRouter' };
  // Companies whose mark Nova does not ship (no permission to use it): a plain letter tile with the name.
  const TEXT_MARKS = { openai: 'OpenAI' };
  // A company's own mark, from a local file (novakit/ui/web/logos, sources in SOURCES.txt). Only to say who it is.
  function mark(id, size) {
    if (TEXT_MARKS[id]) {
      return h('span', { class: 'su-mark letter' + (size ? ' ' + size : ''), title: TEXT_MARKS[id],
        'aria-label': TEXT_MARKS[id], text: TEXT_MARKS[id].charAt(0) });
    }
    if (!LOGOS[id]) return null;
    return h('span', { class: 'su-mark' + (size ? ' ' + size : '') + (id === 'gemini' ? '' : ' mono') },
      h('img', { src: `logos/${id}.svg`, alt: '', draggable: 'false' }));
  }
  function choice(on, onclick, logo, title, line) {
    return h('button', { class: 'su-choice' + (on ? ' on' : ''), type: 'button', role: 'radio', 'aria-checked': on ? 'true' : 'false', onclick },
      h('span', { class: 'tick' }, svg(ICON.check)), logo,
      h('span', { class: 'su-choice-head' }, h('b', { text: title })), line ? h('small', { text: line }) : null);
  }

  async function act(action, extra = {}) {
    try {
      const v = await api('setup', { action, ...extra });
      if (action === 'next' || action === 'agree' || action === 'skip') SOUND.step();
      show(v, true);
      return v;
    } catch (e) { if (e.message !== 'locked') toast(e.message, true); }
  }

  function resultBox(d, okTitle) {
    const cls = d.ok ? 'ok' : d.mood === 'red' ? 'red' : 'warn';
    const ico = cls === 'ok' ? svg(ICON.check) : (cls === 'red' ? '!' : '?');
    return h('div', { class: 'su-result ' + cls, role: cls === 'red' ? 'alert' : null },
      h('span', { class: 'ico' }, ico),
      h('div', null, h('b', { text: d.ok ? okTitle : d.title }),
        d.ok ? (d.note ? h('p', { text: d.note }) : null) : h('p', { text: d.detail }),
        d.fix ? h('p', { class: 'fix', text: d.fix }) : null,
        d.fix_url && !d.ok ? h('a', { class: 'su-btn small', href: d.fix_url, target: '_blank', rel: 'noopener', text: d.fix_label || 'Fix it' }) : null));
  }

  function keyBox(vendor, name, state, getUrl) {
    const input = h('input', { class: 'su-key' + (state && state.code ? (state.ok ? ' good' : ' bad') : ''), type: 'password',
      placeholder: `${name} API key`, autocomplete: 'off', spellcheck: 'false', 'aria-label': `${name} API key` });
    const test = btn('Test', null, 'su-btn', { style: 'min-width:96px' });
    const out = h('div', { 'aria-live': 'polite' });
    const draw = (d) => {
      out.replaceChildren();
      if (d && d.code) out.append(resultBox(d, d.saved || (S.v && S.v.sample) ? 'Key works. Saved to your Keychain.' : 'Key works.'));
    };
    draw(state);
    const run = async () => {
      const key = input.value.trim();
      if (!key) { input.focus(); return; }
      test.disabled = true; test.textContent = 'Testing...';
      mascot('think', 'Checking...');
      try {
        const d = await api('setup/key', { vendor, key });
        input.value = '';
        input.className = 'su-key ' + (d.ok ? 'good' : 'bad');
        draw(d);
        mascot(MOOD[d.mood], d.ok ? 'Your key works.' : d.say, d.mood === 'red');
        if (d.ok) SOUND.good(); else SOUND.bad();
        if (!d.ok && !d.nova_said) speak(d.say);
        if (d.ok) setTimeout(() => act('next'), 900);
      } catch (e) { toast(e.message, true); mascot('puzzled', 'Something went wrong. Try again.'); }
      test.disabled = false; test.textContent = 'Test';
    };
    test.addEventListener('click', run);
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') run(); });
    return h('div', null, h('div', { class: 'su-keyrow' }, input, test), out,
      getUrl ? h('p', { class: 'su-hint' }, h('a', { class: 'su-link small', href: getUrl, target: '_blank', rel: 'noopener', text: `Get a key from ${name}` })) : null);
  }

  // The models to pick from, searchable, the recommended one first. A server without a list: its model's name is typed.
  async function loadList(vendor) {
    if (!S.list || S.list.vendor !== vendor) S.list = await api('setup/models', { vendor });
    return S.list;
  }
  function modelPicker(vendor, chosen, onPick) {
    const list = h('div', { class: 'su-pick-list', role: 'radiogroup', 'aria-label': 'Model' });
    const search = h('input', { class: 'su-search', type: 'search', placeholder: 'Search models', 'aria-label': 'Search models', autocomplete: 'off', spellcheck: 'false' });
    const meta = h('p', { class: 'su-hint' });
    const draw = () => {
      const got = S.list && S.list.vendor === vendor ? S.list : null;
      if (!got) { list.replaceChildren(h('p', { class: 'su-hint pad', text: 'Loading models...' })); return; }
      if (!got.models.length) { list.replaceChildren(h('p', { class: 'su-hint pad', text: got.error ? 'The model list could not be loaded.' : 'No models found.' })); return; }
      const q = search.value.trim().toLowerCase();
      const rows = got.models.filter((m) => !q || `${m.name} ${m.maker} ${m.id} ${m.tag}`.toLowerCase().includes(q));
      list.replaceChildren(...rows.slice(0, 80).map((m) => h('button', { class: 'su-pick' + (m.id === chosen ? ' on' : ''), type: 'button', role: 'radio',
        'aria-checked': m.id === chosen ? 'true' : 'false', title: m.id, onclick: () => onPick(m.id) },
      m.logo ? mark(m.logo, 'sm') : h('span', { class: 'su-mark sm letter', 'aria-hidden': 'true', text: (m.maker || m.name || '?').trim().charAt(0).toUpperCase() }),
      h('span', { class: 'grow' }, h('b', { text: m.name }), m.maker ? h('small', { text: m.maker }) : null),
      m.recommended ? h('span', { class: 'su-tag', text: 'Recommended' }) : null,
      m.tag ? h('span', { class: 'su-chip', text: m.tag }) : null)));
      if (!rows.length) list.append(h('p', { class: 'su-hint pad', text: 'No model matches.' }));
      meta.textContent = vendor === 'openrouter' ? `${got.count} models that can use tools and see your screen.` : '';
    };
    search.addEventListener('input', draw);
    draw();
    loadList(vendor).then((got) => { draw(); if (!chosen && got.default) act('choose', { model: got.default }); })
      .catch((e) => { S.list = { vendor, models: [], error: e.message, count: 0 }; draw(); });
    return h('div', { class: 'su-picker' }, search, list, meta);
  }

  // What connects the picked provider, under the cards: {body, ready, mood, say, red}.
  function connect(v) {
    const k = v.key, st = k.state || {};
    if (k.kind === 'signin') {
      const ok = k.signed_in;
      const again = btn('Check Again', refresh, 'su-btn soft small');
      return { ready: ok, mood: ok ? 'happy' : 'puzzled', say: ok ? 'Found it.' : "I can't find it yet.",
        body: h('div', null, resultBox(ok ? { ok: true, note: 'Nothing to paste: Nova uses it through the Codex app.' }
          : { ok: false, mood: 'warn', title: 'Not signed in yet', detail: 'Nova uses your plan through the Codex app.',
            fix: 'Install Codex, open Terminal and run: codex login. Then press Check Again.' }, 'Signed in to ChatGPT'),
        ok ? null : h('div', { class: 'su-center', style: 'margin-top:12px' }, again)) };
    }
    if (k.kind === 'server') {
      const url = h('input', { class: 'su-key', type: 'url', placeholder: 'Address, like http://localhost:8000/v1', value: S.url || k.base_url || '', 'aria-label': 'Server address', spellcheck: 'false' });
      const key = h('input', { class: 'su-key', type: 'password', placeholder: k.have ? 'API key (saved)' : 'API key, if it needs one', 'aria-label': 'API key', autocomplete: 'off', spellcheck: 'false' });
      const go = btn('Connect', null, 'su-btn', { style: 'min-width:112px' });
      const run = async () => {
        S.url = url.value.trim();
        if (!S.url) { url.focus(); return; }
        go.disabled = true; go.textContent = 'Connecting...'; mascot('think', 'Knocking...');
        try {
          const d = await api('setup/server', { base_url: S.url, key: key.value.trim() });
          S.list = null;
          if (d.ok) { S.url = ''; SOUND.good(); await act('next'); } else { SOUND.bad(); await refresh(); }
        } catch (e) { toast(e.message, true); mascot('puzzled', 'That address does not look right.'); go.disabled = false; go.textContent = 'Connect'; }
      };
      go.addEventListener('click', run);
      for (const i of [url, key]) i.addEventListener('keydown', (e) => { if (e.key === 'Enter') run(); });
      return { ready: st.ok, mood: st.code ? MOOD[st.mood] : 'listen', say: st.code ? (st.ok ? 'Connected.' : st.say) : 'Where is it?', red: st.mood === 'red',
        body: h('div', { class: 'su-stackf' }, url, h('div', { class: 'su-keyrow' }, key, go), st.code ? resultBox({ ...st, note: st.detail }, 'Connected') : null) };
    }
    return { ready: st.ok || k.have, mood: st.code ? MOOD[st.mood] : 'listen', say: st.code ? (st.ok ? 'Your key works.' : st.say) : `Paste your ${k.name} key.`,
      red: st.mood === 'red', body: h('div', null, k.have && !st.code ? resultBox({ ok: true, note: 'Paste another one only if you want to change it.' }, 'A key is already saved') : null,
        keyBox(k.vendor, k.name, st, k.get_url), h('p', { class: 'su-hint' }, `Your key stays in your Mac's Keychain.${k.hint ? ' ' + k.hint : ''}`)) };
  }

  // ------------------------------------------------------------------ steps
  const STEP = {
    name(v) {
      const p = v.download, busy = p && (p.state === 'running' || p.state === 'waiting' || p.state === 'done');
      const inp = h('input', { class: 'su-key', type: 'text', placeholder: 'Your first name', value: S.typed != null ? S.typed : (v.name && v.name.value) || '',
        'aria-label': 'Your name', autocomplete: 'given-name', spellcheck: 'false', maxlength: '40', oninput: (e) => { S.typed = e.target.value; } });
      const on = () => act('next', { name: inp.value.trim() });
      const fetchAndGo = async () => {
        try {
          const r = await api('setup/download', { do: 'start' });
          if (r.state === 'error') { S.v.download = { ...p, ...r }; show(S.v); } else on();
        } catch (e) { toast(e.message, true); }
      };
      const go = p && !busy ? fetchAndGo : on;
      inp.addEventListener('keydown', (e) => { if (e.key === 'Enter') go(); });
      if (!SHOT) setTimeout(() => inp.focus(), 0);
      return { title: "Hi, I'm Nova.", sub: 'I get things done on your Mac while you talk to me.', mood: 'hello', say: 'What should I call you?',
        body: h('div', { class: 'su-stackf su-narrow' }, inp,
          p && !busy ? h('p', { class: 'su-note' }, `I also download ${p.need_text} once, so I can hear and speak right on your Mac.`) : null,
          p && p.state === 'error' && p.message ? resultBox({ ok: false, mood: 'warn', title: 'The download stopped', detail: p.message }) : null),
        extra: p && !busy ? ['Download later', on] : null,
        primary: [p && !busy ? (p.state === 'error' ? 'Try Again' : 'Download and Continue') : 'Continue', go] };
    },
    provider(v) {
      const grid = h('div', { class: 'su-grid', role: 'radiogroup', 'aria-label': 'Provider' },
        v.providers.map((p) => choice(v.choices.provider === p.id, () => act('choose', { provider: p.id }), mark(p.id), p.name, p.line)));
      const picked = v.key, link = picked ? connect(v) : null;
      if (picked) grid.classList.add('compact');
      const inMore = (v.more || []).some((p) => p.id === v.choices.provider);
      const open = S.showMore || inMore;
      const more = h('div', { class: 'su-more' },
        h('p', { class: 'su-note' }, h('button', { class: 'su-link small', type: 'button', 'aria-expanded': open ? 'true' : 'false',
          text: open ? 'Fewer providers' : 'More providers', onclick: () => { S.showMore = !open; show(S.v); } })),
        open ? h('div', { class: 'su-options', role: 'radiogroup', 'aria-label': 'More providers' },
          (v.more || []).map((p) => { const on = v.choices.provider === p.id;
            return h('button', { class: 'su-pick' + (on ? ' on' : ''), type: 'button', role: 'radio', 'aria-checked': on ? 'true' : 'false',
              onclick: () => act('choose', { provider: p.id }) }, h('span', { class: 'grow' }, h('b', { text: p.name }), h('small', { text: p.line }))); }),
          h('p', { class: 'su-note' }, h('button', { class: 'su-link small', type: 'button', text: 'Just looking? Try Nova without a key', onclick: () => act('demo') }))) : null);
      return { title: 'Give me a brain', sub: 'Pick the company whose AI I think with, on your own account.',
        mood: link ? link.mood : 'nod', say: link ? link.say : 'Which one do you use?', red: link && link.red,
        body: h('div', null, grid, more, link ? h('div', { class: 'su-connect' }, link.body) : null),
        primary: ['Continue', () => act('next'), !(link && link.ready)] };
    },
    model(v) {
      const vendor = v.choices.provider, chosen = v.choices.model || '', chk = v.check || {}, m = v.model;
      const agree = v.on_this_mac
        ? h('div', { class: 'su-agree' }, 'Nova thinks on this Mac, with the server at ', h('b', { text: v.sends_to }), '. Your words and screen stay here.')
        : h('div', { class: 'su-agree' }, 'Nova thinks with ', h('b', { text: v.sends_to }), ': it sends them your words and what a task needs, like your screen when it has to look. Your voice itself stays on your Mac.');
      const pick = async (id) => {
        S.showModels = false;
        await act('choose', { model: id });
        mascot('think', 'Trying this model...');
        try {
          const r = await api('setup/model-check', { model: id, vendor });
          if (r.ok) SOUND.good(); else { SOUND.bad(); if (!S.v.sample) speak(r.say); }
          if (S.v.step === 'model' && S.v.choices.model === id) show(await api('setup'));
        } catch (e) { toast(e.message, true); }
      };
      const open = S.showModels || !chosen;
      const card = m && !open ? h('div', { class: 'su-models' }, h('div', { class: 'su-model on' },
        ['anthropic', 'openai', 'gemini', 'openrouter'].includes(vendor) ? mark(vendor, 'sm') : null,
        h('span', { class: 'grow', text: m.name, title: m.id }), m.tag ? h('span', { class: m.recommended ? 'su-tag' : 'su-chip', text: m.tag }) : null)) : null;
      const change = chosen && vendor !== 'chatgpt' ? h('p', { class: 'su-note' }, h('button', { class: 'su-link small', type: 'button',
        text: open ? 'Keep this one' : 'Change', onclick: () => { S.showModels = !open; show(S.v); } })) : null;
      return { title: open ? 'Choose a model' : 'Your model',
        sub: open ? 'I try the one you pick with one small request.' : 'You can change it any time.',
        mood: chk.code ? MOOD[chk.mood] : 'happy', say: chk.code ? (chk.ok ? 'This model works.' : chk.say) : open ? 'Pick one. I will try it.' : 'This one is fast and capable.',
        red: !!chk.code && chk.mood === 'red', body: h('div', null, open ? modelPicker(vendor, chosen, pick) : card,
          chk.code && !open ? resultBox({ ...chk, note: chk.detail }, 'Works with Nova') : null, change, agree),
        primary: ['Agree and Continue', () => { S.showModels = false; act('agree'); }, !chosen || (!!chk.code && chk.mood === 'red')] };
    },
    voice(v) {
      const p = v.voice, on = p.listening, done = p.state === 'learned';
      const go = async (what) => { try { S.v.voice = await api('setup/voice', { do: what }); show(S.v); } catch (e) { toast(e.message, true); } };
      const warn = (title, fix, b) => h('div', null, resultBox({ ok: false, mood: 'warn', title, fix }), b ? h('div', { class: 'su-center', style: 'margin-top:12px' }, b) : null);
      const note = p.note ? h('p', { class: 'su-hint su-say-note', role: 'status', text: p.note }) : null;
      const base = { title: 'Want me to know your voice?', sub: 'Then I can tell you apart from others, and it stays on this Mac.' };
      const read = (text, pips) => h('div', null, h('div', { class: 'su-say' + (p.hears ? ' hears' : '') }, h('p', { text }), pips), note);
      const wait = ['Continue', () => act('next'), true];
      if (on) startPoll();
      if (!p.mic) return { ...base, mood: 'puzzled', say: "I can't hear you yet.", body: warn('The microphone is off', 'Turn it on first.', btn('Turn It On', () => act('go', { step: 'permissions' }), 'su-btn soft small')), primary: ['Continue', () => act('next')] };
      if (p.state === 'none') return { ...base, mood: 'puzzled', say: 'Not on this Mac.', body: warn('Not available', p.note), primary: ['Continue', () => act('next')] };
      if (p.state === 'testing') return { ...base, title: "Let's see if I learned it", sub: 'Read this one too.', mood: 'listen', say: p.hears ? 'Is that you?' : 'Last one.',
        body: read(p.sentences[(p.need + p.fails.length) % p.sentences.length]), primary: wait };
      if (p.state === 'failed') return { ...base, title: "Let's skip this one", sub: 'I could not tell it was you, twice. I work fine without it, and kept nothing.', noskip: true,
        mood: 'puzzled', say: 'Not your fault.', body: h('div', { class: 'su-center' }, h('a', { class: 'su-btn soft small', href: p.report, target: '_blank', rel: 'noopener', text: 'Let My Makers Know' }),
          h('p', { class: 'su-hint', text: 'Opens a filled-in report for you to send. No recording, and nothing you said.' })), primary: ['Continue', () => act('next')] };
      if (done) return { ...base, title: p.passed ? 'That was you' : 'I know your voice', sub: 'I can tell you from other people now.', noskip: true, mood: 'happy', say: 'Got it!',
        body: h('div', null, resultBox({ ok: true, note: 'Others are not shut out. Nova just knows it is not you.' }, 'Learned'), note,
          h('p', { class: 'su-note' }, p.passed ? null : h('button', { class: 'su-link small', type: 'button', text: 'Test it', onclick: () => go('start') }), p.passed ? null : ' ',
            h('button', { class: 'su-link small', type: 'button', text: 'Start over', onclick: async () => { await go('forget'); go('start'); } }))),
        primary: ['Continue', () => act('next')] };
      if (!on) return { ...base, mood: 'listen', say: 'Three sentences and a test.', body: note, primary: ['Learn My Voice', () => go('start')] };
      const n = Math.min(p.have, p.need - 1), all = p.have >= p.need, again = p.fails.length > 0;
      return { ...base, title: all && !p.note ? 'One moment' : again ? "Let's do it once more" : 'Read this out loud', sub: again ? 'I was not sure that was you. Same thing, from the start.' : 'In your normal voice, the way you will talk to Nova.',
        mood: all && !p.note ? 'think' : again && !p.have ? 'puzzled' : 'listen', say: p.hears ? 'I hear you.' : 'I am listening.',
        body: read(p.sentences[p.have % p.sentences.length], h('div', { class: 'su-pips', role: 'img', 'aria-label': `${n} of ${p.need} done` }, Array.from({ length: p.need }, (_, i) => h('i', { class: i < p.have ? 'on' : null })))),
        primary: wait };
    },
    permissions(v) {
      const p = v.permissions, icon = { Microphone: ICON.mic, Accessibility: ICON.hand, 'Screen Recording': ICON.screen };
      if (!p.all_ok) startPoll();
      const rows = h('div', { class: 'su-items' }, p.cards.map((c) => h('div', { class: 'su-item' },
        h('span', { class: 'su-mark glyph' }, svg(icon[c.name] || ICON.lock)),
        h('div', { class: 'grow' }, h('b', { text: c.title }), h('small', { text: c.why })),
        c.ok ? h('span', { class: 'su-tag', text: 'On' }) : btn('Turn On', async () => {
          try { await api('setup/permission', { name: c.name }); toast('Switch Nova on in the list.'); } catch (e) { toast(e.message, true); }
        }, 'su-btn soft small', { 'aria-label': `Turn on ${c.title}` }))));
      return { title: 'Let me help', sub: p.all_ok ? 'Everything I need is on.' : 'Switch these on so I can hear you and work for you.',
        mood: p.all_ok ? 'happy' : 'nod', say: p.all_ok ? 'All set here.' : 'One switch each.', body: rows,
        primary: ['Continue', () => act('next')] };
    },
    look(v) {
      const keep = () => {
        const look = draft(v);
        act('next', { look: { style: look.style, colour: look.colour, tip: look.tip, cheeks: look.cheeks, voice: look.voice, ...(look.named ? { pronouns: look.pronouns } : {}),
          ...(look.dressed ? { avatar: look.avatar } : look.follows ? { follows: true } : {}) } });
      };
      return { title: 'Voice and look', sub: 'Pick how I sound and how I look, or just ask me later.',
        mood: 'nod', say: 'How do I look?', body: lookPicker(v), primary: ['Continue', keep],
        skip: v.look.is_default ? 'Keep the default' : 'Keep it as it is' };
    },
    ready(v) {
      const r = v.ready, d = r.download || {}, bad = r.items.find((i) => i.state === 'bad');
      const c = v.connections;
      if (!r.ok || c.looking) startPoll();
      const loading = d.state === 'running' || d.state === 'waiting' || d.state === 'paused' || d.state === 'error';
      const pct = Math.round((d.fraction || 0) * 100);
      const bar = loading ? h('div', null, h('div', { class: 'su-bar', role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100',
        'aria-valuenow': String(pct), 'aria-label': 'Download progress' }, h('i', { style: `width:${pct}%` })),
      h('div', { class: 'su-barline' }, h('span', { text: `${d.done_text || '0'} of ${d.total_text || ''}` }),
        h('span', { text: d.message || [d.speed_text, d.eta_s != null ? `about ${fmtEta(d.eta_s)} left` : ''].filter(Boolean).join(', ') }))) : null;
      const rows = h('div', { class: 'su-items' }, r.items.map((i) => h('div', { class: 'su-item su-check ' + i.state },
        h('span', { class: 'ico', 'aria-hidden': 'true' }, i.state === 'ok' ? svg(ICON.check) : i.state === 'bad' ? '!' : null),
        h('div', { class: 'grow' }, h('b', { text: i.name }), i.text ? h('small', { text: i.text }) : null),
        i.state === 'ok' ? h('span', { class: 'su-tag', text: 'Works' }) : null,
        i.step ? btn('Fix', () => act('go', { step: i.step }), 'su-btn soft small') : null,
        i.id === 'thinking' && i.state === 'bad' ? btn('Try Again', () => check(true), 'su-btn soft small') : null)));
      // What they connected in other programs works as it is: one row, nothing to set up.
      const named = (state) => c.groups.flatMap((g) => g.services).filter((x) => x.state === state).map((x) => x.name);
      const some = (names) => names.slice(0, 8).join(', ') + (names.length > 8 ? ` and ${names.length - 8} more` : '');
      const ok = named('ok'), ask = named('sign-in'), down = named('down');
      const found = ok.length || ask.length || down.length;
      const services = found || c.looking ? h('div', { class: 'su-items su-more-rows' }, h('div', { class: 'su-item' },
        h('span', { class: 'su-mark glyph' }, svg(ICON.link)),
        h('div', { class: 'grow' }, h('b', { text: ok.length ? 'Already connected' : found ? 'What you use' : 'Looking for what you already use...' }),
          ok.length ? h('small', { text: some(ok) }) : null,
          ask.length ? h('small', { text: `Needs a sign-in: ${some(ask)}` }) : null,
          down.length ? h('small', { text: `Not answering: ${some(down)}` }) : null))) : null;
      const on = v.reports.on;
      const reports = h('div', { class: 'su-items su-more-rows' }, h('div', { class: 'su-item' },
        h('div', { class: 'grow' }, h('b', { text: 'Send anonymous reports' }), h('small', null, 'Only what breaks, never your words or screen. ',
          h('a', { class: 'su-link small', href: 'https://abdulmunimjemal.github.io/nova/anonymous-reports/', target: '_blank', rel: 'noopener', text: 'See what is sent' }))),
        h('button', { class: 'switch' + (on ? ' on' : ''), type: 'button', role: 'switch', 'aria-checked': on ? 'true' : 'false',
          'aria-label': 'Send anonymous reports', onclick: () => act('choose', { reports: !on }) })));
      const again = d.state === 'error' ? h('div', { class: 'su-center', style: 'margin-top:12px' }, btn('Try the Download Again', () => dl('start'), 'su-btn soft small')) : null;
      const finish = async (talk) => { const f = await act('finish', { talk }); if (f && f.finished) location.replace('index.html' + location.search + '#thread'); };
      const k = v.talk_key;
      return { title: r.ok ? "Let's talk" : bad ? 'One thing to fix' : 'Getting ready',
        sub: r.ok ? 'Everything works, so let us have a short first talk: just answer out loud.' : 'I am trying out every part of myself.',
        mood: r.ok ? 'cheer' : bad ? 'puzzled' : 'think', say: r.ok ? `Nice to meet you${v.name.value ? ', ' + v.name.value : ''}!` : bad ? 'Almost there.' : 'One moment.',
        body: h('div', null, rows, bar, again, services, reports, r.ok ? h('p', { class: 'su-note' }, 'Later, hold ', h('kbd', { text: k.hotkey }), ' or say \u201cHey Nova\u201d. ',
          h('button', { class: 'su-link small', type: 'button', text: 'Skip the talk', onclick: () => finish(false) })) : null),
        primary: ['Start Talking', () => finish(true), !r.ok], party: r.ok };
    },
  };

  function fmtEta(s) { return s < 60 ? `${s} s` : s < 3600 ? `${Math.round(s / 60)} min` : `${(s / 3600).toFixed(1)} h`; }

  async function dl(what) {
    try { await api('setup/download', { do: what }); refresh(); } catch (e) { toast(e.message, true); }
  }
  async function check(ask) {
    try {
      const r = await api('setup/ready', { ask: !!ask });
      const c = S.v.connections && S.v.connections.looking ? await api('setup/connections', { do: 'status' }) : null;
      if (S.v.step === 'ready') { S.v.ready = r; if (c) S.v.connections = c; show(S.v); }
    } catch (e) { /* asked again soon */ }
  }
  // Permissions, the voice and the last page change by themselves: look again until everything is there.
  function startPoll() {
    const step = S.v.step;
    if (SHOT || (S.poll && S.polled === step)) return;
    clearInterval(S.poll);
    S.polled = step;
    S.poll = setInterval(async () => {
      const over = !S.v || S.v.step !== step || (step === 'ready' ? S.v.ready.ok && !S.v.connections.looking : step === 'voice' ? !S.v.voice.listening : S.v.permissions.all_ok);
      if (over) { clearInterval(S.poll); S.poll = null; return; }
      if (S.asking) return;
      S.asking = true;
      try {
        if (step === 'ready') await check(false);
        else if (step === 'voice') {
          const was = S.v.voice, now = await api('setup/voice', { do: 'status' });
          if (S.v.step === step && S.v.voice === was && JSON.stringify(now) !== JSON.stringify(was)) {
            if (now.state === 'learned' && was.state !== 'learned') SOUND.party(); else if (now.have > was.have || (now.match && !was.match)) SOUND.good();
            S.v.voice = now; show(S.v);
          }
        }
        else { const v = await api('setup'); if (S.v.step === step && JSON.stringify(v.permissions) !== JSON.stringify(S.v.permissions)) show(v); }
      } catch (e) { /* keep trying */ }
      S.asking = false;
    }, step === 'voice' ? 300 : 1000);
  }

  function confetti() {
    const box = $('confetti');
    box.replaceChildren();
    if (reduced) return;
    const colors = ['#6250de', '#a395ff', '#ffcf5c', '#ff8cb6', '#5fd39c', '#5b8cff'];
    for (let n = 0; n < 90; n++) {
      const x = SHOT ? (n % 2 ? 2 + Math.random() * 24 : 74 + Math.random() * 24) : Math.random() * 100;   // a still keeps the middle clear
      const i = h('i', { style: `left:${x}%;background:${colors[n % colors.length]};--d:${2.4 + Math.random() * 2}s;--delay:${Math.random() * 0.6}s;--dx:${(Math.random() - 0.5) * 240}px;--r:${(Math.random() - 0.5) * 1080}deg;${SHOT ? `top:${4 + Math.random() * 60}%;animation:none;transform:rotate(${Math.random() * 360}deg)` : ''}` });
      box.append(i);
    }
  }

  // ------------------------------------------------------------------ render
  function show(v, moved) {
    const prev = S.v && S.v.step;
    if (v.step !== 'look') S.look = null;               // picks not kept are forgotten
    if (v.step !== 'name') S.typed = null;
    $('card').dataset.step = v.step;
    S.v = v;
    $('sample').hidden = !v.sample;
    $('sound').classList.toggle('muted', v.sound === false);
    $('sound').setAttribute('aria-label', v.sound === false ? 'Sounds off' : 'Sounds on');
    $('sound').title = v.sound === false ? 'Sounds off' : 'Sounds on';
    $('dots').replaceChildren(...v.steps.map((s) => h('button', { class: 'su-dot' + (s.on ? ' on' : s.seen ? ' seen' : ''), type: 'button', role: 'listitem',
      'aria-label': `${s.name}${s.on ? ', current step' : ''}`, 'aria-current': s.on ? 'step' : null, disabled: s.seen && !s.on ? null : true,
      onclick: () => act('go', { step: s.id }) })));
    const st = STEP[v.step](v);
    $('pos').textContent = v.position;
    $('su-title').textContent = st.title;
    $('sub').textContent = st.sub;
    $('body').replaceChildren(...(st.body ? [st.body] : []));
    const nav = $('nav');
    nav.replaceChildren(...[
      v.can_back ? h('button', { class: 'su-link', type: 'button', text: 'Back', onclick: () => act('back') }) : null,
      h('span', { class: 'grow' }),
      v.can_skip && !st.noskip ? h('button', { class: 'su-link', type: 'button', text: st.skip || 'Skip', onclick: () => act('skip') }) : null,
      st.extra ? h('button', { class: 'su-link', type: 'button', text: st.extra[0], onclick: st.extra[1] }) : null,
      btn(st.primary[0], st.primary[1], 'su-btn', { disabled: st.primary[2] ? true : null })].filter(Boolean));
    if (v.step !== prev || moved) {
      mascot(st.mood, st.say, st.red);
      if (st.party && !S.partied) { S.partied = true; confetti(); SOUND.party(); }
      if (v.step !== prev && prev) $('su-title').focus({ preventScroll: true });
      window.scrollTo(0, 0);
    } else {
      mascot(st.mood, st.say, st.red);
      if (st.party && !S.partied) { S.partied = true; confetti(); SOUND.party(); }
    }
    fitNav();
  }
  // A step taller than the window gets the bottom button bar (setup.css body.tall).
  function fitNav() {
    document.body.classList.remove('tall');
    const tall = document.documentElement.scrollHeight > window.innerHeight + 1;
    document.body.classList.toggle('tall', tall);
  }
  window.addEventListener('resize', fitNav);
  async function refresh() {
    try { show(await api('setup')); } catch (e) { if (e.message !== 'locked') toast(e.message, true); }
  }

  function boot() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
    if (qs.get('native') === '1') document.body.classList.add('native');
    if (SHOT) document.body.classList.add('shot');
    if (SHOT) { S.showMore = qs.get('open') === 'more'; S.showModels = qs.get('open') === 'models'; S.tab = qs.get('tab'); }
    if (hash.get('token')) { sessionStorage.setItem('nova-token', hash.get('token')); history.replaceState(null, '', location.pathname + location.search); }
    S.token = sessionStorage.getItem('nova-token');
    if (!S.token) { $('locked').hidden = false; return; }
    $('sound').addEventListener('click', () => act('sound', { on: S.v && S.v.sound === false }));
    refresh();
  }
  boot();
})();
