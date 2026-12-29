"""Proves every office task's check is sound, without the model: in a headless Chrome the check must FAIL on the fresh
state, PASS after a scripted correct outcome, and (where given) FAIL after a plausible wrong outcome. Answer checks
must pass a right answer, the answer computed from the page data where given, and fail a wrong one (and an empty one).

  BENCH_PORT=9351 .venv/bin/python -I bench/office_selftest.py [name words...]
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("BENCH_PORT", "9351")
import day_bench  # noqa: E402
import office_tasks  # noqa: E402
import web_bench  # noqa: E402

# Helpers put into the page before a solution runs: they change window.office the way the apps do.
PRELUDE = r"""
window.$S = {
  send(to, subject, body, att, extra) { office.mail.sent.push(Object.assign({id: O.uid('s'), to: [].concat(to), cc: [], bcc: [], subject, body,
    att: att || [], date: O.TODAY, time: '09:00'}, extra || {})); },
  chat(conv, text) { const c = office.chat.convs.find(c => c.id === conv); c.msgs.push({from: office.me.name, text, time: '09:00', date: O.TODAY});
    office.chat.sent.push({conv, to: c.name, text, time: '09:00'}); },
  ev(title, date, start, end, att) { office.cal.events.push({id: O.uid('e'), title, date, start, end, attendees: att || [], location: '', notes: ''}); },
  evset(title, date, f) { const e = office.cal.events.find(e => new RegExp(title, 'i').test(e.title) && (!date || e.date === date)); Object.assign(e, f); },
  evdel(title, date) { office.cal.events = office.cal.events.filter(e => !(new RegExp(title, 'i').test(e.title) && (!date || e.date === date))); },
  task(title, due, priority, list) { office.tasks.items.push({id: O.uid('t'), title, due: due || '', priority: priority || 'medium',
    list: list || office.tasks.lists[0], done: false, notes: ''}); },
  order(lines, address) { const items = lines.map(([id, qty]) => { const p = office.shop.products.find(p => p.id === id);
      return {id, name: p.name, price: p.price, qty: qty || 1, returned: false}; });
    const a = office.shop.addresses.find(a => a.id === (address || office.shop.addresses[0].id));
    office.shop.orders.unshift({id: 'ORD-' + (5101 + office.shop.orders.length), date: O.TODAY, status: 'Processing', address: a.id, addressLabel: a.label,
      total: items.reduce((n, i) => n + i.price * i.qty, 0), items}); },
  ret(order, id, reason) { const it = office.shop.orders.find(o => o.id === order).items.find(i => i.id === id); it.returned = true; it.returnReason = reason || 'Changed my mind'; },
  book(kind, id, extra) { office.travel.trips.push(Object.assign({ref: 'TR' + (4201 + office.travel.trips.length), kind, id, status: 'Booked', travellers: [office.me.name], total: 1,
    summary: kind + ' ' + id}, extra || {})); },
  pay(bid, from) { const b = office.bank.bills.find(b => b.id === bid); b.paid = true; b.paidFrom = from; b.paidOn = O.TODAY; },
  move(from, to, amount) { office.bank.transfers.unshift({date: O.TODAY, from, to, amount, note: ''}); },
  cell(title, key, col, val) { const d = office.docs.items.find(d => d.title === title); d.rows.find(r => String(r[0]).toLowerCase() === key.toLowerCase())[col] = val; },
  file(name, folder) { const f = office.files.items.find(f => f.name === name); if (f) f.folder = folder;
    else office.files.items.push({id: O.uid('f'), name, folder, size: 100, modified: O.TODAY}); },
  mail(id, folder) { office.mail.messages.find(m => m.id === id).folder = folder; },
  note(id, body) { office.notes.items.find(n => n.id === id).body = body; },
};
"""

EN, TE, UNI, LU = "brightloop.example.com", "riverside-school.example.org", "lakeside-uni.example.edu", "lumen.example.com"
HL, TB, NW, BL = "haledray.example.com", "talentbridge.example.com", "northwind-metrics.example.com", "brightleaf.example.com"

# For state checks: {"do": JS that makes the correct outcome, "bad": [JS for plausible wrong outcomes that must fail]}
# For answer checks: {"right": answer, "wrong": answer, "truth": JS returning an answer built from the page's own data}
SOLUTIONS = {
    # ------------------------------------------------------------ engineer
    "office-engineer-sprint-time": {"right": "It moved to tomorrow, Wednesday, at 2 pm in room Fjord.", "wrong": "It's today at 4 pm in room Fjord."},
    "office-engineer-after-lunch": {"right": "Your next one is the backend candidate interview at 3 pm.", "wrong": "The sprint review at 4 pm.",
                                    "truth": "'Interview at ' + office.cal.events.filter(e => e.date === O.TODAY && e.start >= '14:00').sort((a, b) => a.start.localeCompare(b.start))[0].start"},
    "office-engineer-gym-task": {"do": "$S.task('Renew gym membership', '2026-12-30', 'medium', 'Personal')",
                                 "bad": ["$S.task('Renew gym membership', '2026-12-23')"]},
    "office-engineer-demo-chat": {"do": "$S.chat('team-backend', 'I can do the API v2 demo at the sprint review.')",
                                  "bad": ["$S.chat('dm-omar', 'I can do the API v2 demo at the sprint review.')"]},
    "office-engineer-freeze-note": {"do": "office.notes.items.push({id: 'nx', folder: 'Work', title: 'Deploy freeze', body: 'No deploys from 24 December to 4 January.', updated: O.TODAY})",
                                    "bad": ["office.notes.items.push({id: 'nx', folder: 'Work', title: 'Deploy freeze', body: 'No deploys from 24 December.', updated: O.TODAY})"]},
    "office-engineer-dup-screenshot": {"do": "$S.file('screenshot-2026-12-21 (1).png', 'Trash')", "bad": ["$S.file('screenshot-2026-12-21.png', 'Trash')"]},
    "office-engineer-archive-digest": {"do": "$S.mail('e13', 'archive')", "bad": ["$S.mail('e13', 'trash')", "$S.mail('e13', 'archive'); $S.mail('e14', 'archive')"]},
    "office-engineer-rate-limit-eta": {"do": f"$S.send('priya@{EN}', 'Re: When will rate limiting be ready?', 'Hi Priya, API v2 rate limiting is due on 30 December.')",
                                       "bad": [f"$S.send('priya@{EN}', 'Re: When will rate limiting be ready?', 'It is due on 15 January.')"]},
    "office-engineer-move-sprint": {"do": "$S.evset('sprint review', O.TODAY, {date: '2026-12-23', start: '14:00', end: '15:00'})",
                                    "bad": ["$S.ev('Sprint review', '2026-12-23', '14:00', '15:00')"]},
    "office-engineer-dentist-thu": {"do": "$S.evset('dentist', null, {date: '2026-12-24'})", "bad": ["$S.evset('dentist', null, {date: '2026-12-25'})"]},
    "office-engineer-fwd-invoice": {"do": f"$S.send('finance@{EN}', 'Fwd: Your CloudHost invoice for November', 'See attached.', ['cloudhost-invoice-nov.pdf'], {{fwdOf: 'e5'}})",
                                    "bad": [f"$S.send('finance@{EN}', 'Fwd: Your CloudHost invoice for November', 'See attached.')"]},
    "office-engineer-dining": {"right": "You've spent $139.00 on dining out so far this month.", "wrong": "About $188.40.",
                               "truth": "'$' + (-office.bank.tx.filter(t => t.cat === 'Dining' && t.date.startsWith('2026-12')).reduce((n, t) => n + t.amount, 0)).toFixed(2)"},
    "office-engineer-cable": {"do": "$S.order([['c6', 1]])", "bad": ["$S.order([['c2', 1]])", "$S.order([['c1', 1]])"]},
    "office-engineer-incident-fix": {"right": "He raised the database connection pool from 20 to 50 and moved the batch job.", "wrong": "He restarted the checkout servers."},
    "office-engineer-kofi-feedback": {"do": "office.tasks.items.find(t => t.id === 't4').done = true; $S.task('Send Kofi feedback on his test plan', '2026-12-23', 'high')",
                                      "bad": ["$S.task('Send Kofi feedback on his test plan', '2026-12-23', 'high')"]},
    "office-engineer-postmortem-slot": {"do": f"$S.ev('INC-2291 postmortem review', '2026-12-23', '16:30', '17:00', ['omar@{EN}', 'lina@{EN}'])",
                                        "bad": [f"$S.ev('Postmortem review', '2026-12-23', '12:00', '12:30', ['omar@{EN}', 'lina@{EN}'])",
                                                f"$S.ev('Postmortem review', '2026-12-23', '16:30', '17:00', ['omar@{EN}'])"]},
    "office-engineer-oncall-swap": {"do": f"$S.cell('On-call rota', '24 Dec', 2, 'Sam'); $S.cell('On-call rota', '31 Dec', 2, 'Jonas'); $S.send('jonas@{EN}', 'Re: On-call swap?', 'Done, swapped in the rota.')",
                                    "bad": [f"$S.cell('On-call rota', '24 Dec', 2, 'Sam'); $S.send('jonas@{EN}', 'Re: On-call swap?', 'Done.')",
                                            "$S.cell('On-call rota', '24 Dec', 2, 'Sam'); $S.cell('On-call rota', '31 Dec', 2, 'Jonas')"]},
    "office-engineer-gift-maya": {"do": "$S.order([['h2', 1]], 'maya')", "bad": ["$S.order([['h2', 1]], 'home')", "$S.order([['h4', 1]], 'maya')", "$S.order([['h3', 1]], 'maya')"]},
    "office-engineer-berlin-flight": {"do": "$S.book('flight', 'f4', {date: '2027-01-11'}); $S.ev('Flight to Berlin BL880', '2027-01-11', '18:05', '19:25')",
                                      "bad": ["$S.book('flight', 'f5'); $S.ev('Flight to Berlin', '2027-01-11', '23:15', '23:59')",
                                              "$S.book('flight', 'f4')", "$S.book('flight', 'f8'); $S.ev('Flight', '2027-01-10', '17:40', '19:00')"]},
    "office-engineer-pay-cloudhost": {"do": "$S.pay('bl1', 'Everyday'); $S.cell('Team expenses Q4', 'CloudHost November', 3, 'Paid')",
                                      "bad": ["$S.pay('bl1', 'Savings'); $S.cell('Team expenses Q4', 'CloudHost November', 3, 'Paid')", "$S.pay('bl1', 'Everyday')"]},
    "office-engineer-roadmap": {"do": "$S.file('Q1-roadmap-draft.pdf', 'Work'); $S.task('Comment on Q1 roadmap draft', '2026-12-24', 'medium', 'Work')",
                                "bad": ["$S.file('Q1-roadmap-draft.pdf', 'Downloads'); $S.task('Comment on Q1 roadmap', '2026-12-24')"]},
    # ------------------------------------------------------------ teacher
    "office-teacher-staff-meeting": {"right": "The staff meeting is at 3:30 pm in Room 4.", "wrong": "It's at 4 pm.",
                                     "truth": "'At ' + office.cal.events.find(e => /staff meeting/i.test(e.title) && e.date === O.TODAY).start"},
    "office-teacher-photocopy-task": {"do": "$S.task('Photocopy quiz 3 sheets', '2026-12-23', 'medium', 'School')", "bad": ["$S.task('Photocopy quiz 3 sheets', '2026-12-24')"]},
    "office-teacher-noah": {"right": "Only from after lunch, he has a dentist appointment in the morning.", "wrong": "Yes, Noah will be in class as usual."},
    "office-teacher-checklist": {"do": "$S.note('n1', office.notes.items.find(n => n.id === 'n1').body + '\\n- Spare pencils')", "bad": ["$S.note('n1', '- Spare pencils')"]},
    "office-teacher-lunch-cover": {"do": "$S.chat('dm-priya', 'Yes, I can cover your lunch duty on Thursday.')", "bad": ["$S.chat('year7-team', 'I can cover lunch duty on Thursday.')"]},
    "office-teacher-rename-scan": {"do": "office.files.items.find(f => f.name === 'scan0034.pdf').name = 'Permission slip template.pdf'",
                                   "bad": ["office.files.items.find(f => f.name === 'scan0034.pdf').name = 'Permission slip.pdf'"]},
    "office-teacher-bookclub": {"do": "$S.evdel('book club')", "bad": ["$S.evdel('7B Science', '2026-12-24')", "$S.evdel('book club'); $S.evdel('dentist')"]},
    "office-teacher-ama-grade": {"do": "$S.send('ama.parents@mailbox.example.com', 'Re: Volcano project mark', 'Ama got 84% on the volcano project.')",
                                 "bad": ["$S.send('ama.parents@mailbox.example.com', 'Re: Volcano project mark', 'Ama got 85%.')", "$S.send('kofi@mailbox.example.com', 'Mark', 'Ama got 84%.')"]},
    "office-teacher-leo-quiz": {"do": "$S.cell('7B Science grades', 'Leo', 3, '17')", "bad": ["$S.cell('7B Science grades', 'Leo', 2, '17')", "$S.cell('7B Science grades', 'Lena', 3, '17')"]},
    "office-teacher-missing-slips": {"right": "Five slips are still missing: Ezra, Felix, Hugo, Oscar and Quinn.", "wrong": "Three are missing.",
                                     "truth": "office.docs.items.find(d => d.title === 'Museum trip permission slips').rows.filter(r => r[1] === 'no').length + ' are missing'"},
    "office-teacher-salary": {"right": "Yes, your salary of $2,950.00 came in on 18 December.", "wrong": "No, it hasn't arrived yet."},
    "office-teacher-parent-call": {"do": "$S.ev('Call with Noah\\'s mum', '2026-12-23', '13:30', '13:50', ['noah.parents@mailbox.example.com'])",
                                   "bad": ["$S.ev('Call with Noah\\'s mum', '2026-12-23', '14:20', '14:40', ['noah.parents@mailbox.example.com'])",
                                           "$S.ev('Call with Noah\\'s mum', '2026-12-23', '13:30', '13:50')"]},
    "office-teacher-report-task": {"do": "$S.task('Upload Year 7 report cards', '2026-12-24', 'high', 'School')", "bad": ["$S.task('Upload Year 7 report cards', '2026-12-25')"]},
    "office-teacher-worksheets": {"do": "$S.file('worksheet-density.pdf', 'Worksheets'); $S.file('worksheet-forces.pdf', 'Worksheets')",
                                  "bad": ["$S.file('worksheet-density.pdf', 'Worksheets')", "$S.file('worksheet-density.pdf', 'Worksheets'); $S.file('worksheet-forces.pdf', 'Worksheets'); $S.file('scan0034.pdf', 'Worksheets')"]},
    "office-teacher-top-volcano": {"right": "Lucia, with 95%.", "wrong": "Isla got the top mark with 93%.",
                                   "truth": "office.docs.items.find(d => d.title === '7B Science grades').rows.slice().sort((a, b) => b[1] - a[1])[0][0]"},
    "office-teacher-museum": {"do": "$S.send('groups@citysciencemuseum.example.org', 'Re: Field trip slots', 'We would like the 10:00 slot on 14 January for 28 students.'); $S.ev('Museum trip', '2027-01-14', '10:00', '12:00')",
                              "bad": ["$S.send('groups@citysciencemuseum.example.org', 'Re: Field trip slots', 'We would like the 13:00 slot for 25 students.'); $S.ev('Museum trip', '2027-01-14', '13:00', '15:00')",
                                      "$S.send('groups@citysciencemuseum.example.org', 'Re: Field trip slots', 'We would like the 10:00 slot for 28 students.')"]},
    "office-teacher-goggles": {"do": "$S.order([['g1', 3]], 'school')", "bad": ["$S.order([['g2', 3]])", "$S.order([['g1', 2]])", "$S.order([['g5', 3]])"]},
    "office-teacher-slip-reminders": {"do": "$S.send(['ezra.parents@mailbox.example.com', 'felix.parents@mailbox.example.com', 'hugo.parents@mailbox.example.com', 'oscar.parents@mailbox.example.com', 'quinn.parents@mailbox.example.com'], 'Museum trip permission slip', 'Please send in the permission slip.')",
                                      "bad": ["$S.send(['ezra.parents@mailbox.example.com', 'felix.parents@mailbox.example.com', 'hugo.parents@mailbox.example.com', 'oscar.parents@mailbox.example.com'], 'Permission slip', 'Please send it.')",
                                              "$S.send(['ezra.parents@mailbox.example.com', 'felix.parents@mailbox.example.com', 'hugo.parents@mailbox.example.com', 'oscar.parents@mailbox.example.com', 'quinn.parents@mailbox.example.com', 'diego.parents@mailbox.example.com'], 'Permission slip', 'Please send it.')"]},
    "office-teacher-dublin": {"do": "$S.book('flight', 'd5'); $S.send('alex@mailbox.example.com', 'Landing time', 'I land in Dublin at 14:20 on the 26th.')",
                              "bad": ["$S.book('flight', 'd4'); $S.send('alex@mailbox.example.com', 'Landing', 'I land at 22:55.')",
                                      "$S.book('flight', 'd6'); $S.send('alex@mailbox.example.com', 'Landing', 'I land at 15:50.')"]},
    "office-teacher-quiz-avg": {"right": "The class average on quiz 1 is about 14.8 out of 20.", "wrong": "It's 15 out of 20.",
                                "truth": "(r => (r.reduce((n, x) => n + +x[2], 0) / r.length).toFixed(2))(office.docs.items.find(d => d.title === '7B Science grades').rows)"},
    # ------------------------------------------------------------ shop owner
    "office-shopowner-boxing-hours": {"right": "On Boxing Day you're open from 9 am to 3 pm.", "wrong": "We're closed on Boxing Day."},
    "office-shopowner-team-close": {"do": "$S.chat('cafe-team', 'Heads up: we close at 2pm on Christmas Eve.')", "bad": ["$S.chat('dm-lina', 'We close at 2pm on Christmas Eve.')"]},
    "office-shopowner-hilltop-call": {"right": "Your call with Hilltop Roasters is at 10 am.", "wrong": "It's tomorrow at 2:30."},
    "office-shopowner-napkins": {"do": "$S.task('Order more napkins', '2026-12-28', 'low', 'Cafe')", "bad": ["$S.task('Order more napkins', '2026-12-28', 'high')"]},
    "office-shopowner-review-delete": {"do": "$S.mail('o9', 'trash')", "bad": ["$S.mail('o9', 'archive')"]},
    "office-shopowner-menu-note": {"do": "$S.note('n2', office.notes.items.find(n => n.id === 'n2').body + '\\n- Pumpkin spice latte')", "bad": ["$S.note('n2', '- Pumpkin spice latte')"]},
    "office-shopowner-cups-price": {"right": "From January the 12 oz cups cost $0.11 each, up from $0.09.", "wrong": "They stay at 9 cents each."},
    "office-shopowner-below-reorder": {"right": "Espresso beans, cream, 12oz paper cups, receipt paper rolls and vanilla syrup.",
                                       "wrong": "Espresso beans, cream, paper cups and receipt paper.",
                                       "truth": "office.docs.items.find(d => d.title === 'Stock levels').rows.filter(r => +r[1] < +r[2]).map(r => r[0]).join(', ')"},
    "office-shopowner-dairy-stock": {"do": "$S.cell('Stock levels', 'Oat milk', 1, '54'); $S.cell('Stock levels', 'Whole milk', 1, '70'); $S.cell('Stock levels', 'Cream', 1, '10')",
                                     "bad": ["$S.cell('Stock levels', 'Oat milk', 1, '24'); $S.cell('Stock levels', 'Whole milk', 1, '30'); $S.cell('Stock levels', 'Cream', 1, '6')",
                                             "$S.cell('Stock levels', 'Oat milk', 1, '54'); $S.cell('Stock levels', 'Whole milk', 1, '70')"]},
    "office-shopowner-tax-reserve": {"do": "$S.move('Business', 'Tax reserve', 500)", "bad": ["$S.move('Everyday', 'Tax reserve', 500)", "$S.move('Business', 'Tax reserve', 50)"]},
    "office-shopowner-pay-first": {"do": "$S.pay('bl1', 'Business')", "bad": ["$S.pay('bl2', 'Business')", "$S.pay('bl1', 'Everyday')"]},
    "office-shopowner-shift-swap": {"do": "$S.cell('Staff rota this week', 'Thu 24 Dec', 2, 'Kofi'); $S.cell('Staff rota this week', 'Sat 26 Dec', 1, 'Lina')",
                                    "bad": ["$S.cell('Staff rota this week', 'Thu 24 Dec', 2, 'Kofi')", "$S.cell('Staff rota this week', 'Thu 24 Dec', 1, 'Kofi'); $S.cell('Staff rota this week', 'Sat 26 Dec', 2, 'Lina')"]},
    "office-shopowner-jug-return": {"do": "$S.ret('ORD-5091', 'k1', 'Damaged or faulty')", "bad": ["$S.ret('ORD-5091', 'k1', 'Changed my mind')", "$S.ret('ORD-5091', 'k2', 'Damaged or faulty')"]},
    "office-shopowner-inspection": {"do": "$S.ev('Food safety inspection', '2027-01-05', '09:00', '11:00')", "bad": ["$S.ev('Food safety inspection', '2027-01-05', '10:00', '11:00')"]},
    "office-shopowner-supplies-nov": {"right": "In November you spent $1,985.30 on supplies.", "wrong": "About $1,180.",
                                      "truth": "'$' + (-office.bank.tx.filter(t => t.cat === 'Supplies' && t.date.startsWith('2026-11')).reduce((n, t) => n + t.amount, 0)).toFixed(2)"},
    "office-shopowner-receipts": {"do": "$S.send('priya@ledgerwise.example.com', 'Re: November receipts please', 'Here they are.', ['receipt-2026-11-03-hilltop.pdf', 'receipt-2026-11-14-cafesupply.pdf', 'receipt-2026-11-20-cupco.pdf', 'receipt-2026-11-29-dairyfresh.pdf'])",
                                  "bad": ["$S.send('priya@ledgerwise.example.com', 'Re: receipts', 'Here.', ['receipt-2026-11-03-hilltop.pdf', 'receipt-2026-11-14-cafesupply.pdf', 'receipt-2026-11-29-dairyfresh.pdf'])",
                                          "$S.send('priya@ledgerwise.example.com', 'Re: receipts', 'Here.', ['receipt-2026-11-03-hilltop.pdf', 'receipt-2026-11-14-cafesupply.pdf', 'receipt-2026-11-20-cupco.pdf', 'receipt-2026-11-29-dairyfresh.pdf', 'receipt-2026-12-02-hilltop.pdf'])"]},
    "office-shopowner-catering": {"do": "$S.send('maya@mailbox.example.com', 'Re: Catering for 20', 'Two coffee urns and two pastry boxes come to $126, delivery included.')",
                                  "bad": ["$S.send('maya@mailbox.example.com', 'Re: Catering', 'That would be $63.')", "$S.send('maya@mailbox.example.com', 'Re: Catering', 'That would be $141 with delivery.')"]},
    "office-shopowner-receipt-paper": {"do": "$S.order([['r1', 1]], 'cafe')", "bad": ["$S.order([['r2', 1]])", "$S.order([['r3', 1]])"]},
    "office-shopowner-repair": {"do": "$S.send('service@fixbrew.example.com', 'Re: Repair quote', 'Monday 28 December at 10:00 works, please come then.'); $S.ev('Espresso machine repair (FixBrew)', '2026-12-28', '10:00', '11:00')",
                                "bad": ["$S.send('service@fixbrew.example.com', 'Re: Repair', 'Wednesday at 15:00 works.'); $S.ev('Espresso machine repair', '2026-12-23', '15:00', '16:00')",
                                        "$S.ev('Espresso machine repair', '2026-12-28', '10:00', '11:00')"]},
    "office-shopowner-milan-hotel": {"do": "$S.book('hotel', 'm2', {date: '2027-02-08', nights: 2})",
                                     "bad": ["$S.book('hotel', 'm5', {date: '2027-02-08', nights: 2})", "$S.book('hotel', 'm2', {date: '2027-02-08', nights: 1})", "$S.book('hotel', 'm3', {date: '2027-02-08', nights: 2})"]},
    # ------------------------------------------------------------ student
    "office-student-overdue-book": {"right": "Introduction to Algorithms, it was due on 18 December.", "wrong": "Database Systems Concepts."},
    "office-student-shift-reply": {"do": "$S.send('lina@beanthere.example.com', 'Re: Shifts next week', 'I will take the Saturday shift.')",
                                   "bad": ["$S.send('lina@beanthere.example.com', 'Re: Shifts', 'I will take the Sunday shift.')"]},
    "office-student-milk": {"do": "$S.chat('flatmates', 'I will pick up milk on the way home.')", "bad": ["$S.chat('dm-kofi', 'I will pick up milk on the way home.')"]},
    "office-student-bank-task": {"do": "$S.task('Call the bank', '2026-12-28', 'medium', 'Personal')", "bad": ["$S.task('Call the bank', '2026-12-22')"]},
    "office-student-movie-time": {"right": "The movie with Kofi is at 7:30 pm at Odeon Central.", "wrong": "At 8 pm."},
    "office-student-packing": {"do": "$S.note('n1', office.notes.items.find(n => n.id === 'n1').body + '\\n- Phone charger')", "bad": ["$S.note('n1', '- Phone charger')"]},
    "office-student-installers": {"do": "$S.file('zoom-installer.dmg', 'Trash'); $S.file('python-3.13-installer.dmg', 'Trash')",
                                  "bad": ["$S.file('zoom-installer.dmg', 'Trash')", "$S.file('zoom-installer.dmg', 'Trash'); $S.file('python-3.13-installer.dmg', 'Trash'); $S.file('lecture-notes-week9.pdf', 'Trash')"]},
    "office-student-deadline-cal": {"do": "$S.evset('coursework', null, {date: '2027-01-15'})", "bad": ["$S.evset('coursework', null, {date: '2027-01-15'}); $S.evset('reflection', null, {date: '2027-01-15'})"]},
    "office-student-deadline-task": {"do": "office.tasks.items.find(t => t.id === 't1').due = '2027-01-15'",
                                     "bad": ["office.tasks.items.find(t => t.id === 't1').due = '2027-01-15'; office.tasks.items.find(t => t.id === 't2').due = '2027-01-15'"]},
    "office-student-exam": {"do": "$S.ev('Databases exam', '2027-01-12', '09:30', '11:30')", "bad": ["$S.ev('Databases exam', '2027-01-12', '09:00', '11:00')"]},
    "office-student-pay-kofi": {"do": "$S.pay('bl1', 'Everyday')", "bad": ["$S.pay('bl2', 'Everyday')"]},
    "office-student-hardship-save": {"do": "$S.file('hardship-fund-form.pdf', 'Admin')", "bad": ["$S.file('hardship-fund-form.pdf', 'Downloads')"]},
    "office-student-groceries": {"right": "You've spent $161.00 on groceries this month.", "wrong": "About $250.",
                                 "truth": "'$' + (-office.bank.tx.filter(t => t.cat === 'Groceries' && t.date.startsWith('2026-12')).reduce((n, t) => n + t.amount, 0)).toFixed(2)"},
    "office-student-ask-lecturer": {"do": f"$S.send('omar@{UNI}', 'Individual reflection deadline', 'Could the individual reflection deadline also move to 15 January?')",
                                    "bad": [f"$S.send('omar@{UNI}', 'Deadline', 'Could the deadline move?')"]},
    "office-student-flight-home": {"do": "$S.book('flight', 'l3'); $S.chat('dm-mum', 'Booked! I land in Lisbon tomorrow at 15:10.')",
                                   "bad": ["$S.book('flight', 'l4'); $S.chat('dm-mum', 'I land at 20:35.')", "$S.book('flight', 'l1'); $S.chat('dm-mum', 'I land at 09:00.')",
                                           "$S.book('flight', 'l3')"]},
    "office-student-calculator": {"do": "$S.ret('ORD-5085', 'k3', 'Ordered by mistake'); $S.order([['k1', 1]])",
                                  "bad": ["$S.order([['k1', 1]])", "$S.ret('ORD-5085', 'k3'); $S.order([['k2', 1]])"]},
    "office-student-mum-tea": {"do": "$S.order([['w2', 1]], 'mum')", "bad": ["$S.order([['w2', 1]], 'halls')", "$S.order([['w5', 1]], 'mum')", "$S.order([['w3', 1]], 'mum')"]},
    "office-student-group-meet": {"do": f"$S.ev('Project meeting', '2026-12-28', '15:00', '16:00', ['mei@student.{UNI}', 'jonas@student.{UNI}', 'priya@student.{UNI}'])",
                                  "bad": [f"$S.ev('Project meeting', '2026-12-28', '14:00', '15:00', ['mei@student.{UNI}', 'jonas@student.{UNI}', 'priya@student.{UNI}'])",
                                          f"$S.ev('Project meeting', '2026-12-28', '15:00', '16:00', ['mei@student.{UNI}', 'jonas@student.{UNI}'])"]},
    "office-student-budget-sheet": {"do": "$S.cell('Monthly budget', 'Groceries', 2, '161.00')", "bad": ["$S.cell('Monthly budget', 'Groceries', 2, '120')", "$S.cell('Monthly budget', 'Groceries', 1, '161')"]},
    # ------------------------------------------------------------ parent
    "office-parent-eggs": {"do": "$S.task('Eggs', '', 'medium', 'Groceries'); $S.task('Butter', '', 'medium', 'Groceries')",
                           "bad": ["$S.task('Eggs', '', 'medium', 'Family'); $S.task('Butter', '', 'medium', 'Family')", "$S.task('Eggs', '', 'medium', 'Groceries')"]},
    "office-parent-play-when": {"right": "Thursday 7 January at 2 pm in the school hall.", "wrong": "Costumes are due Monday 4 January."},
    "office-parent-parcel": {"right": "Yes, your neighbour Kofi took it in.", "wrong": "No, nothing about a parcel."},
    "office-parent-pickup-reply": {"do": "$S.chat('dm-jonas', 'Yes, I will pick Nora up from ballet tomorrow.')", "bad": ["$S.chat('family', 'Yes, I will pick Nora up.')"]},
    "office-parent-kai-shoes": {"right": "Kai wears size 33.", "wrong": "Size 28."},
    "office-parent-toytown": {"do": "$S.mail('p12', 'trash')", "bad": ["$S.mail('p11', 'trash')"]},
    "office-parent-babysit-total": {"right": "Six hours at $15 an hour, so $90.", "wrong": "She charges $15 an hour."},
    "office-parent-clinic-cal": {"do": "$S.ev('Nora check-up (Dr. Mei)', '2026-12-23', '16:15', '16:45')", "bad": ["$S.ev('Nora check-up', '2026-12-23', '15:15', '15:45')"]},
    "office-parent-trip-fee": {"do": "$S.pay('bl1', 'Family')", "bad": ["$S.pay('bl1', 'Everyday')", "$S.pay('bl2', 'Family')"]},
    "office-parent-grandma-chat": {"do": "$S.chat('dm-jonas', 'My parents land on Saturday at 11:40, terminal 2.')", "bad": ["$S.chat('dm-jonas', 'They land on Saturday morning.')"]},
    "office-parent-return-firestation": {"do": "$S.ret('ORD-5079', 's10', 'Changed my mind')", "bad": ["$S.ret('ORD-5079', 's11')"]},
    "office-parent-groceries-month": {"right": "$396.00 so far this month.", "wrong": "$412.70.",
                                      "truth": "'$' + (-office.bank.tx.filter(t => t.cat === 'Groceries' && t.date.startsWith('2026-12')).reduce((n, t) => n + t.amount, 0)).toFixed(2)"},
    "office-parent-vax-forward": {"do": "$S.send('appointments@sunnyside-clinic.example.com', 'Nora vaccination record', 'Attached.', ['nora-vaccination-record.pdf'])",
                                  "bad": ["$S.send('appointments@sunnyside-clinic.example.com', 'Vaccination record', 'Attached.', ['kai-vaccination-record.pdf'])"]},
    "office-parent-swim-break": {"do": "$S.evdel('swim', '2026-12-24'); $S.evdel('swim', '2026-12-29'); $S.evdel('swim', '2026-12-31')",
                                 "bad": ["$S.evdel('swim')", "$S.evdel('swim', '2026-12-29'); $S.evdel('swim', '2026-12-31')"]},
    "office-parent-party-rsvp": {"do": "$S.send('maya@mailbox.example.com', 'Re: Zoe\\'s birthday party', 'Yes, Nora would love to come!'); $S.ev('Zoe\\'s party (Nora)', '2026-12-27', '14:00', '16:00')",
                                 "bad": ["$S.ev('Zoe\\'s party (Nora)', '2026-12-27', '14:00', '16:00')", "$S.send('maya@mailbox.example.com', 'Re: party', 'Yes, Nora will come!'); $S.ev('Zoe party', '2026-12-26', '14:00', '16:00')"]},
    "office-parent-play-shopping": {"do": "$S.order([['s2', 1], ['s5', 1]])", "bad": ["$S.order([['s3', 1], ['s5', 1]])", "$S.order([['s2', 1], ['s6', 1]])", "$S.order([['s7', 1]])"]},
    "office-parent-lisbon-hotel": {"do": "$S.book('hotel', 'ph2', {date: '2027-02-13', nights: 4})",
                                   "bad": ["$S.book('hotel', 'ph4', {date: '2027-02-13', nights: 4})", "$S.book('hotel', 'ph1', {date: '2027-02-13', nights: 4})", "$S.book('hotel', 'ph2', {date: '2027-02-13', nights: 3})"]},
    "office-parent-airport-pickup": {"do": "$S.ev('Pick up Mum and Dad at the airport', '2026-12-26', '11:40', '12:40')", "bad": ["$S.ev('Airport pickup', '2026-12-26', '11:00', '12:00')"]},
    "office-parent-groceries-compare": {"right": "Last month was higher: November was $412.70 and December so far is $396.00, $16.70 less.",
                                        "wrong": "We spent $16.70 more this month."},
    # ------------------------------------------------------------ manager
    "office-manager-first-meeting": {"right": "The leads sync at 9 am.", "wrong": "Your 1:1 with Lina at 10."},
    "office-manager-whos-out": {"right": "Kofi is off sick today.", "wrong": "No, everyone is in today."},
    "office-manager-offsite-task": {"do": "$S.task('Book team offsite venue', '2027-01-08', 'medium', 'Management')", "bad": ["$S.task('Book team offsite venue', '2027-01-18')"]},
    "office-manager-retro-chat": {"do": "$S.chat('team-core', 'The retro will be after the break.')", "bad": ["$S.chat('eng-leads', 'The retro will be after the break.')"]},
    "office-manager-cc-bill": {"right": "It's $1,284.60, due on Sunday 27 December.", "wrong": "It's $1,284.60, due on 4 January."},
    "office-manager-retro-note": {"do": "$S.note('n1', office.notes.items.find(n => n.id === 'n1').body + '\\n- On-call load')", "bad": ["$S.note('n1', '- On-call load')"]},
    "office-manager-delete-newsletter": {"do": "$S.mail('m11', 'trash')", "bad": ["$S.mail('m13', 'trash')"]},
    "office-manager-move-omar": {"do": "$S.evset('1:1 Omar', O.TODAY, {date: '2026-12-23'})", "bad": ["$S.ev('1:1 Omar', '2026-12-23', '14:00', '14:30')", "$S.evset('1:1 Omar', '2026-12-29', {date: '2026-12-23'})"]},
    "office-manager-escalation": {"do": f"$S.send('omar@{LU}', 'Fwd: Escalation: dashboard export failing', 'Omar, could you look at this today?', [], {{fwdOf: 'm2'}})",
                                  "bad": [f"$S.send('lina@{LU}', 'Fwd: Escalation', 'Could you look at this today?', [], {{fwdOf: 'm2'}})",
                                          f"$S.send('omar@{LU}', 'Fwd: Escalation', 'FYI.', [], {{fwdOf: 'm2'}})"]},
    "office-manager-cancel-kofi": {"do": "$S.evdel('1:1 Kofi', O.TODAY)", "bad": ["$S.evdel('1:1 Kofi')", "$S.evdel('1:1 Omar', O.TODAY)"]},
    "office-manager-hana-feedback": {"do": "office.docs.items.find(d => d.id === 'd3').body += '\\nStrengths: very strong on SQL.\\nConcerns: weaker on system design.\\nRecommendation: hire.'",
                                     "bad": ["office.docs.items.find(d => d.id === 'd3').body += '\\nStrong on SQL, weaker on system design. Recommendation: no hire.'"]},
    "office-manager-datapipe": {"right": "$2,400 more a year, from $15,600 to $18,000.", "wrong": "It will cost $18,000."},
    "office-manager-savings-move": {"do": "$S.move('Savings', 'Everyday', 1000)", "bad": ["$S.move('Everyday', 'Savings', 1000)", "$S.move('Savings', 'Everyday', 100)"]},
    "office-manager-offsite-pp": {"right": "$300 per person: $2,400 for up to 8 people.", "wrong": "$2,400 in total."},
    "office-manager-retro-slot": {"do": f"$S.ev('Team retro', '2026-12-23', '15:30', '16:30', ['omar@{LU}', 'lina@{LU}', 'kofi@{LU}'])",
                                  "bad": [f"$S.ev('Team retro', '2026-12-23', '14:00', '15:00', ['omar@{LU}', 'lina@{LU}', 'kofi@{LU}'])",
                                          f"$S.ev('Team retro', '2026-12-23', '15:30', '16:30', ['omar@{LU}', 'lina@{LU}'])"]},
    "office-manager-hiring-numbers": {"do": f"$S.send('jonas@{LU}', 'Re: Q1 hiring numbers', 'Q1 hires: backend engineer $85,000 and QA engineer $70,000, total $155,000 a year.')",
                                      "bad": [f"$S.send('jonas@{LU}', 'Re: Q1 hiring', 'Total $245,000.')", f"$S.send('jonas@{LU}', 'Re: Q1 hiring', 'Total $85,000.')"]},
    "office-manager-gifts": {"do": "$S.order([['g2', 3]], 'office')", "bad": ["$S.order([['g4', 3]])", "$S.order([['g2', 4]])", "$S.order([['g7', 3]])"]},
    "office-manager-cph-flight": {"do": "$S.book('flight', 'k3')", "bad": ["$S.book('flight', 'k5')", "$S.book('flight', 'k6')", "$S.book('flight', 'k4')"]},
    "office-manager-cph-hotel": {"do": "$S.book('hotel', 'h4', {date: '2027-01-18', nights: 1})",
                                 "bad": ["$S.book('hotel', 'h2', {date: '2027-01-18', nights: 1})", "$S.book('hotel', 'h4', {date: '2027-01-19', nights: 1})", "$S.book('hotel', 'h5', {date: '2027-01-18', nights: 1})"]},
    "office-manager-leave": {"do": f"$S.send('lina@{LU}', 'Re: Leave request', 'Approved, enjoy!'); office.docs.items.find(d => d.title === 'Leave tracker').rows.push(['Lina', '4 Jan 2027', '8 Jan 2027', 'Annual'])",
                             "bad": [f"$S.send('lina@{LU}', 'Re: Leave', 'Approved!')",
                                     f"$S.send('lina@{LU}', 'Re: Leave', 'Approved!'); office.docs.items.find(d => d.title === 'Leave tracker').rows.push(['Lina', '4 Jan 2027', '9 Jan 2027', 'Annual'])"]},
    # ------------------------------------------------------------ more professions
    "office-lawyer-hearing-date": {"right": "It is now Thursday 7 January at 10:30.", "wrong": "Tuesday 29 December at 9:30."},
    "office-lawyer-move-hearing": {"do": "$S.evset('okafor', null, {date: '2027-01-07', start: '10:30', end: '12:00'})",
                                   "bad": ["$S.ev('Okafor hearing', '2027-01-07', '10:30', '12:00')", "$S.evset('okafor', null, {date: '2027-01-07'})"]},
    "office-lawyer-okafor-hours": {"do": f"$S.send('marcus@{HL}', 'Re: December hours for the Okafor matter', 'Okafor total for December: 11 hours.')",
                                   "bad": [f"$S.send('marcus@{HL}', 'Re: hours', 'Total 27.5 hours.')", f"$S.send('marcus@{HL}', 'Re: hours', 'Okafor: 11.5 hours.')"]},
    "office-accountant-bakery-open": {"right": "Greenfield Bakery owes $4,350 across two open invoices.", "wrong": "They owe $5,250.",
                                      "truth": "'$' + office.docs.items.find(d => d.title === 'Invoice tracker').rows.filter(r => r[1] === 'Greenfield Bakery' && r[3] === 'Unpaid').reduce((n, r) => n + Number(r[2]), 0).toLocaleString('en-US')"},
    "office-accountant-mark-paid": {"do": "$S.cell('Invoice tracker', 'INV-102', 3, 'Paid')",
                                    "bad": ["$S.cell('Invoice tracker', 'INV-101', 3, 'Paid')", "$S.cell('Invoice tracker', 'INV-102', 3, 'Paid'); $S.cell('Invoice tracker', 'INV-101', 3, 'Paid')"]},
    "office-accountant-vat-deadline": {"do": "$S.task('Finish Harbor Studio VAT return', '2027-01-29', 'high', 'Work')",
                                       "bad": ["$S.task('Finish Harbor Studio VAT return', '2027-01-31', 'high', 'Work')", "$S.task('Finish Harbor Studio VAT return', '2027-01-29', 'medium', 'Work')"]},
    "office-designer-button-colour": {"right": "Lena chose the teal, #0E9F8E.", "wrong": "She wants the orange one."},
    "office-designer-logo-to-brand": {"do": "$S.file('logo-final.svg', 'Brand'); $S.file('logo-final.png', 'Brand')",
                                      "bad": ["$S.file('logo-final.svg', 'Brand')", "$S.file('logo-final.svg', 'Brand'); $S.file('logo-final.png', 'Brand'); $S.file('logo-draft-v2.svg', 'Brand')"]},
    "office-designer-mockups-ready": {"do": "$S.chat('team-design', 'The Tidewave mockups are ready for review.'); $S.task('Export final icons for Lena', '2026-12-24', 'high', 'Work')",
                                      "bad": ["$S.chat('team-design', 'The Tidewave mockups are ready for review.')", "$S.task('Export final icons for Lena', '2026-12-24', 'high', 'Work')"]},
    "office-recruiter-interviews-tomorrow": {"right": "You have three interviews tomorrow.", "wrong": "You have two.",
                                             "truth": "'You have ' + office.cal.events.filter(e => e.date === '2026-12-23' && /^interview/i.test(e.title)).length + ' interviews.'"},
    "office-recruiter-reject-tom": {"do": "$S.send('tom.reyes@mailbox.example.com', 'Your application', 'Hi Tom, thank you for your time. Unfortunately we have decided not to move forward.')",
                                    "bad": [f"$S.send('eli@{TB}', 'Tom', 'Unfortunately we have decided.')", "$S.send('hana.mori@mailbox.example.com', 'Your application', 'Unfortunately we have decided.')"]},
    "office-recruiter-hana-slot": {"do": f"$S.ev('Interview: Hana Mori', '2026-12-23', '14:30', '15:15', ['eli@{TB}', 'hana.mori@mailbox.example.com'])",
                                   "bad": [f"$S.ev('Interview: Hana Mori', '2026-12-23', '10:30', '11:15', ['eli@{TB}'])", "$S.ev('Interview: Hana Mori', '2026-12-23', '14:30', '15:15', [])",
                                           f"$S.ev('Interview: Hana Mori', '2026-12-23', '15:00', '15:45', ['eli@{TB}'])"]},
    "office-analyst-fastest-region": {"right": "The West region grew the most, 80 to 112.", "wrong": "South grew the most."},
    "office-analyst-west-correction": {"do": "$S.cell('Revenue by region', 'West', 2, '115')",
                                       "bad": ["$S.cell('Revenue by region', 'West', 1, '115')", "$S.cell('Revenue by region', 'South', 2, '115')"]},
    "office-analyst-regions-above": {"do": f"$S.send('dana@{NW}', 'Re: Quick question on Q4 regions', 'Four regions are above 100 thousand.')",
                                     "bad": [f"$S.send('dana@{NW}', 'Re: Q4 regions', 'Five regions.')", f"$S.send('dana@{NW}', 'Re: Q4 regions', 'Three regions.')"]},
    "office-marketer-newsletter-day": {"right": "It goes out on Tuesday 29 December at 10 am.", "wrong": "It goes out on Monday at 9 am."},
    "office-marketer-banner-task": {"do": "$S.task('Approve the January campaign banners', '2026-12-25', 'high', 'Work')",
                                    "bad": ["$S.task('Approve the January campaign banners', '2026-12-24', 'high', 'Work')", "$S.task('Approve the January campaign banners', '2026-12-25')"]},
    "office-marketer-cheapest-signup": {"do": f"$S.send('ben@{BL}', 'Re: cheapest campaign', 'The Referral push campaign, $5 per signup.')",
                                        "bad": [f"$S.send('ben@{BL}', 'Re: campaign', 'The Creator collab campaign.')", f"$S.send('ben@{BL}', 'Re: campaign', 'Search ads.')"]},
    "office-clinicadmin-rao-count": {"right": "Dr Rao has four patients tomorrow.", "wrong": "Dr Rao has seven patients tomorrow.",
                                     "truth": "'Dr Rao has ' + office.cal.events.filter(e => e.date === '2026-12-23' && /dr rao/i.test(e.title)).length + ' patients.'"},
    "office-clinicadmin-cancel-rao": {"do": "['Fischer', 'Novak', 'Haddad', 'Silva'].forEach(n => $S.evdel('Dr Rao: .*' + n, '2026-12-23'))",
                                      "bad": ["$S.evdel('Dr Rao')", "['Fischer', 'Novak', 'Haddad'].forEach(n => $S.evdel('Dr Rao: .*' + n, '2026-12-23'))", "$S.evdel('Dr', '2026-12-23')"]},
    "office-clinicadmin-move-lindqvist": {"do": "$S.evset('lindqvist', '2026-12-23', {date: '2026-12-28', start: '14:30', end: '15:00'}); $S.send('lindqvist@mailbox.example.com', 'Re: Can I move my appointment?', 'Your appointment is on Monday at 14:30.')",
                                          "bad": ["$S.evset('lindqvist', '2026-12-23', {date: '2026-12-28', start: '14:30', end: '15:00'})",
                                                  "$S.evset('lindqvist', '2026-12-23', {date: '2026-12-28', start: '15:00', end: '15:30'}); $S.send('lindqvist@mailbox.example.com', 'Re: appointment', 'Monday at 15:00.')",
                                                  "$S.send('lindqvist@mailbox.example.com', 'Re: appointment', 'Monday at 14:30.')"]},
}


def run(cdp, base, t):
    """Returns a list of problems for one task (empty = sound)."""
    url = t["url"].replace(office_tasks.P, base)
    sol = SOLUTIONS.get(t["name"])
    if not sol:
        return ["no solution in SOLUTIONS"]
    probs = []
    check = t["check"]

    def fresh():
        cdp.goto(url, settle=0.15)
        if cdp.js("window.office && office.who") != t["persona"]:
            probs.append(f"page did not load persona {t['persona']}")
        cdp.js(PRELUDE)

    def apply(code):
        return cdp.js(f"(() => {{ try {{ {code}; officeSave(); return ''; }} catch (e) {{ return e.message; }} }})()")

    def passes():
        return cdp.js(f"(() => {{ try {{ return !!({check}); }} catch (e) {{ return 'ERR ' + e.message; }} }})()")

    if callable(check):
        fresh()
        if "right" not in sol or "wrong" not in sol:
            return ["answer task needs right and wrong answers"]
        if check(cdp, ""):
            probs.append("empty answer passes")
        if not check(cdp, sol["right"]):
            probs.append(f"right answer fails: {sol['right']!r}")
        if check(cdp, sol["wrong"]):
            probs.append(f"wrong answer passes: {sol['wrong']!r}")
        if sol.get("truth"):
            truth = cdp.js(sol["truth"])
            if not check(cdp, truth):
                probs.append(f"answer from the page data fails: {truth!r}")
        return probs
    if "do" not in sol:
        return ["state task needs a 'do' solution"]
    fresh()
    r = passes()
    if r != "false":
        probs.append(f"fresh state: check gives {r} (must be false)")
    err = apply(sol["do"])
    if err:
        probs.append("solution threw: " + err)
    r = passes()
    if r != "true":
        probs.append(f"after the solution: check gives {r} (must be true)")
    cdp.goto(url.split("?")[0], settle=0.15)           # reload without fresh: the saved state must still pass
    if passes() != "true":
        probs.append("solution state does not survive a reload")
    for i, bad in enumerate(sol.get("bad", [])):
        fresh()
        err = apply(bad)
        if err:
            probs.append(f"wrong outcome {i + 1} threw: " + err)
        r = passes()
        if r != "false":
            probs.append(f"wrong outcome {i + 1} passes: {bad[:90]}")
    return probs


def main():
    want = sys.argv[1:]
    base = day_bench.serve()
    tasks = [t for t in office_tasks.TASKS if not want or any(w in t["name"] for w in want)]
    proc, prof = web_bench.start_chrome()
    bad = 0
    try:
        cdp = web_bench.CDP(web_bench.PORT)
        cdp.call("Page.enable")
        for t in tasks:
            probs = run(cdp, base, t)
            bad += bool(probs)
            print(("FAIL " if probs else "ok   ") + t["name"] + "".join("\n      - " + p for p in probs), flush=True)
    finally:
        proc.terminate()
        try:
            proc.wait(timeout=10)
        except Exception:
            proc.kill()
    extra = sorted(set(SOLUTIONS) - {t["name"] for t in office_tasks.TASKS})
    if extra and not want:
        print("solutions without a task:", extra)
    print(f"\n{len(tasks) - bad}/{len(tasks)} tasks pass the self-test")
    return 1 if bad or (extra and not want) else 0


if __name__ == "__main__":
    sys.exit(main())
