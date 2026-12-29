/* Nova window. Plain JS, no build step, no network beyond the local server. */
(() => {
  'use strict';

  const VIEWS = ['thread', 'today', 'tasks', 'memory', 'skills', 'rules', 'history', 'settings', 'setup'];
  const RELEVANT = {
    thread: ['thread'], today: ['notices', 'tasks', 'thread'], tasks: ['tasks'],
    memory: ['memory'], skills: ['skills'], rules: ['settings'], settings: ['settings'], history: ['live'],
  };
  const S = {
    token: null, view: 'thread', version: 0, seq: 0, nova: {}, state: {}, fake: false,
    threadLimit: 8, search: '', pending: false, skill: null, showAllDone: false, showDropped: false, memPast: false,
  };
  const $ = (id) => document.getElementById(id);
  const viewEl = () => $('view');
  const mainEl = () => $('main');

  // ------------------------------------------------------------------ helpers
  function h(tag, props, ...kids) {
    const el = document.createElement(tag);
    if (props) {
      for (const [k, v] of Object.entries(props)) {
        if (v == null || v === false) continue;
        if (k === 'class') el.className = v;
        else if (k === 'text') el.textContent = v;
        else if (k.startsWith('on')) el.addEventListener(k.slice(2), v);
        else if (k === 'dataset') Object.assign(el.dataset, v);
        else if (k === 'value') el.value = v;
        else if (k === 'style') el.style.cssText = v;   // CSSOM: allowed by the page's CSP
        else el.setAttribute(k, v === true ? '' : v);
      }
    }
    for (const kid of kids.flat(Infinity)) {
      if (kid == null || kid === false) continue;
      el.append(kid instanceof Node ? kid : document.createTextNode(String(kid)));
    }
    return el;
  }
  function icon(name, cls) {
    const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
    if (cls) svg.setAttribute('class', cls);
    svg.setAttribute('aria-hidden', 'true');
    const use = document.createElementNS('http://www.w3.org/2000/svg', 'use');
    use.setAttribute('href', '#i-' + name);
    svg.append(use);
    return svg;
  }
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));

  let toastTimer = null;
  function toast(msg, bad) {
    const t = $('toast');
    t.textContent = msg;
    t.classList.toggle('bad', !!bad);
    t.classList.add('show');
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => t.classList.remove('show'), bad ? 4200 : 2200);
  }

  async function api(path, opts = {}) {
    const init = { method: opts.method || 'GET', headers: { 'X-Nova-Token': S.token || '' } };
    if (opts.body !== undefined) {
      init.headers['Content-Type'] = 'application/json';
      init.body = JSON.stringify(opts.body);
    }
    const res = await fetch(path, init);
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (res.status === 401) { $('locked').hidden = false; throw new Error('locked'); }
    if (!res.ok) throw new Error((data && data.error) || 'Something went wrong.');
    return data;
  }

  // ------------------------------------------------------------------- dates
  const D = (ts) => new Date(ts * 1000);
  function sameDay(a, b) { return a.toDateString() === b.toDateString(); }
  function dayLabel(ts) {
    const d = D(ts), now = new Date();
    const y = new Date(now); y.setDate(now.getDate() - 1);
    if (sameDay(d, now)) return 'Today';
    if (sameDay(d, y)) return 'Yesterday';
    const diff = (now - d) / 86400000;
    if (diff < 6.5 && diff > 0) return d.toLocaleDateString(undefined, { weekday: 'long' });
    const o = { weekday: 'long', day: 'numeric', month: 'long' };
    if (d.getFullYear() !== now.getFullYear()) o.year = 'numeric';
    return d.toLocaleDateString(undefined, o);
  }
  function timeStr(ts) { return ts ? D(ts).toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' }) : ''; }
  function shortDate(ts) { return D(ts).toLocaleDateString(undefined, { weekday: 'short', day: 'numeric', month: 'short' }); }
  function whenStr(ts) {
    if (!ts) return '';
    const l = dayLabel(ts);
    return (l === 'Today' ? '' : l + ', ') + timeStr(ts);
  }
  function ago(ts) {
    if (!ts) return '';
    const s = Date.now() / 1000 - ts;
    if (s < 60) return 'just now';
    if (s < 3600) { const m = Math.round(s / 60); return m === 1 ? 'a minute ago' : m + ' minutes ago'; }
    if (sameDay(D(ts), new Date())) { const hr = Math.round(s / 3600); return hr === 1 ? 'an hour ago' : hr + ' hours ago'; }
    const l = dayLabel(ts);
    if (l === 'Yesterday') return 'yesterday';
    const days = Math.round(s / 86400);
    if (days < 7) return days + ' days ago';
    return 'on ' + shortDate(ts);
  }
  function plural(n, one, many) { return n + ' ' + (n === 1 ? one : (many || one + 's')); }

  // ---------------------------------------------------------------- routing
  function currentView() {
    const v = location.hash.replace(/^#\/?/, '');
    return VIEWS.includes(v) ? v : 'thread';
  }
  function go(v) { if (location.hash !== '#' + v) location.hash = v; else render(); }

  function setNav() {
    document.querySelectorAll('.nav a').forEach((a) => {
      const on = a.dataset.view === S.view;
      a.classList.toggle('on', on);
      if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
    });
  }

  function editing() {
    const a = document.activeElement;
    if (viewEl().querySelector('.editing, .confirm')) return true;
    return !!(a && viewEl().contains(a) && /^(INPUT|TEXTAREA|SELECT)$/.test(a.tagName) &&
      a.id !== 'search-input' && (a.value || a.tagName !== 'INPUT'));
  }

  async function render(opts = {}) {
    S.view = currentView();
    setNav();
    const my = ++S.seq;
    const keep = opts.soft ? mainEl().scrollTop : 0;
    try {
      const node = await RENDER[S.view](opts);
      if (my !== S.seq || !node) return;
      viewEl().replaceChildren(node);
      if (S.view === 'thread') afterThreadRender(opts);
      else mainEl().scrollTop = keep;
      document.title = 'Nova';
    } catch (e) {
      if (e.message === 'locked' || my !== S.seq) return;
      viewEl().replaceChildren(h('div', { class: 'page narrow' }, h('div', { class: 'empty' }, e.message)));
    }
  }

  // ------------------------------------------------------------------ thread
  let searchTimer = null;
  function renderThreadTop() {
    const input = h('input', {
      class: 'field', id: 'search-input', type: 'search', placeholder: 'Search everything you and Nova said',
      value: S.search, autocomplete: 'off', spellcheck: 'false', 'aria-label': 'Search the thread',
    });
    input.addEventListener('input', () => {
      clearTimeout(searchTimer);
      searchTimer = setTimeout(() => { S.search = input.value.trim(); renderSearchOrThread(); }, 220);
    });
    input.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') { input.value = ''; S.search = ''; renderSearchOrThread(); }
    });
    return h('div', { class: 'thread-top', id: 'thread-top' },
      h('div', { class: 'thread-top-inner' },
        h('h1', { text: 'Thread' }),
        h('label', { class: 'search' }, icon('search'), input, S.search ? null : h('kbd', { text: '⌘F' }))));
  }

  async function renderSearchOrThread() {
    const holder = $('thread-body');
    if (!holder) return;
    const my = ++S.seq;
    const body = S.search ? await searchResults(S.search) : await threadBody();
    if (my !== S.seq) return;
    holder.replaceChildren(body);
    const kbd = document.querySelector('.search kbd');
    if (kbd) kbd.hidden = !!S.search;
    const hint = document.querySelector('.voice-hint');
    if (hint) hint.hidden = !!S.search;
    if (!S.search) scrollToBottom();
  }

  function messageNodes(messages, highlightId) {
    const out = [];
    let events = null, lastRole = null;
    for (const m of messages) {
      if (m.role === 'event' || m.role === 'tool') {
        if (!events) { events = h('div', { class: 'events' }); out.push(events); }
        const screen = (m.meta && m.meta.tool === 'freefall') || /^on screen/i.test(m.text);
        events.append(h('div', { class: 'event' + (screen ? ' screen' : '') }, icon(screen ? 'screen' : 'gear'), h('span', { text: m.text })));
        continue;
      }
      events = null;
      const who = m.role === 'user' ? 'user' : 'nova';
      const cls = ['msg', who];
      if (who === 'nova' && lastRole === 'nova') cls.push('cont');
      if (highlightId != null && m.id === highlightId) cls.push('flash');
      out.push(h('div', { class: cls.join(' '), dataset: { id: m.id }, title: timeStr(m.ts) },
        who === 'nova' ? h('div', { class: 'avatar', 'aria-label': 'Nova' }) : null,
        h('div', { class: 'text', text: m.text })));
      lastRole = who;
    }
    return out;
  }

  async function threadBody() {
    const data = await api(`/api/thread?offset=0&limit=${S.threadLimit}`);
    const wrap = h('div', { class: 'thread', id: 'thread' });
    if (data.has_more) {
      wrap.append(h('div', { class: 'more-row' }, h('button', {
        class: 'btn', type: 'button', text: 'Show earlier conversations',
        onclick: async () => {
          const before = mainEl().scrollHeight - mainEl().scrollTop;
          S.threadLimit += 8;
          const node = await threadBody();
          $('thread-body').replaceChildren(node);
          mainEl().scrollTop = mainEl().scrollHeight - before;
        },
      })));
    }
    if (!data.sessions.length) {
      wrap.append(h('div', { class: 'empty', style: null }, 'Nothing here yet. Say “Hey Nova” and your conversations will show up here.'));
      return wrap;
    }
    let lastDay = null;
    for (const s of data.sessions) {
      const day = s.started ? D(s.started).toDateString() : '';
      if (day !== lastDay) { wrap.append(h('div', { class: 'day', text: s.started ? dayLabel(s.started) : 'Earlier' })); lastDay = day; }
      wrap.append(h('section', { class: 'session', dataset: { id: s.id } },
        h('div', { class: 'session-head' },
          h('span', { class: 't', text: timeStr(s.started) }),
          s.title ? h('span', { class: 'title', text: s.title }) : null),
        messageNodes(s.messages)));
    }
    return wrap;
  }

  async function searchResults(q) {
    const data = await api('/api/search?q=' + encodeURIComponent(q) + '&limit=40');
    const wrap = h('div', { class: 'results' });
    wrap.append(h('div', { class: 'results-count', text: data.hits.length ? plural(data.hits.length, 'match', 'matches') : '' }));
    if (!data.hits.length) {
      wrap.append(h('div', { class: 'empty' }, `Nothing matches “${q}”. Try fewer or different words.`));
      return wrap;
    }
    for (const hit of data.hits) {
      wrap.append(h('button', { class: 'hit', type: 'button', onclick: () => openSession(hit.session_id, hit.message_id) },
        h('div', { class: 'hit-top' },
          h('span', { class: 'title', text: hit.session_title || 'Conversation' }),
          h('span', { text: whenStr(hit.ts) || '' }),
          h('span', { text: { user: 'You', nova: 'Nova', summary: 'Summary', event: 'Action', tool: 'Action' }[hit.role] || '' })),
        h('div', { class: 'hit-snip' }, snippetNodes(hit.snippet, q))));
    }
    return wrap;
  }
  function snippetNodes(snip, q) {
    if (/\[[^\]]+\]/.test(snip)) {
      return snip.split(/\[([^\]]+)\]/).map((part, i) => (i % 2 ? h('mark', { text: part }) : part));
    }
    return highlight(snip.replace(/<\/?(b|mark|em)>/gi, ''), q);
  }
  function highlight(text, q) {
    const terms = q.split(/\s+/).filter((t) => t.length > 1).map((t) => t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&'));
    if (!terms.length) return [text];
    const re = new RegExp('(' + terms.join('|') + ')', 'gi');
    return text.split(re).map((part, i) => (i % 2 ? h('mark', { text: part }) : part));
  }

  async function openSession(sid, mid) {
    const [msgs, sessions] = await Promise.all([api(`/api/sessions/${sid}/messages`), api('/api/sessions?limit=500')]);
    const s = sessions.sessions.find((x) => x.id === sid) || {};
    openSheet(h('span', null, s.title || 'Conversation', h('small', { text: s.started ? dayLabel(s.started) + ', ' + timeStr(s.started) : '' })),
      h('div', { class: 'thread' }, messageNodes(msgs.messages, mid)));
    const el = $('sheet-body').querySelector('.flash');
    if (el) el.scrollIntoView({ block: 'center' });
  }

  function nearBottom() { const m = mainEl(); return m.scrollHeight - m.scrollTop - m.clientHeight < 140; }
  function scrollToBottom() { const m = mainEl(); m.scrollTop = m.scrollHeight; }
  let threadWasNearBottom = true;
  function afterThreadRender(opts) {
    if (!opts.soft || threadWasNearBottom) scrollToBottom();
    if (opts.focusSearch) $('search-input').focus();
  }

  async function renderThread(opts) {
    threadWasNearBottom = opts.soft ? nearBottom() : true;
    const keep = mainEl().scrollTop;
    const body = S.search ? await searchResults(S.search) : await threadBody();
    const node = h('div', { class: 'thread-page' }, renderThreadTop(), h('div', { id: 'thread-body' }, body),
      h('div', { class: 'voice-hint', hidden: !!S.search }, h('span', null, icon('mic'), 'Say \u201cHey Nova\u201d to talk')));
    if (opts.soft && !threadWasNearBottom) requestAnimationFrame(() => { mainEl().scrollTop = keep; });
    return node;
  }

  // ------------------------------------------------------------------- today
  function greeting() {
    const hr = new Date().getHours();
    return hr < 5 ? 'Good evening' : hr < 12 ? 'Good morning' : hr < 18 ? 'Good afternoon' : 'Good evening';
  }

  function briefBody(text) {
    const lines = text.split('\n');
    const out = [];
    let list = null, leadDone = false;
    for (let i = 0; i < lines.length; i++) {
      const raw = lines[i].trim();
      if (!raw) { list = null; continue; }
      const bullet = raw.match(/^[-*•]\s+(.*)$/);
      if (bullet) {
        if (!list) { list = h('ul'); out.push(list); }
        list.append(h('li', { text: bullet[1] }));
        leadDone = true;
        continue;
      }
      list = null;
      const next = (lines[i + 1] || '').trim();
      if (/^[-*•]\s+/.test(next) && raw.length < 48 && !/[.!?]$/.test(raw)) {
        out.push(h('h3', { text: raw.replace(/:$/, '') }));
      } else if (!leadDone) {
        out.push(h('p', { class: 'lead', text: raw }));
        leadDone = true;
      } else {
        out.push(h('p', { text: raw }));
      }
    }
    return out;
  }

  function noticeCard(n, opts = {}) {
    const urgent = n.urgency === 'high' || n.urgency === 'urgent';
    const cls = ['card', 'notice', n.read ? 'read' : 'unread'];
    if (urgent && !n.read) cls.push('urgent');
    return h('article', { class: cls.join(' ') },
      h('div', { class: 'n-title', text: n.title }),
      h('div', { class: 'n-time', text: ago(n.ts) }),
      n.body ? h('div', { class: 'n-body', text: n.body }) : null,
      !n.read && !opts.noActions ? h('div', { class: 'n-actions' },
        h('button', { class: 'btn quiet', type: 'button', text: 'Mark as read', onclick: () => markRead(n.id) })) : null);
  }

  async function markRead(id) {
    try { await api(`/api/notices/${id}/read`, { method: 'POST' }); await refreshCounts(); render({ soft: true }); }
    catch (e) { toast(e.message, true); }
  }

  async function control(cmd, okText) {
    try {
      const r = await api('/api/control', { method: 'POST', body: { cmd } });
      if (r.ok) { if (okText) toast(okText); return r; }
      toast(r.unreachable ? 'Nova is not running right now. Start it, then try again.' : (r.error || 'Nova could not do that.'), true);
    } catch (e) { toast(e.message, true); }
    return null;
  }

  async function renderToday() {
    const [nd, td] = await Promise.all([api('/api/notices?limit=60'), api('/api/tasks?status=waiting_on_user')]);
    const notices = nd.notices;
    const brief = notices.find((n) => n.kind === 'brief');
    const others = notices.filter((n) => n.kind !== 'brief');
    const unread = others.filter((n) => !n.read).sort((a, b) => (b.urgency === 'high') - (a.urgency === 'high') || b.ts - a.ts);
    const earlier = others.filter((n) => n.read).slice(0, 4);

    const now = new Date();
    const head = h('div', { class: 'page-head' },
      h('div', { class: 'grow' },
        h('h1', { text: greeting() }),
        h('p', { class: 'sub', text: now.toLocaleDateString(undefined, { weekday: 'long', day: 'numeric', month: 'long' }) })),
      h('div', { class: 'actions' },
        h('button', { class: 'btn', type: 'button', onclick: () => control('brief_now', 'Nova is putting your brief together.') },
          icon('today'), 'Brief me now')));

    let briefCard;
    if (brief) {
      const isToday = sameDay(D(brief.ts), now);
      briefCard = h('article', { class: 'card brief' },
        h('div', { class: 'brief-meta' }, icon('today'),
          h('span', { text: isToday ? `Morning brief, ${timeStr(brief.ts)}` : `Last brief, ${dayLabel(brief.ts)} at ${timeStr(brief.ts)}` })),
        h('h2', { text: brief.title || 'Your morning brief' }),
        briefBody(brief.body));
      if (!brief.read) api(`/api/notices/${brief.id}/read`, { method: 'POST' }).then(refreshCounts).catch(() => {});
    } else {
      briefCard = h('article', { class: 'card brief' },
        h('h2', { text: 'No brief yet' }),
        h('p', { class: 'brief-empty', text: 'Nova gives a short brief each morning: your calendar, mail that matters, and anything waiting on you. Ask for one any time with Brief me now.' }));
    }

    const attention = h('section', { class: 'side-block' },
      h('div', { class: 'col-head' }, h('h2', { text: 'Needs your attention' }), unread.length ? h('span', { class: 'count', text: String(unread.length) }) : null),
      unread.length ? h('div', { class: 'stack' }, unread.map((n) => noticeCard(n)))
        : h('div', { class: 'empty', text: 'Nothing needs you right now.' }));

    const waiting = h('section', { class: 'side-block' },
      h('div', { class: 'col-head' }, h('h2', { text: 'Waiting on you' }), h('span', { class: 'count', text: td.tasks.length ? String(td.tasks.length) : '' }),
        h('span', { class: 'grow' }), td.tasks.length ? h('button', { class: 'btn quiet', type: 'button', text: 'Open tasks', onclick: () => go('tasks') }) : null),
      td.tasks.length ? h('div', { class: 'card waiting-list' }, td.tasks.slice(0, 5).map((t) =>
        h('div', { class: 'waiting-item' }, h('span', { class: 'dot' }),
          h('div', null, h('div', { text: t.title }), t.details ? h('div', { class: 'sub', text: t.details }) : null))))
        : h('div', { class: 'empty', text: 'Nothing is waiting on you.' }));

    const earlierBlock = earlier.length ? h('section', { class: 'side-block' },
      h('div', { class: 'col-head' }, h('h2', { text: 'Earlier' })),
      h('div', { class: 'stack' }, earlier.map((n) => noticeCard(n, { noActions: true })))) : null;

    return h('div', { class: 'page' }, head,
      h('div', { class: 'today-grid' }, h('div', null, briefCard), h('div', null, attention, waiting, earlierBlock)));
  }

  // ------------------------------------------------------------------- tasks
  const COLS = [
    ['active', 'Active', 'Nothing active. Tasks you or Nova add show up here.'],
    ['waiting_on_user', 'Waiting on you', 'Nothing is waiting on you.'],
    ['done', 'Done', 'Tasks you finish land here.'],
  ];

  async function updateTask(id, fields, okText) {
    try { await api(`/api/tasks/${id}`, { method: 'PATCH', body: fields }); if (okText) toast(okText); await refreshCounts(); render({ soft: true }); }
    catch (e) { toast(e.message, true); }
  }

  function dueChip(t) {
    if (!t.due_at) return null;
    const d = D(t.due_at), now = new Date();
    const tom = new Date(now); tom.setDate(now.getDate() + 1);
    if (t.status !== 'done' && d < now && !sameDay(d, now)) return h('span', { class: 'chip overdue', text: 'Overdue, ' + shortDate(t.due_at) });
    if (sameDay(d, now)) return h('span', { class: 'chip due-soon', text: 'Due today' });
    if (sameDay(d, tom)) return h('span', { class: 'chip due-soon', text: 'Due tomorrow' });
    return h('span', { class: 'chip', text: 'Due ' + shortDate(t.due_at) });
  }

  function taskItem(t) {
    const done = t.status === 'done';
    const titleEl = h('div', { class: 'task-title', text: t.title, tabindex: '0', role: 'button', title: 'Click to rename' });
    const startEdit = () => {
      const input = h('input', { class: 'field task-title-input', value: t.title, 'aria-label': 'Task title' });
      let finished = false;
      const finish = (save) => {
        if (finished) return; finished = true;
        const v = input.value.trim();
        if (save && v && v !== t.title) updateTask(t.id, { title: v }, 'Renamed');
        else render({ soft: true });
      };
      input.addEventListener('keydown', (e) => { if (e.key === 'Enter') finish(true); if (e.key === 'Escape') finish(false); });
      input.addEventListener('blur', () => finish(true));
      titleEl.replaceWith(input);
      input.focus(); input.select();
    };
    titleEl.addEventListener('click', startEdit);
    titleEl.addEventListener('keydown', (e) => { if (e.key === 'Enter') startEdit(); });

    const actions = [];
    if (t.status === 'active') actions.push(['Move to Waiting on you', { status: 'waiting_on_user' }, 'Moved to Waiting on you']);
    if (t.status === 'waiting_on_user') actions.push(['Move to Active', { status: 'active' }, 'Moved to Active']);
    if (t.status === 'dropped') actions.push(['Restore', { status: 'active' }, 'Restored']);
    else if (!done) actions.push(['Drop', { status: 'dropped' }, 'Dropped']);

    return h('div', { class: 'task' + (done ? ' done' : '') + (t.status === 'dropped' ? ' done' : '') },
      h('button', {
        class: 'check', type: 'button', 'aria-label': done ? 'Mark as not done' : 'Mark as done',
        onclick: () => updateTask(t.id, { status: done ? 'active' : 'done' }, done ? 'Moved back to Active' : 'Done'),
      }, icon('check')),
      titleEl,
      t.details ? h('div', { class: 'task-details', text: t.details }) : null,
      h('div', { class: 'task-meta' },
        dueChip(t),
        t.source === 'nova' ? h('span', { class: 'chip nova', text: 'From Nova' }) : null,
        done ? h('span', { text: 'Done ' + ago(t.updated_at) }) : t.status === 'dropped' ? h('span', { text: 'Dropped ' + ago(t.updated_at) }) : null),
      actions.length ? h('div', { class: 'task-actions' }, actions.map(([label, f, ok]) =>
        h('button', { class: 'btn quiet' + (label === 'Drop' ? ' danger' : ''), type: 'button', text: label, onclick: () => updateTask(t.id, f, ok) }))) : null);
  }

  async function renderTasks() {
    const [{ tasks }, { schedules }] = await Promise.all([api('/api/tasks'), api('/api/schedules')]);
    const by = { active: [], waiting_on_user: [], done: [], dropped: [] };
    for (const t of tasks) (by[t.status] || (by[t.status] = [])).push(t);
    by.done.sort((a, b) => (b.updated_at || 0) - (a.updated_at || 0));
    const dueSort = (a, b) => (a.due_at || 9e12) - (b.due_at || 9e12) || (b.updated_at || 0) - (a.updated_at || 0);
    by.active.sort(dueSort); by.waiting_on_user.sort(dueSort);

    const input = h('input', { class: 'field', placeholder: 'Add a task', 'aria-label': 'New task', maxlength: '300' });
    const add = async () => {
      const title = input.value.trim();
      if (!title) { input.focus(); return; }
      try { await api('/api/tasks', { method: 'POST', body: { title } }); input.value = ''; toast('Added'); render({ soft: true }); }
      catch (e) { toast(e.message, true); }
    };
    input.addEventListener('keydown', (e) => { if (e.key === 'Enter') add(); });

    const cols = COLS.map(([status, label, emptyText]) => {
      let items = by[status] || [];
      const total = items.length;
      let foot = null;
      if (status === 'done') {
        if (!S.showAllDone && items.length > 8) {
          items = items.slice(0, 8);
          foot = h('button', { class: 'btn quiet', type: 'button', text: `Show all ${total}`, onclick: () => { S.showAllDone = true; render({ soft: true }); } });
        }
        if (by.dropped.length) {
          const dropBtn = h('button', { class: 'btn quiet', type: 'button', text: S.showDropped ? 'Hide dropped' : `Show dropped (${by.dropped.length})`,
            onclick: () => { S.showDropped = !S.showDropped; render({ soft: true }); } });
          foot = h('div', null, foot, dropBtn);
          if (S.showDropped) items = items.concat(by.dropped);
        }
      }
      return h('section', { class: 'task-col', dataset: { status } },
        h('div', { class: 'col-head' }, h('h2', null, h('span', { class: 'ico' }), label), h('span', { class: 'count', text: String(total) })),
        h('div', { class: 'task-list' },
          items.length ? items.map(taskItem) : h('div', { class: 'list-empty', text: emptyText }),
          foot ? h('div', { class: 'list-foot' }, foot) : null));
    });

    return h('div', { class: 'page' },
      h('div', { class: 'page-head' }, h('div', { class: 'grow' },
        h('h1', { text: 'Tasks' }),
        h('p', { class: 'sub', text: 'Nova adds tasks as you talk and checks your accounts. Only you can mark a task done.' }))),
      h('div', { class: 'add-task' }, input, h('button', { class: 'btn primary', type: 'button', onclick: add }, icon('plus'), 'Add')),
      schedules.length ? h('section', { class: 'task-col' },
        h('div', { class: 'col-head' }, h('h2', { text: 'Scheduled' }), h('span', { class: 'count', text: String(schedules.length) })),
        h('div', { class: 'task-list' }, schedules.map(scheduleItem))) : null,
      h('div', { class: 'task-cols' }, cols));
  }
  function scheduleItem(s) {
    const act = async (action, ok) => {
      try { await api(`/api/schedules/${s.id}`, { method: 'PATCH', body: { action } }); toast(ok); render({ soft: true }); }
      catch (e) { toast(e.message, true); }
    };
    const next = s.paused ? 'Paused' : s.problem ? 'No times found yet' : s.next ? 'Next: ' + new Date(s.next * 1000).toLocaleString([], { weekday: 'long', day: 'numeric', month: 'short', hour: 'numeric', minute: '2-digit' }) : 'None coming';
    return h('div', { class: 'task', style: 'display:flex;align-items:center;gap:8px' }, h('div', { style: 'flex:1;min-width:0' },
      h('div', { text: s.title }), h('div', { class: 'list-empty', style: 'padding:2px 0 0;text-align:left', text: `${s.when} \u00b7 ${next}` })),
      h('button', { class: 'btn quiet', type: 'button', text: s.paused ? 'Resume' : 'Pause', onclick: () => act(s.paused ? 'resume' : 'pause', s.paused ? 'On again' : 'Paused') }),
      h('button', { class: 'btn quiet danger', type: 'button', text: 'Remove', onclick: () => act('remove', 'Removed') }));
  }

  // ------------------------------------------------------------------ memory
  const KIND_LABEL = { fact: 'Fact', preference: 'Preference', opinion: 'Opinion', event: 'Event', procedure: 'How to' };

  async function memPost(path, body, done) {
    try {
      const r = await api('/api/memory' + path, { method: 'POST', body });
      if (r.ok) { if (done) toast(done); render({ soft: true }); }
      else toast(r.message || 'Nothing changed.', true);
      return r.ok;
    } catch (e) { toast(e.message, true); return false; }
  }

  function memWhen(it) {
    if (!it.date) return '';
    const d = new Date(it.date + 'T12:00:00');
    const o = { day: 'numeric', month: 'short' };
    if (d.getFullYear() !== new Date().getFullYear()) o.year = 'numeric';
    return d.toLocaleDateString(undefined, o);
  }

  function memEntry(it) {
    const li = h('li', { class: 'entry' + (it.state !== 'live' ? ' past' : '') });
    const meta = () => h('div', { class: 'e-meta' },
      h('span', { text: KIND_LABEL[it.kind] || it.kind }),
      it.date ? h('span', { text: memWhen(it) }) : null,
      it.pinned ? h('span', { class: 'tag', text: 'Kept' })
        : it.state === 'ended' ? h('span', { class: 'tag', text: 'No longer true' })
          : it.state === 'faded' || it.strength < 0.3 ? h('span', { class: 'tag', text: 'Fading' }) : null,
      it.session ? h('button', { class: 'linkish', type: 'button', text: 'Where from', onclick: () => openSession(it.session) }) : null);
    const show = () => {
      li.className = 'entry' + (it.state !== 'live' ? ' past' : '');
      li.replaceChildren(h('span', { text: it.text }), meta(),
        h('span', { class: 'e-actions' },
          it.state === 'live' ? h('button', { class: 'btn quiet', type: 'button', text: 'Edit', onclick: edit }) : null,
          h('button', { class: 'btn quiet', type: 'button', text: it.pinned ? 'Let fade' : 'Keep', title: it.pinned ? 'Let it fade with time like other things' : 'Keep it: it will not fade', onclick: () => memPost('/' + it.id, { action: it.pinned ? 'unpin' : 'pin' }, it.pinned ? 'It can fade now' : 'Kept') }),
          h('button', { class: 'btn quiet danger', type: 'button', text: 'Forget', onclick: confirmForget })));
    };
    const edit = () => {
      const ta = h('textarea', { class: 'field', rows: '2', 'aria-label': 'Correct this' });
      ta.value = it.text;
      li.className = 'entry editing';
      const save = async () => {
        const v = ta.value.trim();
        if (!v || v === it.text) { show(); maybeRefresh(); return; }
        await memPost('/' + it.id, { action: 'edit', text: v }, 'Corrected');
      };
      ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && (e.metaKey || !e.shiftKey)) { e.preventDefault(); save(); } if (e.key === 'Escape') { show(); maybeRefresh(); } });
      li.replaceChildren(ta, h('div', { class: 'edit-row' },
        h('button', { class: 'btn', type: 'button', text: 'Cancel', onclick: () => { show(); maybeRefresh(); } }),
        h('button', { class: 'btn primary', type: 'button', text: 'Save', onclick: save })));
      ta.focus(); ta.setSelectionRange(ta.value.length, ta.value.length);
    };
    const confirmForget = () => {
      li.replaceChildren(h('span', { text: it.text }), h('div', { class: 'confirm' }, 'Forget this, and the lines it came from?',
        h('button', { class: 'btn danger', type: 'button', text: 'Forget', onclick: () => memPost('/' + it.id, { action: 'forget' }, 'Forgotten') }),
        h('button', { class: 'btn', type: 'button', text: 'Keep', onclick: () => { show(); maybeRefresh(); } })));
    };
    show();
    return li;
  }

  function memGroups(items) {
    // things about the user alone first, then one card per person, place or thing, the most talked about first
    const groups = new Map([['you', { label: 'About you', items: [] }]]);
    for (const it of items) {
      const who = it.about.length ? it.about[0] : null;
      const key = who ? 'e' + who.id : 'you';
      if (!groups.has(key)) groups.set(key, { label: who.name + (who.relation ? ', ' + who.relation : ''), items: [] });
      groups.get(key).items.push(it);
    }
    const you = groups.get('you');
    groups.delete('you');
    return [you, ...[...groups.values()].sort((a, b) => b.items.length - a.items.length)].filter((g) => g.items.length);
  }

  function memAddBox() {
    const box = h('div', { class: 'mem-add' });
    const closed = () => box.replaceChildren(h('button', { class: 'btn quiet', type: 'button', onclick: open }, icon('plus'), 'Tell Nova something to keep'));
    const open = () => {
      const ta = h('textarea', { class: 'field', rows: '2', placeholder: 'Something Nova should remember', 'aria-label': 'New memory' });
      const save = async () => { const v = ta.value.trim(); if (v) await memPost('', { text: v }, 'Kept'); };
      ta.addEventListener('keydown', (e) => { if (e.key === 'Enter' && !e.shiftKey) { e.preventDefault(); save(); } if (e.key === 'Escape') { closed(); maybeRefresh(); } });
      box.replaceChildren(ta, h('div', { class: 'edit-row' },
        h('button', { class: 'btn', type: 'button', text: 'Cancel', onclick: () => { closed(); maybeRefresh(); } }),
        h('button', { class: 'btn primary', type: 'button', text: 'Save', onclick: save })));
      ta.focus();
    };
    closed();
    return box;
  }

  async function renderMemory() {
    const { items } = await api('/api/memory' + (S.memPast ? '?past=1' : ''));
    const groups = memGroups(items);
    return h('div', { class: 'page' },
      h('div', { class: 'page-head' }, h('div', { class: 'grow' },
        h('h1', { text: 'Memory' }),
        h('p', { class: 'sub', text: 'What Nova knows about you and the people and things in your life. Small things fade with time unless they come up again; what you keep never fades. Correct anything that is wrong, or make Nova forget it.' })),
        h('button', { class: 'btn quiet', type: 'button', text: S.memPast ? 'Hide faded and past' : 'Show faded and past', onclick: () => { S.memPast = !S.memPast; render({ soft: true }); } })),
      memAddBox(),
      groups.length ? h('div', { class: 'mem-grid' }, groups.map((g) => h('section', { class: 'card mem' },
        h('div', { class: 'mem-head' }, h('h2', { text: g.label }), h('span', { class: 'meter', text: g.items.length + (g.items.length === 1 ? ' thing' : ' things') })),
        h('ul', { class: 'entries' }, g.items.map(memEntry)))))
        : h('div', { class: 'list-empty', text: 'Nova does not know anything about you yet. Talk to it, or tell it something to keep.' }));
  }

  // ------------------------------------------------------------------ skills
  function prettyName(n) { const s = n.replace(/[-_]+/g, ' ').trim(); return s.charAt(0).toUpperCase() + s.slice(1); }

  function md(text) {
    let body = text;
    const front = {};
    const fm = body.match(/^---\n([\s\S]*?)\n---\n?/);
    if (fm) {
      fm[1].split('\n').forEach((l) => { const m = l.match(/^(\w[\w-]*):\s*(.*)$/); if (m) front[m[1]] = m[2]; });
      body = body.slice(fm[0].length);
    }
    const out = h('div', { class: 'md' });
    const lines = body.split('\n');
    let list = null, para = [], code = null;
    const flush = () => { if (para.length) { out.append(h('p', null, inline(para.join(' ')))); para = []; } };
    for (const line of lines) {
      if (code) {
        if (/^```/.test(line)) { out.append(h('pre', { text: code.join('\n') })); code = null; } else code.push(line);
        continue;
      }
      if (/^```/.test(line)) { flush(); list = null; code = []; continue; }
      const hd = line.match(/^(#{1,3})\s+(.*)$/);
      const ol = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const ul = line.match(/^\s*[-*]\s+(.*)$/);
      if (hd) { flush(); list = null; out.append(h('h' + hd[1].length, null, inline(hd[2]))); }
      else if (ol || ul) {
        flush();
        const tag = ol ? 'ol' : 'ul';
        if (!list || list.tagName.toLowerCase() !== tag) { list = h(tag); out.append(list); }
        list.append(h('li', null, inline((ol || ul)[1])));
      } else if (!line.trim()) { flush(); list = null; }
      else { list = null; para.push(line.trim()); }
    }
    flush();
    if (code) out.append(h('pre', { text: code.join('\n') }));
    return { node: out, front };
  }
  function inline(s) {
    return s.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map((p) => {
      if (/^`[^`]+`$/.test(p)) return h('code', { text: p.slice(1, -1) });
      if (/^\*\*[^*]+\*\*$/.test(p)) return h('strong', { text: p.slice(2, -2) });
      return p;
    });
  }

  async function skillReader(sk) {
    const r = await api('/api/skills/' + encodeURIComponent(sk.name));
    const { node } = md(r.text);
    return [h('div', { class: 'reader-meta' },
      h('span', { text: 'Used ' + plural(sk.uses || 0, 'time') }),
      sk.updated ? h('span', { text: 'Updated ' + ago(sk.updated) }) : null,
      h('span', { text: sk.name })), node];
  }

  async function renderSkills() {
    const { skills } = await api('/api/skills');
    const wide = viewEl().clientWidth >= 980;
    if (!skills.length) {
      return h('div', { class: 'page narrow' }, skillsHead(),
        h('div', { class: 'empty', text: 'No skills yet. When Nova finishes a task worth repeating, it writes down the steps here.' }));
    }
    if (!S.skill || !skills.find((s) => s.name === S.skill)) S.skill = wide ? skills[0].name : null;
    const list = h('div', { class: 'skill-list' }, skills.map((sk) =>
      h('button', {
        class: 'skill' + (wide && sk.name === S.skill ? ' on' : ''), type: 'button',
        onclick: async () => {
          S.skill = sk.name;
          if (viewEl().clientWidth >= 980) render({ soft: true });
          else openSheet(h('span', null, prettyName(sk.name)), h('div', null, await skillReader(sk)));
        },
      },
        h('div', { class: 'skill-name' }, icon('skills'), prettyName(sk.name)),
        h('div', { class: 'skill-desc', text: sk.description }),
        h('div', { class: 'skill-meta', text: 'Used ' + plural(sk.uses || 0, 'time') + (sk.updated ? ', updated ' + ago(sk.updated) : '') }))));
    let reader = null;
    if (wide && S.skill) {
      const sk = skills.find((s) => s.name === S.skill);
      reader = h('article', { class: 'card reader' }, await skillReader(sk));
    }
    return h('div', { class: 'page' }, skillsHead(), h('div', { class: 'skills-layout' }, list, reader));
  }
  function skillsHead() {
    return h('div', { class: 'page-head' }, h('div', { class: 'grow' },
      h('h1', { text: 'Skills' }),
      h('p', { class: 'sub', text: 'Things Nova has learned to do. After a task worth repeating, Nova writes down the steps so it does them better next time.' })));
  }

  // ------------------------------------------------------------------- rules
  const DAYS = ['Mon', 'Tue', 'Wed', 'Thu', 'Fri', 'Sat', 'Sun'];
  function everyLabel(m) {
    if (m < 60) return `Every ${m} minutes`;
    if (m === 60) return 'Every hour';
    if (m % 60 === 0) return `Every ${m / 60} hours`;
    return `Every ${Math.floor(m / 60)} h ${m % 60} min`;
  }
  async function saveSettings(set, okText) {
    const body = set.add_rule !== undefined || set.remove_rule !== undefined ? set : { set };
    try {
      const r = await api('/api/settings', { method: 'PATCH', body });
      if (r.changed) toast(okText || 'Saved');
      else toast(r.message || 'Nothing changed.', !r.ok);
      if (!r.ok) render({ soft: true });
      return r.ok ? r.settings : null;
    } catch (e) { toast(e.message, true); render({ soft: true }); return null; }
  }
  function toggle(key, on, label) {
    const b = h('button', { class: 'switch' + (on ? ' on' : ''), type: 'button', role: 'switch', 'aria-checked': on ? 'true' : 'false', 'aria-label': label });
    b.addEventListener('click', async () => {
      const next = !b.classList.contains('on');
      b.classList.toggle('on', next); b.setAttribute('aria-checked', next ? 'true' : 'false');
      if (await saveSettings({ [key]: next }, next ? 'Turned on' : 'Turned off')) render({ soft: true });
    });
    return b;
  }

  function timeInput(key, val, label) {
    const i = h('input', { class: 'field', type: 'time', value: val, 'aria-label': label, step: '300' });
    i.addEventListener('change', () => { if (i.value) saveSettings({ [key]: i.value }); });
    return i;
  }
  function everySelect(key, val, label) {
    const opts = [10, 15, 20, 30, 45, 60, 90, 120, 180, 240, 360];
    if (!opts.includes(val)) opts.push(val), opts.sort((a, b) => a - b);
    const s = h('select', { class: 'field', 'aria-label': label }, opts.map((m) => h('option', { value: String(m), text: everyLabel(m), selected: m === val })));
    s.addEventListener('change', () => saveSettings({ [key]: parseInt(s.value, 10) }));
    return s;
  }
  function row(title, small, ctl, cls) {
    return h('div', { class: 'row' + (cls ? ' ' + cls : '') },
      h('div', { class: 'label' }, h('b', { text: title }), small ? h('small', { text: small }) : null),
      ctl ? h('div', { class: 'ctl' }, ctl) : null);
  }

  async function renderRules() {
    const st = await api('/api/settings');
    const can = new Set(st.editable || []);
    const ro = (v) => h('span', { text: Array.isArray(v) ? v.join(', ') : String(v ?? '') });

    const briefOn = st.brief_enabled !== false;
    const brief = h('div', { class: 'group' },
      can.has('brief_enabled') ? row('Give me a morning brief', 'Your day in under a minute: calendar, mail that matters, and what is waiting on you.',
        toggle('brief_enabled', briefOn, 'Morning brief')) : null,
      !briefOn ? null : row('Brief time', sentence(st.brief_rule) || 'Nova gives the brief at this time if you are at the laptop, or the first time you use it after that.',
        can.has('brief_time') ? timeInput('brief_time', st.brief_time, 'Brief time') : ro(st.brief_time)));

    const quiet = h('div', { class: 'group' },
      row('Stay quiet', 'No speech and no notifications during these hours.',
        [can.has('quiet_start') ? timeInput('quiet_start', st.quiet_start, 'Quiet hours start') : ro(st.quiet_start),
          h('span', { text: 'to' }),
          can.has('quiet_end') ? timeInput('quiet_end', st.quiet_end, 'Quiet hours end') : ro(st.quiet_end)]),
      can.has('urgent_in_quiet') ? row('Let urgent alerts through', 'Something truly urgent can still reach you in quiet hours.',
        toggle('urgent_in_quiet', !!st.urgent_in_quiet, 'Let urgent alerts through')) : null);

    const checkRows = [];
    const checksOn = st.checks_enabled !== false;
    if (can.has('checks_enabled')) {
      checkRows.push(row('Check my accounts', 'Nova looks for new mail, calendar changes and messages, and only speaks up when something matters.',
        toggle('checks_enabled', checksOn, 'Check my accounts')));
    }
    const daysTxt = Array.isArray(st.busy_days) ? daysSummary(st.busy_days) : (st.busy_days || '');
    if (checksOn && st.busy_every != null) {
      checkRows.push(row('During busy hours', [daysTxt, st.busy_start && st.busy_end ? `${clock(st.busy_start)} to ${clock(st.busy_end)}` : ''].filter(Boolean).join(', '),
        can.has('busy_every') ? everySelect('busy_every', st.busy_every, 'Check interval during busy hours') : ro(everyLabel(st.busy_every))));
    }
    if (checksOn && st.busy_start != null) {
      checkRows.push(row('Busy hours', null,
        [can.has('busy_start') ? timeInput('busy_start', st.busy_start, 'Busy hours start') : ro(st.busy_start), h('span', { text: 'to' }),
          can.has('busy_end') ? timeInput('busy_end', st.busy_end, 'Busy hours end') : ro(st.busy_end)]));
    }
    if (checksOn && Array.isArray(st.busy_days) && can.has('busy_days')) {
      const sel = new Set(st.busy_days.map((d) => d.slice(0, 3)));
      checkRows.push(row('Busy days', null, h('div', { class: 'days' }, DAYS.map((d) =>
        h('button', {
          class: 'day-btn' + (sel.has(d) ? ' on' : ''), type: 'button', text: d.slice(0, 2), 'aria-pressed': sel.has(d) ? 'true' : 'false', title: d,
          onclick: async () => { sel.has(d) ? sel.delete(d) : sel.add(d); if (await saveSettings({ busy_days: DAYS.filter((x) => sel.has(x)) })) render({ soft: true }); },
        })))));
    }
    if (checksOn && st.other_every != null) {
      checkRows.push(row('Other times', 'Evenings, nights and weekends.',
        can.has('other_every') ? everySelect('other_every', st.other_every, 'Check interval at other times') : ro(everyLabel(st.other_every))));
    }

    const accts = (st.accounts || []).filter((a) => a.enabled !== null && a.enabled !== undefined);
    const accounts = accts.length ? h('div', { class: 'group' }, accts.map((a) =>
      row(a.label, a.what, can.has(a.key) ? toggle(a.key, a.enabled, a.label) : ro(a.enabled ? 'On' : 'Off')))) : null;

    let speak = null;
    if (st.speak_policy != null) {
      const ta = h('textarea', { class: 'field', rows: '2', 'aria-label': 'When Nova speaks up' });
      ta.value = st.speak_policy;
      ta.addEventListener('change', () => { if (ta.value.trim()) saveSettings({ speak_policy: ta.value.trim() }); });
      speak = h('div', { class: 'group' }, h('div', { class: 'row block' },
        h('div', { class: 'label' }, h('small', { text: 'Describe in your own words when Nova may talk out loud without being asked.' })),
        can.has('speak_policy') ? ta : ro(st.speak_policy)));
    }

    const rules = st.rules || [];
    const ruleInput = h('input', { class: 'field', placeholder: 'Add a rule, for example: Never bother me about newsletters', 'aria-label': 'New rule', maxlength: '600' });
    const addRule = async () => {
      const v = ruleInput.value.trim();
      if (!v) { ruleInput.focus(); return; }
      if (await saveSettings({ add_rule: v }, 'Rule added')) { ruleInput.value = ''; render({ soft: true }); }
    };
    ruleInput.addEventListener('keydown', (e) => { if (e.key === 'Enter') addRule(); });
    const rulesGroup = h('div', { class: 'group' },
      rules.length ? rules.map((r, i) => h('div', { class: 'rule' },
        h('span', { class: 'q', text: '“' }), h('span', { class: 'rt', text: r }),
        can.has('rules') ? h('button', {
          class: 'icon-btn', type: 'button', 'aria-label': 'Remove rule', title: 'Remove rule',
          onclick: async () => { if (await saveSettings({ remove_rule: r }, 'Rule removed')) render({ soft: true }); },
        }, icon('close')) : null))
        : h('div', { class: 'list-empty', text: 'No rules yet. Rules are plain sentences Nova follows when it decides whether to bother you.' }),
      can.has('rules') ? h('div', { class: 'rule-add' }, ruleInput, h('button', { class: 'btn', type: 'button', text: 'Add', onclick: addRule })) : null);

    const changes = (st.changes || []).length ? [h('h2', { class: 'group-title', text: 'Recent changes' }),
      h('div', { class: 'group' }, h('ul', { class: 'changes' }, st.changes.slice(0, 6).map((c) =>
        h('li', null, h('span', { class: 'when', text: c.ts ? ago(c.ts) : '' }), h('span', { text: c.text }),
          c.by ? h('span', { class: 'by', text: c.by }) : null))))] : [];

    return h('div', { class: 'page narrow' },
      h('div', { class: 'page-head' }, h('div', { class: 'grow' },
        h('h1', { text: 'Rules and schedule' }),
        h('p', { class: 'sub', text: 'When Nova checks in, when it stays quiet, and the rules it follows. Changes save right away.' }))),
      h('h2', { class: 'group-title', text: 'Morning brief' }), brief,
      h('h2', { class: 'group-title', text: 'Quiet hours' }), quiet,
      checkRows.length ? [h('h2', { class: 'group-title', text: 'Checking your accounts' }),
        h('div', { class: 'group' }, checkRows),
        h('p', { class: 'mem-hint', text: 'Each check is a small model request on your key. Most checks end quietly.' })] : null,
      accounts ? [h('h2', { class: 'group-title', text: 'Accounts Nova watches' }), accounts] : null,
      speak ? [h('h2', { class: 'group-title', text: 'When Nova speaks up' }), speak] : null,
      h('h2', { class: 'group-title', text: 'Your rules' }), rulesGroup,
      h('div', { class: 'say' }, icon('mic'), h('span', null, 'You can also just say it: ', h('q', { text: 'Hey Nova, move my brief to 9 and keep weekends quiet.' }))),
      changes);
  }
  function sentence(s) {
    if (!s) return '';
    s = String(s).trim().replace(/;\s*/g, '. ');
    s = s.replace(/(^|\.\s+)([a-z])/g, (m, a, b) => a + b.toUpperCase());
    return /[.!?]$/.test(s) ? s : s + '.';
  }
  function clock(hhmm) {
    const m = /^(\d{1,2}):(\d{2})$/.exec(hhmm || '');
    if (!m) return hhmm || '';
    const d = new Date(); d.setHours(+m[1], +m[2], 0, 0);
    return d.toLocaleTimeString(undefined, { hour: 'numeric', minute: '2-digit' });
  }
  function daysSummary(days) {
    const idx = days.map((d) => DAYS.indexOf(String(d).slice(0, 3))).filter((i) => i >= 0).sort();
    if (!idx.length) return 'No days';
    const run = idx.every((v, i) => i === 0 || v === idx[i - 1] + 1);
    if (run && idx.length > 2) return `${DAYS[idx[0]]} to ${DAYS[idx[idx.length - 1]]}`;
    return idx.map((i) => DAYS[i]).join(', ');
  }

  // ------------------------------------------------------------- settings
  // Every setting Nova has (read fresh from novakit/settings), permissions with live checks, open at login,
  // health (doctor, self-test), models found on this Mac, and updates.
  async function savePref(key, value) {
    try {
      const r = await api('/api/prefs', { method: 'PATCH', body: { set: { [key]: value } } });
      if (r.changed) toast(r.message || 'Saved');
      else if (r.cancelled) toast('Cancelled.');
      else toast(r.message || 'Nothing changed.', !r.ok);
      if (r.changed && key.startsWith('mascot.')) render({ soft: true });      // the preview and which rows show follow
      return r;
    } catch (e) { toast(e.message, true); return { ok: false }; }
  }
  // The key recorder for hotkeys.talk, .open and .stop: press a combination (⌃⇧Space), or press and release one
  // modifier on its own (Right Option). Esc alone cancels. The server checks it (novakit/voice/listen/hotkeys.py).
  const SOLO_CODES = ['AltRight', 'MetaRight', 'ControlRight', 'AltLeft', 'MetaLeft', 'ControlLeft', 'ShiftLeft', 'ShiftRight'];
  function shortcutControl(it, label) {
    const b = h('button', { class: 'btn kbd-rec', type: 'button', 'aria-label': label + ': press to record a new key',
      text: it.display || 'None' });
    let solo = null, other = false, done = false;
    const stop = () => {
      window.removeEventListener('keydown', down, true);
      window.removeEventListener('keyup', up, true);
      b.classList.remove('recording');
    };
    const finish = async (js) => {
      if (done) return;
      done = true;
      stop();
      b.textContent = '…';
      const r = await savePref(it.key, { js });
      const item = (((r.prefs || {}).groups || []).flatMap((g) => g.items)).find((x) => x.key === it.key);
      if (item) it.display = item.display;
      b.textContent = it.display || 'None';
    };
    const down = (e) => {
      e.preventDefault(); e.stopPropagation();
      if (SOLO_CODES.includes(e.code)) { if (solo === null && !other) solo = e.code; else other = true; return; }
      other = true;
      finish({ code: e.code, ctrlKey: e.ctrlKey, altKey: e.altKey, shiftKey: e.shiftKey, metaKey: e.metaKey });
    };
    const up = (e) => {
      e.preventDefault(); e.stopPropagation();
      if (solo !== null && e.code === solo && !other) finish({ code: e.code });
      else if (SOLO_CODES.includes(e.code) && !(e.ctrlKey || e.altKey || e.shiftKey || e.metaKey)) { solo = null; other = false; }
    };
    b.addEventListener('click', () => {
      solo = null; other = false; done = false;
      b.textContent = 'Press the key…';
      b.classList.add('recording');
      window.addEventListener('keydown', down, true);
      window.addEventListener('keyup', up, true);
    });
    b.addEventListener('blur', () => { if (!done && b.classList.contains('recording')) { stop(); b.textContent = it.display || 'None'; } });
    return b;
  }
  function prefControl(it, mics) {
    const label = it.label;
    const v = it.value;
    if (it.kind === 'shortcut') return shortcutControl(it, label);
    if (it.kind === 'swatches') {
      return it.swatches.map((c) => h('button', { class: 'swatch' + (c.id === v ? ' on' : ''), type: 'button', title: c.name, 'aria-label': c.name,
        'aria-pressed': c.id === v ? 'true' : 'false', style: `--c:${c.hex}`, onclick: () => savePref(it.key, c.id) }));
    }
    if (it.kind === 'colour') {
      const hex = (it.swatches.find((c) => c.id === v) || {}).hex || v;
      const own = h('input', { type: 'color', class: 'swatch-own', value: hex, 'aria-label': 'Your own colour' });
      const dots = it.swatches.map((c) => h('button', { class: 'swatch' + (c.id === v ? ' on' : ''), type: 'button', title: c.name,
        'aria-label': c.name, 'aria-pressed': c.id === v ? 'true' : 'false', style: `--c:${c.hex}` }));
      const mark = (on) => dots.forEach((d, i) => {
        d.classList.toggle('on', it.swatches[i].id === on); d.setAttribute('aria-pressed', it.swatches[i].id === on ? 'true' : 'false');
      });
      dots.forEach((d, i) => d.addEventListener('click', async () => {
        if ((await savePref(it.key, it.swatches[i].id)).ok) { mark(it.swatches[i].id); own.value = it.swatches[i].hex; }
      }));
      own.addEventListener('change', async () => { if ((await savePref(it.key, own.value)).ok) mark(own.value); });
      return [...dots, own];
    }
    if (it.kind === 'switch') {
      const b = h('button', { class: 'switch' + (v ? ' on' : ''), type: 'button', role: 'switch', 'aria-checked': v ? 'true' : 'false', 'aria-label': label });
      b.addEventListener('click', async () => {
        const next = !b.classList.contains('on');
        b.classList.toggle('on', next); b.setAttribute('aria-checked', next ? 'true' : 'false');
        if (!(await savePref(it.key, next)).ok) { b.classList.toggle('on', !next); b.setAttribute('aria-checked', !next ? 'true' : 'false'); }
      });
      return b;
    }
    if (it.kind === 'select' || it.kind === 'microphone') {
      let opts = (it.choices || []).map((c, i) => [c, (it.names || [])[i] || String(c).replace(/_/g, ' ') || 'Default']);
      if (it.kind === 'microphone') opts = [['', 'System default']].concat((mics || []).map((m) => [m.name, m.name]));
      if (!opts.some((o) => String(o[0]) === String(v))) opts.push([v, String(v || 'System default')]);
      const s = h('select', { class: 'field', 'aria-label': label }, opts.map(([val, txt]) => h('option', { value: String(val), text: txt.charAt(0).toUpperCase() + txt.slice(1), selected: String(val) === String(v) })));
      s.addEventListener('change', () => savePref(it.key, s.value));
      return s;
    }
    if (it.kind === 'slider') {
      const min = it.min ?? 0, max = it.max ?? 1, step = it.step ?? 0.5;
      const r = h('input', { type: 'range', class: 'range', min: String(min), max: String(max), step: String(step), value: String(v), 'aria-label': label });
      r.addEventListener('change', () => savePref(it.key, parseFloat(r.value)));
      return [h('small', { class: 'end', text: 'Careful' }), r, h('small', { class: 'end', text: 'Fast' })];
    }
    if (it.kind === 'number') {
      const i = h('input', { class: 'field num', type: 'number', value: String(v), 'aria-label': label, min: it.min != null ? String(it.min) : null, max: it.max != null ? String(it.max) : null, step: it.step != null ? String(it.step) : (Number.isInteger(it.default) ? '1' : 'any') });
      i.addEventListener('change', () => { if (i.value !== '') savePref(it.key, Number(i.value)); });
      return i;
    }
    if (it.kind === 'time') {
      const i = h('input', { class: 'field', type: 'time', value: v, 'aria-label': label, step: '300' });
      i.addEventListener('change', () => { if (i.value) savePref(it.key, i.value); });
      return i;
    }
    if (it.kind === 'timerange') {
      const a = h('input', { class: 'field', type: 'time', value: v[0], 'aria-label': label + ' start', step: '300' });
      const b = h('input', { class: 'field', type: 'time', value: v[1], 'aria-label': label + ' end', step: '300' });
      const save = () => { if (a.value && b.value) savePref(it.key, [a.value, b.value]); };
      a.addEventListener('change', save); b.addEventListener('change', save);
      return [a, h('span', { text: 'to' }), b];
    }
    if (it.kind === 'list') {
      const i = h('input', { class: 'field wide', value: (v || []).join(', '), 'aria-label': label });
      i.addEventListener('change', () => savePref(it.key, i.value.split(',').map((x) => x.trim()).filter(Boolean)));
      return i;
    }
    const i = h(it.kind === 'textarea' ? 'textarea' : 'input', { class: 'field wide', 'aria-label': label, rows: it.kind === 'textarea' ? '2' : null });
    i.value = v ?? '';
    i.addEventListener('change', () => savePref(it.key, i.value.trim()));
    return i;
  }
  function permRows(perms) {
    const first = perms.findIndex((p) => !p.ok);
    return perms.map((p, i) => row(p.name, p.ok ? 'Allowed' : p.why,
      p.ok ? h('span', { class: 'chip ok', text: 'On' })
        : h('button', { class: 'btn' + (i === first ? ' primary' : ''), type: 'button', text: 'Open System Settings',
          onclick: async () => { await api('/api/permissions/open', { method: 'POST', body: { name: p.name } }); } }),
      p.ok ? 'perm ok' : 'perm'));
  }
  let permTimer = null;
  function livePermissions(box) {
    clearInterval(permTimer);
    permTimer = setInterval(async () => {
      if (!document.body.contains(box)) { clearInterval(permTimer); return; }
      try { const p = await api('/api/permissions'); box.replaceChildren(...permRows(p.permissions)); } catch (e) { /* keep */ }
    }, 2000);
  }
  // What the user connected in other programs (novakit/ui/connections.py): the same list as in setup, with a switch for each.
  const SERVICE_STATE = { 'sign-in': 'Needs a sign-in there', down: 'Does not answer', off: 'Left alone' };
  function connectionRows(c, box) {
    const again = async () => { const n = await api('/api/connections'); if (document.body.contains(box)) box.replaceChildren(...connectionRows(n, box)); };
    const look = h('button', { class: 'btn', type: 'button', text: c.looking ? 'Looking' : 'Look again', disabled: c.looking || !c.on ? true : null,
      onclick: async () => { try { box.replaceChildren(...connectionRows(await api('/api/connections', { method: 'POST', body: { do: 'look' } }), box)); } catch (e) { toast(e.message, true); } } });
    if (c.looking) setTimeout(() => again().catch(() => { /* the next visit shows it */ }), 2000);
    return [row('Found on this Mac', 'What you connected in other programs. Nova uses it as it is; your sign-ins stay there.', look),
      ...c.groups.flatMap((g) => g.services.map((s) => {
        const b = h('button', { class: 'switch' + (s.state !== 'off' ? ' on' : ''), type: 'button', role: 'switch', 'aria-checked': s.state !== 'off' ? 'true' : 'false', 'aria-label': `Use ${s.name}` });
        b.addEventListener('click', async () => {
          try { const r = await api('/api/connections', { method: 'PATCH', body: { name: s.name, use: s.state === 'off' } }); toast(r.message || 'Saved', r.ok === false); await again(); } catch (e) { toast(e.message, true); }
        });
        return row(s.name, [g.via, SERVICE_STATE[s.state]].filter(Boolean).join('. '), b);
      }))];
  }
  function avatarPreview(cat, look) {
    const surprise = async () => {
      try {
        const r = await api('/api/prefs', { method: 'PATCH', body: { set: cat.surprise } });
        toast(r.message || 'Saved', !r.ok);
        render({ soft: true });
      } catch (e) { toast(e.message, true); }
    };
    return h('div', { class: 'row avatar-preview' }, NovaAvatar.node(cat, look.avatar.parts, 'happy', { label: 'Your avatar' }),
      h('button', { class: 'btn', type: 'button', text: 'Surprise me', onclick: surprise }));
  }
  async function renderSettings() {
    const [prefs, perms, login, upd, mics, conns] = await Promise.all([
      api('/api/prefs'), api('/api/permissions'), api('/api/login'),
      api('/api/update').catch(() => null), api('/api/microphones').catch(() => ({ microphones: [] })), api('/api/connections').catch(() => null)]);
    const connBox = conns ? h('div', { class: 'group' }) : null;
    if (conns) connBox.append(...connectionRows(conns, connBox));
    const permBox = h('div', { class: 'group' }, permRows(perms.permissions));
    livePermissions(permBox);
    const loginBtn = h('button', { class: 'switch' + (login.enabled ? ' on' : ''), type: 'button', role: 'switch', 'aria-checked': login.enabled ? 'true' : 'false', 'aria-label': 'Open Nova at login' });
    loginBtn.addEventListener('click', async () => {
      const next = !loginBtn.classList.contains('on');
      const r = await api('/api/login', { method: 'PATCH', body: { enabled: next } });
      loginBtn.classList.toggle('on', !!r.enabled); loginBtn.setAttribute('aria-checked', r.enabled ? 'true' : 'false');
      toast(r.message || 'Saved', !r.ok);
    });
    const health = h('div', { class: 'group' },
      row('Check Nova', 'Permissions, the model, signed-in tools and Nova’s own parts. Changes nothing.',
        h('button', { class: 'btn', type: 'button', text: 'Run check', onclick: () => showDoctor() })),
      row('Self-test', 'Proves this copy works in a throwaway folder, with no input and no change to your setup.',
        h('button', { class: 'btn', type: 'button', text: 'Run self-test', onclick: (e) => runSelfTest(e.currentTarget) })),
      row('Model and tools', 'The model Nova uses, its key, and the agent tools you are signed in to.',
        h('button', { class: 'btn', type: 'button', text: 'Show', onclick: () => showModels() })),
      row('Change the model', 'The models of the provider you use. Each pick is tried with one small request.',
        h('button', { class: 'btn', type: 'button', text: 'Choose', onclick: () => showModelPicker() })));
    const updates = upd && upd.ok !== false ? h('div', { class: 'group' },
      row(`Nova ${upd.version || ''}`, upd.can_rollback ? `You can go back to ${upd.previous}.` : 'Updates are signed; Nova checks the signature before installing.',
        [h('button', { class: 'btn', type: 'button', text: 'Check for updates', onclick: (e) => updateAction('check', e.currentTarget) }),
          upd.can_rollback ? h('button', { class: 'btn', type: 'button', text: `Go back to ${upd.previous}`, onclick: (e) => updateAction('rollback', e.currentTarget) }) : null])) : null;
    const values = Object.fromEntries(prefs.groups.flatMap((g) => g.items).map((it) => [it.key, it.value]));
    const shown = (it) => !it.show_if || values[it.show_if.key] === it.show_if.value;
    const avatar = values['mascot.style'] === 'avatar' ? await api('/api/avatar') : null;
    const groups = prefs.groups.map((g) => [
      h('h2', { class: 'group-title', text: g.title }),
      h('div', { class: 'group' }, g.id === 'look' && avatar ? avatarPreview(avatar, prefs.look) : null,
        g.items.filter(shown).map((it) => row(it.label, it.help || null, prefControl(it, mics.microphones), 'pref')))]);
    return h('div', { class: 'page narrow' },
      h('div', { class: 'page-head' }, h('div', { class: 'grow' },
        h('h1', { text: 'Settings' }),
        h('p', { class: 'sub', text: 'Everything Nova can be told, in one place. Changes save right away; you can also say them.' })),
        h('div', { class: 'actions' }, h('button', { class: 'btn', type: 'button', text: 'Run setup again', onclick: async () => { await api('/api/setup', { method: 'POST', body: { action: 'reset' } }); go('setup'); } }))),
      prefs.sample ? h('p', { class: 'mem-hint', text: 'Sample settings: changes here do not reach Nova.' }) : null,
      h('h2', { class: 'group-title', text: 'Permissions' }), permBox,
      h('p', { class: 'mem-hint', text: 'Checked every two seconds. macOS asks Nova to restart after some of these change.' }),
      h('h2', { class: 'group-title', text: 'Startup' }),
      h('div', { class: 'group' }, row('Open Nova at login', 'Starts listening when you log in. Turning this off does not stop Nova now.', loginBtn)),
      connBox ? [h('h2', { class: 'group-title', text: 'Connected services' }), connBox] : null,
      groups,
      updates ? [h('h2', { class: 'group-title', text: 'Updates' }), updates] : null,
      h('h2', { class: 'group-title', text: 'Health' }), health);
  }
  async function updateAction(action, btn) {
    btn.disabled = true;
    try {
      const r = await api('/api/update/' + action, { method: 'POST', body: {} });
      if (action === 'check') toast(r.available ? `Nova ${r.version} is available.` : (r.error || 'Nova is up to date.'), !!r.error);
      else toast(r.message || (r.ok ? 'Done.' : 'Nothing changed.'), !r.ok);
    } catch (e) { toast(e.message, true); }
    btn.disabled = false;
    render({ soft: true });
  }
  async function showDoctor() {
    const body = h('div', { class: 'doctor' }, h('p', { class: 'mem-hint', text: 'Checking...' }));
    openSheet(h('span', null, 'Check Nova', h('small', { text: 'Nothing is changed by this check.' })), body);
    try {
      const r = await api('/api/doctor');
      body.replaceChildren(
        r.fixes.length ? h('div', { class: 'fixes' }, h('h3', { text: `To fix (${r.fixes.length})` }), h('ol', null, r.fixes.map((f) => h('li', { text: f }))))
          : h('p', { class: 'ok-line', text: 'All good.' }),
        h('h3', { text: 'Nova’s parts' }),
        h('div', { class: 'group' }, r.pieces.map((p) => row(p.name, p.detail, h('span', { class: 'chip' + (p.ok ? ' ok' : ' bad'), text: p.ok ? 'OK' : 'Problem' })))),
        h('h3', { text: 'Agent tools signed in on this Mac' }),
        h('div', { class: 'group' }, r.agents.map((a) => row(`${a.account} (${a.binary})`, a.route || null, h('span', { text: a.words })))));
    } catch (e) { body.replaceChildren(h('p', { text: e.message })); }
  }
  async function runSelfTest(btn) {
    btn.disabled = true; btn.textContent = 'Running...';
    try {
      const r = await api('/api/selftest', { method: 'POST', body: {} });
      const failed = Object.entries(r.checks || {}).filter(([, ok]) => !ok).map(([k]) => k.replace(/_/g, ' '));
      toast(r.ok ? `Self-test passed in ${r.seconds} s.` : `Self-test failed: ${failed.join(', ') || r.error || 'see the result file'}.`, !r.ok);
    } catch (e) { toast(e.message, true); }
    btn.disabled = false; btn.textContent = 'Run self-test';
  }
  function modelsBody(m) {
    return [
      h('div', { class: 'group' }, row(m.model.provider, m.model.model || 'No model chosen', h('span', { class: 'chip' + (m.model.has_key ? ' ok' : ' bad'), text: m.model.has_key ? (m.model.key ? `Key: ${m.model.key}` : 'No key needed') : 'No key' }))),
      h('h3', { text: 'Agent tools signed in on this Mac' }),
      h('div', { class: 'group' }, m.agents.map((a) => row(`${a.account} (${a.binary})`, a.route || null, h('span', { text: a.words })))),
      h('p', { class: 'mem-hint', text: 'Found by each tool’s own status command. Nova never opens their files or reads their sign-in.' })];
  }
  // The same list as setup (/api/setup/models), for the provider in use; a pick is tried with one small request
  // and saved to provider.model only when it works.
  async function showModelPicker() {
    const list = h('div', { class: 'group' }, h('p', { class: 'mem-hint', text: 'Loading models...' }));
    const search = h('input', { class: 'field', type: 'search', placeholder: 'Search models', 'aria-label': 'Search models', style: 'width:100%;margin-bottom:10px' });
    const note = h('p', { class: 'mem-hint' });
    openSheet(h('span', null, 'Change the model', h('small', { text: 'Nova needs one that can use tools and see your screen.' })), h('div', null, search, list, note));
    let cat;
    try { cat = await api('/api/setup/models', { method: 'POST', body: {} }); } catch (e) { list.replaceChildren(h('p', { text: e.message })); return; }
    let current = cat.in_settings || '';
    const draw = () => {
      const q = search.value.trim().toLowerCase();
      const rows = cat.models.filter((m) => !q || `${m.name} ${m.maker} ${m.id} ${m.tag}`.toLowerCase().includes(q)).slice(0, 80);
      list.replaceChildren(...rows.map((m) => row(m.name, [m.maker, m.tag, m.recommended ? 'recommended' : ''].filter(Boolean).join(', '),
        m.id === current ? h('span', { class: 'chip ok', text: 'In use' })
          : h('button', { class: 'btn', type: 'button', text: 'Use', onclick: async (e) => {
            const b = e.currentTarget; b.disabled = true; b.textContent = 'Checking...';
            try {
              const r = await api('/api/setup/model-check', { method: 'POST', body: { model: m.id, vendor: cat.vendor, save: 'settings' } });
              if (r.ok) { current = m.id; toast(`Now using ${m.name}.`); }
              else toast(`${r.title}. ${r.fix || r.detail}`, true);
            } catch (err) { toast(err.message, true); }
            draw();
          } }))));
      if (!rows.length) list.replaceChildren(h('p', { class: 'mem-hint', text: cat.error ? 'The model list could not be loaded.' : 'No model matches.' }));
    };
    note.textContent = `${cat.name}${cat.date ? `, list of ${cat.date}` : ''}. Another provider: Run setup again.`;
    search.addEventListener('input', draw);
    draw();
  }
  async function showModels() {
    const body = h('div', null, h('p', { class: 'mem-hint', text: 'Looking...' }));
    openSheet('Model and tools', body);
    try { body.replaceChildren(...modelsBody(await api('/api/models'))); } catch (e) { body.replaceChildren(h('p', { text: e.message })); }
  }

  // -------------------------------------------------------------- history
  const CLOCKS = ['observation', 'transport', 'inference', 'dispatch', 'app_response', 'feedback'];
  const CLOCK_NAMES = ['See', 'Send', 'Think', 'Act', 'App', 'Check'];
  async function renderHistory() {
    const r = await api('/api/history?limit=200' + (S.hq ? '&q=' + encodeURIComponent(S.hq) : ''));
    const tasks = r.tasks;
    if (!S.hsel || !tasks.some((t) => t.id === S.hsel)) S.hsel = tasks.length ? tasks[0].id : null;
    const groups = [['Today', []], ['Yesterday', []], ['Earlier', []]];
    for (const t of tasks) { const l = dayLabel(t.started); groups[l === 'Today' ? 0 : l === 'Yesterday' ? 1 : 2][1].push(t); }
    const search = h('input', { class: 'field', type: 'search', placeholder: 'Search tasks', value: S.hq || '', 'aria-label': 'Search tasks' });
    search.addEventListener('change', () => { S.hq = search.value.trim(); render({ soft: true }); });
    const list = h('div', { class: 'hist-list' }, search, groups.filter((g) => g[1].length).map(([name, ts]) => [
      h('div', { class: 'hist-day', text: name }),
      ts.map((t) => h('button', { class: 'hist-row' + (t.id === S.hsel ? ' on' : ''), type: 'button', onclick: () => { S.hsel = t.id; render({ soft: true }); } },
        h('span', { class: 'hglyph ' + (t.state === 'done' ? 'done' : 'failed') }),
        h('span', { class: 'ht' }, h('b', { text: t.title }), h('small', { text: timeStr(t.started) + (t.mode === 'dry run' ? ', dry run' : '') })),
        h('span', { class: 'hd', text: (t.duration || 0).toFixed(1) + ' s' })))]),
    tasks.length ? null : h('div', { class: 'list-empty', text: S.hq ? 'No tasks match your search.' : 'No tasks yet. What Nova does for you shows up here, with how long each step took.' }));
    const t = tasks.find((x) => x.id === S.hsel);
    return h('div', { class: 'page' },
      h('div', { class: 'page-head' }, h('div', { class: 'grow' }, h('h1', { text: 'History' }),
        h('p', { class: 'sub', text: 'Every task, each action with its six clocks: seeing the screen, sending, thinking, acting, the app answering, and checking the result.' }))),
      h('div', { class: 'hist' }, list, t ? historyDetail(t) : h('div', { class: 'hist-detail empty', text: 'Pick a task.' })));
  }
  function historyDetail(t) {
    const acts = t.actions || [];
    const scale = Math.max(1, ...acts.map((a) => CLOCKS.reduce((s, k) => s + (a.clocks[k] || 0), 0)));
    const waited = acts.reduce((s, a) => s + (a.waited_ms || 0), 0);
    const meta = `${dayLabel(t.started)} ${timeStr(t.started)} · ${t.mode === 'dry run' ? 'Dry run' : 'Live'} · ${t.source === 'typed' ? 'Typed' : 'Spoken'} · ${plural(acts.length, 'action')} · ${(t.duration || 0).toFixed(1)} s` + (waited ? `, ${(waited / 1000).toFixed(1)} s of it waiting for you` : '');
    const legend = h('div', { class: 'legend' }, CLOCK_NAMES.map((n, i) => h('span', null, h('i', { class: 'c' + i }), n)), h('span', null, h('i', { class: 'hatch' }), 'Waited for you'));
    const rows = acts.map((a, i) => {
      const bars = h('div', { class: 'bars', title: CLOCKS.map((k, j) => `${CLOCK_NAMES[j]} ${Math.round(a.clocks[k] || 0)} ms`).join('  ') },
        CLOCKS.map((k, j) => { const w = (a.clocks[k] || 0) / scale * 100; return w > 0 ? h('i', { class: 'c' + j, style: `width:${Math.max(0.6, w)}%` }) : null; }),
        a.waited_ms ? h('i', { class: 'hatch', style: `width:${Math.min(40, a.waited_ms / scale * 100)}%` }) : null);
      const total = CLOCKS.slice(0, 5).reduce((s, k) => s + (a.clocks[k] || 0), 0);
      return h('div', { class: 'act-row' }, h('span', { class: 'n', text: String(i + 1) }),
        h('span', { class: 'at' }, h('b', { text: a.text || a.command }), h('small', { text: a.command })),
        h('span', { class: 'hglyph ' + (a.ok ? 'done' : 'failed') }), bars,
        h('span', { class: 'tot', text: (total / 1000).toFixed(2) + ' s' }));
    });
    const copy = async () => {
      const r = await api('/api/history/' + encodeURIComponent(t.id));
      try { await navigator.clipboard.writeText(r.replay); toast('Copied'); } catch (e) { openSheet('Task log', h('pre', { class: 'log', text: r.replay })); }
    };
    const replay = async () => {
      try {
        const r = await api('/api/history/' + encodeURIComponent(t.id) + '/replay', { method: 'POST', body: {} });
        toast(r.ok ? 'Sent to Nova as a dry run: nothing will be clicked or typed.' : (r.error || 'Nova did not take it.'), !r.ok);
      } catch (e) { toast(e.message, true); }
    };
    return h('div', { class: 'hist-detail card' },
      h('h2', { text: t.title }), h('p', { class: 'meta', text: meta }),
      (t.notes || []).length ? h('p', { class: 'notes', text: t.notes.join(' ') }) : null,
      acts.length ? [legend, h('div', { class: 'acts' }, rows)] : h('p', { class: 'mem-hint', text: 'No actions: Nova answered in words.' }),
      (t.steps || []).length ? h('details', { class: 'steps-detail' }, h('summary', { text: 'Steps' }),
        h('ul', null, t.steps.map((s) => h('li', { class: s.status }, h('span', { class: 'hglyph ' + (s.status === 'done' ? 'done' : 'failed') }), s.text)))) : null,
      h('div', { class: 'actions' },
        h('button', { class: 'btn', type: 'button', text: 'Replay as dry run', title: 'Asks Nova again with this request. Nothing is clicked, typed, opened or sent.', onclick: replay }),
        h('button', { class: 'btn', type: 'button', text: 'Copy log', onclick: copy })));
  }

  // ---------------------------------------------------------------- setup
  // The first-run setup has its own full-window page (setup.html, setup.js; the API is /api/setup). It shares
  // this window's token (sessionStorage), so opening the "setup" section just moves there.
  async function renderSetup() {
    location.replace('setup.html' + location.search);
    return h('div', { class: 'page narrow' }, h('p', { class: 'mem-hint', text: 'Opening setup...' }));
  }

  const RENDER = { thread: renderThread, today: renderToday, tasks: renderTasks, memory: renderMemory, skills: renderSkills, rules: renderRules,
    history: renderHistory, settings: renderSettings, setup: renderSetup };

  // ------------------------------------------------------------------- sheet
  let lastFocus = null;
  function openSheet(title, body) {
    lastFocus = document.activeElement;
    $('sheet-title').replaceChildren(title);
    $('sheet-body').replaceChildren(body);
    $('sheet').hidden = false; $('sheet-backdrop').hidden = false;
    $('sheet-close').focus();
  }
  function closeSheet() {
    if ($('sheet').hidden) return;
    $('sheet').hidden = true; $('sheet-backdrop').hidden = true;
    if (lastFocus && lastFocus.focus) lastFocus.focus();
  }

  // ------------------------------------------------------------ status + live
  const STATE_TEXT = {
    sleeping: 'Say “Hey Nova”', waking: 'Listening', listening: 'Listening', thinking: 'Thinking',
    speaking: 'Talking', acting: 'Working on your screen', error: 'Something went wrong',
  };
  function paintState() {
    const m = $('mascot'), t = $('who-state'), btn = $('listen-toggle');
    const running = !!(S.nova && S.nova.ok);
    const listening = running && S.nova.listening !== false;
    const state = (S.state && S.state.state) || S.nova.state || 'sleeping';
    m.className = 'mascot';
    if (!running) { m.classList.add('off'); t.textContent = 'Nova is not running'; t.classList.remove('live'); }
    else if (!listening) { m.classList.add('off'); t.textContent = 'Listening is paused'; t.classList.remove('live'); }
    else {
      t.textContent = STATE_TEXT[state] || 'Ready';
      const live = ['listening', 'waking', 'thinking', 'speaking', 'acting'].includes(state);
      t.classList.toggle('live', live);
      if (state === 'sleeping') m.classList.add('asleep');
      if (live) m.classList.add('awake');
      if (state === 'thinking' || state === 'acting') m.classList.add('thinking');
      if (state === 'speaking') m.classList.add('talking');
    }
    btn.hidden = !running;
    btn.replaceChildren(icon('mic'), h('span', { text: listening ? 'Pause listening' : 'Resume listening' }));
    btn.title = listening ? 'Pause listening' : 'Resume listening';
  }
  async function refreshStatus() {
    try {
      const st = await api('/api/status');
      S.nova = st.nova || {};
      if (st.state && st.state.state) S.state = st.state;
      S.fake = !!st.fake;
      $('sample-pill').hidden = !S.fake;
      paintState();
    } catch (e) { /* keep last */ }
  }
  async function refreshCounts() {
    try {
      const [n, t] = await Promise.all([api('/api/notices?unread_only=1&limit=99'), api('/api/tasks?status=waiting_on_user')]);
      const b1 = $('badge-today'), b2 = $('badge-tasks');
      b1.textContent = n.notices.length; b1.hidden = !n.notices.length;
      b1.title = plural(n.notices.length, 'unread notice');
      b2.textContent = t.tasks.length; b2.hidden = !t.tasks.length;
      b2.title = plural(t.tasks.length, 'task') + ' waiting on you';
    } catch (e) { /* ignore */ }
  }

  function maybeRefresh() {
    if (S.pending && !editing()) { S.pending = false; render({ soft: true }); }
  }

  async function live() {
    let failures = 0;
    for (;;) {
      try {
        const r = await api(`/api/events?since=${S.version}&timeout=25`);
        failures = 0;
        const first = S.version === 0 || r.version < S.version;
        S.version = r.version;
        if (r.state && r.state.state && JSON.stringify(r.state) !== JSON.stringify(S.state)) { S.state = r.state; paintState(); }
        if (first || !r.areas.length) continue;
        const areas = new Set(r.areas);
        if (areas.has('all') || areas.has('tasks') || areas.has('notices')) refreshCounts();
        const rel = RELEVANT[S.view] || [];
        if (areas.has('all') || rel.some((a) => areas.has(a))) {
          if (editing() || !$('sheet').hidden) S.pending = true;
          else render({ soft: true });
        }
      } catch (e) {
        if (e.message === 'locked') return;
        failures++;
        await sleep(Math.min(15000, 1000 * failures));
      }
    }
  }

  // -------------------------------------------------------------------- boot
  function boot() {
    const hash = new URLSearchParams(location.hash.replace(/^#/, ''));
    const qs = new URLSearchParams(location.search);
    if (qs.get('native') === '1') document.body.classList.add('native');
    if (hash.get('token')) {
      sessionStorage.setItem('nova-token', hash.get('token'));
      const section = VIEWS.includes(hash.get('section')) ? hash.get('section') : 'thread';
      history.replaceState(null, '', location.pathname + location.search + '#' + section);
    }
    S.token = sessionStorage.getItem('nova-token');
    if (!S.token) { $('locked').hidden = false; return; }

    window.addEventListener('hashchange', () => { closeSheet(); mainEl().scrollTop = 0; render(); });
    $('sheet-close').addEventListener('click', closeSheet);
    $('sheet-backdrop').addEventListener('click', closeSheet);
    $('listen-toggle').addEventListener('click', async () => {
      const pause = S.nova.listening !== false;
      const r = await control(pause ? 'pause_listening' : 'resume_listening', pause ? 'Listening paused' : 'Listening again');
      if (r) { S.nova.listening = !pause; paintState(); }
    });
    mainEl().addEventListener('scroll', () => {
      const top = $('thread-top');
      if (top) top.classList.toggle('scrolled', mainEl().scrollTop > 4);
    }, { passive: true });
    document.addEventListener('focusout', () => setTimeout(maybeRefresh, 250));
    document.addEventListener('keydown', (e) => {
      if (e.key === 'Escape') closeSheet();
      if (e.metaKey && !e.shiftKey && !e.altKey) {
        const n = parseInt(e.key, 10);
        if (n >= 1 && n <= 8) { e.preventDefault(); go(VIEWS[n - 1]); }
        if (e.key === 'f') {
          e.preventDefault();
          if (S.view !== 'thread') { location.hash = 'thread'; setTimeout(() => $('search-input') && $('search-input').focus(), 120); }
          else $('search-input').focus();
        }
      }
    });
    let lastWidth = viewEl().clientWidth;
    window.addEventListener('resize', () => {
      const w = viewEl().clientWidth;
      if (S.view === 'skills' && (w >= 980) !== (lastWidth >= 980)) render({ soft: true });
      lastWidth = w;
    });

    render();
    refreshStatus();
    refreshCounts();
    if (qs.get('shot') === '1') return;   // offscreen screenshots: no long poll, so the page settles
    setInterval(refreshStatus, 20000);
    live();
  }

  boot();
})();
