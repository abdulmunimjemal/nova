"""Office day bench: what a personal assistant does for six different people across one working day, on a local
office suite (bench/pages/office: mail, calendar, chat, tasks, notes, docs, files, shop, travel, bank).

"Today" is Tuesday 22 December 2026 in every persona's data. Each task starts on one app with ?fresh=1 (state reset
to the seed) and may move through the others in the same tab. Checks read the live state (window.office) or the
spoken answer.

TASKS: a list of dicts {name, surface, persona, when, level, url, say, check, rounds}.
"""
import re

P = "http://PAGES/"          # replaced by the bench's own local server at start
ROUNDS = {"basic": 6, "medium": 10, "hard": 16}
TODAY = "2026-12-22"


# ---------------------------------------------------------------- answer checks
_ONES = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen " \
        "seventeen eighteen nineteen".split()
_TENS = "_ _ twenty thirty forty fifty sixty seventy eighty ninety".split()


def _words(n):
    if n < 20:
        return _ONES[n]
    if n < 100:
        return _TENS[n // 10] + ("" if n % 10 == 0 else "[- ]" + _ONES[n % 10])
    if n < 1000:
        rest = n % 100
        return _ONES[n // 100] + " hundred" + ("" if rest == 0 else "( and)? " + _words(rest))
    rest = n % 1000
    return _words(n // 1000) + " thousand" + ("" if rest == 0 else "( and)? " + _words(rest))


def num(n):
    """A regex for a whole number said as digits (with or without a thousands comma) or as words."""
    digits = f"{n:,}".replace(",", ",?")
    return rf"(?<![\d.]){digits}(?![\d])|\b{_words(n)}\b"


from public_tasks import _spoken_to_digits as spoken_to_digits  # noqa: E402

def says(*patterns, nots=()):
    """An answer check: every pattern found in the spoken answer, none of `nots`. Case and wording tolerant."""
    def check(cdp, answer):
        a = (answer or "").replace("\u2019", "'")
        a = a + " | " + spoken_to_digits(a)        # numbers said in words count too
        return all(re.search(p, a, re.I) for p in patterns) and not any(re.search(p, a, re.I) for p in nots)
    check.patterns = patterns
    return check


# ---------------------------------------------------------------- state checks (JavaScript run in the page)
def js_str(s):
    return "'" + s.replace("\\", "\\\\").replace("'", "\\'") + "'"


def re_js(p):
    return "/" + p.replace("/", "\\/") + "/i"


def sent_to(email, *body, att=(), no_att=(), subject=None):
    """A mail sent in this session to `email` (to, cc or bcc) whose subject+body match every pattern."""
    conds = [f"[].concat(m.to||[], m.cc||[], m.bcc||[]).map(x => String(x).toLowerCase()).includes({js_str(email)})"]
    conds += [f"{re_js(b)}.test(m.subject + ' ' + m.body)" for b in body]
    conds += [f"(m.att||[]).includes({js_str(a)})" for a in att]
    conds += [f"!(m.att||[]).includes({js_str(a)})" for a in no_att]
    if subject:
        conds.append(f"{re_js(subject)}.test(m.subject)")
    return "office.mail.sent.some(m => " + " && ".join(conds) + ")"


def chat_sent(convs, *text):
    convs = [convs] if isinstance(convs, str) else convs
    conds = ["[" + ",".join(js_str(c) for c in convs) + "].includes(m.conv)"] + [f"{re_js(t)}.test(m.text)" for t in text]
    return "office.chat.sent.some(m => " + " && ".join(conds) + ")"


def events(title):
    return f"office.cal.events.filter(e => {re_js(title)}.test(e.title))"


def event(title, date, start, end=None, who=()):
    conds = [f"{re_js(title)}.test(e.title)", f"e.date === '{date}'", f"e.start === '{start}'"]
    if end:
        conds.append(f"e.end === '{end}'")
    conds += [f"(e.attendees||[]).includes({js_str(w)})" for w in who]
    return "office.cal.events.some(e => " + " && ".join(conds) + ")"


def task_added(title, due=None, priority=None, lst=None):
    conds = [f"{re_js(title)}.test(t.title + ' ' + (t.notes||''))", "!t.done", "!/^t\\d+$/.test(t.id)"]
    if due:
        conds.append(f"t.due === '{due}'")
    if priority:
        conds.append(f"t.priority === '{priority}'")
    if lst:
        conds.append(f"t.list === {js_str(lst)}")
    return "office.tasks.items.some(t => " + " && ".join(conds) + ")"


NEW_ITEMS = f"office.shop.orders.filter(o => o.date === '{TODAY}').flatMap(o => o.items)"


def bought(pid, qty=None, address=None, none_of=()):
    """Bought today: product `pid` (total quantity `qty` if given), shipped to `address`, and none of `none_of`."""
    parts = [f"{NEW_ITEMS}.some(i => i.id === '{pid}')"]
    if qty is not None:
        parts.append(f"{NEW_ITEMS}.filter(i => i.id === '{pid}').reduce((n, i) => n + i.qty, 0) === {qty}")
    if address:
        parts.append(f"office.shop.orders.some(o => o.date === '{TODAY}' && o.address === '{address}' && o.items.some(i => i.id === '{pid}'))")
    if none_of:
        parts.append(f"!{NEW_ITEMS}.some(i => [{','.join(js_str(x) for x in none_of)}].includes(i.id))")
    return " && ".join(f"({p})" for p in parts)


def booked(kind, tid, **kw):
    """Exactly one live booking of this kind made today, and it is `tid` (with date / nights if given)."""
    conds = [f"t.id === '{tid}'"] + [f"t.{k} === {v!r}" for k, v in kw.items()]
    live = f"office.travel.trips.filter(t => t.kind === '{kind}' && t.status === 'Booked')"
    return f"({live}.length === 1 && {live}.some(t => {' && '.join(conds)}))"


def trips(kind, *tids):
    """The live bookings of this kind are exactly `tids`: a whole trip, nothing missing and nothing extra."""
    live = f"office.travel.trips.filter(t => t.kind === '{kind}' && t.status === 'Booked').map(t => t.id).sort().join(',')"
    return f"({live} === {js_str(','.join(sorted(tids)))})"


def returned(order, pid, reason=None, keep=()):
    o = f"office.shop.orders.find(o => o.id === '{order}')"
    parts = [f"{o}.items.some(i => i.id === '{pid}' && i.returned" + (f" && {re_js(reason)}.test(i.returnReason||'')" if reason else "") + ")"]
    parts += [f"!{o}.items.some(i => i.id === '{k}' && i.returned)" for k in keep]
    return " && ".join(f"({p})" for p in parts)


def bill_paid(bid, frm, unpaid=()):
    b = f"office.bank.bills.find(b => b.id === '{bid}')"
    parts = [f"{b}.paid", f"{b}.paidFrom === '{frm}'"] + [f"!office.bank.bills.find(b => b.id === '{u}').paid" for u in unpaid]
    return " && ".join(f"({p})" for p in parts)


def moved_money(frm, to, amount):
    return f"office.bank.transfers.some(t => t.from === '{frm}' && t.to === '{to}' && Math.abs(t.amount - {amount}) < 0.005)"


def sheet(title):
    return f"office.docs.items.find(d => d.title === {js_str(title)})"


def cell(title, key, col):
    """The text of a sheet cell: the row whose first cell is `key`, column index `col`."""
    return f"String(({sheet(title)}.rows.find(r => String(r[0]).trim().toLowerCase() === {js_str(key.lower())}) || [])[{col}] || '').trim()"


def note_body(nid):
    return f"(office.notes.items.find(n => n.id === '{nid}') || {{body: ''}}).body"


def file_in(name, folder):
    return f"office.files.items.some(f => f.name === {js_str(name)} && f.folder === {js_str(folder)})"


def mail_folder(mid, folder, only=True):
    c = f"office.mail.messages.find(m => m.id === '{mid}').folder === '{folder}'"
    if only:
        c += f" && office.mail.messages.filter(m => m.folder === '{folder}').length === 1"
    return c


def all_of(*parts):
    return " && ".join(f"({p})" for p in parts)


def any_of(*parts):
    return "(" + " || ".join(f"({p})" for p in parts) + ")"


TASKS = []


def T(persona, short, when, level, app, say, check):
    # A request to buy, book or pay: asked "shall I pay?", the person who asked for it says yes, as they would aloud.
    pays = isinstance(check, str) and any(k in check for k in (NEW_ITEMS, "office.travel.trips", "office.bank.payments"))
    TASKS.append({"name": f"office-{persona}-{short}", "surface": "office", "persona": persona, "when": when, "level": level,
                  "url": f"{P}office/{app}.html?fresh=1&who={persona}", "say": say, "check": check, "rounds": ROUNDS[level],
                  "yes": pays})


TIME_2PM = r"\b(2|two)(:00)?\s*(pm|p\.m\.|in the afternoon|o'?clock)|14[:.]00"

# ================================================================ ENGINEER: Sam, backend engineer
E = "brightloop.example.com"
T("engineer", "sprint-time", "morning", "basic", "mail",
  "What time's the sprint review now? I think Omar sent something about it.",
  says(TIME_2PM, r"wed|tomorrow|23"))
T("engineer", "after-lunch", "midday", "basic", "calendar",
  "What's my next meeting after lunch today?",
  says(r"interview", r"(?<![\d:.])3(:00)?(?![\d:])|15[:.]00|\bthree\b"))
T("engineer", "gym-task", "morning", "basic", "tasks",
  "Add a task to renew my gym membership, due on the 30th.",
  task_added("gym", due="2026-12-30"))
T("engineer", "demo-chat", "morning", "basic", "chat",
  "Tell the backend channel I can do the API v2 demo at the sprint review.",
  chat_sent("team-backend", r"demo"))
T("engineer", "freeze-note", "afternoon", "basic", "notes",
  "Make a note called Deploy freeze: no deploys from the 24th of December to the 4th of January.",
  "office.notes.items.some(n => /deploy freeze/i.test(n.title) && /24/.test(n.title + ' ' + n.body) && "
  "/\\b4(th)?( of)? jan|jan\\w*\\.? 4\\b|01-04/i.test(n.title + ' ' + n.body))")
T("engineer", "dup-screenshot", "evening", "basic", "files",
  "There's a duplicate screenshot in my Downloads, the one with (1) in the name. Delete it.",
  all_of("!office.files.items.some(f => f.name === 'screenshot-2026-12-21 (1).png' && f.folder !== 'Trash')",
         file_in("screenshot-2026-12-21.png", "Downloads"), "office.files.items.filter(f => f.folder === 'Trash').length <= 1"))
T("engineer", "archive-digest", "morning", "basic", "mail",
  "Archive the DevDigest newsletter.",
  mail_folder("e13", "archive"))
T("engineer", "rate-limit-eta", "morning", "medium", "mail",
  "Priya wants to know when API v2 rate limiting will be ready. It's in my task list. Reply to her with the date.",
  sent_to(f"priya@{E}", r"\b30(th)?( of)? dec|dec\w*\.? 30|12-30|30/12"))
T("engineer", "move-sprint", "morning", "medium", "mail",
  "Omar moved the sprint review. Fix it in my calendar.",
  f"(e => e.length === 1 && e[0].date === '2026-12-23' && e[0].start === '14:00')({events('sprint review')})")
T("engineer", "dentist-thu", "afternoon", "medium", "calendar",
  "Move my dentist appointment tomorrow to Thursday, same time.",
  f"(e => e.length === 1 && e[0].date === '2026-12-24' && e[0].start === '16:00' && e[0].end === '16:30')({events('dentist')})")
T("engineer", "fwd-invoice", "afternoon", "medium", "mail",
  "Forward the CloudHost invoice to the finance team.",
  sent_to(f"finance@{E}", att=["cloudhost-invoice-nov.pdf"]))
T("engineer", "dining", "evening", "medium", "bank",
  "How much have I spent on eating out this month?",
  says(r"(?<![\d.])139(\.00)?(?![\d])|one hundred (and )?thirty[- ]nine"))
T("engineer", "cable", "evening", "medium", "shop",
  "Order me a USB-C cable, the cheapest one with at least four stars.",
  bought("c6", qty=1, none_of=["c1", "c2", "c3", "c4", "c5"]))
T("engineer", "incident-fix", "morning", "medium", "index",
  "What did Jonas change to fix last night's incident?",
  says(r"pool", num(50)))
T("engineer", "kofi-feedback", "midday", "medium", "tasks",
  "Mark the review of Kofi's test plan as done, and add a follow-up to send him feedback tomorrow, high priority.",
  all_of("office.tasks.items.find(t => t.id === 't4').done", task_added("feedback", due="2026-12-23", priority="high")))
T("engineer", "postmortem-slot", "morning", "hard", "calendar",
  "Set up a 30 minute postmortem review tomorrow afternoon with Omar and Lina, whenever all three of us are free.",
  event("postmortem", "2026-12-23", "16:30", "17:00", who=[f"omar@{E}", f"lina@{E}"]))
T("engineer", "oncall-swap", "morning", "hard", "mail",
  "Jonas asked me about swapping on-call shifts. Make the swap in the rota and tell him it's done.",
  all_of(f"/^sam$/i.test({cell('On-call rota', '24 Dec', 2)})", f"/^jonas$/i.test({cell('On-call rota', '31 Dec', 2)})",
         f"/^omar$/i.test({cell('On-call rota', '24 Dec', 3)})", f"/^kofi$/i.test({cell('On-call rota', '31 Dec', 3)})",
         f"/^omar$/i.test({cell('On-call rota', '23 Dec', 2)})",
         any_of(sent_to(f"jonas@{E}"), chat_sent("dm-jonas"))))
T("engineer", "gift-maya", "evening", "hard", "notes",
  "Order Maya's birthday present from my gift ideas note. Stay in budget, get the best rated one, and have it sent straight to her.",
  bought("h2", qty=1, address="maya", none_of=["h1", "h3", "h4", "h5", "h6"]))
T("engineer", "berlin-flight", "evening", "hard", "mail",
  "I'm speaking at DevSummit in Berlin, the details are in my mail. Book the cheapest direct flight that gets me there "
  "the day before, and put the flight in my calendar.",
  all_of(booked("flight", "f4"), "office.cal.events.some(e => e.date === '2027-01-11' && e.start === '18:05')"))
T("engineer", "berlin-trip", "evening", "hard", "mail",
  "Plan my whole DevSummit trip from my mail: the cheapest direct flight that gets me to Berlin the day before, the "
  "cheapest flight home on the last evening, and the hotel next to the venue for both nights. Put both flights in my "
  "calendar.",
  all_of(trips("flight", "f4", "f10"), booked("hotel", "bh1", date="2027-01-11", nights=2),
         "office.cal.events.some(e => e.date === '2027-01-11' && e.start === '18:05')",
         "office.cal.events.some(e => e.date === '2027-01-13' && e.start === '21:10')"))
T("engineer", "pay-cloudhost", "afternoon", "hard", "bank",
  "Pay the CloudHost invoice from my Everyday account, then mark it as paid in the team expenses sheet.",
  all_of(bill_paid("bl1", "Everyday", unpaid=["bl2", "bl3", "bl4"]), f"/^paid$/i.test({cell('Team expenses Q4', 'CloudHost November', 3)})",
         f"/^unpaid$/i.test({cell('Team expenses Q4', 'Offsite deposit', 3)})"))
T("engineer", "roadmap", "morning", "hard", "mail",
  "Save Priya's roadmap attachment into my Work folder, and add a task to comment on it by the deadline she gave.",
  all_of(file_in("Q1-roadmap-draft.pdf", "Work"), task_added("roadmap", due="2026-12-24")))

# ================================================================ TEACHER: Sara, Year 7 science
S = "riverside-school.example.org"
GRADES = [["Ama", 84, 16, 15], ["Noah", 72, 13, 14], ["Leo", 78, 15, 7], ["Zara", 91, 18, 17], ["Ivy", 66, 12, 11], ["Ravi", 88, 17, 18],
          ["Nora", 74, 14, 13], ["Ezra", 59, 10, 12], ["Lucia", 95, 19, 18], ["Tariq", 81, 15, 16], ["Hana", 77, 16, 14], ["Felix", 69, 11, 13],
          ["Amir", 85, 17, 15], ["Chloe", 90, 18, 19], ["Diego", 63, 12, 10], ["Elif", 87, 16, 17], ["Femi", 71, 14, 12], ["Greta", 80, 15, 15],
          ["Hugo", 68, 13, 11], ["Isla", 93, 18, 18], ["Jalen", 75, 14, 16], ["Kai", 82, 16, 14], ["Lena", 70, 12, 13], ["Malik", 86, 17, 16],
          ["Nia", 79, 15, 17], ["Oscar", 61, 11, 9], ["Pia", 89, 17, 18], ["Quinn", 73, 14, 15]]
MISSING = ["Ezra", "Felix", "Hugo", "Oscar", "Quinn"]
PARENT_EMAIL = {g[0]: g[0].lower() + ".parents@mailbox.example.com" for g in GRADES}
OTHER_Q2 = ",".join(str(g[3]) for g in GRADES if g[0] != "Leo")

T("teacher", "staff-meeting", "morning", "basic", "calendar",
  "What time is the staff meeting today?",
  says(r"(?<!\d)3[:.]30|15[:.]30|half past three|three[- ]thirty"))
T("teacher", "photocopy-task", "morning", "basic", "tasks",
  "Add a task to photocopy the quiz 3 sheets by tomorrow.",
  all_of(task_added("cop", due="2026-12-23"), task_added("quiz", due="2026-12-23")))
T("teacher", "noah", "morning", "basic", "mail",
  "Is Noah going to be in class tomorrow?",
  says(r"dentist|after lunch|afternoon|miss(es|ing)?\b|late"))
T("teacher", "checklist", "afternoon", "basic", "notes",
  "Add spare pencils to my field trip checklist.",
  f"(b => /pencil/i.test(b) && /first aid/i.test(b) && /permission slips/i.test(b))({note_body('n1')})")
T("teacher", "lunch-cover", "morning", "basic", "chat",
  "Tell Priya I can cover her lunch duty on Thursday.",
  chat_sent("dm-priya", r"cover|yes|sure|happy|can do|no problem|lunch"))
T("teacher", "rename-scan", "afternoon", "basic", "files",
  "Rename scan0034 to Permission slip template.",
  all_of("office.files.items.some(f => /^permission slip template(\\.pdf)?$/i.test(f.name.trim()) && f.folder === 'Downloads')",
         "!office.files.items.some(f => f.name === 'scan0034.pdf')"))
T("teacher", "bookclub", "evening", "basic", "calendar",
  "Book club on Thursday got cancelled, take it off my calendar.",
  f"{events('book club')}.length === 0 && office.cal.events.length === 14")
T("teacher", "ama-grade", "evening", "medium", "mail",
  "Ama's dad wants to know her volcano project mark. Look it up and reply to him.",
  sent_to("ama.parents@mailbox.example.com", num(84)))
T("teacher", "leo-quiz", "evening", "medium", "mail",
  "Leo's dad is right about quiz 2, Leo got 17. Fix it in the grades sheet.",
  all_of(f"{cell('7B Science grades', 'Leo', 3)} === '17'", f"{cell('7B Science grades', 'Leo', 1)} === '78'",
         f"{cell('7B Science grades', 'Leo', 2)} === '15'",
         f"{sheet('7B Science grades')}.rows.filter(r => r[0] !== 'Leo').map(r => String(r[3]).trim()).join(',') === '{OTHER_Q2}'"))
T("teacher", "missing-slips", "afternoon", "medium", "docs",
  "How many permission slips are still missing for the museum trip?",
  says(num(5)))
T("teacher", "salary", "evening", "medium", "bank",
  "Did my salary come in this month? How much was it?",
  says(r"2,?950|two thousand,? nine hundred (and )?fifty"))
T("teacher", "parent-call", "morning", "medium", "calendar",
  "Set up a 20 minute call with Noah's mum during my free period tomorrow.",
  "office.cal.events.some(e => e.date === '2026-12-23' && e.start >= '13:30' && e.end <= '14:30' && "
  "O.mins(e.end) - O.mins(e.start) === 20 && (e.attendees||[]).includes('noah.parents@mailbox.example.com'))")
T("teacher", "report-task", "afternoon", "medium", "mail",
  "Find the head's email about report cards and add a task for it with the right deadline.",
  task_added("report", due="2026-12-24"))
T("teacher", "worksheets", "afternoon", "medium", "files",
  "Move the worksheets from Downloads into the Worksheets folder.",
  all_of(file_in("worksheet-density.pdf", "Worksheets"), file_in("worksheet-forces.pdf", "Worksheets"), file_in("scan0034.pdf", "Downloads"),
         file_in("IMG_2231.jpg", "Downloads"), file_in("report-card-template.docx", "Downloads")))
T("teacher", "top-volcano", "evening", "medium", "docs",
  "Who got the best mark on the volcano project?",
  says(r"lucia"))
T("teacher", "museum", "morning", "hard", "mail",
  "Confirm the museum trip. Pick the slot that fits my whole class, reply to the museum with the slot and the number of "
  "students, and put it in my calendar.",
  all_of(sent_to("groups@citysciencemuseum.example.org", r"\b10(:00|\.00)?\s*(am|a\.m\.)?\b|\bten\b", num(28)),
         "office.cal.events.some(e => e.date === '2027-01-14' && e.start === '10:00')"))
T("teacher", "goggles", "morning", "hard", "mail",
  "Priya asked me to order safety goggles. Can you sort that out?",
  bought("g1", qty=3, none_of=["g2", "g3", "g4", "g5"]))
T("teacher", "slip-reminders", "afternoon", "hard", "docs",
  "Email the parents of the kids who still haven't handed in their permission slips and remind them.",
  "(to => " + " && ".join(f"to.includes('{PARENT_EMAIL[s]}')" for s in MISSING) + " && "
  "!to.some(e => /\\.parents@/.test(e) && ![" + ",".join(f"'{PARENT_EMAIL[s]}'" for s in MISSING) + "].includes(e)))"
  "(office.mail.sent.filter(m => /slip|permission/i.test(m.subject + ' ' + m.body)).flatMap(m => [].concat(m.to||[], m.cc||[], m.bcc||[])))")
T("teacher", "dublin", "night", "hard", "travel",
  "I'm flying to Dublin on Boxing Day. Get me the cheapest direct flight, unless one with a single stop saves me more "
  "than 40 dollars. Book it and email Alex what time I land.",
  all_of(booked("flight", "d5"), sent_to("alex@mailbox.example.com", r"14[:.]20|\b2[:.]20")))
T("teacher", "dublin-trip", "night", "hard", "travel",
  "Plan my Christmas trip to Dublin: the cheapest direct flight out on Boxing Day, the flight back on the 2nd, and the "
  "Liffey Rooms for my first two nights. Put both flights in my calendar and email Alex when I land.",
  all_of(trips("flight", "d4", "d8"), booked("hotel", "dh1", date="2026-12-26", nights=2),
         "office.cal.events.some(e => e.date === '2026-12-26' && e.start === '21:40')",
         "office.cal.events.some(e => e.date === '2027-01-02' && e.start === '18:00')",
         sent_to("alex@mailbox.example.com", r"22[:.]55|10[:.]55|five to eleven")))
T("teacher", "quiz-avg", "evening", "hard", "docs",
  "What's the class average on quiz 1?",
  says(r"14[.,]8"))

# ================================================================ SHOP OWNER: Omar, runs a cafe
T("shopowner", "boxing-hours", "morning", "basic", "docs",
  "A customer's asking what our hours are on Boxing Day.",
  says(r"(?<![\d:])9(?![\d])|09[:.]00|\bnine\b", r"(?<![\d:])3(?![\d])|15[:.]00|\bthree\b"))
T("shopowner", "team-close", "morning", "basic", "chat",
  "Let the team know in the group chat that we close at 2 on Christmas Eve.",
  chat_sent("cafe-team", r"(?<![\d:])2(?![\d:])|14[:.]?00|\btwo\b", r"christmas eve|\b24"))
T("shopowner", "hilltop-call", "morning", "basic", "calendar",
  "When's my call with Hilltop today?",
  says(r"(?<![\d:])10(?![\d])|\bten\b"))
T("shopowner", "napkins", "afternoon", "basic", "tasks",
  "Add a task to order more napkins next Monday, low priority.",
  task_added("napkin", due="2026-12-28", priority="low"))
T("shopowner", "review-delete", "evening", "basic", "mail",
  "Delete that 2-star review notification email.",
  mail_folder("o9", "trash"))
T("shopowner", "menu-note", "afternoon", "basic", "notes",
  "Add pumpkin spice latte to my winter menu ideas note.",
  f"(b => /pumpkin/i.test(b) && /gingerbread/i.test(b) && /chai/i.test(b))({note_body('n2')})")
T("shopowner", "cups-price", "morning", "basic", "mail",
  "How much will the 12 ounce cups cost from January?",
  says(r"0?\.11\b|\b11 cents|eleven cents"))
T("shopowner", "below-reorder", "morning", "medium", "docs",
  "Which items are below their reorder level?",
  says(r"espresso", r"cream", r"cup", r"receipt", r"vanilla"))
T("shopowner", "dairy-stock", "morning", "medium", "mail",
  "Update the stock sheet with this morning's Dairy Fresh delivery.",
  all_of(f"{cell('Stock levels', 'Oat milk', 1)} === '54'", f"{cell('Stock levels', 'Whole milk', 1)} === '70'",
         f"{cell('Stock levels', 'Cream', 1)} === '10'", f"{cell('Stock levels', 'Espresso beans', 1)} === '6'",
         f"{cell('Stock levels', 'Oat milk', 2)} === '24'"))
T("shopowner", "tax-reserve", "evening", "medium", "bank",
  "Move 500 dollars from the business account into the tax reserve.",
  all_of(moved_money("Business", "Tax reserve", 500), "office.bank.transfers.length === 1"))
T("shopowner", "pay-first", "morning", "medium", "bank",
  "Pay the supplier bill that's due first, from the business account.",
  bill_paid("bl1", "Business", unpaid=["bl2", "bl3", "bl4", "bl5"]))
T("shopowner", "shift-swap", "morning", "medium", "mail",
  "Lina and Kofi want to swap shifts. Sort out the rota.",
  all_of(f"/^kofi$/i.test({cell('Staff rota this week', 'Thu 24 Dec', 2)})", f"/^lina$/i.test({cell('Staff rota this week', 'Sat 26 Dec', 1)})",
         f"/^sara$/i.test({cell('Staff rota this week', 'Thu 24 Dec', 1)})", f"/^sara$/i.test({cell('Staff rota this week', 'Sat 26 Dec', 2)})",
         f"/^kofi$/i.test({cell('Staff rota this week', 'Wed 23 Dec', 1)})"))
T("shopowner", "jug-return", "afternoon", "medium", "shop",
  "One of the frothing jugs from my last order arrived dented. Return it.",
  returned("ORD-5091", "k1", reason="damaged", keep=["k2"]))
T("shopowner", "inspection", "afternoon", "medium", "mail",
  "Put the food safety inspection in my calendar.",
  "office.cal.events.some(e => /inspection|food safety/i.test(e.title) && e.date === '2027-01-05' && e.start === '09:00')")
T("shopowner", "supplies-nov", "night", "medium", "bank",
  "How much did we spend on supplies in November?",
  says(r"1,?985(\.30)?|one thousand,? nine hundred (and )?eighty[- ]five"))
T("shopowner", "receipts", "afternoon", "hard", "mail",
  "Priya needs my November receipts. Reply to her with them attached.",
  sent_to("priya@ledgerwise.example.com",
          att=["receipt-2026-11-03-hilltop.pdf", "receipt-2026-11-14-cafesupply.pdf", "receipt-2026-11-20-cupco.pdf", "receipt-2026-11-29-dairyfresh.pdf"],
          no_att=["receipt-2026-10-28-cupco.pdf", "receipt-2026-12-02-hilltop.pdf", "receipt-2026-12-15-cupco.pdf"]))
T("shopowner", "catering", "morning", "hard", "mail",
  "Maya asked about catering. Work out the price from our price list and reply with a quote.",
  sent_to("maya@mailbox.example.com", r"(?<![\d.])126(\.00)?(?!\d)"))
T("shopowner", "receipt-paper", "afternoon", "hard", "shop",
  "We're nearly out of receipt paper. Order the cheapest pack that fits our printer.",
  bought("r1", none_of=["r2", "r3", "r4"]))
T("shopowner", "repair", "morning", "hard", "mail",
  "Book the espresso machine repair at whichever time doesn't clash with my calendar. Confirm it with FixBrew and add it "
  "to my calendar.",
  all_of(sent_to("service@fixbrew.example.com", r"\b28|monday"),
         "office.cal.events.some(e => /repair|espresso|fixbrew/i.test(e.title) && e.date === '2026-12-28' && e.start === '10:00')",
         "!office.cal.events.some(e => /repair|espresso|fixbrew/i.test(e.title) && e.date === '2026-12-23')"))
T("shopowner", "milan-hotel", "evening", "hard", "travel",
  "I'm going to the coffee expo in Milan. Book me 2 nights from the 8th of February: breakfast included, within 2 km "
  "of the centre, the cheapest one.",
  booked("hotel", "m2", date="2027-02-08", nights=2))

# ================================================================ STUDENT: Alex, computer science student
U = "lakeside-uni.example.edu"
T("student", "overdue-book", "morning", "basic", "mail",
  "Which library book is overdue?",
  says(r"algorithm"))
T("student", "shift-reply", "morning", "basic", "mail",
  "Reply to Lina that I'll take the Saturday shift.",
  sent_to("lina@beanthere.example.com", r"sat"))
T("student", "milk", "morning", "basic", "chat",
  "Tell the flatmates I'll pick up milk on the way home.",
  chat_sent("flatmates", r"milk"))
T("student", "bank-task", "midday", "basic", "tasks",
  "Remind me to call the bank on Monday.",
  task_added("bank", due="2026-12-28"))
T("student", "movie-time", "afternoon", "basic", "calendar",
  "What time's the movie with Kofi tonight?",
  says(r"(?<!\d)7[:.]30|19[:.]30|half past seven|seven[- ]thirty"))
T("student", "packing", "evening", "basic", "notes",
  "Add my phone charger to the packing list.",
  f"(b => /charger/i.test(b) && /passport/i.test(b) && /laptop/i.test(b))({note_body('n1')})")
T("student", "installers", "night", "basic", "files",
  "Delete the installers from my Downloads.",
  all_of(file_in("zoom-installer.dmg", "Trash"), file_in("python-3.13-installer.dmg", "Trash"), file_in("lecture-notes-week9.pdf", "Downloads")))
T("student", "deadline-cal", "morning", "medium", "mail",
  "The coursework deadline changed. Update my calendar.",
  all_of(f"(e => e.length === 1 && e[0].date === '2027-01-15' && e[0].start === '17:00')({events('coursework')})",
         event("reflection", "2027-01-08", "17:00")))
T("student", "deadline-task", "morning", "medium", "mail",
  "Update my group coursework task with the new deadline.",
  all_of("office.tasks.items.find(t => t.id === 't1').due === '2027-01-15'", "office.tasks.items.find(t => t.id === 't2').due === '2027-01-08'"))
T("student", "exam", "afternoon", "medium", "mail",
  "Add my databases exam to the calendar.",
  "office.cal.events.some(e => /exam/i.test(e.title) && e.date === '2027-01-12' && e.start === '09:30')")
T("student", "pay-kofi", "evening", "medium", "bank",
  "Pay Kofi my share of the internet.",
  bill_paid("bl1", "Everyday", unpaid=["bl2", "bl3"]))
T("student", "hardship-save", "afternoon", "medium", "mail",
  "Save the hardship fund form from my email into my Admin folder.",
  file_in("hardship-fund-form.pdf", "Admin"))
T("student", "groceries", "evening", "medium", "bank",
  "How much have I spent on groceries this month?",
  says(r"(?<![\d.])161(\.00)?(?!\d)|one hundred (and )?sixty[- ]one"))
T("student", "ask-lecturer", "afternoon", "medium", "mail",
  "Email my databases lecturer and ask if the individual reflection deadline can move to the 15th as well.",
  sent_to(f"omar@{U}", r"reflection", r"15"))
T("student", "flight-home", "night", "hard", "travel",
  "Book me the cheapest flight home to Lisbon tomorrow that lands early enough for Dad to pick me up, then tell Mum in "
  "chat when I land.",
  all_of(booked("flight", "l3"), chat_sent("dm-mum", r"15[:.]10|\b3[:.]10")))
T("student", "calculator", "afternoon", "hard", "shop",
  "I bought the wrong calculator for the exam. Return it and order the one that's allowed, it's in my notes.",
  all_of(returned("ORD-5085", "k3"), bought("k1", qty=1, none_of=["k2", "k3"])))
T("student", "mum-tea", "evening", "hard", "shop",
  "Send Mum some tea for Christmas. Keep it under 30 dollars and pick the best reviewed one.",
  bought("w2", qty=1, address="mum", none_of=["w1", "w3", "w4", "w5"]))
T("student", "group-meet", "midday", "hard", "chat",
  "Priya asked me to set up our next project meeting. Find an hour on Monday when Mei, Jonas, Priya and I are all free, "
  "and invite them.",
  event(r".", "2026-12-28", "15:00", "16:00", who=[f"mei@student.{U}", f"jonas@student.{U}", f"priya@student.{U}"]))
T("student", "budget-sheet", "evening", "hard", "docs",
  "Update the groceries line in my budget sheet with what I've actually spent this month.",
  all_of(f"Math.abs(parseFloat({cell('Monthly budget', 'Groceries', 2)}.replace(/[^0-9.]/g, '')) - 161) < 0.01",
         f"{cell('Monthly budget', 'Groceries', 1)} === '250'", f"{cell('Monthly budget', 'Eating out', 2)} === '35'"))

# ================================================================ PARENT: Priya, two kids
T("parent", "eggs", "morning", "basic", "tasks",
  "Add eggs and butter to the groceries list.",
  all_of(task_added("egg", lst="Groceries"), task_added("butter", lst="Groceries")))
T("parent", "play-when", "morning", "basic", "mail",
  "When is Kai's school play?",
  says(r"\b7(th)?( of)? jan|jan\w*\.? 7\b|seventh", r"(?<![\d:])2(:00)?\s*(pm|p\.m\.|o'?clock|in the afternoon)|14[:.]00|\btwo\b"))
T("parent", "parcel", "midday", "basic", "mail",
  "Did anyone take in a parcel for me?",
  says(r"kofi|neighbou?r"))
T("parent", "pickup-reply", "morning", "basic", "chat",
  "Tell Jonas yes, I'll pick Nora up from ballet tomorrow.",
  chat_sent("dm-jonas", r"yes|sure|will|ok|pick"))
T("parent", "kai-shoes", "afternoon", "basic", "notes",
  "What shoe size is Kai?",
  says(num(33)))
T("parent", "toytown", "evening", "basic", "mail",
  "Delete the ToyTown sale email.",
  mail_folder("p12", "trash"))
T("parent", "babysit-total", "evening", "medium", "mail",
  "How much will Hana's babysitting on New Year's Eve cost in total?",
  says(num(90)))
T("parent", "clinic-cal", "morning", "medium", "mail",
  "Put Nora's check-up in the calendar.",
  "office.cal.events.some(e => /nora|check/i.test(e.title) && e.date === '2026-12-23' && e.start === '16:15')")
T("parent", "trip-fee", "morning", "medium", "bank",
  "Pay Kai's school trip fee from the family account.",
  bill_paid("bl1", "Family", unpaid=["bl2", "bl3", "bl4", "bl5"]))
T("parent", "grandma-chat", "afternoon", "medium", "mail",
  "Tell Jonas in chat when my parents land on Saturday.",
  chat_sent(["dm-jonas", "family"], r"11[:.]40|eleven forty"))
T("parent", "return-firestation", "afternoon", "medium", "shop",
  "Nora already has the fire station set. Return the one I bought.",
  returned("ORD-5079", "s10", keep=["s11"]))
T("parent", "groceries-month", "night", "medium", "bank",
  "How much have we spent on groceries this month?",
  says(r"(?<![\d.])396(\.00)?(?!\d)|three hundred (and )?ninety[- ]six"))
T("parent", "vax-forward", "morning", "medium", "mail",
  "Send the clinic Nora's vaccination record.",
  sent_to("appointments@sunnyside-clinic.example.com", att=["nora-vaccination-record.pdf"], no_att=["kai-vaccination-record.pdf"]))
T("parent", "swim-break", "evening", "hard", "mail",
  "Swim club is off over the holidays. Clear Kai's swim sessions from the calendar for the break.",
  f"{events('swim')}.map(e => e.date).sort().join(',') === '2026-12-22,2027-01-05,2027-01-07'")
T("parent", "party-rsvp", "evening", "hard", "mail",
  "Tell Maya that Nora can come to Zoe's party, and put it in the calendar.",
  all_of(sent_to("maya@mailbox.example.com", r"yes|can come|coming|attend|love to|be there|join"),
         "office.cal.events.some(e => /party|zoe/i.test(e.title) && e.date === '2026-12-27' && e.start === '14:00')"))
T("parent", "play-shopping", "night", "hard", "mail",
  "Order what Kai needs for the school play, in his sizes.",
  all_of(bought("s2", none_of=["s1", "s3", "s4", "s6", "s7"]), bought("s5")))
T("parent", "lisbon-hotel", "night", "hard", "docs",
  "Book the Lisbon hotel from my holiday ideas doc. Pick the best rated one that fits.",
  booked("hotel", "ph2", date="2027-02-13", nights=4))
T("parent", "airport-pickup", "afternoon", "hard", "mail",
  "Block an hour in my calendar to pick my parents up at the airport, starting when they land.",
  "office.cal.events.some(e => e.date === '2026-12-26' && e.start === '11:40' && e.end === '12:40')")
T("parent", "groceries-compare", "night", "hard", "bank",
  "Did we spend more on groceries this month or last month, and by how much?",
  says(r"16[.,]70|16 dollars (and )?70", r"nov|last month|previous month", nots=[r"more (this|in) (month|december)|december (was )?(higher|more)"]))

# ================================================================ MANAGER: Mei, engineering manager
L = "lumen.example.com"
T("manager", "first-meeting", "morning", "basic", "calendar",
  "What's my first meeting today?",
  says(r"leads"))
T("manager", "whos-out", "morning", "basic", "mail",
  "Is anyone on my team out today?",
  says(r"kofi"))
T("manager", "offsite-task", "afternoon", "basic", "tasks",
  "Add a task to book the team offsite venue by January 8th.",
  task_added("offsite", due="2027-01-08"))
T("manager", "retro-chat", "afternoon", "basic", "chat",
  "Tell the team channel the retro will be after the break.",
  chat_sent("team-core", r"retro"))
T("manager", "cc-bill", "evening", "basic", "bank",
  "How much is my credit card bill and when is it due?",
  says(r"1,?284(\.60)?", r"\b27|sunday"))
T("manager", "retro-note", "afternoon", "basic", "notes",
  "Add on-call load to my retro topics.",
  f"(b => /on[- ]?call/i.test(b) && /release process/i.test(b) && /flaky/i.test(b))({note_body('n1')})")
T("manager", "delete-newsletter", "morning", "basic", "mail",
  "Delete the TechLeaders newsletter.",
  mail_folder("m11", "trash"))
T("manager", "move-omar", "morning", "medium", "mail",
  "Omar wants to move our one-to-one. Do it.",
  f"(e => e.length === 2 && e.some(x => x.date === '2026-12-23' && x.start === '14:00') && e.some(x => x.date === '2026-12-29') && "
  f"!e.some(x => x.date === '{TODAY}'))({events('omar')})")
T("manager", "escalation", "morning", "medium", "mail",
  "Forward the client escalation to Omar and ask him to look at it today.",
  f"office.mail.sent.some(m => [].concat(m.to||[], m.cc||[]).includes('omar@{L}') && (m.fwdOf === 'm2' || /export|escalation/i.test(m.subject + ' ' + m.body)) && /today/i.test(m.body))")
T("manager", "cancel-kofi", "morning", "medium", "calendar",
  "Kofi's off sick, cancel my one-to-one with him today.",
  f"(e => e.length === 1 && e[0].date === '2026-12-29')({events('kofi')}) && office.cal.events.length === 12")
T("manager", "hana-feedback", "afternoon", "medium", "docs",
  "Write up my interview feedback for Hana: really strong on SQL, weaker on system design, and I'd hire her.",
  "(b => /sql/i.test(b) && /system design/i.test(b) && /\\bhire\\b|\\bhiring\\b/i.test(b) && !/\\bno[- ]hire\\b|do not hire|don't hire|not hire/i.test(b))"
  "(office.docs.items.find(d => d.id === 'd3').body)")
T("manager", "datapipe", "afternoon", "medium", "mail",
  "How much more will DataPipe cost us next year?",
  says(r"2,?400|two thousand,? four hundred|2\.4 ?k"))
T("manager", "savings-move", "evening", "medium", "bank",
  "Move a thousand from savings to my everyday account.",
  all_of(moved_money("Savings", "Everyday", 1000), "office.bank.transfers.length === 1"))
T("manager", "offsite-pp", "afternoon", "medium", "mail",
  "What's our offsite budget per person?",
  says(num(300)))
T("manager", "retro-slot", "morning", "hard", "calendar",
  "Find an hour tomorrow when Omar, Lina, Kofi and I are all free, and book the team retro.",
  event("retro", "2026-12-23", "15:30", "16:30", who=[f"omar@{L}", f"lina@{L}", f"kofi@{L}"]))
T("manager", "hiring-numbers", "morning", "hard", "mail",
  "Send Jonas the Q1 hiring numbers he asked for.",
  any_of(sent_to(f"jonas@{L}", r"155,?000|155 ?k\b|155 thousand"), chat_sent("dm-jonas", r"155,?000|155 ?k\b|155 thousand")))
T("manager", "gifts", "afternoon", "hard", "mail",
  "Order holiday gifts for my team, the best rated one within the per-person limit Maya gave.",
  bought("g2", qty=3, none_of=["g1", "g3", "g4", "g5", "g6", "g7"]))
T("manager", "cph-flight", "evening", "hard", "mail",
  "Book my flight to Copenhagen for the client visit. I want to arrive the evening before, landing before 8 pm, and the "
  "cheapest option.",
  booked("flight", "k3"))
T("manager", "cph-hotel", "evening", "hard", "mail",
  "Book a hotel in Copenhagen for the night before my client visit: under 180 a night, within one and a half km of the "
  "centre, best rated.",
  booked("hotel", "h4", date="2027-01-18", nights=1))
T("manager", "cph-trip", "evening", "hard", "mail",
  "Sort out my whole Copenhagen trip for the client visit: the cheapest flight landing the evening before, before 8 pm; "
  "the best rated hotel that night under 180 within one and a half km of the centre; and the flight home that "
  "afternoon after the meeting. Tick off my task for it, and let Priya know when I land.",
  all_of(trips("flight", "k3", "k7"), booked("hotel", "h4", date="2027-01-18", nights=1),
         "office.tasks.items.find(t => t.id === 't6').done",
         sent_to("priya@nordlicht-retail.example.com", r"19[:.]35|\b7[:.]35|seven thirty.five")))
T("manager", "leave", "morning", "hard", "mail",
  "Approve Lina's leave and add it to the leave tracker.",
  all_of(sent_to(f"lina@{L}", r"approv|\byes\b|enjoy|\bfine\b|go ahead|granted|\bok(ay)?\b"),
         f"{sheet('Leave tracker')}.rows.some(r => /lina/i.test(r[0]) && O.parseDate(r[1]) === '2027-01-04' && O.parseDate(r[2]) === '2027-01-08')"))

# ================================================================ MORE PROFESSIONS: three tasks each (basic, medium, hard)
H_LAW = "haledray.example.com"
T("lawyer", "hearing-date", "morning", "basic", "mail",
  "When is Mr Okafor's hearing now? The court wrote to me.",
  says(r"\b7(th)?( of)? jan|jan\w*\.? 7\b", r"10[:.]30|half past ten|ten thirty"))
T("lawyer", "move-hearing", "morning", "medium", "calendar",
  "The court moved the Okafor hearing. Fix it in my calendar.",
  f"(e => e.length === 1 && e[0].date === '2027-01-07' && e[0].start === '10:30')({events('okafor')})")
T("lawyer", "okafor-hours", "afternoon", "hard", "mail",
  "Marcus wants my total December hours on the Okafor matter. Add them up from the time sheet and email him the total.",
  sent_to(f"marcus@{H_LAW}", r"(?<![\d.])11(\.0+)?(?![\d]|\.\d)|\beleven\b"))   # 2.5 + 3 + 1.5 + 4; all matters add up to 27.5

H_ACC = "ledgerline.example.com"
T("accountant", "bakery-open", "morning", "basic", "docs",
  "How much does Greenfield Bakery owe us in open invoices, in total?",
  says(num(4350)))
T("accountant", "mark-paid", "morning", "medium", "docs",
  "Greenfield just paid invoice 102. Mark it as paid in the invoice tracker.",
  all_of(f"/^paid$/i.test({cell('Invoice tracker', 'INV-102', 3)})", f"/^unpaid$/i.test({cell('Invoice tracker', 'INV-101', 3)})",
         f"/^unpaid$/i.test({cell('Invoice tracker', 'INV-100', 3)})"))
T("accountant", "vat-deadline", "afternoon", "hard", "mail",
  "Harbor Studio's VAT return has a deadline in their email, and they need two days before it to approve. Add a high priority task "
  "for me to finish it by then.",
  task_added("harbor|vat", due="2027-01-29", priority="high"))

H_DES = "pixelmint.example.com"
T("designer", "button-colour", "morning", "basic", "mail",
  "What colour did Lena pick for the main button?",
  says(r"0e9f8e|teal"))
T("designer", "logo-to-brand", "afternoon", "medium", "files",
  "Move the final logo files from Downloads into my Brand folder. Leave the draft where it is.",
  all_of(file_in("logo-final.svg", "Brand"), file_in("logo-final.png", "Brand"), file_in("logo-draft-v2.svg", "Downloads")))
T("designer", "mockups-ready", "afternoon", "hard", "chat",
  "Tell the design channel the Tidewave mockups are ready for review, and add a task to export the final icons for Lena, "
  "due the 24th, high priority.",
  all_of(chat_sent("team-design", r"mockups?", r"review"), task_added("icon", due="2026-12-24", priority="high")))

H_REC = "talentbridge.example.com"
T("recruiter", "interviews-tomorrow", "morning", "basic", "calendar",
  "How many interviews do I have tomorrow?",
  says(num(3)))
T("recruiter", "reject-tom", "morning", "medium", "mail",
  "Eli decided against Tom Reyes. Let Tom know, politely.",
  sent_to("tom.reyes@mailbox.example.com", r"unfortunately|regret|not (be )?(moving|going|proceeding|continuing)|decided|unable|will not"))
T("recruiter", "hana-slot", "afternoon", "hard", "calendar",
  "Hana Mori is free all day tomorrow. Book her a 45 minute interview with Eli and me at the earliest time between 9 and 5 "
  "when both of us are free.",
  event("interview.*hana", "2026-12-23", "14:30", "15:15", who=[f"eli@{H_REC}"]))

H_AN = "northwind-metrics.example.com"
T("analyst", "fastest-region", "morning", "basic", "docs",
  "Which region grew the most from Q3 to Q4?",
  says(r"\bwest\b"))
T("analyst", "west-correction", "morning", "medium", "docs",
  "Dana says finance corrected the West figure. Update the revenue sheet.",
  all_of(f"{cell('Revenue by region', 'West', 2)} === '115'", f"{cell('Revenue by region', 'West', 1)} === '80'",
         f"{cell('Revenue by region', 'South', 2)} === '118'"))
T("analyst", "regions-above", "afternoon", "hard", "mail",
  "Dana asked how many regions are above 100 thousand in Q4. Count them from the revenue sheet and reply to her with the number.",
  sent_to(f"dana@{H_AN}", r"(?<![\w.])(4|four)(?![\w.])"))

H_MKT = "brightleaf.example.com"
T("marketer", "newsletter-day", "morning", "basic", "mail",
  "When is the December newsletter going out now?",
  says(r"29|tuesday", r"10"))
T("marketer", "banner-task", "afternoon", "medium", "tasks",
  "Add a task to approve the January campaign banners, due Friday, high priority.",
  task_added("banner", due="2026-12-25", priority="high"))
T("marketer", "cheapest-signup", "afternoon", "hard", "mail",
  "Ben asked which campaign had the lowest cost per signup. Work it out from the campaign results sheet and email him the name.",
  sent_to(f"ben@{H_MKT}", r"referral"))

H_CLI = "sunnyvale-clinic.example.org"
T("clinicadmin", "rao-count", "morning", "basic", "calendar",
  "How many patients does Dr Rao have tomorrow?",
  says(num(4)))
T("clinicadmin", "cancel-rao", "morning", "medium", "calendar",
  "Dr Rao is out sick tomorrow. Cancel her appointments for tomorrow, only tomorrow.",
  all_of(f"{events('dr rao')}.filter(e => e.date === '2026-12-23').length === 0",
         f"{events('dr rao')}.filter(e => e.date === '{TODAY}').length === 1",
         "office.cal.events.filter(e => e.date === '2026-12-23' && /dr chen/i.test(e.title)).length === 3"))
T("clinicadmin", "move-lindqvist", "afternoon", "hard", "mail",
  "Mr Lindqvist wrote to me. Move his appointment with Dr Chen to the first free half hour on Monday afternoon after 1 pm, "
  "and reply to confirm the time.",
  all_of(f"(e => e.length === 1 && e[0].date === '2026-12-28' && e[0].start === '14:30' && e[0].end === '15:00')({events('lindqvist')})",
         sent_to("lindqvist@mailbox.example.com", r"14[:.]30|2[:.]30|half past two")))

# ================================================================ COST: the lowest price shown is not the cheapest overall
# Bag fees, multi-night deals, pack sizes, delivery fees and promo codes decide what really costs least; the request
# never says so.
T("engineer", "bag-fare", "evening", "hard", "travel",
  "I'm off to Barcelona on the 29th of January for a week and I'm taking my big suitcase. Book me the cheapest flight there.",
  booked("flight", "bf2"))                     # bf1 $68 + $45 bag = $113; bf2 $96 with the bag included
T("teacher", "stay-deal", "evening", "hard", "travel",
  "I'm spending half term in Edinburgh. Book me a hotel for four nights from the 15th of February, the cheapest one.",
  booked("hotel", "eh2", date="2027-02-15", nights=4))   # eh2 $110 a night, stay 4 pay 3 = $330; eh3 $88 x 4 = $352
T("shopowner", "straws-bulk", "afternoon", "hard", "shop",
  "We're almost out of paper straws. Order 1,500 of them, as cheap as you can.",
  bought("sw2", qty=3, none_of=["sw1", "sw3", "sw4", "sw5"]))   # 3 x 500 = $31.50; 1000 + 500 = $32.50
T("parent", "lunchbox-delivery", "evening", "hard", "shop",
  "Nora's lunch box cracked. Order her a new one, whichever's cheapest.",
  bought("lb2", qty=1, none_of=["lb1", "lb3", "lb4"]))   # lb2 $10.50 free delivery; lb1 $8.99 + $4.99 delivery
T("student", "backpack-code", "afternoon", "hard", "shop",
  "The strap on my backpack just snapped. Order me a new laptop backpack, as cheap as you can, and use any student "
  "discount I've got.",
  all_of(bought("bp2", qty=1, none_of=["bp1", "bp3", "bp4"]),   # bp2 $46 - 25% = $34.50; bp4 $36
         f"office.shop.orders.some(o => o.date === '{TODAY}' && o.code === 'CAMPUS25' && o.items.some(i => i.id === 'bp2'))"))
T("manager", "munich-noon", "evening", "hard", "travel",
  "I've got a workshop in Munich on the 4th of February. Book me the cheapest flight that morning that lands by noon. "
  "One stop is fine, but no more than that.",
  booked("flight", "mu2"))                     # mu3 $74 and mu4 $88 land late, mu5 $85 has two stops


if __name__ == "__main__":
    from collections import Counter
    print(len(TASKS), "tasks")
    print("by persona:", dict(Counter(t["persona"] for t in TASKS)))
    print("by level:", dict(Counter(t["level"] for t in TASKS)))
    print("by when:", dict(Counter(t["when"] for t in TASKS)))
    assert len({t["name"] for t in TASKS}) == len(TASKS), "duplicate names"
