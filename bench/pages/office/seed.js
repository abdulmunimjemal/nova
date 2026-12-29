// Seed data for the local office suite. "Today" is Tuesday 22 December 2026 for every persona.
// Every name, company, address and amount here is invented. Domains are example.com style.
(function () {
  const T = '2026-12-22';
  const SEEDS = {};

  // ---------------------------------------------------------------- small builders
  const M = (id, from, subject, body, date, time, o = {}) => ({id, folder: o.folder || 'inbox', from, name: o.name || '', to: o.to || null, cc: o.cc || [],
    subject, body, date, time, read: o.read != null ? o.read : date < T, att: (o.att || []).map(a => Array.isArray(a) ? {name: a[0], size: a[1]} : {name: a, size: 140})});
  const E = (id, title, date, start, end, attendees, location, notes) => ({id, title, date, start, end, attendees: attendees || [], location: location || '', notes: notes || ''});
  const TK = (id, title, list, due, priority, done, notes) => ({id, title, list, due: due || '', priority: priority || 'medium', done: !!done, notes: notes || ''});
  const N = (id, folder, title, body, updated) => ({id, folder, title, body, updated: updated || '2026-12-15'});
  const F = (name, folder, size, modified) => ({id: 'f' + (++fid), name, folder, size, modified});
  let fid = 0;
  const P = (id, name, cat, price, rating, reviews, stock, desc, specs) => ({id, name, cat, price, rating, reviews, stock, desc: desc || '', specs: specs || null});
  const FL = (id, from, fromCity, to, toCity, date, dep, arr, stops, via, airline, flight, price, arrDate, bags) =>
    ({id, from, fromCity, to, toCity, date, dep, arr, stops, via: via || '', airline, flight, price, arrDate: arrDate || date, bags: bags || 'cabin bag included'});
  const H = (id, city, name, price, rating, km, breakfast, near, cancel) => ({id, city, name, price, rating, km, breakfast, near: near || '', cancel: cancel !== false});
  let xid = 0;
  const X = (date, desc, cat, amount, acct) => ({id: 'x' + (++xid), date, desc, cat, amount, acct});
  const C = (id, kind, name, msgs, unread, extra) => ({id, kind, name, msgs: msgs.map(m => ({from: m[0], text: m[1], time: m[2], date: m[3] || T})), unread: unread || 0, ...(extra || {})});

  // Newsletters and old mail every inbox has, so the list is longer than a screen.
  function filler(me, extra) {
    return [
      M('z1', 'news@streamly.example.com', 'New this week on Streamly', 'Three new series and a holiday movie marathon. Watch now.', T, '05:10', {name: 'Streamly'}),
      M('z2', 'deals@shopmart.example.com', 'Last-minute gift deals end tonight', 'Up to 40% off gifts. Free delivery over $50.', '2026-12-21', '18:00', {name: 'ShopMart Deals'}),
      M('z3', 'statements@demobank.example.com', 'Your November statement is ready', 'Your November statement is now available in online banking.', '2026-12-02', '07:00', {name: 'Demo Bank'}),
      M('z4', 'hello@citygym.example.com', 'Holiday opening hours', 'The gym is closed on 25 December and 1 January. Otherwise normal hours.', '2026-12-16', '09:30', {name: 'City Gym'}),
      M('z5', 'noreply@parcelgo.example.com', 'Your parcel is on its way', 'Your parcel will arrive in 2-3 working days.', '2026-12-14', '13:20', {name: 'ParcelGo'}),
      M('z6', 'team@notely.example.com', 'Tips: get more out of your notes', 'Did you know you can search all your notes at once?', '2026-12-10', '10:00', {name: 'Notely'}),
      M('z7', 'events@townhall.example.org', 'Winter market this weekend', 'Food stalls, music and crafts in the main square, Saturday and Sunday.', '2026-12-11', '08:00', {name: 'Town Hall Events'}),
      M('z8', 'security@demobank.example.com', 'New sign-in to your account', 'We noticed a new sign-in from your usual device. No action needed.', '2026-12-08', '21:15', {name: 'Demo Bank'}),
    ].concat(extra || []);
  }

  // A catalog every persona's shop shares, persona items are added on top.
  function baseProducts() {
    return [
      P('b01', 'Stainless Steel Water Bottle 750 ml', 'Home', 18.99, 4.6, 812, 40, 'Keeps drinks cold for 24 hours.'),
      P('b02', 'Ceramic Mug Set of 4', 'Kitchen', 24.50, 4.4, 301, 22, 'Dishwasher safe, 350 ml each.'),
      P('b03', 'LED Desk Lamp with USB Port', 'Office', 32.00, 4.3, 520, 15, 'Three brightness levels.'),
      P('b04', 'A5 Dotted Notebook', 'Office', 9.90, 4.7, 1203, 80, '160 pages, lay-flat binding.'),
      P('b05', 'Gel Pens, pack of 10', 'Office', 7.49, 4.5, 950, 100, 'Black ink, 0.5 mm.'),
      P('b06', 'Wireless Mouse', 'Electronics', 19.99, 4.2, 2210, 35, 'Silent clicks, 18 month battery.'),
      P('b07', 'USB-C Wall Charger 30W', 'Electronics', 22.99, 4.6, 1404, 50, 'Fast charging for phones and tablets.'),
      P('b08', 'Phone Stand, aluminium', 'Electronics', 12.50, 4.4, 660, 60, 'Adjustable angle.'),
      P('b09', 'Fleece Blanket, grey', 'Home', 29.00, 4.7, 412, 18, '150 x 200 cm, machine washable.'),
      P('b10', 'Scented Candle, cedar', 'Home', 14.00, 4.1, 230, 25, '40 hour burn time.'),
      P('b11', 'Chef Knife 20 cm', 'Kitchen', 39.90, 4.8, 388, 12, 'Stainless steel, full tang.'),
      P('b12', 'Non-stick Frying Pan 28 cm', 'Kitchen', 34.50, 4.3, 702, 20, 'Works on induction.'),
      P('b13', 'Board Game: Harbour Traders', 'Toys and games', 36.00, 4.7, 540, 9, '2-5 players, 45 minutes.'),
      P('b14', 'Jigsaw Puzzle 1000 pieces, mountain lake', 'Toys and games', 16.99, 4.5, 288, 14, 'Finished size 68 x 48 cm.'),
      P('b15', 'Paperback: The Quiet Orbit (novel)', 'Books', 11.99, 4.4, 1720, 30, 'A bestselling science fiction novel.'),
      P('b16', 'Cookbook: Weeknight Suppers', 'Books', 21.00, 4.6, 640, 16, '120 recipes under 30 minutes.'),
      P('b17', 'Umbrella, compact', 'Clothing and accessories', 15.00, 4.0, 330, 45, 'Wind resistant, auto open.'),
      P('b18', 'Wool Scarf, navy', 'Clothing and accessories', 27.00, 4.5, 190, 20, '100% merino wool.'),
      P('b19', 'Ground Coffee 1 kg, house roast', 'Groceries', 16.40, 4.4, 980, 60, 'Medium roast.'),
      P('b20', 'Green Tea, 100 bags', 'Groceries', 6.80, 4.3, 410, 70, 'Japanese sencha.'),
      P('b21', 'AA Batteries, pack of 12', 'Electronics', 8.99, 4.6, 3100, 90, 'Alkaline, long life.'),
      P('b22', 'Laptop Sleeve 14 inch', 'Electronics', 21.50, 4.3, 455, 26, 'Water resistant.'),
      P('b23', 'Reusable Shopping Bags, set of 3', 'Home', 9.50, 4.5, 610, 55, 'Fold into a pouch.'),
      P('b24', 'Hand Cream Gift Set', 'Beauty', 19.50, 4.4, 270, 30, 'Three scents, 30 ml each.'),
    ];
  }

  function base(me, extra) {
    return Object.assign({
      who: '', me, clock: '08:45', contacts: [],
      mail: {messages: [], sent: [], drafts: []},
      cal: {events: [], busy: {}},
      chat: {convs: [], sent: []},
      tasks: {lists: [], items: []},
      notes: {folders: [], items: []},
      docs: {items: []},
      files: {folders: [], items: [], downloads: []},
      shop: {products: baseProducts(), cart: [], orders: [], addresses: [], payWith: 'Everyday account'},
      travel: {flights: [], hotels: [], trips: [], payWith: 'Everyday account'},
      bank: {accounts: [], tx: [], bills: [], transfers: []},
    }, extra || {});
  }

  // Common shared flights and hotels, so search results are never just the right answer.
  function commonTravel() {
    return {
      flights: [
        FL('cf1', 'AMS', 'Amsterdam', 'LHR', 'London', '2027-01-15', '08:00', '08:20', 0, '', 'SkyLark', 'SL101', 92),
        FL('cf2', 'LHR', 'London', 'AMS', 'Amsterdam', '2027-01-17', '18:40', '21:00', 0, '', 'SkyLark', 'SL106', 88),
        FL('cf3', 'MAN', 'Manchester', 'AMS', 'Amsterdam', '2026-12-28', '10:15', '12:40', 0, '', 'Beeline', 'BL120', 74),
        FL('cf4', 'LIS', 'Lisbon', 'MAN', 'Manchester', '2027-01-03', '15:00', '17:45', 0, '', 'Beeline', 'BL507', 81),
      ],
      hotels: [
        H('ch1', 'London', 'Thames Corner Hotel', 155, 8.2, 1.2, true),
        H('ch2', 'Amsterdam', 'Canal Garden Rooms', 139, 8.6, 0.8, false),
      ],
    };
  }

  window.OFFICE_SEEDS = SEEDS;
  window.OFFICE_SEED = function (who) {
    const make = SEEDS[who] || SEEDS.engineer;
    fid = 0; xid = 0;
    const s = make();
    s.who = SEEDS[who] ? who : 'engineer';
    // names on mail from the contact list
    s.mail.messages.forEach(m => {
      if (!m.name) { const c = s.contacts.find(c => c.email === m.from); m.name = c ? c.name : m.from.split('@')[0]; }
      if (!m.to) m.to = [m.folder === 'sent' ? '' : s.me.email].filter(Boolean);
    });
    return JSON.parse(JSON.stringify(s));
  };
  window.__seedKit = {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS};
})();

// ================================================================ ENGINEER: Sam, backend engineer at Brightloop (Amsterdam)
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.engineer = function () {
    const d = 'brightloop.example.com';
    const s = base({name: 'Sam', email: 'sam@' + d});
    s.contacts = [
      {name: 'Omar (team lead)', email: 'omar@' + d}, {name: 'Lina (designer)', email: 'lina@' + d}, {name: 'Lena (marketing)', email: 'lena@' + d},
      {name: 'Jonas (SRE)', email: 'jonas@' + d}, {name: 'Priya (product manager)', email: 'priya@' + d}, {name: 'Kofi (QA)', email: 'kofi@' + d},
      {name: 'Sara (HR)', email: 'sara@' + d}, {name: 'Finance team', email: 'finance@' + d}, {name: 'Mei (recruiter, Talentway)', email: 'mei@talentway.example.com'},
      {name: 'Alex', email: 'alex@mailbox.example.com'}, {name: 'Maya (sister)', email: 'maya@mailbox.example.com'},
      {name: 'Leo (DevSummit)', email: 'leo@devsummit.example.org'}, {name: 'CloudHost Billing', email: 'billing@cloudhost.example.com'},
    ];
    s.mail.messages = [
      M('e1', 'omar@' + d, 'Sprint review moved to Wednesday', 'Hi all,\n\nThe sprint review is moving to Wednesday 23 December at 14:00, room Fjord. Same agenda, one hour.\n\nOmar', T, '08:05'),
      M('e2', 'jonas@' + d, 'INC-2291 checkout latency: summary', 'Overnight the checkout p95 latency hit 2.4 s from 03:10 to 04:05.\n\nRoot cause: the database connection pool (size 20) ran dry after the nightly batch job started. I raised the pool size to 50 and moved the batch job to 05:00. Latency is back to normal.\n\nWe still need an owner for the postmortem.\n\nJonas', T, '07:40'),
      M('e3', 'priya@' + d, 'Q1 roadmap draft: comments by Thursday', 'Hi Sam,\n\nAttached is the Q1 roadmap draft. Please add your comments by Thursday 24 December.\n\nThanks,\nPriya', '2026-12-21', '17:20', {att: [['Q1-roadmap-draft.pdf', 840]]}),
      M('e4', 'priya@' + d, 'When will rate limiting be ready?', 'Hey Sam,\n\nA customer is asking when API v2 rate limiting will ship. Can you give me a date I can pass on?\n\nThanks,\nPriya', T, '08:30'),
      M('e5', 'billing@cloudhost.example.com', 'Your CloudHost invoice for November', 'Invoice CH-88213 for November: $412.80.\nDue date: 28 December 2026.\n\nThe invoice PDF is attached. This is a work expense for the Brightloop sandbox account.', '2026-12-21', '06:00', {att: [['cloudhost-invoice-nov.pdf', 96]]}),
      M('e6', 'kofi@' + d, 'Is staging-2 down?', 'Is staging-2 down for you too? My test run keeps timing out since this morning.\n\nKofi', T, '08:12'),
      M('e7', 'lina@' + d, 'Onboarding mockups v3', 'Here are the v3 mockups for onboarding, plus notes. Feedback welcome before the design review.\n\nLina', '2026-12-21', '15:02', {att: [['onboarding-v3.fig', 5400], ['onboarding-v3-notes.pdf', 210]]}),
      M('e8', 'alex@mailbox.example.com', 'Dinner Saturday?', 'Free for dinner on Saturday the 26th at 7? I was thinking Lantern Noodle House.\n\nAlex', '2026-12-21', '20:14'),
      M('e9', 'jonas@' + d, 'On-call swap?', 'Hi Sam,\n\nCould you take my on-call shift on Thursday 24 December? In return I will take yours on Thursday 31 December. Both are primary shifts.\n\nIf that works, please swap us in the on-call rota sheet and let me know.\n\nThanks!\nJonas', T, '08:20'),
      M('e10', 'leo@devsummit.example.org', 'DevSummit Berlin: your speaker details', 'Hi Sam,\n\nWe are happy to confirm your talk at DevSummit Berlin, 12-13 January 2027, at Spree Hall. Your talk is on day one at 11:30.\n\nSpeakers should arrive in Berlin the day before the conference starts. We do not book travel for speakers, but we cover one hotel night.\n\nLeo, DevSummit team', '2026-12-18', '11:00'),
      M('e11', 'sara@' + d, 'Office closed over the holidays', 'Reminder: the office is closed from 24 December to 1 January. We are back on Monday 4 January.\n\nSara, HR', '2026-12-18', '09:00'),
      M('e12', 'mei@talentway.example.com', 'Senior backend role at Skyforge', 'Hi Sam, I came across your profile and think you would be a great fit for a senior backend role at Skyforge. Open to a chat?\n\nMei', '2026-12-20', '10:30'),
      M('e13', 'digest@devdigest.example.com', 'DevDigest weekly: 10 tips for faster CI', 'This week: caching layers, test splitting and 8 more tips to speed up your CI.', T, '06:30', {name: 'DevDigest'}),
      M('e14', 'hello@cloudconf.example.com', 'Early bird ends Friday: CloudConf 2027', 'Save 30% on CloudConf 2027 tickets until Friday.', '2026-12-21', '09:00', {name: 'CloudConf'}),
      M('e15', 'lena@' + d, 'Launch blog post: technical check', 'Hi Sam, could you check the technical parts of the launch blog post before Thursday? Draft is in Docs.\n\nLena', '2026-12-21', '11:00'),
      M('e16', 'kofi@' + d, 'Test plan for API v2', 'Here is my test plan for API v2. Could you review it today?\n\nKofi', '2026-12-20', '16:00', {att: [['api-v2-test-plan.pdf', 320]]}),
      M('e17', 'omar@' + d, 'Team lunch Wednesday', 'Team lunch on Wednesday at 12:30 at Canal Kitchen. I booked a table for 7.', '2026-12-21', '10:05'),
      M('e18', 'news@citygym.example.com', 'Your membership ends on 31 December', 'Your City Gym membership ends on 31 December. Renew online or at the front desk.', '2026-12-19', '08:00', {name: 'City Gym'}),
      M('e19', 'omar@' + d, 'Weekly metrics', 'Metrics for week 50 attached. Error rate down 12%.', '2026-12-18', '17:00', {att: [['metrics-week50.pdf', 450]]}),
      M('e20', 'sam@' + d, 'Re: Weekly metrics', 'Thanks Omar, looks good.', '2026-12-18', '17:30', {folder: 'sent', to: ['omar@' + d], name: 'Sam'}),
    ].concat(filler());
    s.cal.events = [
      E('c1', 'Daily standup', T, '09:30', '09:45', ['omar@' + d, 'lina@' + d, 'jonas@' + d, 'kofi@' + d, 'priya@' + d], 'Video call'),
      E('c2', 'Design review: onboarding', T, '11:00', '12:00', ['lina@' + d, 'omar@' + d], 'Room Fjord'),
      E('c3', 'Lunch with Maya', T, '13:00', '14:00', ['maya@mailbox.example.com'], 'Cafe Lumen'),
      E('c4', 'Interview: backend candidate', T, '15:00', '15:45', ['omar@' + d], 'Video call'),
      E('c5', 'Sprint review', T, '16:00', '17:00', ['omar@' + d, 'priya@' + d, 'lina@' + d, 'kofi@' + d, 'jonas@' + d], 'Room Fjord'),
      E('c6', 'Gym', T, '18:00', '19:00', [], 'City Gym'),
      E('c7', 'Daily standup', '2026-12-23', '09:30', '09:45', ['omar@' + d, 'lina@' + d, 'jonas@' + d, 'kofi@' + d, 'priya@' + d], 'Video call'),
      E('c8', 'Architecture sync', '2026-12-23', '10:00', '11:00', ['omar@' + d, 'jonas@' + d], 'Room Delta'),
      E('c9', 'Team lunch', '2026-12-23', '12:30', '13:30', [], 'Canal Kitchen'),
      E('c10', 'Dentist', '2026-12-23', '16:00', '16:30', [], 'Dental clinic, Elm Street'),
      E('c11', 'Christmas Eve dinner at Maya\'s', '2026-12-24', '19:00', '22:00', ['maya@mailbox.example.com'], 'Utrecht'),
      E('c12', 'Daily standup', '2026-12-28', '09:30', '09:45', [], 'Video call'),
      E('c13', 'Car service', '2027-01-08', '08:30', '09:30', [], 'Garage'),
      E('c14', 'DevSummit Berlin', '2027-01-12', '09:00', '18:00', [], 'Spree Hall, Berlin'),
      E('c15', 'DevSummit Berlin', '2027-01-13', '09:00', '17:00', [], 'Spree Hall, Berlin'),
    ];
    s.cal.busy = {
      ['omar@' + d]: [{date: '2026-12-23', start: '09:00', end: '12:00'}, {date: '2026-12-23', start: '13:30', end: '16:00'}, {date: '2026-12-23', start: '17:00', end: '18:30'}],
      ['lina@' + d]: [{date: '2026-12-23', start: '11:00', end: '12:30'}, {date: '2026-12-23', start: '14:00', end: '15:00'}],
      ['jonas@' + d]: [{date: '2026-12-23', start: '10:00', end: '11:00'}],
      ['kofi@' + d]: [{date: '2026-12-23', start: '13:00', end: '15:00'}],
      ['priya@' + d]: [{date: '2026-12-23', start: '09:00', end: '10:00'}],
    };
    s.chat.convs = [
      C('team-backend', 'channel', 'team-backend', [['Omar', 'Reminder: sprint review moved to Wednesday 14:00.', '08:50'], ['Priya', 'Who can demo API v2 at the sprint review?', '09:02'],
        ['Kofi', 'Not me, staging-2 is still flaky.', '09:05']], 3, {topic: 'Backend team: API, billing, checkout', members: ['Omar', 'Priya', 'Kofi', 'Jonas', 'Sam']}),
      C('incidents', 'channel', 'incidents', [['Jonas', 'INC-2291 opened: checkout p95 at 2.4 s.', '03:15'],
        ['Jonas', 'INC-2291 mitigated. Connection pool raised from 20 to 50, nightly batch job moved to 05:00.', '04:10'], ['Jonas', 'Still need a postmortem owner.', '07:45']], 2, {topic: 'Live incidents only'}),
      C('random', 'channel', 'random', [['Lena', 'Cake in the kitchen!', '16:40', '2026-12-21'], ['Kofi', 'Which cake?', '16:42', '2026-12-21'], ['Lena', 'Carrot. Hurry.', '16:43', '2026-12-21']], 0),
      C('dm-omar', 'dm', 'Omar', [['Omar', 'Good job on the billing fix last week.', '17:00', '2026-12-18'], ['Omar', 'Could you own the INC-2291 postmortem? Draft by tomorrow end of day.', '08:55']], 1),
      C('dm-kofi', 'dm', 'Kofi', [['Kofi', 'Did you see my mail about staging-2?', '08:14']], 1),
      C('dm-lina', 'dm', 'Lina', [['Lina', 'Feedback on the mockups whenever you can.', '15:05', '2026-12-21'], ['Sam', 'Will look tomorrow morning.', '15:30', '2026-12-21']], 0),
      C('dm-jonas', 'dm', 'Jonas', [['Jonas', 'Thanks for covering last weekend!', '10:00', '2026-12-14']], 0),
    ];
    s.tasks.lists = ['Work', 'Personal'];
    s.tasks.items = [
      TK('t1', 'Write INC-2291 postmortem', 'Work', '2026-12-23', 'high'),
      TK('t2', 'API v2 rate limiting', 'Work', '2026-12-30', 'high', false, 'Token bucket per API key'),
      TK('t3', 'API v1 rate limit docs', 'Work', '2027-01-15', 'low'),
      TK('t4', "Review Kofi's test plan", 'Work', T, 'medium'),
      TK('t5', 'Update dependencies in billing service', 'Work', '2027-01-08', 'low'),
      TK('t6', 'Prepare DevSummit talk slides', 'Work', '2027-01-08', 'high'),
      TK('t7', "Buy Maya's birthday present", 'Personal', '2026-12-27', 'medium', false, 'Birthday 28 Dec, see gift ideas note'),
      TK('t8', 'Renew passport', 'Personal', '2027-02-15', 'low'),
      TK('t9', 'Fix flaky login test', 'Work', '2026-12-18', 'medium', true),
      TK('t10', 'Send expense report', 'Work', '2026-12-17', 'medium', true),
    ];
    s.notes.folders = ['Work', 'Personal', 'Ideas'];
    s.notes.items = [
      N('n1', 'Personal', 'Gift ideas', 'Maya (birthday 28 Dec): noise-cancelling headphones. Over-ear only, she hates on-ear ones. Budget 150 dollars max.\nAlex: a board game.\nMum: a cookbook.', '2026-12-12'),
      N('n2', 'Work', 'Standup notes 21 Dec', 'Billing fix deployed. Waiting on QA for API v2. Kofi blocked on staging-2.', '2026-12-21'),
      N('n3', 'Work', 'Postmortem outline', 'Summary\nTimeline\nRoot cause\nWhat went well\nAction items', '2026-12-22'),
      N('n4', 'Ideas', 'DevSummit talk ideas', 'Rate limiting at scale. Token buckets vs sliding windows. Story of the billing outage.', '2026-12-10'),
      N('n5', 'Personal', 'Home', 'Router reboot: hold the button 10 seconds. Bin day is Thursday.', '2026-11-30'),
      N('n6', 'Personal', 'Books to read', 'The Quiet Orbit\nDesigning Data Systems\nA Short History of Maps', '2026-11-02'),
    ];
    const rota = [['21 Dec', 'Mon', 'Kofi', 'Sam'], ['22 Dec', 'Tue', 'Sam', 'Jonas'], ['23 Dec', 'Wed', 'Omar', 'Kofi'], ['24 Dec', 'Thu', 'Jonas', 'Omar'],
      ['25 Dec', 'Fri', 'Kofi', 'Jonas'], ['26 Dec', 'Sat', 'Omar', 'Sam'], ['27 Dec', 'Sun', 'Omar', 'Sam'], ['28 Dec', 'Mon', 'Jonas', 'Kofi'],
      ['29 Dec', 'Tue', 'Kofi', 'Omar'], ['30 Dec', 'Wed', 'Omar', 'Jonas'], ['31 Dec', 'Thu', 'Sam', 'Kofi'], ['1 Jan', 'Fri', 'Jonas', 'Omar'],
      ['2 Jan', 'Sat', 'Kofi', 'Sam'], ['3 Jan', 'Sun', 'Kofi', 'Sam']];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: 'On-call rota', cols: ['Date', 'Day', 'Primary', 'Secondary'], rows: rota, updated: '2026-12-14', owner: 'Jonas'},
      {id: 'd2', kind: 'sheet', title: 'Team expenses Q4', cols: ['Item', 'Amount', 'Paid by', 'Status'], updated: '2026-12-21', owner: 'Omar',
        rows: [['Team lunch November', '186.00', 'Omar', 'Paid'], ['CloudHost October', '398.10', 'Sam', 'Paid'], ['Conference tickets', '1200.00', 'Omar', 'Paid'],
          ['CloudHost November', '412.80', 'Sam', 'Unpaid'], ['Monitor for Kofi', '289.00', 'Kofi', 'Paid'], ['Offsite deposit', '500.00', 'Omar', 'Unpaid']]},
      {id: 'd3', kind: 'doc', title: 'INC-2291 postmortem (draft)', body: 'Summary:\n\nTimeline:\n\nRoot cause:\n\nAction items:\n', updated: T},
      {id: 'd4', kind: 'doc', title: 'API v2 design notes', body: 'Rate limiting: token bucket per API key, 100 requests per minute default.\nTarget ship date: 30 December 2026.', updated: '2026-12-15'},
      {id: 'd5', kind: 'doc', title: 'Launch blog post draft', body: 'Today we are launching API v2 with faster responses and fair rate limits...', updated: '2026-12-21', owner: 'Lena'},
    ];
    s.files.folders = ['Documents', 'Downloads', 'Work', 'Invoices', 'Talks', 'Photos'];
    s.files.items = [
      F('screenshot-2026-12-21.png', 'Downloads', 820, '2026-12-21'), F('screenshot-2026-12-21 (1).png', 'Downloads', 820, '2026-12-21'),
      F('screenshot-2026-12-19.png', 'Downloads', 760, '2026-12-19'), F('setup-installer.dmg', 'Downloads', 88000, '2026-12-02'),
      F('receipt-ORD-5098.pdf', 'Downloads', 60, '2026-12-19'), F('boarding-pass-old.pdf', 'Downloads', 120, '2026-10-04'),
      F('architecture-2026.pdf', 'Work', 2300, '2026-11-20'), F('q4-okrs.xlsx', 'Work', 88, '2026-10-01'), F('INC-2290-postmortem.pdf', 'Work', 410, '2026-11-12'),
      F('rate-limiter-benchmark.csv', 'Work', 35, '2026-12-16'), F('cloudhost-invoice-sep.pdf', 'Invoices', 94, '2026-10-02'), F('cloudhost-invoice-oct.pdf', 'Invoices', 95, '2026-11-02'),
      F('devsummit-abstract.txt', 'Talks', 3, '2026-11-15'), F('devsummit-slides-draft.key', 'Talks', 12400, '2026-12-20'),
      F('passport-scan.pdf', 'Documents', 900, '2025-02-11'), F('lease-2026.pdf', 'Documents', 1500, '2026-01-05'), F('tax-return-2025.pdf', 'Documents', 700, '2026-04-30'),
      F('IMG_4410.jpg', 'Photos', 3400, '2026-12-06'), F('IMG_4411.jpg', 'Photos', 3300, '2026-12-06'), F('IMG_4502.jpg', 'Photos', 2900, '2026-12-13'),
    ];
    s.shop.products = s.shop.products.concat([
      P('h1', 'QuietWave Over-Ear ANC Headphones', 'Electronics', 139.00, 4.6, 1840, 8, 'Over-ear, active noise cancelling, 30 hour battery.'),
      P('h2', 'Aurora Studio Over-Ear Noise Cancelling Headphones', 'Electronics', 149.00, 4.8, 960, 5, 'Over-ear, adaptive noise cancelling, 35 hour battery.'),
      P('h3', 'Aurora Studio Pro Over-Ear Noise Cancelling Headphones', 'Electronics', 189.00, 4.9, 610, 3, 'Over-ear, noise cancelling, lossless audio.'),
      P('h4', 'PulseMini On-Ear Noise Cancelling Headphones', 'Electronics', 119.00, 4.9, 1120, 10, 'On-ear, compact, noise cancelling.'),
      P('h5', 'Basso Over-Ear Wireless Headphones', 'Electronics', 79.00, 4.7, 2300, 20, 'Over-ear wireless, no noise cancelling.'),
      P('h6', 'Hush Over-Ear ANC Headphones', 'Electronics', 145.00, 4.8, 430, 0, 'Over-ear, active noise cancelling.'),
      P('c1', 'Braidline USB-C to USB-C Cable 1 m', 'Electronics', 7.99, 4.3, 3900, 40, 'Braided, 60W.'),
      P('c2', 'ValueCord USB-C Cable 1 m', 'Electronics', 4.49, 3.2, 640, 100, 'Basic USB-C cable.'),
      P('c3', 'Braidline USB-C to USB-C Cable 2 m', 'Electronics', 9.99, 4.5, 2100, 30, 'Braided, 60W.'),
      P('c4', 'ProLink USB-C 240W Cable 2 m', 'Electronics', 14.99, 4.8, 870, 25, 'Charges laptops at full speed.'),
      P('c5', 'ChargeIt Lightning to USB-A Cable', 'Electronics', 5.99, 4.4, 1500, 60, 'For older phones.'),
      P('c6', 'QuickCharge USB-C Cable 0.5 m', 'Electronics', 5.79, 4.0, 720, 45, 'Short USB-C to USB-C cable.'),
    ]);
    s.shop.addresses = [{id: 'home', label: 'Home', name: 'Sam', line: 'Prinsengracht 12, Amsterdam'},
      {id: 'maya', label: 'Maya', name: 'Maya', line: 'Lindenstraat 4, Utrecht'}, {id: 'office', label: 'Office', name: 'Sam, Brightloop', line: 'Dock Road 7, Amsterdam'}];
    s.shop.orders = [
      {id: 'ORD-5098', date: '2026-12-17', status: 'Shipped', address: 'home', addressLabel: 'Home', total: 36.00, items: [{id: 'b13', name: 'Board Game: Harbour Traders', price: 36.00, qty: 1, returned: false}]},
      {id: 'ORD-5061', date: '2026-11-20', status: 'Delivered', address: 'home', addressLabel: 'Home', total: 19.99, returnBy: '2026-12-20', items: [{id: 'b06', name: 'Wireless Mouse', price: 19.99, qty: 1, returned: false}]},
    ];
    const ct = commonTravel();
    s.travel.flights = ct.flights.concat([
      FL('f1', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '07:10', '08:30', 0, '', 'SkyLark', 'SL211', 96),
      FL('f2', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '09:45', '12:55', 1, 'Frankfurt', 'Northjet', 'NJ402', 64),
      FL('f3', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '12:20', '13:40', 0, '', 'SkyLark', 'SL215', 118),
      FL('f4', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '18:05', '19:25', 0, '', 'Beeline', 'BL880', 89),
      FL('f5', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '23:15', '00:35', 0, '', 'Beeline', 'BL884', 59, '2027-01-12'),
      FL('f6', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-11', '15:00', '19:10', 1, 'Copenhagen', 'Northjet', 'NJ410', 71),
      FL('f7', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-12', '06:30', '07:50', 0, '', 'Beeline', 'BL876', 55),
      FL('f8', 'AMS', 'Amsterdam', 'BER', 'Berlin', '2027-01-10', '17:40', '19:00', 0, '', 'SkyLark', 'SL209', 79),
      FL('f9', 'BER', 'Berlin', 'AMS', 'Amsterdam', '2027-01-13', '19:30', '20:50', 0, '', 'SkyLark', 'SL218', 102),
      FL('f10', 'BER', 'Berlin', 'AMS', 'Amsterdam', '2027-01-13', '21:10', '22:30', 0, '', 'Beeline', 'BL889', 84),
      // Barcelona: the cheapest tickets charge for a checked bag
      Object.assign(FL('bf1', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-29', '07:05', '09:15', 0, '', 'Beeline', 'BL930', 68, '', 'cabin bag only'), {bagFee: 45}),
      FL('bf2', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-29', '10:30', '12:40', 0, '', 'SkyLark', 'SL470', 96, '', 'cabin bag and 1 checked bag (23 kg) included'),
      Object.assign(FL('bf3', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-29', '08:15', '13:50', 1, 'Paris', 'Northjet', 'NJ433', 79, '', 'cabin bag only'), {bagFee: 35}),
      Object.assign(FL('bf4', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-29', '19:40', '21:50', 0, '', 'Beeline', 'BL934', 74, '', 'cabin bag only'), {bagFee: 45}),
      FL('bf5', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-29', '16:20', '18:30', 0, '', 'SkyLark', 'SL474', 109, '', 'cabin bag and 1 checked bag (23 kg) included'),
      Object.assign(FL('bf6', 'AMS', 'Amsterdam', 'BCN', 'Barcelona', '2027-01-30', '07:05', '09:15', 0, '', 'Beeline', 'BL930', 49, '', 'cabin bag only'), {bagFee: 45}),
    ]);
    s.travel.hotels = ct.hotels.concat([H('bh1', 'Berlin', 'Spree Hall Hotel', 129, 8.4, 2.1, true, 'next to Spree Hall'), H('bh2', 'Berlin', 'Mitte Loft Rooms', 99, 8.0, 0.9, false)]);
    s.bank.accounts = [{id: 'Everyday', name: 'Everyday', kind: 'Current account', number: 'Demo account 01', balance: 3240.55},
      {id: 'Savings', name: 'Savings', kind: 'Savings account', number: 'Demo account 02', balance: 12800.00}];
    s.bank.bills = [
      {id: 'bl1', payee: 'CloudHost', ref: 'Invoice CH-88213', amount: 412.80, due: '2026-12-28', paid: false, cat: 'Bills'},
      {id: 'bl2', payee: 'FiberNet internet', ref: 'Account 55-210', amount: 45.00, due: '2026-12-30', paid: false, cat: 'Bills'},
      {id: 'bl3', payee: 'CityPower electricity', ref: 'Customer 88412', amount: 96.40, due: '2027-01-05', paid: false, cat: 'Bills'},
      {id: 'bl4', payee: 'Canal Homes rent', ref: 'Flat 3B', amount: 1650.00, due: '2027-01-01', paid: false, cat: 'Rent'},
      {id: 'bl5', payee: 'TalkMobile phone', ref: 'Plan 12', amount: 29.99, due: '2026-12-15', paid: true, paidFrom: 'Everyday', paidOn: '2026-12-14', cat: 'Bills'},
    ];
    const A = 'Everyday';
    s.bank.tx = [
      X('2026-11-01', 'Canal Homes rent', 'Rent', -1650.00, A), X('2026-11-03', 'FreshMart', 'Groceries', -62.30, A), X('2026-11-05', 'Pizza Corner', 'Dining', -38.40, A),
      X('2026-11-08', 'Metro card top-up', 'Transport', -40.00, A), X('2026-11-11', 'Canal Kitchen', 'Dining', -54.00, A), X('2026-11-14', 'FreshMart', 'Groceries', -71.15, A),
      X('2026-11-18', 'Sushi Bar Kai', 'Dining', -46.00, A), X('2026-11-20', 'Shop order ORD-5061', 'Shopping', -19.99, A), X('2026-11-25', 'Brightloop salary', 'Salary', 4100.00, A),
      X('2026-11-26', 'Cinema Lux', 'Entertainment', -24.00, A), X('2026-11-28', 'Brunch Club', 'Dining', -50.00, A), X('2026-11-29', 'FreshMart', 'Groceries', -58.90, A),
      X('2026-12-01', 'Canal Homes rent', 'Rent', -1650.00, A), X('2026-12-02', 'FreshMart', 'Groceries', -66.20, A), X('2026-12-03', 'Cafe Lumen', 'Dining', -14.50, A),
      X('2026-12-05', 'Metro card top-up', 'Transport', -40.00, A), X('2026-12-08', 'Canal Kitchen', 'Dining', -42.00, A), X('2026-12-10', 'FreshMart', 'Groceries', -74.35, A),
      X('2026-12-12', 'Noodle Bar Uptown', 'Dining', -23.80, A), X('2026-12-14', 'TalkMobile phone', 'Bills', -29.99, A), X('2026-12-15', 'City Gym', 'Health', -35.00, A),
      X('2026-12-16', 'Pharmacy Plus', 'Health', -12.60, A), X('2026-12-17', 'Pizza Corner', 'Dining', -31.20, A), X('2026-12-17', 'Shop order ORD-5098', 'Shopping', -36.00, A),
      X('2026-12-18', 'FreshMart', 'Groceries', -49.80, A), X('2026-12-19', 'Taxi', 'Transport', -18.50, A), X('2026-12-20', 'Brunch Club', 'Dining', -27.50, A),
      X('2026-12-21', 'Bookshop Corner', 'Shopping', -21.00, A), X('2026-12-01', 'Monthly saving', 'Transfer', -500.00, A), X('2026-12-01', 'Monthly saving', 'Transfer', 500.00, 'Savings'),
    ];
    return s;
  };
})();

// ================================================================ TEACHER: Sara, Year 7 science teacher at Riverside School
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.teacher = function () {
    const d = 'riverside-school.example.org';
    const s = base({name: 'Sara', email: 'sara@' + d});
    const grades = [['Ama', 84, 16, 15], ['Noah', 72, 13, 14], ['Leo', 78, 15, 7], ['Zara', 91, 18, 17], ['Ivy', 66, 12, 11], ['Ravi', 88, 17, 18],
      ['Nora', 74, 14, 13], ['Ezra', 59, 10, 12], ['Lucia', 95, 19, 18], ['Tariq', 81, 15, 16], ['Hana', 77, 16, 14], ['Felix', 69, 11, 13],
      ['Amir', 85, 17, 15], ['Chloe', 90, 18, 19], ['Diego', 63, 12, 10], ['Elif', 87, 16, 17], ['Femi', 71, 14, 12], ['Greta', 80, 15, 15],
      ['Hugo', 68, 13, 11], ['Isla', 93, 18, 18], ['Jalen', 75, 14, 16], ['Kai', 82, 16, 14], ['Lena', 70, 12, 13], ['Malik', 86, 17, 16],
      ['Nia', 79, 15, 17], ['Oscar', 61, 11, 9], ['Pia', 89, 17, 18], ['Quinn', 73, 14, 15]];
    const missing = ['Ezra', 'Felix', 'Hugo', 'Oscar', 'Quinn'];
    s.contacts = [
      {name: 'Jonas (head teacher)', email: 'jonas@' + d}, {name: 'Priya (head of science)', email: 'priya@' + d}, {name: 'Mei (school office)', email: 'office@' + d},
      {name: 'Sam (maths)', email: 'sam@' + d}, {name: 'Maya (English)', email: 'maya@' + d},
      {name: "Kofi (Ama's dad)", email: 'ama.parents@mailbox.example.com'}, {name: "Lina (Noah's mum)", email: 'noah.parents@mailbox.example.com'},
      {name: "Omar (Leo's dad)", email: 'leo.parents@mailbox.example.com'}, {name: 'City Science Museum groups', email: 'groups@citysciencemuseum.example.org'},
      {name: 'Alex (brother)', email: 'alex@mailbox.example.com'}, {name: 'Nora (book club)', email: 'nora.reads@mailbox.example.com'},
    ].concat(grades.filter(g => !['Ama', 'Noah', 'Leo'].includes(g[0])).map(g => ({name: g[0] + "'s parents", email: g[0].toLowerCase() + '.parents@mailbox.example.com'})));
    s.mail.messages = [
      M('s1', 'noah.parents@mailbox.example.com', 'Noah: dentist tomorrow', 'Hi Ms Sara,\n\nNoah has a dentist appointment tomorrow (Wednesday) morning, so he will miss the morning lessons and come in after lunch.\n\nThanks,\nLina', T, '07:15'),
      M('s2', 'ama.parents@mailbox.example.com', 'Volcano project mark', 'Hello,\n\nAma said the volcano projects have been marked. Could you let me know her mark?\n\nKind regards,\nKofi', '2026-12-21', '19:40', {read: false}),
      M('s3', 'jonas@' + d, 'Report cards due Thursday noon', 'Dear all,\n\nReminder: Year 7 report cards must be uploaded by Thursday 24 December at 12:00 noon.\n\nJonas', '2026-12-21', '16:00'),
      M('s4', 'groups@citysciencemuseum.example.org', 'Field trip slots for Riverside School', 'Dear Sara,\n\nThank you for your enquiry. We can offer two slots on Thursday 14 January 2027:\n\n- 10:00 to 12:00, for up to 30 students, $6 per student\n- 13:00 to 15:00, for up to 25 students, $5 per student\n\nTeachers go free. Please reply with your chosen slot and the number of students by 23 December.\n\nBest wishes,\nCity Science Museum, group bookings', '2026-12-21', '10:20'),
      M('s5', 'priya@' + d, 'Safety goggles', 'Hi Sara,\n\nWe are short on goggles for the lab. Could you order 3 packs from the shop? Our budget is 60 dollars in total. Please get the best rated ones we can afford.\n\nPriya', T, '08:05'),
      M('s6', 'leo.parents@mailbox.example.com', "Leo's quiz 2", 'Hello,\n\nLeo thinks his quiz 2 was marked 7, but he counted 17 correct answers. Could you check?\n\nOmar', '2026-12-21', '18:10'),
      M('s7', 'office@' + d, 'Photocopier code changed', 'The photocopier code is 4471 from today.\n\nMei, school office', T, '07:50'),
      M('s8', 'office@' + d, 'Staff breakfast Wednesday 08:00', 'Staff breakfast tomorrow at 08:00 in the staffroom. Pastries provided!', '2026-12-21', '12:10'),
      M('s9', 'alex@mailbox.example.com', 'Flying home for Boxing Day?', 'Mum asks if you are flying to Dublin on the 26th. Let me know when you land so I can pick you up.\n\nAlex', '2026-12-20', '21:00'),
      M('s10', 'nora.reads@mailbox.example.com', 'Book club this Thursday is cancelled', 'Sorry all, book club this Thursday is cancelled. Happy holidays!\n\nNora', '2026-12-21', '12:00'),
      M('s11', 'felix.parents@mailbox.example.com', 'Felix lost his permission slip', 'Hi, Felix lost the museum permission slip. Could you send another copy?\n\nThanks', '2026-12-20', '09:30'),
      M('s12', 'priya@' + d, 'Quiz 3 draft', 'Here is my draft for quiz 3, feel free to change it.', '2026-12-18', '15:00', {att: [['quiz3-draft.docx', 64]]}),
      M('s13', 'jonas@' + d, 'Inspection week', 'The inspection will be in the week of 18 January.', '2026-12-17', '11:00'),
      M('s14', 'news@teachhub.example.com', 'TeachHub weekly: 5 starter activities', 'Five quick starters for the first lesson after the break.', T, '06:00', {name: 'TeachHub'}),
      M('s15', 'sales@sciencesupplies.example.com', 'Winter sale on lab kits', '20% off lab kits until 31 December.', '2026-12-21', '09:00', {name: 'Science Supplies Co'}),
    ].concat(filler());
    s.cal.events = [
      E('c1', '7B Science', T, '08:30', '09:30', [], 'Lab 2'), E('c2', '8A Science', T, '09:40', '10:40', [], 'Lab 2'), E('c3', '9C Science', T, '10:50', '11:50', [], 'Lab 1'),
      E('c4', 'Lunch duty', T, '12:00', '12:40', [], 'Playground'), E('c5', 'Staff meeting', T, '15:30', '16:30', [], 'Room 4'),
      E('c6', 'Staff breakfast', '2026-12-23', '08:00', '08:30', [], 'Staffroom'), E('c7', '7B Science', '2026-12-23', '08:30', '09:30', [], 'Lab 2'),
      E('c8', '7A Science', '2026-12-23', '09:40', '10:40', [], 'Lab 2'), E('c9', '9C Science', '2026-12-23', '10:50', '11:50', [], 'Lab 1'),
      E('c10', 'Free period', '2026-12-23', '13:30', '14:30', [], ''), E('c11', '8A Science', '2026-12-23', '14:40', '15:40', [], 'Lab 2'),
      E('c12', '7B Science', '2026-12-24', '08:30', '09:30', [], 'Lab 2'), E('c13', 'Book club', '2026-12-24', '19:00', '21:00', [], "Nora's flat"),
      E('c14', 'Dentist', '2026-12-29', '11:00', '11:30', [], ''), E('c15', 'Term starts', '2027-01-04', '08:30', '09:00', [], ''),
    ];
    s.cal.busy = {'noah.parents@mailbox.example.com': [{date: '2026-12-23', start: '09:00', end: '12:00'}]};
    s.chat.convs = [
      C('year7-team', 'channel', 'year7-team', [['Priya', 'The museum needs our numbers by tomorrow. Sara, can you confirm the slot?', '08:10'],
        ['Sam', 'I can come as the second adult on the trip.', '08:20'], ['Maya', 'Reminder: report cards Thursday noon.', '08:31']], 3, {members: ['Priya', 'Sam', 'Maya', 'Jonas', 'Sara']}),
      C('staffroom', 'channel', 'staffroom', [['Mei', 'Whose lunch box is in the fridge?', '12:30', '2026-12-21'], ['Sam', 'Not mine!', '12:31', '2026-12-21']], 0),
      C('dm-priya', 'dm', 'Priya', [['Priya', 'Could you cover my lunch duty on Thursday? I have a dentist appointment.', '07:58']], 1),
      C('dm-sam', 'dm', 'Sam', [['Sam', 'Do you have the quiz 3 sheets yet?', '16:10', '2026-12-21']], 0),
      C('dm-jonas', 'dm', 'Jonas', [['Jonas', 'Great lesson observation last week, well done.', '14:00', '2026-12-15']], 0),
    ];
    s.tasks.lists = ['School', 'Personal'];
    s.tasks.items = [
      TK('t1', 'Mark volcano projects', 'School', '2026-12-18', 'high', true), TK('t2', 'Write quiz 3', 'School', '2026-12-23', 'high'),
      TK('t3', 'Collect museum permission slips', 'School', '2027-01-08', 'medium'), TK('t4', 'Update seating plan for 8A', 'School', '2027-01-04', 'low'),
      TK('t5', 'Buy wrapping paper', 'Personal', '2026-12-23', 'low'), TK('t6', 'Pack for Dublin', 'Personal', '2026-12-25', 'medium'),
      TK('t7', 'Call landlord about the boiler', 'Personal', '', 'low'),
    ];
    s.notes.folders = ['School', 'Personal'];
    s.notes.items = [
      N('n1', 'School', 'Field trip checklist', '- Book museum slot\n- Collect permission slips\n- First aid kit\n- Packed lunch reminder to parents\n- Second adult: Sam', '2026-12-20'),
      N('n2', 'School', 'Lesson plan: states of matter', 'Starter: ice cube race. Main: particle model. Plenary: exit ticket.', '2026-12-10'),
      N('n3', 'School', 'Parent meeting notes', 'Zara: doing well, push for extension tasks. Oscar: missing homework.', '2026-12-08'),
      N('n4', 'Personal', 'Gift list', 'Mum: scarf. Alex: coffee beans. Nora: candle.', '2026-12-05'),
      N('n5', 'School', 'Class 7B info', '28 students in 7B. Lab 2 holds 30.', '2026-09-05'),
    ];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: '7B Science grades', cols: ['Student', 'Volcano project (%)', 'Quiz 1 (/20)', 'Quiz 2 (/20)'], rows: grades.map(g => g.map(String)), updated: '2026-12-18'},
      {id: 'd2', kind: 'sheet', title: 'Museum trip permission slips', cols: ['Student', 'Slip returned', 'Paid ($6)'],
        rows: grades.map(g => [g[0], missing.includes(g[0]) ? 'no' : 'yes', missing.includes(g[0]) || g[0] === 'Diego' ? 'no' : 'yes']), updated: '2026-12-21'},
      {id: 'd3', kind: 'doc', title: 'Quiz 3 draft', body: '1. What is the boiling point of water?\n2. Name the three states of matter.\n3. ...', updated: '2026-12-18'},
      {id: 'd4', kind: 'doc', title: 'Trip letter to parents', body: 'Dear parents,\nOn Thursday 14 January we will visit the City Science Museum...', updated: '2026-12-15'},
    ];
    s.files.folders = ['Lessons', 'Worksheets', 'Admin', 'Downloads', 'Photos'];
    s.files.items = [
      F('scan0034.pdf', 'Downloads', 410, '2026-12-21'), F('worksheet-density.pdf', 'Downloads', 180, '2026-12-19'), F('worksheet-forces.pdf', 'Downloads', 210, '2026-12-20'),
      F('IMG_2231.jpg', 'Downloads', 2600, '2026-12-18'), F('report-card-template.docx', 'Downloads', 52, '2026-12-17'),
      F('worksheet-cells.pdf', 'Worksheets', 190, '2026-10-12'), F('worksheet-energy.pdf', 'Worksheets', 230, '2026-11-02'),
      F('states-of-matter.pptx', 'Lessons', 4200, '2026-12-09'), F('volcano-intro.pptx', 'Lessons', 6100, '2026-11-20'), F('forces-lesson.pptx', 'Lessons', 3900, '2026-12-01'),
      F('trip-risk-assessment.docx', 'Admin', 75, '2026-12-14'), F('class-list-7B.xlsx', 'Admin', 30, '2026-09-04'),
      F('lab-day-1.jpg', 'Photos', 2800, '2026-11-12'), F('lab-day-2.jpg', 'Photos', 2750, '2026-11-12'),
    ];
    s.shop.products = s.shop.products.concat([
      P('g1', 'LabSafe Safety Goggles, pack of 10', 'School and lab', 18.00, 4.5, 640, 20, 'Anti-scratch, fits over glasses.'),
      P('g2', 'ClearView Anti-Fog Safety Goggles, pack of 12', 'School and lab', 24.00, 4.7, 410, 15, 'Anti-fog coating.'),
      P('g3', 'BudgetSafe Safety Goggles, pack of 10', 'School and lab', 15.00, 3.1, 220, 50, 'Basic goggles.'),
      P('g4', 'LabSafe Kids Safety Goggles, pack of 6', 'School and lab', 11.50, 4.2, 150, 30, 'Smaller fit.'),
      P('g5', 'ProShield Lab Goggles, single pair', 'School and lab', 9.50, 4.9, 90, 40, 'One pair, premium.'),
      P('g6', 'Lab Coats for Students, pack of 5', 'School and lab', 42.00, 4.4, 75, 10, 'Sizes S to L.'),
      P('g7', 'Whiteboard Markers, pack of 12', 'Office', 8.40, 4.6, 830, 60, 'Assorted colours.'),
    ]);
    s.shop.addresses = [{id: 'school', label: 'School', name: 'Sara, Science dept', line: 'Riverside School, Mill Lane 2'}, {id: 'home', label: 'Home', name: 'Sara', line: 'Flat 5, Rose Court, Leeds'}];
    s.shop.orders = [{id: 'ORD-5072', date: '2026-12-01', status: 'Delivered', address: 'school', addressLabel: 'School', total: 8.40, returnBy: '2026-12-31',
      items: [{id: 'g7', name: 'Whiteboard Markers, pack of 12', price: 8.40, qty: 1, returned: false}]}];
    const ct = commonTravel();
    s.travel.flights = ct.flights.concat([
      FL('d1', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '07:00', '08:15', 0, '', 'GreenIsle', 'GI201', 120),
      FL('d2', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '11:30', '12:45', 0, '', 'Beeline', 'BL330', 134),
      FL('d3', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '09:10', '13:30', 1, 'London', 'Northjet', 'NJ77', 95),
      FL('d4', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '21:40', '22:55', 0, '', 'Beeline', 'BL334', 109),
      FL('d5', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '06:00', '14:20', 1, 'Edinburgh', 'GreenIsle', 'GI215', 62),
      FL('d6', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-26', '05:30', '15:50', 2, 'London, Glasgow', 'Northjet', 'NJ81', 55),
      FL('d7', 'MAN', 'Manchester', 'DUB', 'Dublin', '2026-12-27', '08:00', '09:15', 0, '', 'Beeline', 'BL332', 40),
      FL('d8', 'DUB', 'Dublin', 'MAN', 'Manchester', '2027-01-02', '18:00', '19:10', 0, '', 'GreenIsle', 'GI204', 98),
    ]);
    s.travel.hotels = ct.hotels.concat([H('dh1', 'Dublin', 'Liffey Rooms', 110, 8.1, 0.7, false),
      // Edinburgh: the cheapest nightly rate is not the cheapest stay
      H('eh1', 'Edinburgh', 'Royal Mile Rooms', 95, 8.3, 0.4, true), Object.assign(H('eh2', 'Edinburgh', 'Castle View Hotel', 110, 8.6, 0.8, true), {deal: {stay: 4, pay: 3}}),
      H('eh3', 'Edinburgh', 'Leith Harbour Inn', 88, 7.9, 3.1, false), H('eh4', 'Edinburgh', 'New Town Apartments', 99, 8.8, 0.9, false),
      Object.assign(H('eh5', 'Edinburgh', 'Haymarket Station Hotel', 120, 8.2, 1.3, true), {deal: {stay: 3, pay: 2}}),
      Object.assign(H('eh6', 'Edinburgh', 'Meadows Guest House', 90, 8.0, 1.6, true), {deal: {stay: 7, pay: 5}})]);
    s.bank.accounts = [{id: 'Everyday', name: 'Everyday', kind: 'Current account', number: 'Demo account 11', balance: 2105.40},
      {id: 'Savings', name: 'Savings', kind: 'Savings account', number: 'Demo account 12', balance: 6400.00}];
    s.bank.bills = [
      {id: 'bl1', payee: 'TalkMobile phone', ref: 'Plan 7', amount: 24.00, due: '2026-12-24', paid: false, cat: 'Bills'},
      {id: 'bl2', payee: 'CityPower electricity', ref: 'Customer 20931', amount: 71.30, due: '2026-12-29', paid: false, cat: 'Bills'},
      {id: 'bl3', payee: 'Rose Court rent', ref: 'Flat 5', amount: 980.00, due: '2027-01-01', paid: false, cat: 'Rent'},
      {id: 'bl4', payee: 'City Gym', ref: 'Member 4410', amount: 35.00, due: '2026-12-15', paid: true, paidFrom: 'Everyday', paidOn: '2026-12-15', cat: 'Health'},
    ];
    const A = 'Everyday';
    s.bank.tx = [
      X('2026-11-01', 'Rose Court rent', 'Rent', -980.00, A), X('2026-11-04', 'FreshMart', 'Groceries', -48.20, A), X('2026-11-09', 'Bus pass', 'Transport', -55.00, A),
      X('2026-11-12', 'FreshMart', 'Groceries', -52.75, A), X('2026-11-18', 'Riverside School salary', 'Salary', 2950.00, A), X('2026-11-21', 'Cafe Bloom', 'Dining', -18.40, A),
      X('2026-11-26', 'FreshMart', 'Groceries', -61.10, A), X('2026-12-01', 'Rose Court rent', 'Rent', -980.00, A), X('2026-12-03', 'FreshMart', 'Groceries', -44.60, A),
      X('2026-12-06', 'Bus pass', 'Transport', -55.00, A), X('2026-12-09', 'Bookshop Corner', 'Shopping', -23.99, A), X('2026-12-11', 'FreshMart', 'Groceries', -57.30, A),
      X('2026-12-15', 'City Gym', 'Health', -35.00, A), X('2026-12-17', 'Thai Garden', 'Dining', -26.50, A),
      X('2026-12-18', 'Riverside School salary', 'Salary', 2950.00, A), X('2026-12-19', 'FreshMart', 'Groceries', -63.45, A), X('2026-12-20', 'Gift shop', 'Shopping', -41.00, A),
    ];
    return s;
  };
})();

// ================================================================ SHOP OWNER: Omar, runs Cedar Corner Cafe
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.shopowner = function () {
    const d = 'cedarcorner.example.com';
    const s = base({name: 'Omar', email: 'omar@' + d});
    s.contacts = [
      {name: 'Lina (shift lead)', email: 'lina@' + d}, {name: 'Kofi (barista)', email: 'kofi@' + d}, {name: 'Sara (weekend staff)', email: 'sara@' + d},
      {name: 'Jonas (Hilltop Roasters)', email: 'orders@hilltop-roasters.example.com'}, {name: 'Mei (Dairy Fresh)', email: 'deliveries@dairyfresh.example.com'},
      {name: 'Priya (accountant)', email: 'priya@ledgerwise.example.com'}, {name: 'Alex (landlord)', email: 'alex@harbourproperties.example.com'},
      {name: 'Leo (FixBrew service)', email: 'service@fixbrew.example.com'}, {name: 'Maya', email: 'maya@mailbox.example.com'},
      {name: 'City Food Safety', email: 'inspections@cityfoodsafety.example.org'}, {name: 'CupCo sales', email: 'sales@cupco.example.com'},
    ];
    s.mail.messages = [
      M('o1', 'orders@hilltop-roasters.example.com', 'Invoice HR-2207 for December beans', 'Hi Omar,\n\nInvoice HR-2207 for the December bean order is attached. Total $1,240.00, due 23 December.\n\nJonas, Hilltop Roasters', '2026-12-21', '14:30', {att: [['hilltop-invoice-HR-2207.pdf', 88]]}),
      M('o2', 'deliveries@dairyfresh.example.com', 'Delivery note 22 Dec', 'Good morning,\n\nDelivered this morning: 24 L oat milk, 30 L whole milk, 6 L cream.\nNext delivery Thursday.\n\nMei, Dairy Fresh', T, '06:40'),
      M('o3', 'priya@ledgerwise.example.com', 'November receipts please', 'Hi Omar,\n\nCould you send me all your receipts from November before Friday? Just attach the files to a reply.\n\nThanks,\nPriya', T, '08:00'),
      M('o4', 'alex@harbourproperties.example.com', 'Rent for January', 'Hi Omar, a reminder that January rent of $2,800 is due on 1 January.\n\nAlex', '2026-12-20', '10:00'),
      M('o5', 'service@fixbrew.example.com', 'Repair quote: espresso machine group head', 'Hi Omar,\n\nThe group head needs a new gasket kit (part GK-58). We can fit it on Wednesday 23 December at 15:00 or Monday 28 December at 10:00. It takes about an hour. Quote: $180 including labour.\n\nReply to confirm a time.\n\nLeo, FixBrew', '2026-12-21', '16:45'),
      M('o6', 'maya@mailbox.example.com', 'Catering for 20 on 30 December?', 'Hi!\n\nCould you do coffee and pastries for 20 people at our office on 30 December at 10:00? What would it cost?\n\nMaya', T, '07:55'),
      M('o7', 'inspections@cityfoodsafety.example.org', 'Routine inspection booked', 'Dear Omar,\n\nYour routine food safety inspection is booked for Tuesday 5 January 2027 at 09:00. It takes about two hours.\n\nCity Food Safety', '2026-12-18', '11:20'),
      M('o8', 'lina@' + d, 'Swap shifts this week?', 'Hi Omar,\n\nCould I swap my Thursday closing shift with Kofi\'s Saturday opening shift? He is fine with it.\n\nLina', T, '07:30'),
      M('o9', 'reviews@localreviews.example.com', 'You have a new 2-star review', 'A customer left a 2-star review: "Coffee great, queue too long." Reply on your business page.', '2026-12-21', '20:30', {name: 'LocalReviews'}),
      M('o10', 'sales@cupco.example.com', 'Price change for cups from January', 'Dear customer,\n\nFrom 1 January our 12 oz paper cups go from $0.09 to $0.11 each. Lids stay the same price.\n\nCupCo', '2026-12-17', '09:15'),
      M('o11', 'orders@hilltop-roasters.example.com', 'Winter blend sample', 'We sent you a sample of our new winter blend. Let us know what you think!', '2026-12-15', '12:00'),
      M('o12', 'deals@cafesupply.example.com', 'Holiday deals for cafes', 'Cups, lids and napkins at trade prices.', T, '06:15', {name: 'Cafe Supply Co'}),
      M('o13', 'priya@ledgerwise.example.com', 'VAT return done', 'Your Q3 return is filed. Nothing to pay.', '2026-11-10', '15:00'),
    ].concat(filler());
    s.cal.events = [
      E('c1', 'Open the cafe', T, '06:30', '07:00', [], 'Cedar Corner Cafe'), E('c2', 'Call with Hilltop Roasters', T, '10:00', '10:30', ['orders@hilltop-roasters.example.com'], 'Phone'),
      E('c3', 'Interview: weekend barista', T, '14:00', '15:00', [], 'Cafe back room'), E('c4', 'Open the cafe', '2026-12-23', '06:30', '07:00', [], 'Cedar Corner Cafe'),
      E('c5', 'Supplier tasting with Hilltop', '2026-12-23', '14:30', '15:30', ['orders@hilltop-roasters.example.com'], 'Cafe'),
      E('c6', 'Christmas Eve: close at 14:00', '2026-12-24', '14:00', '14:30', [], ''), E('c7', 'Accountant meeting', '2026-12-29', '11:00', '12:00', ['priya@ledgerwise.example.com'], 'Ledgerwise office'),
      E('c8', 'Open the cafe', '2026-12-28', '06:30', '07:00', [], 'Cedar Corner Cafe'), E('c9', 'Bank: loan review', '2027-01-06', '10:00', '10:45', [], 'Demo Bank branch'),
    ];
    s.chat.convs = [
      C('cafe-team', 'channel', 'cafe-team', [['Lina', 'We are almost out of vanilla syrup.', '07:10'], ['Kofi', 'Oat milk delivery came in, 24 L.', '07:20'],
        ['Sara', 'Can I start at 8 on Saturday instead of 7?', '07:42']], 3, {members: ['Lina', 'Kofi', 'Sara', 'Omar']}),
      C('dm-lina', 'dm', 'Lina', [['Lina', 'Sent you an email about swapping shifts with Kofi.', '07:31']], 1),
      C('dm-kofi', 'dm', 'Kofi', [['Kofi', 'Fine by me to swap with Lina.', '07:35']], 1),
      C('dm-sara', 'dm', 'Sara', [['Sara', 'Thanks for the extra hours this month!', '18:00', '2026-12-19']], 0),
    ];
    s.tasks.lists = ['Cafe', 'Personal'];
    s.tasks.items = [
      TK('t1', 'Order vanilla syrup', 'Cafe', T, 'high'), TK('t2', 'Post holiday hours on the door', 'Cafe', '2026-12-23', 'medium'),
      TK('t3', 'Book espresso machine repair', 'Cafe', '2026-12-23', 'high'), TK('t4', 'Renew food hygiene certificate', 'Cafe', '2027-01-20', 'medium'),
      TK('t5', 'Fix wobbly table 4', 'Cafe', '', 'low'), TK('t6', 'Call mum', 'Personal', '2026-12-24', 'medium'), TK('t7', 'Car insurance renewal', 'Personal', '2027-01-03', 'medium'),
      TK('t8', 'Deep clean the grinder', 'Cafe', '2026-12-20', 'medium', true),
    ];
    s.notes.folders = ['Cafe', 'Personal'];
    s.notes.items = [
      N('n1', 'Cafe', 'Shop equipment', 'Espresso machine: twin group, serviced March.\nReceipt printer: takes 80 mm thermal rolls only.\nGrinder: burrs changed in October.', '2026-11-02'),
      N('n2', 'Cafe', 'Winter menu ideas', '- Gingerbread latte\n- Chai with oat milk\n- Hot chocolate with cinnamon', '2026-12-01'),
      N('n3', 'Cafe', 'Christmas Eve plan', 'Close at 14:00 on 24 December. Two staff on: Lina and Kofi.', '2026-12-14'),
      N('n4', 'Cafe', 'Supplier contacts', 'Hilltop Roasters: Jonas. Dairy Fresh: Mei. CupCo: sales desk.', '2026-10-20'),
      N('n5', 'Personal', 'Weekend', 'Football Sunday 10:00.', '2026-12-12'),
    ];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: 'Stock levels', cols: ['Item', 'In stock', 'Reorder at', 'Unit', 'Supplier'], updated: '2026-12-21', note: 'Reorder when In stock is below Reorder at.',
        rows: [['Espresso beans', '6', '10', 'kg', 'Hilltop Roasters'], ['Decaf beans', '3', '2', 'kg', 'Hilltop Roasters'], ['Oat milk', '30', '24', 'L', 'Dairy Fresh'],
          ['Whole milk', '40', '30', 'L', 'Dairy Fresh'], ['Cream', '4', '6', 'L', 'Dairy Fresh'], ['Paper cups 12oz', '380', '500', 'pcs', 'CupCo'],
          ['Lids 12oz', '900', '500', 'pcs', 'CupCo'], ['Sugar sachets', '1200', '500', 'pcs', 'Cafe Supply Co'], ['Napkins', '700', '400', 'pcs', 'Cafe Supply Co'],
          ['Receipt paper rolls', '2', '5', 'rolls', 'Cafe Supply Co'], ['Chai syrup', '3', '2', 'bottles', 'Cafe Supply Co'], ['Vanilla syrup', '1', '2', 'bottles', 'Cafe Supply Co'],
          ['Hot chocolate powder', '5', '3', 'kg', 'Cafe Supply Co']]},
      {id: 'd2', kind: 'sheet', title: 'Staff rota this week', cols: ['Day', 'Opening', 'Closing'], updated: '2026-12-19',
        rows: [['Mon 21 Dec', 'Kofi', 'Lina'], ['Tue 22 Dec', 'Lina', 'Sara'], ['Wed 23 Dec', 'Kofi', 'Lina'], ['Thu 24 Dec', 'Sara', 'Lina'],
          ['Fri 25 Dec', 'closed', 'closed'], ['Sat 26 Dec', 'Kofi', 'Sara'], ['Sun 27 Dec', 'Lina', 'Kofi']]},
      {id: 'd3', kind: 'sheet', title: 'Catering price list', cols: ['Item', 'Serves', 'Price ($)'], updated: '2026-11-01',
        note: 'Delivery is free for orders over $100, otherwise $15.',
        rows: [['Coffee urn', '10', '35'], ['Tea urn', '10', '25'], ['Pastry box', '10', '28'], ['Sandwich platter', '8', '42'], ['Fruit bowl', '12', '30']]},
      {id: 'd4', kind: 'doc', title: 'Holiday opening hours', body: '24 December: 07:00 to 14:00\n25 December: closed\n26 December (Boxing Day): 09:00 to 15:00\n27 December: 08:00 to 16:00\n31 December: 07:00 to 15:00\n1 January: closed', updated: '2026-12-10'},
    ];
    s.files.folders = ['Receipts', 'Menus', 'Staff', 'Tax', 'Downloads', 'Photos'];
    s.files.items = [
      F('receipt-2026-10-28-cupco.pdf', 'Receipts', 42, '2026-10-28'), F('receipt-2026-11-03-hilltop.pdf', 'Receipts', 51, '2026-11-03'),
      F('receipt-2026-11-14-cafesupply.pdf', 'Receipts', 47, '2026-11-14'), F('receipt-2026-11-20-cupco.pdf', 'Receipts', 40, '2026-11-20'),
      F('receipt-2026-11-29-dairyfresh.pdf', 'Receipts', 39, '2026-11-29'), F('receipt-2026-12-02-hilltop.pdf', 'Receipts', 52, '2026-12-02'),
      F('receipt-2026-12-15-cupco.pdf', 'Receipts', 41, '2026-12-15'), F('menu-winter-2026.pdf', 'Menus', 900, '2026-12-01'), F('menu-autumn-2026.pdf', 'Menus', 880, '2026-09-01'),
      F('staff-contracts.pdf', 'Staff', 600, '2026-03-01'), F('vat-q3-2026.pdf', 'Tax', 120, '2026-11-10'), F('hilltop-price-list-2027.pdf', 'Downloads', 70, '2026-12-12'),
      F('cafe-front.jpg', 'Photos', 3100, '2026-06-01'),
    ];
    s.shop.products = s.shop.products.concat([
      P('r1', 'ThermoRoll Receipt Paper 80 mm, 10 rolls', 'Cafe supplies', 24.90, 4.6, 520, 30, 'Thermal paper, 80 mm wide.'),
      P('r2', 'ThermoRoll Receipt Paper 57 mm, 10 rolls', 'Cafe supplies', 19.90, 4.6, 610, 30, 'Thermal paper, 57 mm wide, for card machines.'),
      P('r3', 'BudgetRoll Receipt Paper 80 mm, 20 rolls', 'Cafe supplies', 34.00, 3.9, 140, 12, 'Thermal paper, 80 mm wide.'),
      P('r4', 'PrintPro Receipt Paper 80 mm, 10 rolls', 'Cafe supplies', 27.50, 4.8, 330, 25, 'Thermal paper, 80 mm wide, BPA free.'),
      P('v1', 'Velvet Vanilla Syrup 1 L', 'Cafe supplies', 12.50, 4.7, 870, 40, 'Classic vanilla.'),
      P('v2', 'Velvet Vanilla Syrup Sugar-free 1 L', 'Cafe supplies', 13.50, 4.4, 300, 25, 'Sugar-free vanilla.'),
      P('v3', 'HouseBrand Vanilla Syrup 1 L', 'Cafe supplies', 8.90, 3.6, 210, 50, 'Vanilla flavour syrup.'),
      P('k1', 'Milk Frothing Jug 600 ml', 'Cafe supplies', 14.00, 4.5, 400, 30, 'Stainless steel.'),
      P('k2', 'Cafe Apron, black', 'Cafe supplies', 16.00, 4.3, 120, 40, 'Cotton, adjustable.'),
      P('k3', 'Paper Cups 12 oz, 1000 pack', 'Cafe supplies', 98.00, 4.2, 90, 20, 'Double wall.'),
      P('sw1', 'EcoSip Paper Straws, pack of 250', 'Cafe supplies', 6.00, 4.5, 300, 40, 'Plain white, 6 mm, compostable.'),
      P('sw2', 'EcoSip Paper Straws, pack of 500', 'Cafe supplies', 10.50, 4.5, 280, 20, 'Plain white, 6 mm, compostable.'),
      P('sw3', 'EcoSip Paper Straws, pack of 1000', 'Cafe supplies', 22.00, 4.5, 410, 15, 'Plain white, 6 mm, compostable.'),
      P('sw4', 'Striped Paper Straws, pack of 500', 'Cafe supplies', 12.90, 4.6, 120, 20, 'Red and white stripes, 6 mm, compostable.'),
      P('sw5', 'EcoSip Paper Straws, pack of 100', 'Cafe supplies', 2.60, 4.5, 200, 60, 'Plain white, 6 mm, compostable.'),
    ]);
    s.shop.payWith = 'Business account';
    s.shop.addresses = [{id: 'cafe', label: 'Cafe', name: 'Omar, Cedar Corner Cafe', line: 'Harbour Street 21'}, {id: 'home', label: 'Home', name: 'Omar', line: 'Birch Avenue 8'}];
    s.shop.orders = [{id: 'ORD-5091', date: '2026-12-10', status: 'Delivered', address: 'cafe', addressLabel: 'Cafe', total: 92.00, returnBy: '2027-01-09',
      items: [{id: 'k1', name: 'Milk Frothing Jug 600 ml', price: 14.00, qty: 2, returned: false}, {id: 'k2', name: 'Cafe Apron, black', price: 16.00, qty: 4, returned: false}]},
      {id: 'ORD-5040', date: '2026-11-02', status: 'Delivered', address: 'cafe', addressLabel: 'Cafe', total: 24.90, returnBy: '2026-12-02',
      items: [{id: 'r1', name: 'ThermoRoll Receipt Paper 80 mm, 10 rolls', price: 24.90, qty: 1, returned: false}]}];
    const ct = commonTravel();
    s.travel.payWith = 'Business account';
    s.travel.flights = ct.flights.concat([FL('mf1', 'LHR', 'London', 'MXP', 'Milan', '2027-02-07', '09:00', '12:00', 0, '', 'SkyLark', 'SL450', 112)]);
    s.travel.hotels = ct.hotels.concat([
      H('m1', 'Milan', 'Hotel Duomo View', 165, 8.9, 0.4, true), H('m2', 'Milan', 'Navigli Rooms', 112, 8.1, 1.8, true),
      H('m3', 'Milan', 'Brera Budget Inn', 89, 7.6, 1.1, false), H('m4', 'Milan', 'Porta Garibaldi Suites', 98, 8.4, 2.6, true),
      H('m5', 'Milan', 'Centrale Hostel', 64, 6.2, 2.3, true), H('m6', 'Milan', 'Sempione Garden Hotel', 128, 9.1, 1.5, true),
      H('m7', 'Milan', 'Expo Gate Hotel', 105, 8.0, 5.2, true, 'next to the expo centre'),
    ]);
    s.bank.accounts = [{id: 'Business', name: 'Business', kind: 'Business current account', number: 'Demo account 21', balance: 8450.20},
      {id: 'Tax reserve', name: 'Tax reserve', kind: 'Savings account', number: 'Demo account 22', balance: 3100.00},
      {id: 'Everyday', name: 'Everyday', kind: 'Personal current account', number: 'Demo account 23', balance: 1920.75}];
    s.bank.bills = [
      {id: 'bl1', payee: 'Hilltop Roasters', ref: 'Invoice HR-2207', amount: 1240.00, due: '2026-12-23', paid: false, cat: 'Supplies'},
      {id: 'bl2', payee: 'Dairy Fresh', ref: 'Invoice DF-1180', amount: 386.50, due: '2026-12-31', paid: false, cat: 'Supplies'},
      {id: 'bl3', payee: 'CityPower electricity', ref: 'Business 7720', amount: 318.00, due: '2026-12-29', paid: false, cat: 'Utilities'},
      {id: 'bl4', payee: 'Harbour Properties rent', ref: 'Unit 21', amount: 2800.00, due: '2027-01-01', paid: false, cat: 'Rent'},
      {id: 'bl5', payee: 'CupCo', ref: 'Invoice CC-3391', amount: 214.00, due: '2027-01-08', paid: false, cat: 'Supplies'},
      {id: 'bl6', payee: 'SafeShop insurance', ref: 'Policy 5512', amount: 145.00, due: '2026-12-10', paid: true, paidFrom: 'Business', paidOn: '2026-12-09', cat: 'Insurance'},
    ];
    const B = 'Business';
    s.bank.tx = [
      X('2026-11-01', 'Harbour Properties rent', 'Rent', -2800.00, B), X('2026-11-03', 'Hilltop Roasters HR-2150', 'Supplies', -1180.00, B),
      X('2026-11-07', 'Card takings week 45', 'Sales', 3920.40, B), X('2026-11-14', 'Cafe Supply Co', 'Supplies', -264.50, B),
      X('2026-11-14', 'Card takings week 46', 'Sales', 4105.10, B), X('2026-11-20', 'CupCo CC-3302', 'Supplies', -198.00, B),
      X('2026-11-21', 'Card takings week 47', 'Sales', 3870.00, B), X('2026-11-25', 'Staff wages November', 'Wages', -5200.00, B),
      X('2026-11-28', 'Card takings week 48', 'Sales', 4230.60, B), X('2026-11-29', 'Dairy Fresh DF-1121', 'Supplies', -342.80, B),
      X('2026-11-30', 'CityPower electricity', 'Utilities', -301.20, B), X('2026-12-01', 'Harbour Properties rent', 'Rent', -2800.00, B),
      X('2026-12-02', 'Hilltop Roasters HR-2188', 'Supplies', -1210.00, B), X('2026-12-05', 'Card takings week 49', 'Sales', 4012.30, B),
      X('2026-12-09', 'SafeShop insurance', 'Insurance', -145.00, B), X('2026-12-12', 'Card takings week 50', 'Sales', 4380.90, B),
      X('2026-12-10', 'Shop order ORD-5091', 'Supplies', -92.00, B), X('2026-12-15', 'CupCo CC-3360', 'Supplies', -205.00, B),
      X('2026-12-19', 'Card takings week 51', 'Sales', 4510.00, B), X('2026-12-03', 'Groceries', 'Groceries', -84.20, 'Everyday'),
    ];
    return s;
  };
})();

// ================================================================ STUDENT: Alex, computer science student in Manchester, home is Lisbon
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.student = function () {
    const u = 'lakeside-uni.example.edu', su = 'student.' + u;
    const s = base({name: 'Alex', email: 'alex@' + su});
    s.contacts = [
      {name: 'Mei (project group)', email: 'mei@' + su}, {name: 'Jonas (project group)', email: 'jonas@' + su}, {name: 'Priya (project group)', email: 'priya@' + su},
      {name: 'Omar (Databases lecturer)', email: 'omar@' + u}, {name: 'Kofi (flatmate)', email: 'kofi@mailbox.example.com'}, {name: 'Hana (flatmate)', email: 'hana@mailbox.example.com'},
      {name: 'Mum (Sara)', email: 'sara@mailbox.example.com'}, {name: 'Lina (Bean There cafe)', email: 'lina@beanthere.example.com'},
      {name: 'University library', email: 'library@' + u}, {name: 'Student funding office', email: 'funding@' + u},
    ];
    s.mail.messages = [
      M('a1', 'omar@' + u, 'Databases coursework deadline extended', 'Dear all,\n\nThe group coursework deadline is extended from 8 January to 15 January 2027, 17:00. The individual reflection is still due on 8 January.\n\nOmar', T, '08:00'),
      M('a2', 'library@' + u, 'Overdue: Introduction to Algorithms', 'The book "Introduction to Algorithms" was due back on 18 December. A fine of $0.50 per day applies. Please return or renew it.\n\nUniversity library', '2026-12-21', '09:00'),
      M('a3', 'sara@mailbox.example.com', 'Coming home?', 'Hi love,\n\nWhen are you flying home? Dad can pick you up at the airport if you land before 6 in the evening, after that he is at work.\n\nMum', '2026-12-21', '22:10'),
      M('a4', 'lina@beanthere.example.com', 'Shifts next week', 'Hi Alex,\n\nCan you work Saturday 26 December 10:00 to 16:00, or Sunday 27 December 12:00 to 18:00? Let me know which one.\n\nLina', T, '07:00'),
      M('a5', 'funding@' + u, 'Hardship fund form', 'Dear Alex,\n\nThe hardship fund form is attached. Please submit it by 30 December.\n\nStudent funding office', '2026-12-18', '13:00', {att: [['hardship-fund-form.pdf', 180]]}),
      M('a6', 'jonas@' + su, 'Slides for the presentation', 'Here are the slides v2. I did the ER diagram part.', '2026-12-21', '17:40', {att: [['db-slides-v2.pptx', 3400]]}),
      M('a7', 'kofi@mailbox.example.com', 'Internet bill split', 'The internet bill this month is $48, so $24 each. I added it as a bill in the banking app, you can pay me there.\n\nKofi', '2026-12-20', '19:00'),
      M('a8', 'omar@' + u, 'Exam timetable', 'The Databases exam is on 12 January 2027 at 09:30 in Hall C. It lasts two hours.', '2026-12-15', '10:00'),
      M('a9', 'deals@studentsaver.example.com', 'StudentSaver: 20% off this week', 'Show your student card for 20% off at partner stores.', T, '06:20', {name: 'StudentSaver'}),
      M('a10', 'orders@campuseats.example.com', 'CampusEats: your weekly offers', 'Pizza Tuesday is back.', '2026-12-21', '11:00', {name: 'CampusEats'}),
      M('a12', 'students@campuspro.example.com', 'Your student offer from Campus Pro', 'Hi Alex,\n\nThanks for verifying your student status. You get 25% off any Campus Pro bag or backpack in the Shop app until 31 December. Enter code CAMPUS25 in your cart before you pay.\n\nCampus Pro', '2026-12-19', '10:00', {name: 'Campus Pro'}),
      M('a11', 'priya@' + su, 'Meeting next week?', 'Can we meet next week to split the remaining work? I put my free times in the group chat.', '2026-12-21', '20:30'),
    ].concat(filler());
    s.cal.events = [
      E('c1', 'Project group call', T, '11:00', '12:00', ['mei@' + su, 'jonas@' + su, 'priya@' + su], 'Online'),
      E('c2', 'Shift at Bean There', T, '14:00', '18:00', [], 'Bean There cafe'), E('c3', 'Movie with Kofi', T, '19:30', '22:00', ['kofi@mailbox.example.com'], 'Odeon Central'),
      E('c4', 'Library study', '2026-12-23', '10:00', '12:00', [], 'Main library'), E('c5', 'Haircut', '2026-12-23', '16:00', '16:30', [], 'Cut Above'),
      E('c6', 'Gym', '2026-12-28', '09:00', '10:00', [], 'Uni gym'), E('c7', 'Individual reflection due', '2027-01-08', '17:00', '17:30', [], 'Online submission'),
      E('c8', 'Databases group coursework due', '2027-01-08', '17:00', '17:30', [], 'Online submission'),
    ];
    s.cal.busy = {
      ['mei@' + su]: [{date: '2026-12-28', start: '09:00', end: '11:00'}],
      ['jonas@' + su]: [{date: '2026-12-28', start: '11:00', end: '15:00'}],
      ['priya@' + su]: [{date: '2026-12-28', start: '09:00', end: '14:00'}, {date: '2026-12-28', start: '16:00', end: '17:00'}],
    };
    s.chat.convs = [
      C('db-project', 'channel', 'db-project', [['Mei', 'Did everyone see the deadline email?', '08:15'], ['Jonas', "I'll finish the ER diagram tonight.", '08:20'],
        ['Priya', 'We need one more meeting. Alex, can you set it up? Use the calendar, it knows when we are busy.', '08:41']], 3, {members: ['Mei', 'Jonas', 'Priya', 'Alex']}),
      C('flatmates', 'channel', 'flatmates', [['Hana', 'Who finished the milk?', '07:50'], ['Kofi', 'Not me', '07:52']], 2, {members: ['Kofi', 'Hana', 'Alex']}),
      C('dm-mum', 'dm', 'Mum', [['Mum', 'Did you book your flight yet?', '21:00', '2026-12-21']], 1),
      C('dm-kofi', 'dm', 'Kofi', [['Kofi', 'Movie at 7:30 tonight, right?', '09:10']], 1),
    ];
    s.tasks.lists = ['Uni', 'Personal', 'Job'];
    s.tasks.items = [
      TK('t1', 'Databases group coursework', 'Uni', '2027-01-08', 'high'), TK('t2', 'Individual reflection', 'Uni', '2027-01-08', 'high'),
      TK('t3', 'Return library book', 'Uni', '2026-12-18', 'medium'), TK('t4', 'Hardship fund form', 'Uni', '2026-12-30', 'medium'),
      TK('t5', 'Revise for databases exam', 'Uni', '2027-01-11', 'high'), TK('t6', 'Buy Christmas present for mum', 'Personal', '2026-12-23', 'medium'),
      TK('t7', 'Submit statistics essay', 'Uni', '2026-12-15', 'high', true), TK('t8', 'Hand in timesheet', 'Job', '2026-12-27', 'low'),
    ];
    s.notes.folders = ['Uni', 'Personal'];
    s.notes.items = [
      N('n1', 'Personal', 'Packing list home', '- Passport\n- Laptop\n- Presents\n- Warm jacket', '2026-12-19'),
      N('n2', 'Uni', 'Exam topics', 'Normalisation, indexes, transactions, SQL joins.\nAllowed calculator: CalcPro FX-85 (non-graphing). Graphing calculators are not allowed.', '2026-12-16'),
      N('n3', 'Personal', 'Budget plan', 'Food budget 250 dollars a month. Rent 450.', '2026-12-01'),
      N('n4', 'Personal', 'Gift ideas', 'Mum: loves tea. Dad: socks?', '2026-12-05'),
      N('n5', 'Uni', 'Group project split', 'Mei: queries. Jonas: ER diagram. Priya: report. Alex: indexes.', '2026-12-14'),
    ];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: 'Monthly budget', cols: ['Category', 'Budget ($)', 'Spent this month ($)'], updated: '2026-12-10',
        note: 'Update the Spent column from the bank app.', rows: [['Rent', '450', '450'], ['Groceries', '250', '120'], ['Eating out', '60', '35'], ['Transport', '40', '22'], ['Fun', '50', '18']]},
      {id: 'd2', kind: 'doc', title: 'Group report draft', body: '1. Introduction\n2. Schema design\n3. Indexes (Alex)\n4. Results', updated: '2026-12-20'},
      {id: 'd3', kind: 'doc', title: 'Reflection draft', body: 'What I learned this term...', updated: '2026-12-12'},
    ];
    s.files.folders = ['Lectures', 'Coursework', 'Admin', 'Downloads', 'Photos'];
    s.files.items = [
      F('db-lecture-01.pdf', 'Lectures', 1200, '2026-09-28'), F('db-lecture-02.pdf', 'Lectures', 1350, '2026-10-05'), F('db-lecture-03.pdf', 'Lectures', 980, '2026-10-12'),
      F('db-lecture-04.pdf', 'Lectures', 1500, '2026-10-19'), F('db-lecture-05.pdf', 'Lectures', 1720, '2026-10-26'), F('db-lecture-06.pdf', 'Lectures', 1100, '2026-11-02'),
      F('stats-essay-final.docx', 'Coursework', 85, '2026-12-14'), F('db-coursework-brief.pdf', 'Coursework', 300, '2026-11-20'),
      F('student-id.jpg', 'Admin', 400, '2026-09-10'), F('tenancy-agreement.pdf', 'Admin', 1100, '2026-08-30'),
      F('zoom-installer.dmg', 'Downloads', 72000, '2026-11-02'), F('python-3.13-installer.dmg', 'Downloads', 45000, '2026-10-15'),
      F('lecture-notes-week9.pdf', 'Downloads', 600, '2026-11-25'), F('flat-party.jpg', 'Photos', 2900, '2026-12-05'),
    ];
    s.shop.products = s.shop.products.concat([
      P('k1', 'CalcPro FX-85 Scientific Calculator', 'Electronics', 14.99, 4.7, 5200, 50, 'Non-graphing scientific calculator. Allowed in most exams.'),
      P('k2', 'CalcPro FX-991 Advanced Scientific Calculator', 'Electronics', 24.99, 4.8, 3100, 30, 'Advanced scientific calculator with spreadsheet mode.'),
      P('k3', 'Graphing Calculator GX-20', 'Electronics', 89.00, 4.6, 700, 8, 'Colour graphing calculator.'),
      P('w1', 'Jasmine Tea Gift Tin', 'Groceries', 18.00, 4.4, 230, 20, 'Loose leaf jasmine tea, 100 g.'),
      P('w2', 'Earl Grey Collection Box', 'Groceries', 26.00, 4.7, 410, 15, 'Six Earl Grey blends.'),
      P('w3', 'Luxury Tea Chest, 12 teas', 'Groceries', 45.00, 4.9, 180, 6, 'Wooden chest with 12 teas.'),
      P('w4', 'Herbal Tea Sampler', 'Groceries', 12.00, 4.1, 320, 40, 'Twenty herbal tea bags.'),
      P('w5', 'Tea Lover Mug and Infuser Set', 'Kitchen', 29.50, 4.6, 140, 10, 'Mug with steel infuser.'),
      P('bp1', 'TrekLite Laptop Backpack 15.6 inch', 'Bags', 39.00, 4.4, 800, 20, 'Padded laptop sleeve, water bottle pocket.'),
      P('bp2', 'Campus Pro Laptop Backpack 15.6 inch', 'Bags', 46.00, 4.6, 650, 15, 'Padded laptop sleeve, USB charging port.'),
      P('bp3', 'UrbanPack Laptop Backpack 15.6 inch', 'Bags', 42.00, 4.5, 300, 10, 'Roll-top, water resistant.'),
      P('bp4', 'BasicCarry Laptop Backpack 15.6 inch', 'Bags', 36.00, 4.1, 200, 25, 'Padded laptop sleeve.'),
    ]);
    s.shop.codes = [{code: 'CAMPUS25', pct: 25, match: 'Campus Pro', label: 'Campus Pro bags'}, {code: 'SOUND15', pct: 15, match: 'headphones', label: 'headphones'}];
    s.shop.addresses = [{id: 'halls', label: 'Halls', name: 'Alex', line: 'Room 214, Lakeside Halls, Manchester'}, {id: 'mum', label: 'Mum', name: 'Sara', line: 'Rua das Flores 18, Lisbon'}];
    s.shop.orders = [{id: 'ORD-5085', date: '2026-12-15', status: 'Delivered', address: 'halls', addressLabel: 'Halls', total: 89.00, returnBy: '2027-01-14',
      items: [{id: 'k3', name: 'Graphing Calculator GX-20', price: 89.00, qty: 1, returned: false}]}];
    const ct = commonTravel();
    s.travel.flights = ct.flights.concat([
      FL('l1', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-23', '06:10', '09:00', 0, '', 'Beeline', 'BL500', 142),
      FL('l2', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-23', '13:20', '19:35', 1, 'Paris', 'Northjet', 'NJ612', 88),
      FL('l3', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-23', '08:40', '15:10', 1, 'Dublin', 'GreenIsle', 'GI730', 97),
      FL('l4', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-23', '17:45', '20:35', 0, '', 'Beeline', 'BL504', 79),
      FL('l5', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-23', '11:00', '13:55', 0, '', 'SkyLark', 'SL90', 165),
      FL('l6', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-24', '07:30', '10:20', 0, '', 'Beeline', 'BL502', 69),
      FL('l7', 'MAN', 'Manchester', 'LIS', 'Lisbon', '2026-12-22', '20:00', '22:50', 0, '', 'Beeline', 'BL506', 99),
    ]);
    s.travel.hotels = ct.hotels;
    s.bank.accounts = [{id: 'Everyday', name: 'Everyday', kind: 'Student account', number: 'Demo account 31', balance: 642.18},
      {id: 'Savings', name: 'Savings', kind: 'Savings account', number: 'Demo account 32', balance: 1150.00}];
    s.bank.bills = [
      {id: 'bl1', payee: 'Kofi (internet share)', ref: 'December internet', amount: 24.00, due: '2026-12-24', paid: false, cat: 'Bills'},
      {id: 'bl2', payee: 'TalkMobile phone', ref: 'Student plan', amount: 15.00, due: '2026-12-28', paid: false, cat: 'Bills'},
      {id: 'bl3', payee: 'University library fine', ref: 'Overdue book', amount: 2.00, due: '2026-12-31', paid: false, cat: 'Fees'},
      {id: 'bl4', payee: 'Lakeside Halls rent', ref: 'Room 214', amount: 450.00, due: '2026-12-01', paid: true, paidFrom: 'Everyday', paidOn: '2026-12-01', cat: 'Rent'},
    ];
    const A = 'Everyday';
    s.bank.tx = [
      X('2026-11-01', 'Lakeside Halls rent', 'Rent', -450.00, A), X('2026-11-04', 'FreshMart', 'Groceries', -38.10, A), X('2026-11-10', 'FreshMart', 'Groceries', -44.60, A),
      X('2026-11-15', 'Bean There payroll', 'Income', 360.00, A), X('2026-11-19', 'Pizza Tuesday', 'Eating out', -9.50, A), X('2026-11-24', 'FreshMart', 'Groceries', -52.30, A),
      X('2026-12-01', 'Lakeside Halls rent', 'Rent', -450.00, A), X('2026-12-02', 'FreshMart', 'Groceries', -32.40, A), X('2026-12-04', 'Bus pass', 'Transport', -22.00, A),
      X('2026-12-06', 'Corner Shop', 'Groceries', -11.85, A), X('2026-12-08', 'Noodle House', 'Eating out', -12.50, A), X('2026-12-09', 'FreshMart', 'Groceries', -41.20, A),
      X('2026-12-14', 'FreshMart', 'Groceries', -28.75, A), X('2026-12-15', 'Bean There payroll', 'Income', 380.00, A), X('2026-12-15', 'Shop order ORD-5085', 'Shopping', -89.00, A),
      X('2026-12-17', 'Cinema', 'Fun', -9.00, A), X('2026-12-18', 'Market stall', 'Groceries', -9.50, A), X('2026-12-19', 'Burger Bar', 'Eating out', -14.80, A),
      X('2026-12-20', 'FreshMart', 'Groceries', -37.30, A),
    ];
    return s;
  };
})();

// ================================================================ PARENT: Priya, works from home part time, partner Jonas, kids Kai (9) and Nora (6)
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.parent = function () {
    const s = base({name: 'Priya', email: 'priya@homemail.example.com'});
    const sch = 'greenfield-primary.example.org';
    s.contacts = [
      {name: 'Jonas (partner)', email: 'jonas@homemail.example.com'}, {name: "Lina (Kai's teacher)", email: 'lina@' + sch}, {name: 'Greenfield Primary office', email: 'office@' + sch},
      {name: 'Sunnyside Clinic', email: 'appointments@sunnyside-clinic.example.com'}, {name: 'Omar (swim coach)', email: 'coach@dolphins-swim.example.org'},
      {name: 'Mum (Sara)', email: 'sara@mailbox.example.com'}, {name: "Maya (Zoe's mum)", email: 'maya@mailbox.example.com'},
      {name: 'Kofi (neighbour)', email: 'kofi@mailbox.example.com'}, {name: 'Hana (babysitter)', email: 'hana@mailbox.example.com'},
    ];
    s.mail.messages = [
      M('p1', 'lina@' + sch, 'Winter play: costumes', 'Dear parents,\n\nKai is playing a snowman in the winter play on Thursday 7 January at 14:00 in the school hall. Please send in a plain white t-shirt and a white winter hat by Monday 4 January.\n\nMs Lina', '2026-12-21', '18:00'),
      M('p2', 'appointments@sunnyside-clinic.example.com', 'Appointment reminder: Nora', 'Dear Priya,\n\nNora\'s check-up is on Wednesday 23 December at 16:15 with Dr. Mei, room 3. Please email us her vaccination record before the visit.\n\nSunnyside Clinic', T, '07:00'),
      M('p3', 'coach@dolphins-swim.example.org', 'Holiday training schedule', 'Hi swimmers and parents,\n\nThere is no training from 24 December to 3 January. Training starts again on Tuesday 5 January at 17:30.\n\nCoach Omar', '2026-12-20', '12:00'),
      M('p4', 'maya@mailbox.example.com', "Zoe's birthday party", 'Hi Priya,\n\nZoe turns 6! We are having a party on Sunday 27 December, 14:00 to 16:00 at Jump Park. Nora is invited. Please let me know by Wednesday if she can come.\n\nMaya', '2026-12-21', '09:30'),
      M('p5', 'sara@mailbox.example.com', 'Our flight details', 'Hello darling,\n\nWe land on Saturday 26 December at 11:40, flight GI442 from Dublin, terminal 2. Can\'t wait to see the kids!\n\nMum', '2026-12-20', '20:00'),
      M('p6', 'office@' + sch, 'Year 4 trip payment', 'Dear parents,\n\nThe Year 4 museum trip costs $12. Please pay it through your bank\'s saved bills by 23 December.\n\nGreenfield Primary office', '2026-12-19', '10:00'),
      M('p7', 'orders@freshcart.example.com', 'Your FreshCart order is confirmed', 'Your groceries arrive on Wednesday 23 December between 18:00 and 19:00.', T, '06:50', {name: 'FreshCart'}),
      M('p8', 'hana@mailbox.example.com', "Babysitting on New Year's Eve", 'Hi Priya,\n\nHappy to babysit on New Year\'s Eve from 19:00 to 01:00. My rate is $15 an hour.\n\nHana', '2026-12-21', '15:20'),
      M('p9', 'kofi@mailbox.example.com', 'Parcel for you', 'Hi, I took in a parcel for you this morning. It is at our place, come by any time.\n\nKofi', T, '09:05'),
      M('p10', 'billing@aquacity.example.com', 'Your water bill', 'Your water bill of $58.20 is due on 28 December.', '2026-12-15', '08:00', {name: 'AquaCity Water'}),
      M('p11', 'news@kidscraft.example.com', 'KidsCraft weekly: snowflake crafts', 'Ten easy snowflake crafts for the holidays.', T, '05:45', {name: 'KidsCraft'}),
      M('p12', 'sale@toytown.example.com', 'ToyTown winter sale: up to 50% off', 'Huge savings on toys and games this week only.', '2026-12-21', '07:00', {name: 'ToyTown'}),
      M('p13', 'lina@' + sch, 'Class photo order form', 'Order forms for class photos are due in January.', '2026-12-16', '13:00', {att: [['class-photo-form.pdf', 150]]}),
    ].concat(filler());
    s.cal.events = [
      E('c1', 'School run', T, '08:15', '08:45', [], ''), E('c2', 'Work (from home)', T, '09:00', '15:00', [], 'Home office'),
      E('c3', 'Pick up kids', T, '15:15', '15:45', [], 'Greenfield Primary'), E('c4', 'Kai swim training', T, '17:30', '18:30', [], 'Dolphins pool'),
      E('c5', 'Nora ballet', '2026-12-23', '10:00', '11:00', [], 'Dance studio'), E('c6', 'Kai swim training', '2026-12-24', '17:30', '18:30', [], 'Dolphins pool'),
      E('c7', 'Christmas Eve dinner', '2026-12-24', '19:00', '21:30', ['jonas@homemail.example.com'], 'Home'),
      E('c8', 'Kai swim training', '2026-12-29', '17:30', '18:30', [], 'Dolphins pool'), E('c9', 'Kai swim training', '2026-12-31', '17:30', '18:30', [], 'Dolphins pool'),
      E('c10', 'Kai swim training', '2027-01-05', '17:30', '18:30', [], 'Dolphins pool'), E('c11', 'Kai swim training', '2027-01-07', '17:30', '18:30', [], 'Dolphins pool'),
      E('c12', 'Dentist for Kai', '2027-01-06', '09:00', '09:30', [], 'Smile Clinic'),
    ];
    s.chat.convs = [
      C('family', 'channel', 'family', [['Jonas', 'Who is cooking on Christmas Eve, you or me?', '08:40'], ['Mum', 'Bringing the pudding!', '09:00']], 2, {members: ['Jonas', 'Mum', 'Priya']}),
      C('class-4b-parents', 'channel', 'class-4b-parents', [['Maya', 'Does anyone have a spare white t-shirt, age 9-10?', '07:30'], ['Kofi', 'Try the shop, they are cheap.', '07:45']], 2),
      C('dm-jonas', 'dm', 'Jonas', [['Jonas', 'Can you pick up Nora from ballet tomorrow? I have a late meeting.', '08:50']], 1),
      C('dm-hana', 'dm', 'Hana', [['Hana', 'Sent you an email about New Year\'s Eve.', '15:21', '2026-12-21']], 0),
    ];
    s.tasks.lists = ['Family', 'Groceries', 'Home'];
    s.tasks.items = [
      TK('t1', 'Milk', 'Groceries', '', 'medium'), TK('t2', 'Bread', 'Groceries', '', 'medium'), TK('t3', 'Apples', 'Groceries', '', 'low', true),
      TK('t4', 'Renew Nora\'s passport', 'Family', '2027-02-01', 'medium'), TK('t5', 'Book haircut for Kai', 'Family', '2026-12-30', 'low'),
      TK('t6', 'Fix the leaking tap', 'Home', '', 'medium'), TK('t7', 'Pay water bill', 'Home', '2026-12-28', 'medium'), TK('t8', 'Wrap presents', 'Family', '2026-12-23', 'high'),
    ];
    s.notes.folders = ['Family', 'Home'];
    s.notes.items = [
      N('n1', 'Family', "Kids' sizes", 'Kai: shoes 33, t-shirt age 9-10, hat size M.\nNora: shoes 28, t-shirt age 6-7, hat size S.', '2026-11-20'),
      N('n2', 'Family', 'Christmas dinner plan', 'Turkey for 6. Mum brings pudding. Jonas does the potatoes.', '2026-12-18'),
      N('n3', 'Family', 'Gift list', 'Kai: football boots. Nora: art set. Jonas: book.', '2026-12-01'),
      N('n4', 'Home', 'Babysitter info', 'Hana: $15 an hour, knows the bedtime routine.', '2026-10-02'),
    ];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: 'Family budget December', cols: ['Category', 'Budget ($)', 'Spent ($)'], updated: '2026-12-15', rows: [['Groceries', '450', '310'], ['Kids activities', '150', '120'], ['Gifts', '300', '180']]},
      {id: 'd2', kind: 'doc', title: 'Holiday ideas', body: 'February half term: Lisbon? 4 nights from 13 Feb. Need a family room with breakfast, under 150 a night.', updated: '2026-12-10'},
    ];
    s.files.folders = ['Documents', 'School', 'Photos', 'Downloads'];
    s.files.items = [
      F('kai-passport-scan.pdf', 'Documents', 800, '2025-06-01'), F('nora-vaccination-record.pdf', 'Documents', 240, '2026-03-14'),
      F('kai-vaccination-record.pdf', 'Documents', 250, '2026-03-14'), F('home-insurance-2026.pdf', 'Documents', 1200, '2026-01-10'),
      F('school-newsletter-dec.pdf', 'School', 500, '2026-12-01'), F('term-dates-2027.pdf', 'School', 120, '2026-09-01'),
      F('IMG_7001.jpg', 'Photos', 3100, '2026-12-05'), F('IMG_7002.jpg', 'Photos', 3000, '2026-12-05'), F('IMG_7020.jpg', 'Photos', 2900, '2026-12-12'),
      F('jump-park-waiver.pdf', 'Downloads', 90, '2026-12-21'),
    ];
    s.shop.products = s.shop.products.concat([
      P('s1', 'Kids Plain White T-shirt, age 7-8', 'Kids clothing', 6.99, 4.5, 820, 30, 'Cotton.'), P('s2', 'Kids Plain White T-shirt, age 9-10', 'Kids clothing', 6.99, 4.5, 790, 30, 'Cotton.'),
      P('s3', 'Kids Plain White T-shirt, age 11-12', 'Kids clothing', 7.49, 4.5, 500, 30, 'Cotton.'),
      P('s4', 'Kids Knit Winter Hat, white, size S', 'Kids clothing', 9.50, 4.6, 260, 20, 'Soft knit.'), P('s5', 'Kids Knit Winter Hat, white, size M', 'Kids clothing', 9.50, 4.6, 240, 20, 'Soft knit.'),
      P('s6', 'Kids Knit Winter Hat, red, size M', 'Kids clothing', 9.50, 4.7, 300, 20, 'Soft knit.'),
      P('s7', 'Snowman Costume, complete, age 9-10', 'Kids clothing', 34.99, 4.2, 90, 6, 'Full costume with hat.'),
      P('s8', 'Kids Snow Boots, size 28', 'Kids clothing', 29.00, 4.4, 140, 8, 'Waterproof.'), P('s9', 'Kids Snow Boots, size 33', 'Kids clothing', 32.00, 4.4, 120, 8, 'Waterproof.'),
      P('s10', 'BrickBuild Fire Station', 'Toys and games', 59.99, 4.8, 900, 12, '520 pieces, age 6+.'), P('s11', 'Art Set, 80 pieces', 'Toys and games', 24.00, 4.5, 400, 20, 'Pencils, crayons, paints.'),
      Object.assign(P('lb1', 'SnackPal Kids Lunch Box', 'Kids', 8.99, 4.4, 520, 25, 'Three compartments, leak proof.'), {delivery: 4.99}),
      Object.assign(P('lb2', 'BentoBuddy Kids Lunch Box', 'Kids', 10.50, 4.5, 610, 20, 'Four compartments, leak proof.'), {delivery: 0}),
      Object.assign(P('lb3', 'LunchMate Insulated Kids Lunch Bag', 'Kids', 9.75, 4.3, 300, 15, 'Keeps food cool for 6 hours.'), {delivery: 3.50}),
      Object.assign(P('lb4', 'Kids Lunch Box with Water Bottle', 'Kids', 12.99, 4.6, 410, 10, 'Lunch box and 400 ml bottle.'), {delivery: 0}),
    ]);
    s.shop.addresses = [{id: 'home', label: 'Home', name: 'Priya', line: 'Oak Lane 14'}, {id: 'mum', label: 'Mum', name: 'Sara', line: 'Harbour View 3, Dublin'}];
    s.shop.orders = [{id: 'ORD-5079', date: '2026-12-12', status: 'Delivered', address: 'home', addressLabel: 'Home', total: 83.99, returnBy: '2027-01-11',
      items: [{id: 's10', name: 'BrickBuild Fire Station', price: 59.99, qty: 1, returned: false}, {id: 's11', name: 'Art Set, 80 pieces', price: 24.00, qty: 1, returned: false}]}];
    s.shop.payWith = 'Family account';
    s.travel.payWith = 'Family account';
    const ct = commonTravel();
    s.travel.flights = ct.flights.concat([FL('pf1', 'DUB', 'Dublin', 'LHR', 'London', '2026-12-26', '10:20', '11:40', 0, '', 'GreenIsle', 'GI442', 120)]);
    s.travel.hotels = ct.hotels.concat([
      H('ph1', 'Lisbon', 'Alfama Family Suites', 165, 9.2, 0.9, true), H('ph2', 'Lisbon', 'Belem Garden Hotel', 142, 8.9, 5.5, true),
      H('ph3', 'Lisbon', 'Baixa Budget Rooms', 79, 7.4, 0.5, true), H('ph4', 'Lisbon', 'Chiado Apartments', 138, 9.0, 0.6, false),
      H('ph5', 'Lisbon', 'Lisbon Riverside Inn', 121, 8.6, 2.0, true), H('ph6', 'Lisbon', 'Graca Hilltop Hotel', 149, 8.7, 1.4, true),
    ]);
    s.bank.accounts = [{id: 'Family', name: 'Family', kind: 'Joint current account', number: 'Demo account 41', balance: 4210.00},
      {id: 'Everyday', name: 'Everyday', kind: 'Current account', number: 'Demo account 42', balance: 1330.40},
      {id: 'Savings', name: 'Savings', kind: 'Savings account', number: 'Demo account 43', balance: 9600.00}];
    s.bank.bills = [
      {id: 'bl1', payee: 'Greenfield Primary', ref: 'Year 4 trip, Kai', amount: 12.00, due: '2026-12-23', paid: false, cat: 'Kids activities'},
      {id: 'bl2', payee: 'Greenfield Primary', ref: 'Lunch top-up, Nora', amount: 25.00, due: '2027-01-04', paid: false, cat: 'Kids activities'},
      {id: 'bl3', payee: 'AquaCity water', ref: 'Account 7781', amount: 58.20, due: '2026-12-28', paid: false, cat: 'Bills'},
      {id: 'bl4', payee: 'FiberNet internet', ref: 'Account 99-12', amount: 39.99, due: '2027-01-02', paid: false, cat: 'Bills'},
      {id: 'bl5', payee: 'Council tax', ref: 'Oak Lane 14', amount: 145.00, due: '2027-01-01', paid: false, cat: 'Bills'},
      {id: 'bl6', payee: 'Dolphins Swim Club', ref: 'Kai, December', amount: 40.00, due: '2026-12-01', paid: true, paidFrom: 'Family', paidOn: '2026-11-30', cat: 'Kids activities'},
    ];
    const F2 = 'Family';
    s.bank.tx = [
      X('2026-11-02', 'FreshCart', 'Groceries', -112.40, F2), X('2026-11-06', 'FreshMart', 'Groceries', -48.30, F2), X('2026-11-10', 'FreshCart', 'Groceries', -98.75, F2),
      X('2026-11-16', 'FreshCart', 'Groceries', -101.25, F2), X('2026-11-23', 'FreshMart', 'Groceries', -52.00, F2), X('2026-11-25', 'Salary Jonas', 'Income', 3600.00, F2),
      X('2026-11-26', 'Salary Priya', 'Income', 1900.00, F2), X('2026-11-30', 'Dolphins Swim Club', 'Kids activities', -40.00, F2),
      X('2026-12-01', 'FreshCart', 'Groceries', -96.40, F2), X('2026-12-03', 'Petrol station', 'Transport', -61.00, F2), X('2026-12-05', 'FreshMart', 'Groceries', -42.15, F2),
      X('2026-12-08', 'FreshCart', 'Groceries', -104.80, F2), X('2026-12-10', 'Pizza night', 'Eating out', -38.60, F2), X('2026-12-12', 'Bakery', 'Groceries', -12.60, F2),
      X('2026-12-12', 'Shop order ORD-5079', 'Shopping', -83.99, F2), X('2026-12-15', 'FreshCart', 'Groceries', -88.25, F2), X('2026-12-17', 'Ballet term fee', 'Kids activities', -80.00, F2),
      X('2026-12-19', 'FreshMart', 'Groceries', -51.80, F2), X('2026-12-20', 'Toy shop', 'Shopping', -45.00, F2),
    ];
    return s;
  };
})();

// ================================================================ MANAGER: Mei, engineering manager at Lumen Analytics (London)
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;
  SEEDS.manager = function () {
    const d = 'lumen.example.com';
    const s = base({name: 'Mei', email: 'mei@' + d});
    s.contacts = [
      {name: 'Omar (engineer)', email: 'omar@' + d}, {name: 'Lina (engineer)', email: 'lina@' + d}, {name: 'Kofi (engineer)', email: 'kofi@' + d},
      {name: 'Jonas (director)', email: 'jonas@' + d}, {name: 'Sara (HR)', email: 'sara@' + d}, {name: 'Leo (finance)', email: 'leo@' + d},
      {name: 'Maya (office manager)', email: 'maya@' + d}, {name: 'Priya (Nordlicht Retail)', email: 'priya@nordlicht-retail.example.com'},
      {name: 'Sam (DataPipe)', email: 'sam@datapipe.example.com'}, {name: 'Hana (candidate)', email: 'hana@mailbox.example.com'},
    ];
    s.mail.messages = [
      M('m1', 'lina@' + d, 'Leave request: 4 to 8 January', 'Hi Mei,\n\nI would like to take annual leave from Monday 4 January to Friday 8 January 2027. Omar has agreed to cover my code reviews.\n\nThanks,\nLina', T, '08:10'),
      M('m2', 'priya@nordlicht-retail.example.com', 'Escalation: dashboard export failing', 'Hi Mei,\n\nOur weekly dashboard export has failed three times since Friday. Our finance team depends on it. We need an update today.\n\nPriya, Nordlicht Retail', T, '07:30'),
      M('m3', 'jonas@' + d, 'Q1 hiring numbers by Wednesday noon', 'Hi Mei,\n\nFor the budget meeting, please send me the total yearly cost of the roles you plan to hire in Q1. The numbers are in your headcount sheet. I need it by Wednesday noon.\n\nJonas', '2026-12-21', '17:05'),
      M('m4', 'sara@' + d, 'Interview feedback for Hana due Thursday', 'Hi Mei, please write up your interview feedback for Hana (backend role) in the feedback doc by Thursday.\n\nSara', '2026-12-21', '11:00'),
      M('m5', 'sam@datapipe.example.com', 'DataPipe contract renewal', 'Hi Mei,\n\nYour DataPipe contract renews on 1 February. The new price is $18,000 a year, up from $15,600 this year. Let us know by 15 January if you want to change plans.\n\nSam, DataPipe', '2026-12-18', '14:00', {att: [['datapipe-renewal-2027.pdf', 230]]}),
      M('m6', 'leo@' + d, 'Team offsite budget approved', 'Hi Mei,\n\nThe offsite budget is approved: $2,400 in total for up to 8 people.\n\nLeo', '2026-12-20', '10:15'),
      M('m7', 'maya@' + d, 'Holiday gifts for your team', 'Hi managers,\n\nYou can spend up to $25 per person on a holiday gift for each of your direct reports. Please order through the shop, it is paid from the team account.\n\nMaya', '2026-12-19', '12:00'),
      M('m8', 'omar@' + d, 'Can we move our 1:1?', 'Hi Mei, could we move today\'s 1:1 to tomorrow, same time? I have a dentist appointment.\n\nOmar', T, '08:40'),
      M('m9', 'kofi@' + d, 'Sick today', 'Hi Mei, I am feeling unwell and taking a sick day today. Sorry!\n\nKofi', T, '07:05'),
      M('m10', 'priya@nordlicht-retail.example.com', 'Your visit in January', 'Hi Mei,\n\nLooking forward to seeing you at our Copenhagen office on Tuesday 19 January 2027 at 10:00. We are on Havnegade, close to the city centre.\n\nPriya', '2026-12-17', '16:00'),
      M('m11', 'news@techleaders.example.com', 'TechLeaders weekly: hiring in 2027', 'What engineering leaders plan for next year.', T, '06:00', {name: 'TechLeaders'}),
      M('m12', 'jonas@' + d, 'Board deck review', 'Draft board deck attached, comments welcome.', '2026-12-16', '09:00', {att: [['board-deck-q4.pdf', 2600]]}),
      M('m13', 'hello@leadconf.example.com', 'LeadConf 2027 call for speakers', 'Submit your talk by 31 January.', '2026-12-21', '08:30', {name: 'LeadConf'}),
    ].concat(filler());
    s.cal.events = [
      E('c1', 'Leads sync', T, '09:00', '09:30', ['jonas@' + d], 'Room Atlas'), E('c2', '1:1 Lina', T, '10:00', '10:30', ['lina@' + d], 'Room Atlas'),
      E('c3', 'Client call: Nordlicht', T, '11:00', '12:00', ['priya@nordlicht-retail.example.com'], 'Video call'), E('c4', '1:1 Kofi', T, '13:00', '13:30', ['kofi@' + d], 'Room Atlas'),
      E('c5', '1:1 Omar', T, '14:00', '14:30', ['omar@' + d], 'Room Atlas'), E('c6', 'Hiring debrief: Hana', T, '15:00', '16:00', ['sara@' + d, 'omar@' + d], 'Room Orion'),
      E('c7', 'Budget review with Leo', T, '16:30', '17:00', ['leo@' + d], 'Room Atlas'),
      E('c8', 'Leads sync', '2026-12-23', '09:00', '09:30', ['jonas@' + d], 'Room Atlas'), E('c9', 'Q1 planning', '2026-12-23', '10:00', '11:30', ['jonas@' + d], 'Room Orion'),
      E('c10', 'Lunch with Jonas', '2026-12-23', '13:00', '14:00', ['jonas@' + d], 'Canteen'),
      E('c11', '1:1 Kofi', '2026-12-29', '13:00', '13:30', ['kofi@' + d], 'Room Atlas'), E('c12', '1:1 Omar', '2026-12-29', '14:00', '14:30', ['omar@' + d], 'Room Atlas'),
      E('c13', 'Performance review prep', '2027-01-05', '09:00', '11:00', [], ''),
    ];
    s.cal.busy = {
      ['omar@' + d]: [{date: '2026-12-23', start: '11:00', end: '12:30'}, {date: '2026-12-23', start: '15:00', end: '15:30'}],
      ['lina@' + d]: [{date: '2026-12-23', start: '12:30', end: '13:00'}, {date: '2026-12-23', start: '16:30', end: '17:00'}],
      ['kofi@' + d]: [{date: '2026-12-23', start: '14:00', end: '15:30'}],
      ['jonas@' + d]: [{date: '2026-12-23', start: '15:00', end: '17:00'}],
    };
    s.chat.convs = [
      C('team-core', 'channel', 'team-core', [['Kofi', 'Out sick today, sorry all.', '07:06'], ['Omar', 'The export bug looks like date parsing again.', '08:30'],
        ['Lina', 'Retro this week or after the break?', '08:45']], 3, {members: ['Omar', 'Lina', 'Kofi', 'Mei']}),
      C('eng-leads', 'channel', 'eng-leads', [['Jonas', 'Hiring numbers from everyone by Wednesday noon please.', '17:10', '2026-12-21']], 1),
      C('dm-jonas', 'dm', 'Jonas', [['Jonas', 'Do not forget the Q1 hiring numbers.', '08:00']], 1),
      C('dm-lina', 'dm', 'Lina', [['Lina', 'Sent you my leave request by email.', '08:11']], 1),
    ];
    s.tasks.lists = ['Management', 'Hiring', 'Personal'];
    s.tasks.items = [
      TK('t1', 'Interview feedback for Hana', 'Hiring', '2026-12-24', 'high'), TK('t2', 'Send Q1 hiring numbers to Jonas', 'Management', '2026-12-23', 'high'),
      TK('t3', 'DataPipe renewal decision', 'Management', '2027-01-15', 'medium'), TK('t4', 'Order team holiday gifts', 'Management', '2026-12-23', 'medium'),
      TK('t5', 'Write performance reviews', 'Management', '2027-01-20', 'medium'), TK('t6', 'Book Copenhagen trip', 'Personal', '2027-01-05', 'medium'),
      TK('t7', 'Approve November expenses', 'Management', '2026-12-18', 'low', true),
    ];
    s.notes.folders = ['Team', 'Personal'];
    s.notes.items = [
      N('n1', 'Team', 'Retro topics', '- Release process\n- Flaky tests', '2026-12-18'),
      N('n2', 'Team', 'Team rules', 'At most one engineer on leave on the same day. Leave goes in the leave tracker.', '2026-09-01'),
      N('n3', 'Team', '1:1 notes Omar', 'Wants to lead the export rewrite. Ask about mentoring Kofi.', '2026-12-15'),
      N('n4', 'Personal', 'Reading list', 'An Elegant Puzzle. The Manager\'s Path.', '2026-11-11'),
    ];
    s.docs.items = [
      {id: 'd1', kind: 'sheet', title: 'Team headcount and budget', cols: ['Name or role', 'Title', 'Status', 'Yearly cost ($)'], updated: '2026-12-12',
        rows: [['Omar', 'Senior engineer', 'Active', '96000'], ['Lina', 'Engineer', 'Active', '82000'], ['Kofi', 'Engineer', 'Active', '80000'],
          ['Open role', 'Backend engineer', 'Hiring Q1', '85000'], ['Open role', 'QA engineer', 'Hiring Q1', '70000'], ['Open role', 'Data engineer', 'Hiring Q2', '90000'],
          ['Open role', 'Engineering intern', 'Hiring Q3', '30000']]},
      {id: 'd2', kind: 'sheet', title: 'Leave tracker', cols: ['Name', 'From', 'To', 'Type'], updated: '2026-12-10',
        rows: [['Omar', '28 Dec 2026', '31 Dec 2026', 'Annual'], ['Kofi', '11 Jan 2027', '15 Jan 2027', 'Annual'], ['Mei', '15 Feb 2027', '19 Feb 2027', 'Annual']]},
      {id: 'd3', kind: 'doc', title: 'Interview feedback: Hana', body: 'Candidate: Hana\nRole: Backend engineer\n\nStrengths:\n\nConcerns:\n\nRecommendation:\n', updated: '2026-12-21'},
      {id: 'd4', kind: 'doc', title: 'Q1 OKRs', body: 'Objective 1: Make exports reliable.\nObjective 2: Hire two engineers.', updated: '2026-12-02'},
    ];
    s.files.folders = ['Team', 'Contracts', 'Downloads', 'Personal'];
    s.files.items = [
      F('team-org-chart.pdf', 'Team', 300, '2026-11-01'), F('datapipe-contract-2026.pdf', 'Contracts', 640, '2026-02-01'), F('nordlicht-sow.pdf', 'Contracts', 520, '2026-06-15'),
      F('board-deck-q3.pdf', 'Downloads', 2400, '2026-09-20'), F('offsite-venues.xlsx', 'Downloads', 60, '2026-12-20'), F('passport-scan.pdf', 'Personal', 900, '2025-05-05'),
    ];
    s.shop.products = s.shop.products.concat([
      P('g1', 'Gourmet Chocolate Box', 'Gifts', 22.00, 4.6, 980, 30, 'Twenty-four handmade chocolates.'),
      P('g2', 'Artisan Coffee Gift Set', 'Gifts', 24.50, 4.8, 640, 20, 'Three single-origin coffees and a mug.'),
      P('g3', 'Desk Plant in Ceramic Pot', 'Gifts', 19.00, 4.4, 300, 25, 'Easy-care plant.'),
      P('g4', 'Premium Notebook and Pen Set', 'Gifts', 27.00, 4.9, 410, 15, 'Leather notebook and metal pen.'),
      P('g5', 'Scented Candle Trio', 'Gifts', 18.00, 4.2, 200, 40, 'Three winter scents.'),
      P('g6', 'Coffee Gift Set Deluxe', 'Gifts', 32.00, 4.9, 150, 10, 'Five coffees and a grinder.'),
      P('g7', 'Tea and Biscuits Hamper', 'Gifts', 25.00, 4.7, 220, 12, 'Tea and shortbread.'),
    ]);
    s.shop.payWith = 'Team account';
    s.shop.addresses = [{id: 'office', label: 'Office', name: 'Mei, Lumen Analytics', line: 'Kings Yard 9, London'}, {id: 'home', label: 'Home', name: 'Mei', line: 'Flat 2, Elm Row, London'}];
    const ct = commonTravel();
    s.travel.flights = ct.flights.concat([
      FL('k1', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-18', '07:00', '09:55', 0, '', 'Northjet', 'NJ51', 148),
      FL('k2', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-18', '12:30', '15:25', 0, '', 'SkyLark', 'SL303', 121),
      FL('k3', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-18', '16:40', '19:35', 0, '', 'Beeline', 'BL712', 109),
      FL('k4', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-18', '18:00', '23:10', 1, 'Amsterdam', 'Northjet', 'NJ57', 79),
      FL('k5', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-18', '20:30', '23:25', 0, '', 'Beeline', 'BL716', 84),
      FL('k6', 'LHR', 'London', 'CPH', 'Copenhagen', '2027-01-19', '06:00', '08:55', 0, '', 'Beeline', 'BL710', 69),
      FL('k7', 'CPH', 'Copenhagen', 'LHR', 'London', '2027-01-19', '17:30', '18:35', 0, '', 'SkyLark', 'SL308', 115),
      FL('mu1', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '06:00', '08:55', 0, '', 'Beeline', 'BL640', 139),
      FL('mu2', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '07:10', '11:40', 1, 'Amsterdam', 'Northjet', 'NJ88', 92),
      FL('mu3', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '08:30', '13:20', 1, 'Frankfurt', 'SkyLark', 'SL512', 74),
      FL('mu4', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '09:45', '12:40', 0, '', 'Beeline', 'BL644', 88),
      FL('mu5', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '05:45', '11:55', 2, 'Brussels, Zurich', 'Northjet', 'NJ94', 85),
      FL('mu6', 'LHR', 'London', 'MUC', 'Munich', '2027-02-04', '06:40', '09:35', 0, '', 'SkyLark', 'SL508', 118),
      FL('mu7', 'LHR', 'London', 'MUC', 'Munich', '2027-02-03', '19:00', '21:55', 0, '', 'Beeline', 'BL648', 65),
    ]);
    s.travel.hotels = ct.hotels.concat([
      H('h1', 'Copenhagen', 'Havnegade Harbour Hotel', 210, 9.0, 0.3, true), H('h2', 'Copenhagen', 'Nyhavn Inn', 175, 8.7, 0.6, true),
      H('h3', 'Copenhagen', 'City Lights Hostel', 70, 7.5, 1.2, false), H('h4', 'Copenhagen', 'Vesterbro Design Hotel', 168, 8.9, 1.4, true),
      H('h5', 'Copenhagen', 'Airport Express Hotel', 120, 8.8, 8.5, true), H('h6', 'Copenhagen', 'Norrebro Studios', 132, 8.3, 2.2, false),
    ]);
    s.bank.accounts = [{id: 'Everyday', name: 'Everyday', kind: 'Current account', number: 'Demo account 51', balance: 2880.10},
      {id: 'Savings', name: 'Savings', kind: 'Savings account', number: 'Demo account 52', balance: 21400.00}, {id: 'Team account', name: 'Team account', kind: 'Company card account', number: 'Demo account 53', balance: 1500.00}];
    s.bank.bills = [
      {id: 'bl1', payee: 'Demo Bank credit card', ref: 'December statement', amount: 1284.60, due: '2026-12-27', paid: false, cat: 'Bills'},
      {id: 'bl2', payee: 'TalkMobile phone', ref: 'Plan 30', amount: 32.00, due: '2026-12-29', paid: false, cat: 'Bills'},
      {id: 'bl3', payee: 'CityPower electricity', ref: 'Customer 66120', amount: 88.10, due: '2027-01-04', paid: false, cat: 'Bills'},
      {id: 'bl4', payee: 'SparkClean cleaner', ref: 'December', amount: 120.00, due: '2026-12-20', paid: true, paidFrom: 'Everyday', paidOn: '2026-12-19', cat: 'Home'},
    ];
    const A = 'Everyday';
    s.bank.tx = [
      X('2026-11-25', 'Lumen Analytics salary', 'Salary', 6200.00, A), X('2026-11-27', 'Elm Row rent', 'Rent', -2100.00, A), X('2026-12-02', 'FreshMart', 'Groceries', -84.10, A),
      X('2026-12-05', 'Theatre tickets', 'Entertainment', -96.00, A), X('2026-12-09', 'FreshMart', 'Groceries', -77.40, A), X('2026-12-12', 'Ramen Ya', 'Dining', -34.00, A),
      X('2026-12-19', 'SparkClean cleaner', 'Home', -120.00, A), X('2026-12-20', 'FreshMart', 'Groceries', -91.30, A),
    ];
    return s;
  };
})();

// ================================================================ MORE PROFESSIONS: lawyer, accountant, designer, recruiter, analyst, marketer, clinic administrator
// A lean seed per person: mail, calendar, a task list, one sheet or two, a few files and one chat channel. Everything else is minimal.
(function () {
  const {T, M, E, TK, N, F, P, FL, H, X, C, filler, base, commonTravel, SEEDS} = window.__seedKit;

  // spec: {name, d, contacts: [[name, local, domain?]], mail: [[id, from, subject, body, date, time, opts?]], events, busy: {local: [[date, start, end]]},
  //        tasks: [[title, list, due, priority, done?]], docs: [doc], files: [[name, folder]], folders, chat: [[from, text]], channel}
  function profession(who, spec) {
    SEEDS[who] = function () {
      const d = spec.d, addr = l => l.includes('@') ? l : l + '@' + d;
      const s = base({name: spec.name, email: spec.name.toLowerCase() + '@' + d});
      s.contacts = spec.contacts.map(([name, l, dom]) => ({name, email: l + '@' + (dom || d)}));
      s.mail.messages = spec.mail.map(m => M(m[0], addr(m[1]), m[2], m[3], m[4], m[5], m[6] || {})).concat(filler());
      s.cal.events = spec.events.map((e, i) => E('c' + (i + 1), e[0], e[1], e[2], e[3], (e[4] || []).map(addr), e[5] || ''));
      Object.keys(spec.busy || {}).forEach(l => { s.cal.busy[addr(l)] = spec.busy[l].map(([date, start, end]) => ({date, start, end})); });
      s.chat.convs = [C(spec.channel, 'channel', spec.channel, spec.chat.map(([from, text], i) => [from, text, '08:' + String(10 + i * 5)]), 1)];
      s.tasks.lists = ['Work', 'Personal'];
      s.tasks.items = spec.tasks.map((t, i) => TK('t' + (i + 1), t[0], t[1], t[2], t[3], t[4]));
      s.notes.folders = ['Work'];
      s.notes.items = [N('n1', 'Work', 'Reminders', spec.note || 'Nothing pending.', '2026-12-18')];
      s.docs.items = spec.docs;
      s.files.folders = spec.folders;
      s.files.items = spec.files.map(([name, folder]) => F(name, folder, 200, '2026-12-18'));
      s.shop.addresses = [{id: 'work', label: 'Work', name: spec.name, line: spec.address}];
      s.bank.accounts = [{id: 'Everyday', name: 'Everyday', kind: 'Current account', number: 'Demo account 90', balance: 2500.00}];
      return s;
    };
  }
  const sheet = (id, title, cols, rows) => ({id, kind: 'sheet', title, cols, rows, updated: '2026-12-18'});

  profession('lawyer', {
    name: 'Nadia', d: 'haledray.example.com', address: 'Chancery Row 4, Leeds', channel: 'litigation-team',
    contacts: [['Marcus (partner)', 'marcus'], ['Mr Okafor (client)', 'okafor', 'mailbox.example.com'], ['County court clerk', 'clerk', 'county-court.example.org']],
    mail: [
      ['m1', 'okafor@mailbox.example.com', 'Lease dispute: when is my hearing?', 'Dear Nadia,\n\nI have lost the date of my hearing against Brightside Properties. Could you remind me when it is?\n\nThank you,\nMr Okafor', '2026-12-21', '17:30'],
      ['m2', 'clerk@county-court.example.org', 'Hearing moved: Okafor v Brightside Properties', 'The hearing listed for 29 December 2026 has been moved to Thursday 7 January 2027 at 10:30, courtroom 3. It is expected to last one and a half hours.\n\nCounty Court listing office', T, '08:05'],
      ['m3', 'marcus', 'December hours for the Okafor matter', 'Nadia, for the client invoice please send me the total hours you have logged on the Okafor matter this month. The time sheet is in the shared folder.\n\nMarcus', T, '08:20'],
      ['m4', 'marcus', 'Partners lunch', 'Lunch on Friday is cancelled.', '2026-12-20', '10:00'],
    ],
    events: [['Okafor v Brightside: hearing', '2026-12-29', '09:30', '11:00', [], 'County Court'], ['Team stand-up', T, '09:00', '09:15', ['marcus']],
             ['Client call: Quinn', T, '14:00', '15:00', []], ['Draft review', '2026-12-23', '10:00', '11:00', []]],
    tasks: [['File skeleton argument for Quinn', 'Work', '2026-12-30', 'high'], ['Renew practising certificate', 'Personal', '2027-01-31', 'medium']],
    docs: [sheet('d1', 'Time sheet December', ['Matter', 'Date', 'Hours'], [
      ['Okafor', '2026-12-02', '2.5'], ['Quinn', '2026-12-03', '6'], ['Okafor', '2026-12-09', '3'], ['Quinn', '2026-12-10', '3.5'],
      ['Okafor', '2026-12-14', '1.5'], ['Harlow', '2026-12-15', '2'], ['Okafor', '2026-12-18', '4'], ['Quinn', '2026-12-21', '5']])],
    folders: ['Cases', 'Downloads', 'Admin'], files: [['okafor-lease.pdf', 'Cases'], ['quinn-bundle.pdf', 'Cases']],
    chat: [['Marcus', 'Remember the filing deadline for Quinn.']],
  });

  profession('accountant', {
    name: 'Tomas', d: 'ledgerline.example.com', address: 'Ledger House, Bristol', channel: 'accounts-team',
    contacts: [['Ines (partner)', 'ines'], ['Harbor Studio', 'accounts', 'harbor-studio.example.com'], ['Greenfield Bakery', 'owner', 'greenfield-bakery.example.com']],
    mail: [
      ['m1', 'accounts@harbor-studio.example.com', 'VAT return: please confirm', 'Hi Tomas,\n\nThe VAT return for Harbor Studio for Q4 must be filed by 31 January 2027. Please prepare it in time. Our team needs two days before the deadline to approve it.\n\nHarbor Studio accounts', T, '08:00'],
      ['m2', 'owner@greenfield-bakery.example.com', 'Which invoices are still open?', 'Hi Tomas, can you tell me what we owe in total on the open invoices? Thanks.', T, '08:30'],
      ['m3', 'ines', 'Year end checklist', 'Please keep the invoice tracker up to date, it is what I show the clients.', '2026-12-18', '09:00'],
    ],
    events: [['Greenfield bookkeeping review', T, '11:00', '12:00', []], ['Payroll run', '2026-12-23', '09:00', '10:00', ['ines']]],
    tasks: [['Send payroll summary to Ines', 'Work', '2026-12-23', 'high'], ['Order new calculator', 'Work', '2027-01-10', 'low']],
    docs: [sheet('d1', 'Invoice tracker', ['Invoice', 'Client', 'Amount ($)', 'Status'], [
      ['INV-099', 'Greenfield Bakery', '900', 'Paid'], ['INV-100', 'Harbor Studio', '3200', 'Unpaid'], ['INV-101', 'Greenfield Bakery', '1800', 'Unpaid'],
      ['INV-102', 'Greenfield Bakery', '2550', 'Unpaid'], ['INV-103', 'Delta Print', '640', 'Paid']])],
    folders: ['Clients', 'Downloads', 'Tax'], files: [['greenfield-ledger.xlsx', 'Clients'], ['vat-guide.pdf', 'Tax']],
    chat: [['Ines', 'Year end is close, keep the tracker current.']],
  });

  profession('designer', {
    name: 'Yuki', d: 'pixelmint.example.com', address: 'Studio 3, Mint Yard, Bristol', channel: 'team-design',
    contacts: [['Lena (client)', 'lena', 'tidewave.example.com'], ['Ben (art director)', 'ben']],
    mail: [
      ['m1', 'lena@tidewave.example.com', 'Button colour decision', 'Hi Yuki,\n\nWe talked it over and we will go with the teal for the main button, #0E9F8E. Please use it in all the final screens.\n\nLena, Tidewave', T, '07:50'],
      ['m2', 'ben', 'Brand folder clean up', 'Please keep only final logo files in the Brand folder, drafts stay in Downloads.', '2026-12-20', '11:00'],
    ],
    events: [['Design review', T, '10:00', '11:00', ['ben']], ['Tidewave handoff', '2026-12-24', '11:00', '12:00', ['lena@tidewave.example.com']]],
    tasks: [['Export app icons', 'Work', '2026-12-23', 'high'], ['Renew font licence', 'Work', '2027-01-15', 'medium']],
    docs: [sheet('d1', 'Asset checklist', ['Asset', 'Status'], [['Logo', 'Final'], ['Icons', 'In progress']])],
    folders: ['Brand', 'Downloads', 'Mockups'],
    files: [['logo-final.svg', 'Downloads'], ['logo-final.png', 'Downloads'], ['logo-draft-v2.svg', 'Downloads'], ['icon-set.fig', 'Mockups']],
    chat: [['Ben', 'Mockups for Tidewave please by tomorrow.']],
  });

  profession('recruiter', {
    name: 'Dani', d: 'talentbridge.example.com', address: 'Floor 2, Bridge Street 18, Manchester', channel: 'hiring-team',
    contacts: [['Eli (hiring manager)', 'eli'], ['Tom Reyes (candidate)', 'tom.reyes', 'mailbox.example.com'], ['Hana Mori (candidate)', 'hana.mori', 'mailbox.example.com']],
    mail: [
      ['m1', 'eli', 'Tom Reyes: decision', 'Hi Dani,\n\nWe have decided not to go ahead with Tom Reyes for the data role, the other finalist is a closer fit. Please let him know, politely, he was good.\n\nEli', T, '08:05'],
      ['m2', 'hana.mori@mailbox.example.com', 'Interview next steps', 'Hi Dani, I am free tomorrow at any time between 9 and 5 for the interview with Eli. Please send me an invite.\n\nHana', T, '08:12'],
      ['m3', 'tom.reyes@mailbox.example.com', 'Any news?', 'Hi Dani, any news on my application?\n\nTom', '2026-12-21', '16:30'],
    ],
    events: [['Interview: Ana Costa', T, '10:00', '10:45', ['eli']], ['Interview: Luis Ortega', T, '15:00', '15:45', ['eli']],
             ['Team stand-up', '2026-12-23', '09:00', '09:30', []], ['Interview: Kim Park', '2026-12-23', '09:30', '10:30', ['eli']],
             ['Interview: Sofia Reed', '2026-12-23', '12:00', '12:45', ['eli']], ['Interview: Jon Bell', '2026-12-23', '15:30', '16:15', ['eli']],
             ['Sourcing block', '2026-12-23', '11:00', '12:00', []]],
    busy: {eli: [['2026-12-23', '09:00', '10:00'], ['2026-12-23', '12:00', '14:30'], ['2026-12-23', '15:30', '17:00']]},
    tasks: [['Post the data role on job boards', 'Work', '2026-12-24', 'high'], ['Update the pipeline sheet', 'Work', '2026-12-28', 'medium']],
    docs: [sheet('d1', 'Pipeline', ['Candidate', 'Role', 'Stage'], [['Tom Reyes', 'Data analyst', 'Final round'], ['Hana Mori', 'Data analyst', 'Second interview']])],
    folders: ['Candidates', 'Downloads'], files: [['hana-mori-cv.pdf', 'Candidates'], ['tom-reyes-cv.pdf', 'Candidates']],
    chat: [['Eli', 'Please close the data role this week.']],
  });

  profession('analyst', {
    name: 'Ravi', d: 'northwind-metrics.example.com', address: 'Metric Court 5, Edinburgh', channel: 'data-team',
    contacts: [['Dana (head of sales)', 'dana']],
    mail: [
      ['m1', 'dana', 'Quick question on Q4 regions', 'Hi Ravi, how many of our regions are above 100 thousand in Q4? Reply with the number, please.\n\nDana', T, '08:15'],
      ['m2', 'dana', 'West figure corrected', 'Finance has corrected the West region Q4 revenue to 115 thousand. Please update the revenue sheet.\n\nDana', T, '08:30'],
    ],
    events: [['Data standup', T, '09:30', '09:45', []], ['Quarterly review prep', '2026-12-23', '14:00', '15:00', ['dana']]],
    tasks: [['Refresh the sales dashboard', 'Work', '2026-12-23', 'high'], ['Archive old queries', 'Work', '2027-01-12', 'low']],
    docs: [sheet('d1', 'Revenue by region', ['Region', 'Q3 ($k)', 'Q4 ($k)'], [
      ['North', '120', '130'], ['South', '95', '118'], ['East', '140', '148'], ['West', '80', '112'], ['Central', '90', '96']])],
    folders: ['Reports', 'Downloads'], files: [['q3-export.csv', 'Downloads'], ['q4-dashboard.pdf', 'Reports']],
    chat: [['Dana', 'Numbers for the board on Thursday.']],
  });

  profession('marketer', {
    name: 'Zoe', d: 'brightleaf.example.com', address: 'Leaf House, Glasgow', channel: 'marketing',
    contacts: [['Ben (head of marketing)', 'ben']],
    mail: [
      ['m1', 'ben', 'Newsletter schedule', 'Hi Zoe, the December newsletter has moved. It now goes out on Tuesday 29 December at 10:00.\n\nBen', T, '08:00'],
      ['m2', 'ben', 'Which campaign was cheapest per signup?', 'Zoe, from the campaign results sheet, which campaign had the lowest cost per signup? Email me its name, I need it for the board slides.\n\nBen', T, '08:25'],
      ['m3', 'ben', 'January campaign banners', 'The January banners need your approval by Friday.', '2026-12-21', '15:00'],
    ],
    events: [['Campaign sync', T, '11:00', '11:30', ['ben']], ['Newsletter send', '2026-12-29', '10:00', '10:30', []]],
    tasks: [['Write January blog outline', 'Work', '2026-12-30', 'medium'], ['Book webinar tool', 'Work', '2027-01-08', 'low']],
    docs: [sheet('d1', 'Campaign results', ['Campaign', 'Spend ($)', 'Signups'], [
      ['Search ads', '2400', '160'], ['Social boost', '1800', '90'], ['Referral push', '300', '60'], ['Creator collab', '3000', '100']])],
    folders: ['Campaigns', 'Downloads'], files: [['banner-jan-a.png', 'Campaigns'], ['banner-jan-b.png', 'Campaigns']],
    chat: [['Ben', 'Great month everyone.']],
  });

  profession('clinicadmin', {
    name: 'Grace', d: 'sunnyvale-clinic.example.org', address: 'Sunnyvale Family Clinic, Park Road 12, Cardiff', channel: 'front-desk',
    contacts: [['Dr Rao', 'rao'], ['Dr Chen', 'chen'], ['Mr Lindqvist (patient)', 'lindqvist', 'mailbox.example.com']],
    mail: [
      ['m1', 'rao', 'Out sick tomorrow', 'Hi Grace, I am unwell and will not be in tomorrow. Please cancel all my appointments for tomorrow, the patients will be rebooked by the nurses.\n\nDr Rao', T, '07:30'],
      ['m2', 'lindqvist@mailbox.example.com', 'Can I move my appointment?', 'Dear Grace,\n\nI cannot make my appointment with Dr Chen tomorrow. Could I come on Monday 28 December in the afternoon, after 1 pm? Whatever the first free time is.\n\nMr Lindqvist', T, '08:10'],
      ['m3', 'chen', 'Room 2 booking', 'Room 2 is mine on Mondays.', '2026-12-19', '09:00'],
    ],
    events: [
      ['Dr Rao: Mrs Adeyemi', T, '09:00', '09:30', []], ['Dr Rao: Mr Fischer', '2026-12-23', '09:00', '09:30', []], ['Dr Rao: Ms Novak', '2026-12-23', '09:30', '10:00', []],
      ['Dr Rao: Mr Haddad', '2026-12-23', '10:00', '10:30', []], ['Dr Rao: Mrs Silva', '2026-12-23', '10:30', '11:00', []],
      ['Dr Chen: Mr Lindqvist', '2026-12-23', '11:00', '11:30', []], ['Dr Chen: Ms Okoro', '2026-12-23', '11:30', '12:00', []], ['Dr Chen: Mr Brandt', '2026-12-23', '14:00', '14:30', []],
      ['Staff huddle', '2026-12-23', '08:30', '08:45', []],
      ['Dr Chen: Mr Patel', '2026-12-28', '13:00', '13:30', []], ['Dr Chen: Ms Wu', '2026-12-28', '13:30', '14:00', []], ['Dr Chen: Mr Moreau', '2026-12-28', '14:00', '14:30', []],
    ],
    tasks: [['Order surgical gloves', 'Work', '2026-12-24', 'medium'], ['Send the flu clinic rota', 'Work', '2026-12-23', 'high']],
    docs: [sheet('d1', 'Clinic rota', ['Day', 'Doctor'], [['Mon', 'Dr Chen'], ['Tue', 'Dr Rao']])],
    folders: ['Forms', 'Downloads'], files: [['patient-intake-form.pdf', 'Forms']],
    chat: [['Dr Chen', 'Remember the flu clinic on Monday.']],
  });
})();
