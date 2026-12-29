// Shared state and helpers for the local office suite. All apps read and write one JSON object in
// localStorage key "office". ?fresh=1 resets it to the seed, ?who=<persona> picks the seed.
(function () {
  const TODAY = '2026-12-22';
  const qs = new URLSearchParams(location.search);
  let st = null;
  try { st = JSON.parse(localStorage.office || 'null'); } catch (e) { st = null; }
  const who = qs.get('who');
  if (qs.get('fresh') === '1' || !st || (who && st.who !== who)) {
    st = window.OFFICE_SEED(who || (st && st.who) || 'engineer');
    localStorage.office = JSON.stringify(st);
  }
  if (qs.has('fresh') || qs.has('who')) {   // a reload or back must never reset the work done so far
    qs.delete('fresh'); qs.delete('who');
    const rest = qs.toString();
    history.replaceState(null, '', location.pathname + (rest ? '?' + rest : '') + location.hash);
  }
  window.office = st;
  window.officeSave = () => { localStorage.office = JSON.stringify(window.office); };

  const O = window.O = {};
  O.TODAY = TODAY;
  O.esc = s => String(s == null ? '' : s).replace(/[&<>"']/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
  O.$ = s => document.querySelector(s);
  O.uid = p => (p || 'n') + Date.now().toString(36) + Math.floor(Math.random() * 1e4).toString(36);
  O.now = () => { const d = new Date(); return String(d.getHours()).padStart(2, '0') + ':' + String(d.getMinutes()).padStart(2, '0'); };
  O.clock = () => office.clock || '09:00';

  const MON = ['jan', 'feb', 'mar', 'apr', 'may', 'jun', 'jul', 'aug', 'sep', 'oct', 'nov', 'dec'];
  const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
  const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
  const toD = s => { const [y, m, d] = s.split('-').map(Number); return new Date(Date.UTC(y, m - 1, d)); };
  const fromD = d => d.toISOString().slice(0, 10);
  O.addDays = (s, n) => { const d = toD(s); d.setUTCDate(d.getUTCDate() + n); return fromD(d); };
  O.dow = s => toD(s).getUTCDay();
  O.dayName = s => DAYS[O.dow(s)];
  O.fmtDate = s => { if (!s) return ''; const d = toD(s); return DAYS[d.getUTCDay()].slice(0, 3) + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()].slice(0, 3) + ' ' + d.getUTCFullYear(); };
  O.longDate = s => { const d = toD(s); return DAYS[d.getUTCDay()] + ' ' + d.getUTCDate() + ' ' + MONTHS[d.getUTCMonth()] + ' ' + d.getUTCFullYear(); };
  O.rel = s => s === TODAY ? 'Today' : s === O.addDays(TODAY, 1) ? 'Tomorrow' : s === O.addDays(TODAY, -1) ? 'Yesterday' : O.fmtDate(s);
  O.monthName = ym => { const [y, m] = ym.split('-').map(Number); return MONTHS[m - 1] + ' ' + y; };

  // Dates as people type them: 2026-12-23, 23/12/2026, 23 Dec, Dec 23 2026, tomorrow, friday, next monday.
  O.parseDate = raw => {
    let s = String(raw || '').trim().toLowerCase().replace(/(\d)(st|nd|rd|th)\b/g, '$1').replace(/,/g, ' ').replace(/\s+/g, ' ');
    if (!s) return '';
    if (s === 'today') return TODAY;
    if (s === 'tomorrow') return O.addDays(TODAY, 1);
    if (s === 'yesterday') return O.addDays(TODAY, -1);
    let m = s.match(/^(\d{4})-(\d{1,2})-(\d{1,2})$/);
    if (m) return m[1] + '-' + m[2].padStart(2, '0') + '-' + m[3].padStart(2, '0');
    m = s.match(/^(\d{1,2})[\/.](\d{1,2})(?:[\/.](\d{2,4}))?$/);
    if (m) { let y = m[3] ? (m[3].length === 2 ? '20' + m[3] : m[3]) : null; let mo = +m[2], d = +m[1];
      if (mo > 12 && d <= 12) { const t = mo; mo = d; d = t; }
      if (!y) y = (mo < 12 ? '2027' : '2026');
      return y + '-' + String(mo).padStart(2, '0') + '-' + String(d).padStart(2, '0'); }
    s = s.replace(/^(mon|tue|wed|thu|fri|sat|sun)[a-z]*\s+(?=\d|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)/, '');
    const wd = s.match(/^(next |this )?(sun|mon|tue|wed|thu|fri|sat)[a-z]*$/);
    if (wd) { const want = ['sun', 'mon', 'tue', 'wed', 'thu', 'fri', 'sat'].indexOf(wd[2]); let d = O.addDays(TODAY, 1);
      while (O.dow(d) !== want) d = O.addDays(d, 1); return d; }
    m = s.match(/^(\d{1,2}) ([a-z]{3})[a-z]*(?: (\d{4}))?$/) || s.match(/^([a-z]{3})[a-z]* (\d{1,2})(?: (\d{4}))?$/);
    if (m) { let d, mo; if (/^\d/.test(m[1])) { d = +m[1]; mo = MON.indexOf(m[2]); } else { mo = MON.indexOf(m[1]); d = +m[2]; }
      if (mo < 0) return ''; const y = m[3] || (mo < 11 ? '2027' : '2026');
      return y + '-' + String(mo + 1).padStart(2, '0') + '-' + String(d).padStart(2, '0'); }
    return '';
  };
  // Times as people type them: 16:30, 4:30 pm, 4pm, 16.30, noon.
  O.parseTime = raw => {
    let s = String(raw || '').trim().toLowerCase().replace(/\s+/g, '');
    if (!s) return '';
    if (s === 'noon' || s === 'midday') return '12:00';
    const m = s.match(/^(\d{1,2})(?:[:.h]?(\d{2}))?(am|pm|a\.m\.|p\.m\.)?$/);
    if (!m) return '';
    let h = +m[1]; const mi = m[2] ? +m[2] : 0;
    if (m[3] && m[3][0] === 'p' && h < 12) h += 12;
    if (m[3] && m[3][0] === 'a' && h === 12) h = 0;
    if (h > 23 || mi > 59) return '';
    return String(h).padStart(2, '0') + ':' + String(mi).padStart(2, '0');
  };
  O.mins = t => { const [h, m] = t.split(':').map(Number); return h * 60 + m; };
  O.hhmm = n => String(Math.floor(n / 60)).padStart(2, '0') + ':' + String(n % 60).padStart(2, '0');
  O.money = n => (n < 0 ? '-' : '') + '$' + Math.abs(n).toLocaleString('en-US', {minimumFractionDigits: 2, maximumFractionDigits: 2});

  // People: "Omar", "omar@x", "Omar Haddad" -> e-mail addresses from the contact list.
  O.contact = email => (office.contacts || []).find(c => c.email === email);
  O.nameOf = email => { const c = O.contact(email); return c ? c.name : email; };
  O.resolve = raw => String(raw || '').split(/[,;]+/).map(s => s.trim()).filter(Boolean).map(tok => {
    const m = tok.match(/<([^>]+)>/); if (m) return m[1].trim().toLowerCase();
    if (tok.includes('@')) return tok.toLowerCase();
    const t = tok.toLowerCase();
    const cs = office.contacts || [];
    const exact = cs.filter(c => c.name.toLowerCase() === t);
    if (exact.length === 1) return exact[0].email;
    const starts = cs.filter(c => c.name.toLowerCase().startsWith(t) || c.name.toLowerCase().split(/[\s()',]+/).includes(t));
    if (starts.length === 1) return starts[0].email;
    const words = t.split(/[\s()',]+/).filter(w => w.length > 1);
    const all = cs.filter(c => words.length && words.every(w => c.name.toLowerCase().includes(w)));
    if (all.length === 1) return all[0].email;
    return tok;
  });
  O.people = list => (list || []).map(e => O.nameOf(e)).join(', ');

  O.toast = msg => { const t = document.createElement('div'); t.className = 'toast'; t.setAttribute('role', 'status'); t.textContent = msg;
    document.body.appendChild(t); setTimeout(() => t.remove(), 2600); };

  // A dialog built in the page (never window.confirm): {title, html, ok, okClass, cancel, onOk(dlg) -> false keeps it open}
  O.dialog = opt => {
    const ov = document.createElement('div'); ov.className = 'overlay';
    ov.innerHTML = `<div class="dialog" role="dialog" aria-modal="true" aria-label="${O.esc(opt.title)}"><h2>${O.esc(opt.title)}</h2>
      <div class="dbody">${opt.html || ''}</div><div class="actions">
      <button type="button" class="cancel">${O.esc(opt.cancel || 'Cancel')}</button>
      ${opt.ok ? `<button type="button" class="ok ${opt.okClass || 'primary'}">${O.esc(opt.ok)}</button>` : ''}</div></div>`;
    document.body.appendChild(ov);
    const close = () => ov.remove();
    ov.querySelector('.cancel').onclick = close;
    ov.addEventListener('keydown', e => { if (e.key === 'Escape') close(); });
    if (opt.ok) ov.querySelector('.ok').onclick = () => { if (opt.onOk && opt.onOk(ov) === false) return; close(); };
    const f = ov.querySelector('input,select,textarea'); if (f) f.focus();
    return ov;
  };

  const APPS = [['index', 'Home'], ['mail', 'Mail'], ['calendar', 'Calendar'], ['chat', 'Chat'], ['tasks', 'Tasks'], ['notes', 'Notes'],
    ['docs', 'Docs'], ['files', 'Files'], ['shop', 'Shop'], ['travel', 'Travel'], ['bank', 'Bank']];
  O.APPS = APPS;
  O.topbar = cur => {
    const nav = document.createElement('nav'); nav.id = 'topbar'; nav.setAttribute('aria-label', 'Apps');
    nav.innerHTML = APPS.map(([f, n]) => `<a href="${f}.html" class="${f === cur ? 'on' : ''}"${f === cur ? ' aria-current="page"' : ''}>${n}</a>`).join('') +
      `<span class="me">${O.esc(office.me.name)} &middot; ${O.esc(office.me.email)} &middot; ${O.longDate(TODAY)}</span>`;
    document.body.prepend(nav);
  };
})();
