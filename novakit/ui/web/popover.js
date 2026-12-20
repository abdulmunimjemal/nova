/* The menu bar box. Plain JS. Typed requests go to Nova over /api/ask, the same path as speech.
   nova:// links are handled by the menu bar (open the window on a section, quit). */
(() => {
  'use strict';
  const $ = (id) => document.getElementById(id);
  const S = { token: null, live: null, fast: true, busyUntil: 0, timer: null };

  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    for (const [k, v] of Object.entries(props || {})) {
      if (v == null || v === false) continue;
      if (k === 'class') el.className = v;
      else if (k === 'text') el.textContent = v;
      else el.setAttribute(k, v === true ? '' : v);
    }
    for (const kid of kids.flat()) if (kid != null && kid !== false) el.append(kid instanceof Node ? kid : String(kid));
    return el;
  }
  function svgUse(name) {
    const s = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    const u = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    u.setAttribute('href', '#i-' + name);
    s.append(u);
    return s;
  }
  let toastTimer = null;
  function toast(msg, bad) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.toggle('bad', !!bad);
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), bad ? 4000 : 2000);
  }
  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: { 'X-Nova-Token': S.token || '' } };
    if (opts.body !== undefined) { init.headers['Content-Type'] = 'application/json'; init.body = JSON.stringify(opts.body); }
    const res = await fetch(path, init);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) throw new Error((data && data.error) || 'Something went wrong.');
    return data;
  }

  const fmt = (s) => `${Math.floor(s / 60)}:${String(Math.floor(s % 60)).padStart(2, '0')}`;
  const dur = (s) => (s == null ? '' : s < 60 ? `${s.toFixed(1)} s` : `${Math.floor(s / 60)} m ${Math.round(s % 60)} s`);
  function ago(ts) {
    const s = Date.now() / 1000 - ts;
    if (s < 3600) return `${Math.max(1, Math.round(s / 60))} m`;
    if (s < 86400) return `${Math.round(s / 3600)} h`;
    return new Date(ts * 1000).toLocaleDateString(undefined, { weekday: 'short' });
  }
  const STATE = {
    sleeping: ['Ready', 'ready'], waking: ['Listening', 'live'], listening: ['Listening', 'live'],
    thinking: ['Thinking', 'live'], speaking: ['Talking', 'live'], acting: ['Working', 'live'], error: ['Problem', 'bad'],
  };

  function glyph(status) {
    const g = h('span', { class: 'glyph ' + status, 'aria-hidden': 'true' });
    if (status === 'done') g.append(svgUse('check'));
    if (status === 'failed' || status === 'stopped') g.append(svgUse('x'));
    return g;
  }

  function paint(L) {
    S.live = L;
    const st = $('status'), txt = $('status-text');
    let word = 'Not running', cls = 'bad';
    if (L.running && !L.listening) { word = 'Paused'; cls = 'hold'; }
    else if (L.running) [word, cls] = STATE[L.state] || ['Ready', 'ready'];
    if (L.running && L.problems.length && cls === 'ready') { word = 'Problem'; cls = 'bad'; }
    st.className = 'pop-status ' + cls;
    txt.textContent = word;

    const problem = !L.running ? 'Nova is not running. Start it with: nova start'
      : (L.problems[0] ? L.problems[0] + '.' : '');
    $('problem').hidden = !problem;
    $('problem-text').textContent = problem;
    $('retry').hidden = !problem;

    $('offer').hidden = !L.offer;
    if (L.offer) $('offer-text').textContent = L.offer.note;

    const mic = $('mic');
    const on = L.running && L.listening && (L.awake || ['listening', 'waking'].includes(L.state));
    mic.classList.toggle('on', !!on);
    mic.setAttribute('aria-label', on ? 'Stop listening' : 'Talk');
    mic.disabled = !L.running;
    $('ask-input').placeholder = L.running ? 'Ask Nova to do something' : 'Nova is not running';

    const hints = L.hints || {};
    $('talk-hint').replaceChildren(...(hints.talk && hints.talk_solo
      ? ['Hold ', h('b', { text: hints.talk }), ' to talk, tap it to listen to everything, or say ', h('b', { text: hints.wake || 'Hey Nova' })]
      : hints.talk
        ? ['Hold ', h('b', { text: hints.talk }), ' or say ', h('b', { text: hints.wake || 'Hey Nova' })]
        : ['Say ', h('b', { text: hints.wake || 'Hey Nova' }), ' from any app']));

    const up = L.update;
    $('update').hidden = !up;
    if (up) $('update-text').textContent = `Nova ${up.version} is ready to install.`;

    const t = L.task;
    $('now').hidden = !t;
    if (t) {
      $('now-title').textContent = t.title;
      $('now-title').title = t.title;
      $('now-elapsed').textContent = fmt(t.elapsed || 0);
      const rows = (t.steps || []).map((s) => h('li', { class: s.status },
        glyph(s.status), h('span', { class: 't', text: s.text, title: s.text }),
        h('span', { class: 'ms mono', text: s.status === 'waiting' ? 'waiting for your yes' : (s.ms ? (s.ms / 1000).toFixed(1) + ' s' : '') })));
      if (!rows.length) rows.push(h('li', { class: 'active' }, glyph('active'), h('span', { class: 't', text: 'Thinking' })));
      const box = $('steps');
      const stick = box.scrollTop + box.clientHeight >= box.scrollHeight - 4;
      box.replaceChildren(...rows);
      if (stick) box.scrollTop = box.scrollHeight;
    }
    const rec = L.recent || [];
    $('recent').replaceChildren(...(rec.length ? rec.map((r) => h('li', null,
      glyph(r.state === 'done' ? 'done' : r.state === 'active' ? 'active' : 'failed'),
      h('span', { class: 't', text: r.title, title: r.title }),
      h('span', { class: 'mono', text: dur(r.duration) }),
      h('span', { class: 'when', text: r.started ? ago(r.started) : '' })))
      : [h('li', { class: 'none', text: 'Nothing yet. Ask for something above.' })]));
  }

  async function refresh() {
    try { paint(await api('/api/live')); } catch (e) { /* keep the last view */ }
  }
  function schedule() {
    clearTimeout(S.timer);
    const busy = S.live && (S.live.task || Date.now() < S.busyUntil);
    S.timer = setTimeout(async () => { await refresh(); schedule(); }, !S.fast ? 4000 : busy ? 300 : 900);
  }
  // The menu bar calls this when the box opens or closes: poll fast only while it is on screen.
  window.novaShown = (shown) => {
    S.fast = !!shown;
    if (shown) { refresh(); setTimeout(() => $('ask-input').focus(), 30); }
    schedule();
  };

  async function ask(e) {
    e.preventDefault();
    const input = $('ask-input');
    const text = input.value.trim();
    if (!text) return;
    $('ask').classList.add('busy');
    try {
      const r = await api('/api/ask', { method: 'POST', body: { text } });
      if (r.ok) { input.value = ''; S.busyUntil = Date.now() + 15000; toast('Sent to Nova'); refresh(); schedule(); }
      else toast(r.error || 'Nova did not take it.', true);
    } catch (err) { toast(err.message, true); }
    $('ask').classList.remove('busy');
  }

  async function control(cmd, body) {
    try {
      const r = await api('/api/control', { method: 'POST', body: Object.assign({ cmd }, body || {}) });
      if (!r.ok) toast(r.error || 'Nova did not answer.', true);
      return r;
    } catch (e) { toast(e.message, true); return null; }
  }

  function boot() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
    const qs = new URLSearchParams(location.search);
    if (qs.get('native') === '1') document.body.classList.add('native');
    if (hash.get('token')) {
      sessionStorage.setItem('nova-token', hash.get('token'));
      history.replaceState(null, '', location.pathname + location.search);
    }
    S.token = sessionStorage.getItem('nova-token');
    $('ask').addEventListener('submit', ask);
    $('ask-input').addEventListener('keydown', (e) => { if (e.key === 'Escape') location.href = 'nova://close'; });
    $('mic').addEventListener('click', async () => {
      const on = $('mic').classList.contains('on');
      $('mic').classList.toggle('on', !on);
      await control('listen', { on: !on });
      refresh();
    });
    $('stop').addEventListener('click', async () => { await control('stop'); toast('Stopped'); refresh(); });
    $('retry').addEventListener('click', async () => {
      $('problem-text').textContent = 'Checking again...';
      await control('retry');
      setTimeout(refresh, 1200);
    });
    $('update-later').addEventListener('click', async () => { await api('/api/update/dismiss', { method: 'POST', body: {} }); refresh(); });
    $('update-install').addEventListener('click', async () => {
      $('update-text').textContent = 'Installing the update...';
      try {
        const r = await api('/api/update/install', { method: 'POST', body: {} });
        toast(r.message || (r.ok ? 'Installed.' : 'The update did not install.'), !r.ok);
      } catch (e) { toast(e.message, true); }
      refresh();
    });
    if (qs.get('shot') === '1') document.body.classList.add('shot');
    if (document.body.classList.contains('native') && window.ResizeObserver) {
      let last = 0;   // the menu bar fits the box to its content
      new ResizeObserver(() => {
        const hgt = Math.ceil($('pop').getBoundingClientRect().height);
        if (Math.abs(hgt - last) > 2) { last = hgt; location.href = 'nova://size?h=' + hgt; }
      }).observe($('pop'));
    }
    refresh();
    schedule();
    $('ask-input').focus();
  }
  boot();
})();
