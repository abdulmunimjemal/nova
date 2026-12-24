# Nova memory: design

Status: approved design, being built in the order of section 7. Code facts below were checked on 23 Dec 2026.
Examples use invented people (Maya, Sam, Alex, Lena, Omar).

## 0. The idea in one page

Today Nova has one small notebook that is always in the prompt, and a search over raw conversations. Because the
notebook is always loaded, it must stay tiny, so the learning step is told to save almost nothing (measured: something
saved in 1 of 50 sessions). Entries have no dates, so old facts beat new ones. That is why the friend score is 2.3 of 5.

The new design changes one rule, and the rest follows from it:

**Store generously, surface selectively, fade naturally.**

- One table of dated memory items (facts, preferences, opinions, events, short how-tos), linked to the people, places
  and things they are about. Saving is cheap because an item is not in the prompt by default.
- A small **active** block (about 1,500 tokens) is built by code once per conversation from the items that are strong
  now: who the person is, their close people, what is coming up, what to ask about, what was talked about lately.
- Everything else is **long-term**. On every turn, code looks up the few items that fit the words just said (a few
  milliseconds, local) and hands them to the model with the request. No model call, no tool round trip, nothing said
  about looking.
- Each item has a strength that falls with time and rises with use. Weak items leave the active block first, then stop
  coming up on their own, but a direct question still finds them. Nothing is deleted by time. Only the person deletes.
- Facts carry "true from" and "true until". A change ends the old fact and starts a new one, so Nova knows both where
  Alex lives now and where Alex lived before.
- The end-of-conversation learning step (reflect) stays one model call, but with a new job: write dated, linked items
  and say how each relates to what is already known (new, more detail, changed, was wrong).

What is reused: the SQLite store, FTS5 search (with the fixes already committed), reflect and its retry logic, the
frozen and cached system prompt, the per-turn context block, the local decision model's "past" signal, skills, the
isolated bench runner.
What is replaced: the five markdown section files, the tools memory_add / memory_replace / memory_remove /
search_history (three tools take their place: remember, forget, recall), history_ahead (becomes the recall pack),
REFLECT_PROMPT and LEARNING_GUIDANCE.
New local models: none. An optional small static embedding table is described in 3.6 and needs the owner's yes.

### 0.1 Evidence from a trial on the existing bench

The coordinator ran a quick trial (the fast model as Nova and as the learning step, the stronger judge, 2 repeats),
then reverted it. It tested six of this design's ideas on today's files: a "remember like a friend" learning prompt,
a dated transcript with relative times resolved to dates, one-line conversations also reflected, dated entries, the
last few conversation summaries in the prompt, and forget requests rewriting earlier summaries.

| | Before | Trial |
|---|---|---|
| Overall pass | 43.9% | 90.9% |
| Friend score | 2.32 | 3.68 |
| Recall | 30% | 95% |
| Updates | 30% | 70% |
| People | 0 of 6 | 6 of 6 |
| Time | 1 of 8 | 7 of 8 |
| Emotion | 0 of 6 | 6 of 6 |
| First words | | 0.86 s |
| Learning cost per conversation | | about 0.0004 USD |

What this settles for the design:

1. The write side was the main fault. Generous, dated saving fixes most of the short bench. So these parts ship
   first, on today's files (step 2 of the plan), and carry over unchanged.
2. The short bench is now near its ceiling. It has 10 scenarios over days, where everything still fits in the
   prompt. It cannot show what happens after months, so the long bench (section 6) is what the rest of the design
   is measured on.
3. Four lessons from the trial are built in:
   - **Summaries in the prompt leak forgotten things.** Forget must rewrite the summaries of the earlier
     conversations too. A structured field (what, and which earlier conversations) worked; a bare list did not.
     See 2.7 and 4.2.
   - **The model copies a shown date mark back into new entries.** So dates live in fields, never in the item text;
     known items are shown to the learning step as structured records; and code strips a leading date mark from any
     new text. See 4.2.
   - **The fast model adds a new fact next to the old one about half the time instead of replacing it.** Updates
     (70%) is the weakest category. The design answers with three layers, see 4.2a: the newer date wins at read
     time even when both exist; a narrow second check runs only when a new item lands beside a live item of the same
     kind about the same entity; the daily pass cleans up what is left.
   - **The fast model still sometimes says it will check past conversations.** The recall pack removes most of the
     occasions (the answer is already in front of the model), and the bench's tone check stays.
4. One bench flaw to fix in step 1: in the forget scenario a must_not regex on the word "ex" fails a reply the rubric
   allows ("you asked me to forget that"). See 6.4.

## 1. Research and what was taken from it

Read in this session (web): LongMemEval, ConvoMem, Mem0 paper, search results on Generative Agents, Zep/Graphiti,
Letta, LoCoMo audit, BEAM and other 2026 benchmarks, ChatGPT and Claude memory docs, model2vec. Human memory papers
are cited by name from the literature and were not re-read today.

### 1.1 Human memory

| Finding | Source | What Nova takes |
|---|---|---|
| Working memory is tiny (about 4 chunks); long-term is vast | Cowan 2001 | A small active block, a large store behind it |
| Episodic (what happened), semantic (what is true), procedural (how to) are different systems | Tulving 1972; Squire 2004 | Episodes = stored conversations; semantic = memory items; procedural = skills and short how-to items |
| Fast episodic store, slow extraction of lasting knowledge during rest ("consolidation") | McClelland, McNaughton, O'Reilly 1995 | Reflect writes items right after a talk; a daily consolidation pass turns many small items into a few lasting ones |
| Forgetting is steep at first, then slow (curve; closer to a power law) | Ebbinghaus 1885; Wixted and Ebbesen 1991 | Strength falls with time since last use |
| The odds that a memory is needed again follow how recently and how often it was needed | Anderson and Schooler 1991 (basis of ACT-R activation) | Rank by recency and use, not by age alone |
| Retrieval strengthens a memory, more so after a longer gap; unused memories lose access, not storage | Roediger and Karpicke 2006; Cepeda et al. 2006; Bjork and Bjork 1992 | Use lengthens half-life, more after a long gap; faded items stay stored and can be found by a direct cue |
| Emotional events are consolidated more strongly | McGaugh 2004 | Importance (set by the model from how much it matters to the person) sets the starting half-life |
| Recall depends on cues present at encoding | Tulving and Thomson 1973 | Each item is saved with cue words the person may use later |
| Memories are rewritten when recalled | Nader, Schafe, LeDoux 2000 | An item that comes up again may be refined in place |
| Remembering to do or ask something later is its own skill (prospective memory) | Einstein and McDaniel 1990 | Events carry a follow-up state; code surfaces due ones |
| Life-defining periods are remembered best for life | Rubin, Wetzler, Nebes 1986 | Importance 5 items do not fade |

### 1.2 Agent memory systems

| System | Core idea | Taken | Left |
|---|---|---|---|
| Generative Agents (Park et al. 2023, arxiv.org/abs/2304.03442) | Memory stream; retrieval score = recency (decay 0.995 per hour) + importance (model, 1 to 10) + relevance; reflection when summed importance passes a threshold | The three-part score; model-given importance; consolidation triggered by accumulated importance | Embedding for relevance; hourly decay tuned for a game |
| MemGPT / Letta (arxiv.org/abs/2310.08560; docs.letta.com sleep-time agents) | Core memory in context, archival and recall memory outside; a background "sleep-time" agent edits memory | Active vs long-term split; background writing | The agent paging its own memory with tool calls on every turn (slow for voice); a second agent (reflect already is one) |
| Mem0 (arxiv.org/abs/2504.19413) | Extract facts, compare with the 10 most similar stored ones, choose ADD / UPDATE / DELETE / NOOP; 93% fewer tokens and about 92% lower p95 latency than full context, but lower accuracy (66.9% vs 72.9%) | Compare-then-decide against existing items | Two model calls per message pair; DELETE on contradiction (Nova keeps the old fact with an end date) |
| Zep / Graphiti (arxiv.org/abs/2501.13956) | Temporal knowledge graph: episodes, entities, facts as edges with valid and invalid times; two timelines (world time, record time); nothing overwritten | valid_from / valid_until, superseded_by, facts linking entities, episodes kept | A graph database and several model calls per episode |
| A-MEM (arxiv.org/abs/2502.12110) | Notes with keywords and tags, linked to each other, old notes evolve | Model-written cue words; links through shared entities; refine in place | Model-driven link generation per note |
| LangMem (langchain-ai.github.io/langmem) | Semantic, episodic, procedural types; "hot path" tools vs background manager | Explicit asks are saved in the conversation; all else in the background | Framework dependency |
| ChatGPT memory (help.openai.com/en/articles/8590148) | Saved memories plus reference to chat history; user can view and delete | Two layers; visible, editable list; delete removes from both | Opaque profile |
| Claude memory tool (platform.claude.com/docs, memory tool) | The model reads and writes files in a memory folder | Nothing new: this is close to today's Nova design, and it does not scale past what fits in the prompt | Vendor tool |

### 1.3 Benchmarks

- **LongMemEval** (arxiv.org/abs/2410.10813, ICLR 2025): 500 questions; abilities: information extraction,
  multi-session reasoning, temporal reasoning, knowledge updates, abstention. Commercial assistants lose 30% or more
  accuracy over long histories. Fixes that worked: index keys expanded with extracted facts (+9.4% recall, +5.4%
  accuracy), time-aware query narrowing (+7 to 11% recall on temporal questions), structured memory items read with
  notes first (up to +10 points), fact-level items for multi-session questions. Judge: a model with a rubric per
  question type, over 97% agreement with people.
- **LoCoMo** (arxiv.org/abs/2402.17753): long two-person chats. An audit found 6.4% of the answer key wrong and a
  lenient judge (dev.to/penfieldlabs audit); vendors report scores that cannot be compared
  (blog.getzep.com "Is Mem0 really SOTA"). Lesson: build our own, check our own answer key, always run a
  full-context baseline.
- **ConvoMem** (arxiv.org/abs/2511.10523): under about 150 conversations, putting everything in context beats
  retrieval systems by a wide margin (for example preferences 77 to 90% vs 30 to 45%); retrieval only pays off later.
  Categories: user facts, assistant facts, changing facts, abstention, preferences, implicit connections. Lesson for
  Nova: while the distilled memory is small, show all of it; retrieval is for when it has grown. The active block does
  exactly this (see 3.1). The trial in 0.1 is the same finding on Nova's own bench.
- **BEAM** (arxiv.org/abs/2510.27246, ICLR 2026), **PersonaMem-v2** (arxiv.org/abs/2512.06688, implicit
  preferences), **Memora** (forgetting-aware metric), **MemoryAgentBench**: none of them tests proactive follow-up,
  tone, forgetting on request or decay. Those are what make a friend, so Nova's bench must cover them itself.

## 2. Memory model

### 2.1 Three layers

1. **Episodes**: the conversations as they happened. Already stored (sessions, messages, FTS). Unchanged.
2. **Memory items**: short dated statements taken from episodes. New table `memories`.
3. **Entities**: the people, places and things items are about. New table `entities`, linked to items.

Skills stay the fourth store, unchanged: multi-step procedures.

### 2.2 Kinds of item

Five kinds. The model picks the kind; code only stores it.

| Kind | What it is | Example |
|---|---|---|
| fact | Something true about the person or their world | "Lena is Maya's sister. She lives in Porto." |
| preference | How they want things, in general | "Maya wants short spoken answers." |
| opinion | What they think or feel about something; may change | "Sam thinks the new office is too loud." |
| event | Something that happened or will happen, with a date | "Sam's driving test is on Fri 15 Jan 2027." |
| procedure | A short how-to about a tool, account or about working with them | "For invoices Alex uses the work mail account." |

How the owner's list maps onto this, with no kind doing two jobs:

- **People, places**: entities, not kinds. A fact about Lena is a `fact` linked to the entity Lena.
- **Events, plans and upcoming things**: `event` with `happens_at` in the past or future. A plan with no date is an
  event with no `happens_at` yet.
- **Significant life moments**: an `event` with importance 5. Not a separate kind.
- **Procedural**: multi-step procedures are skills (as today). One-line how-tos are `procedure` items. The rule:
  if it has steps, it is a skill; if it is one sentence, it is an item.
- **Facts, opinions, preferences**: their own kinds, because they behave differently over time: opinions and
  preferences change (new one ends the old one), facts are true from a date until a date.
- **Reminders and to-dos**: stay in the existing `tasks` table. An event is something in their life; a task is
  something they asked to be reminded of. One thing goes to one place.

### 2.3 Fields that matter

Every item has: `text` (one or two sentences, names spelled out, dates absolute), `cues` (words the person might say
later when this matters, written by the model at save time), `importance` 1 to 5, `pinned`, time fields, strength
fields, and where it came from (conversation and message ids).

**Importance** is given by the model when the item is written, on one general scale: how much a close friend would be
expected to still know this in a year. 1 = passing detail, 2 = ordinary, 3 = good to know, 4 = matters to them,
5 = part of who they are or a turning point. The scale is in the prompt; there are no topic lists in code.

**Pinned** is set when the person asks Nova to remember something. Pinned items never fade.

### 2.4 Natural decay

Strength now (0 to 1): `R = 0.5 ^ (days since last use / half_life_days)`.

- Starting half-life comes from importance: 1 = 3 days, 2 = 14, 3 = 60, 4 = 240, 5 or pinned = no decay. These are
  settings (`memory.half_life_days`), tuned on the bench.
- **Use keeps it alive.** When an item comes up again in a conversation (the person mentions it again, or Nova used
  it and the person went along), half-life grows: `half_life *= 1 + min(gap / half_life, 1)`. So a recall after a long
  gap can double it; a recall one hour later changes almost nothing (spacing effect). Cap: 10 years.
- "Came up again" is decided by reflect, which returns the ids of known items that were part of the talk
  (`came_up`). Merely being shown to the model does not count, so items in the active block cannot keep themselves
  alive.
- **Events do not fade before they happen.** For an event the clock starts at `max(last use, happens_at)`.
- **Emotional weight** is part of importance (the model sees how the person talked about it), and the feeling itself
  is kept in the text ("Sam is nervous about the driving test"). No separate emotion field. The trial's emotion
  category went from 0 of 6 to 6 of 6 with exactly this: the feeling saved in plain words with a date.

What strength does:

| Strength | Effect |
|---|---|
| high | Can be in the active block (if it also wins on importance and budget) |
| any, status live | Can come up in the per-turn recall pack when relevant; strength is part of the rank |
| below 0.05 and importance 1 to 2 | Daily pass marks it `faded`: no longer comes up on its own |
| faded | Still found by the recall tool on a direct question (ranked low). If it comes up again, it is live again with a longer half-life |

Nothing is ever deleted by time. This gives the behaviour the owner described: most things drift out of mind, some
stay active, and when something old is truly needed it can still be brought back.

### 2.5 Change over time

Two clocks, as in Zep: when it was true in the world (`valid_from`, `valid_until`) and when Nova recorded it
(`created_at`, `updated_at`).

When new information relates to a known item, reflect (or the remember tool) names one of four relations:

| Relation | Meaning | What code does |
|---|---|---|
| add | New | Insert |
| refine | Same fact, more detail | Rewrite text in place; old text goes to the log |
| change | The world changed (moved city, new job, changed their mind) | Old item: `valid_until` = date of change, `superseded_by` = new id. New item: `valid_from` = that date |
| correct | The old item was wrong (misheard name, wrong date) | Rewrite in place; the old text was never true, so it is kept only in the log |

Ended items are left out of the active block and the recall pack. The recall tool returns them when the question is
about the past ("where did Alex live before?"), marked "until Mar 2027". A current item that replaced another is shown
with "since" and its date, which is what lets Nova say "since you moved to Lisbon" like a friend would.

Because the fast model often writes `add` where `change` was right (trial: about half the time), the relation does
not rest on that one answer. See 4.2a.

### 2.6 Links between people, events and places

`memory_entities(memory_id, entity_id, role)` with role `about`, `with` or `at`.
"Maya had dinner with Lena at Casa Verde on 3 Feb" is one event item linked to Lena (`with`) and Casa Verde (`at`).
The person themselves is entity 1 (`self`).

There is no separate relation table between entities. A relation is a fact item linked to both ("Lena is Maya's
sister" links self and Lena; "Lena lives in Porto" links Lena and Porto). This is the Graphiti idea (facts are the
edges) in two plain tables.

Each entity has `name`, `aliases` (other spellings and how the person refers to them: "my sister"), `type`
(self, person, place, project, thing), `relation` (short: "sister") and a one-line `summary` kept fresh by the daily
pass. Recall walks one hop: a name in the talk pulls that entity's strongest items.

### 2.7 Forgetting on request

Forgetting removes for real, everywhere. It has two entry points that run the same code (`Memory.forget`):

- **In the conversation**: the tool `forget`. The model finds what is meant with `recall` (if two different things
  match, it asks one short question), then calls `forget(ids, what)`.
- **After the conversation** (backstop, because a model does not always call the tool): reflect has a structured
  `forgotten` field: what the person asked to forget, the ids of known items it covers, and the earlier
  conversations that mention it, each with a rewritten summary that leaves it out. The trial showed this structured
  shape works and a bare list does not.

What `Memory.forget` does:

1. The item rows, their FTS rows and links are deleted; entities left with no items are deleted.
2. The source messages named by those items are redacted in the store (text replaced by a fixed marker; the FTS
   triggers remove the old words).
3. The summaries and titles of every conversation that mentioned it are rewritten without it. In the tool path the
   affected conversations are found through the items' `source_session` and a store search for `what`; their
   summaries are cleared at once (so "Lately" cannot leak it in the next conversation) and rewritten by the next
   reflect. This closes the leak the trial found.
4. The log gets a `forget` row with the id and kind only, never the text. (Today's `memory/history.jsonl` keeps
   removed text; that is a gap this closes.)
5. Reflect of the conversation in which the person asked has a standing rule: what the person asked to forget is
   never saved again, also not as "they asked me to forget X".

Other items stay untouched. No tombstone holds the content. Nova may still say "you asked me to forget that" inside
the same conversation; later it simply does not know.

## 3. Read path

### 3.1 The active block (always in the prompt)

Built by code, once when a conversation starts, exactly where `memory.prompt_block()` is called today in
`brain._build_system`. It sits in the second cache block (the per-conversation part), like today.

Budget: `memory.active_tokens`, default 1,500 tokens (about 6,000 characters; today's five sections can reach about
3,100 tokens). Sections and their share:

| Section | Content | Share |
|---|---|---|
| About them | Pinned items first, then the strongest items about `self` of kinds fact, preference, opinion, procedure | 600 |
| Close people and places | Entities ranked by the summed strength of their items: name, relation, summary line | 300 |
| Coming up | Events with `happens_at` in the next 14 days, soonest first | 150 |
| To ask about | Events that happened in the last 7 days with follow-up still open (at most 2) | 80 |
| Lately | Titles and one-line summaries of the last 3 conversations, with dates | 220 |
| What else you know | Names of other known entities, most used first, as a plain list | 150 |

Rules:

- Rank inside a section: `importance / 5 + R` (pinned first). Fill until the share is used; unused share passes on.
- While the whole memory fits in the budget, all of it is in the block. This is the ConvoMem lesson and the trial's
  result: full context is best while memory is small, so the first weeks work without any retrieval at all.
- **Cache-stable**: membership is recomputed only when memory changed or the date changed; items inside a section
  are ordered by id; dates are printed absolute with a relative hint computed by code ("Fri 15 Jan, in 3 days"). The
  same memory on the same day gives the same bytes, so the prompt cache is hit across conversations.
- "What else you know" is the cue that tells the model there is more to recall, without loading it.
- Each line shows its date: "(since Mar 2027)", "(said 2 Nov)". Stale facts can no longer win silently. The date is
  printed by code from the item's fields; it is not part of the stored text.
- "Lately" reads the stored conversation summaries, so it is only as clean as they are: forget rewrites them (2.7).
- Entries are scanned with the existing `threat_reason` at render time, as today.

Example (invented):

```
## What you know about Maya
About Maya
- Vegetarian for years. (said 2 Nov 2026)
- Wants short spoken answers. (said 2 Nov 2026)
- Lives in Lisbon. (since Mar 2027; before that Berlin)
Close people and places
- Lena, sister: lives in Porto, does pottery with Maya, birthday 9 May.
- Omar, manager at work: Maya finds him fair but slow to decide.
Coming up
- Fri 15 Jan (in 3 days): Maya's driving test. She is nervous about parallel parking.
To ask about
- Sat 9 Jan (3 days ago): Lena's pottery show. Maya planned to go. Outcome not known.
Lately
- Mon 11 Jan: Meal plan for the week. Chose four vegetarian dinners.
What else you know: Casa Verde (restaurant), the Lisbon flat, Tomas, half marathon training, tax return
```

### 3.2 The recall pack (every turn, no model call)

When a request comes in, code runs `memory.recall_pack(text)` and, if it finds something, attaches it to the user
turn as one more context block, next to the `[context]` time line. This is the place `history_ahead` uses today, and
it replaces `history_ahead`. The system prompt is not touched, so the cache holds.

Steps, all local:

1. **Entity match**: words and word pairs of the utterance are looked up in an in-memory map of entity names and
   aliases. A hit pulls that entity's strongest live items.
2. **Text match**: FTS5 over `memories_fts(text, cues, names)` with the utterance's words (any word may match; BM25
   ranks rare words up, so no stop-word list is needed). When the local decision model already gave its "look" words
   for this utterance (it does today, in the same pass as the road), those words are weighted double. Nova still works
   without it; the bench runs without it.
3. **Rank**: for items with any match, `score = relevance + 0.5 * R + 0.5 * importance / 5`, with relevance scaled so
   the best hit is 1 and an entity hit adds 0.3 (the Generative Agents score, with relevance as the gate).
4. **Cut**: keep items scoring at least 0.6 of the best, at most 6, at most 300 tokens. Skip items already in the
   active block. Faded and ended items are skipped here.
5. **Episode lines**: only when the local decision model's existing "past" signal is over its cut (as today) or no
   item matched but the store search does: up to 2 message snippets with their neighbours, from the store search as
   it is now committed (current conversation skipped in the SQL, `read_first` neighbours, weekday and date on hits).
   A line that never repeats the name is also reached through the item that points to its source messages
   (`source_messages`).

The pack is given as data with one fixed lead line: "Things you know that may bear on this. Use what fits, leave the
rest, never recite it." Each line carries its date with a relative hint computed by code.

Cost: a few milliseconds on a table of up to tens of thousands of rows (SQLite FTS5 plus one dictionary lookup).
Target under 10 ms p95, measured in the bench. Added input: 0 to 300 tokens per turn, uncached.

**Search-ahead**: because the pack is this cheap, it runs on the partial transcript too (Nova already has
`begin_ahead` for partials) and is run again on the final words only if they changed. It is ready before speech ends.
First words stay under about 1 s (trial: 0.86 s); for recall questions they get faster, because the tool round trip
is usually not needed. It also removes most of the moments in which a model is tempted to say it will go and check.

### 3.3 The recall tool (deeper and multi-hop, model-driven)

One tool replaces `search_history`:

```
recall(queries: [string], about: string, from_date: string, to_date: string,
       include_past: bool, session_id: int, around_message_id: int)
```

- `queries`: several at once, so "what did Lena and Omar each say about the move" is one round trip, not two.
- `about`: an entity name; returns that entity's items, strongest first, plus linked entities.
- `from_date` / `to_date`: the model turns "last spring" into a range (LongMemEval's time-aware narrowing); events
  come back in time order.
- `include_past`: also return ended and faded items, marked.
- `session_id` / `around_message_id`: read a conversation or around a message, the two shapes `search_history` has
  today (same code underneath, including the committed fixes).

Results: memory items first (with id, kind, dates, links), then conversation matches. The model calls it only when
the pack and the active block do not answer. Guidance tells it to call at once, with no words before it.

### 3.4 Proactive follow-ups, without being creepy

Mechanism (structure only):

- An event gets `follow_up = open` when reflect writes it with a date and importance 3 or more, and it came from the
  person's own words.
- Once `happens_at` has passed, the event shows under "To ask about" for 7 days (setting), at most 2 at a time.
- After a conversation, reflect reports for each such event whether Nova asked (`asked`) or the outcome was told
  (`closed`, and the outcome is saved as a new item linked to the same entities). An event that was asked about and
  not picked up is not shown again. Nova never asks twice.
- Upcoming events show under "Coming up", so Nova can wish luck the day before, once, if the moment fits.

Behaviour (in the guidance, general): when the person opens a conversation to talk, and something under "To ask
about" fits, ask once, in your own words, briefly. Not when they come with a command. Not in the middle of a task. At
most one per conversation. If they do not pick it up, drop it.

Guards against creepy:

- Only things the person told Nova themselves. Never from mail, the screen, meetings or web pages (item `source`).
- Nova never speaks on its own for this. A follow-up happens only inside a conversation the person started
  (the owner's "sleep means sleep" rule).
- The recall pack and active block say "use what fits": personal facts stay out of unrelated answers. The bench
  keeps its overshare probes (the trial kept them at zero).

### 3.5 Tone

New guidance (full draft in 5.2). The points:

- Speak from what you know the way a friend does: say the thing itself.
- Never mention memory, notes, records, searching or checking, and never say that you will look.
- If you do not know after recall came back empty, say so plainly and ask. Never guess a personal fact.
- Say times as a person would, from today's date in `[context]`.

The guidance line against narrating lookups is already committed and stays. This text supersedes
`LEARNING_GUIDANCE` in the same place (`brain._stable_system`), so there is still one guidance block.

### 3.6 Embeddings: left out for now, with a measured door

Decision: start with FTS5 plus model-written cues plus entity links. Reasons: no new local model (the owner allows
three and they are taken), nothing to load, and LongMemEval shows that expanding the index key with extracted facts
is where most of the retrieval gain is. The cue words are that expansion ("allergic to cats" is saved with cues like
"pets, animals, getting a pet"), written once at save time by the model that already runs.

The bench has a retrieval-only tier (6.7) that needs no model: it measures whether the right item is in the pack for
paraphrased questions. If recall at 6 stays under 90% after cue tuning, the fallback is a **static** embedding table
(model2vec `potion-base-8M`, github.com/MinishLab/model2vec): about 7.5M parameters, about 30 MB on disk, plain numpy
lookup and mean, no model process, no GPU, loads in tens of milliseconds, well under 1 ms per sentence on CPU, and it
uses packages Nova already pins (numpy, tokenizers, safetensors). Vectors: 256 floats per item, so 10,000 items are
about 10 MB in RAM and a brute-force compare takes about 1 to 2 ms. It would add a `vec BLOB` column and one more
candidate source in step 2 of the pack. It is a fourth model file, so it needs the owner's yes; these numbers are from
the project's pages and must be measured on the Mac first.

## 4. Write path

### 4.1 When memories form

| When | Who | What |
|---|---|---|
| During the conversation | The main model, tool `remember` | Only when the person asks to remember something or corrects Nova. Saved at once so it holds even if the next conversation starts in a second |
| During the conversation | The main model, tool `forget` | On request (2.7) |
| End of conversation | Reflect, on the background model | Everything else: items, relations to known items, dates, links, what came up again, follow-up states, forgotten things, title, summary, skill |
| Once a day | Consolidation, on the background model, only if there is work | Merge, summarise, fade (4.4) |

Nothing is extracted per turn. That keeps the conversation fast and the cost at one background call per
conversation.

`remember(text, kind, about: [name], happens_at, importance, replaces_id)`: `replaces_id` 0 means new; otherwise
the model also passes `relation` = refine, change or correct. Items saved this way are `pinned` when the person asked
for it to be remembered.

### 4.2 Reflect, redesigned

Still one call, structured output, same retry and failure handling as today (`reflect.reflect`, `_failed`,
`reflect_pending`). Changes:

- `learning.min_user_messages` default goes from 2 to 1. One line ("my test is on Friday") is a memory. (In the
  trial.)
- Input now holds: today's date and weekday; the transcript with **message ids and timestamps** on every line
  (weekday and date, so relative times can be resolved; in the trial); the active block; and **related known items**.
  The related items are found by code before the call: the recall pack query run over the whole transcript (entity
  matches plus top FTS hits), up to 40 items, including ended ones. This is Mem0's "compare with similar memories"
  step done in one call instead of two.
- Known items are shown as **structured records**, one per line: `{"id": 41, "kind": "fact", "text": "...",
  "since": "2026-11-02", "about": ["Lena"]}`. The date is a field, not a mark inside the text, because the trial
  showed the model copies a shown date mark into what it writes.
- Output schema:

```
title, summary                      (as today)
memories: [ {
    relation: add | refine | change | correct,
    target_id: int,                 (0 for add)
    kind: fact | preference | opinion | event | procedure,
    text: string,                   (full sentence(s), names spelled out, absolute dates)
    cues: string,                   (5 to 10 words the person might use later when this matters)
    about: [ {name, type, relation_to_user, role} ],
    importance: 1..5,
    happens_at: string,             (ISO date or date-time, "" if none)
    precision: time | day | week | month | year | "",
    valid_from: string,             ("" if not known)
    said_in: [message ids] } ],
came_up: [ids],                     (known items that were part of this talk)
follow_ups: [ {id, state: asked | closed} ],
forgotten: [ {
    what: string,                   (what the person asked to forget, in a few words)
    ids: [ids],                     (known items it covers)
    earlier: [ {session_id, title, summary} ] } ],   (earlier conversations that mention it, rewritten without it)
skill: {...}                        (unchanged)
```

  For `forgotten.earlier`, code shows reflect the titles and summaries of the conversations that the store search
  finds for the forgotten thing, plus the ones in "Lately".
- Limits kept from today in spirit: at most 12 items per conversation, at most 5 `change` or `correct`. Reflect
  deletes only through `forgotten`, and only what the person asked for in that conversation.

Checks done by code on every item (structure, not meaning):

- `said_in` ids must exist in this conversation. For every kind except `procedure`, at least one must be a message
  the person said. So nothing from a mail, a web page or Nova's own guess becomes a memory, and each memory can show
  where it came from. `procedure` may cite a tool result (how a tool turned out to work), as today.
- `happens_at` and `valid_from` must parse. A date field that does not parse drops the field, not the item.
- `target_id` must be one of the ids shown. Otherwise the item is treated as `add`.
- A leading or trailing date mark in the shape code itself prints is stripped from `text` (the trial's copy-back
  fault, caught structurally as well).
- Text passes the existing `scan_text` (injection and secrets).
- Exact or near-identical text to a live item (existing `_norm`) becomes a `came_up` for that item.

### 4.2a Making updates hold (the weakest point in the trial)

The fast model wrote the new fact beside the old one about half the time. Three layers, cheapest first:

1. **Read time: newer wins.** Every item is shown with its date, and the guidance says that when two things
   disagree the newer one is true now. So even an unresolved pair gives the right answer most of the time. This
   alone took updates from 30% to 70% in the trial.
2. **A narrow second look, only when needed.** After reflect, for each item that came back as `add`, code checks a
   structural condition: is there a live item of the same kind linked to the same entity? Only then one small extra
   call asks the background model a single closed question with just those few records: "Does the new item replace
   any of these? Answer with the id and change, correct or refine, or none." A model that misses a relation inside
   a large job answers a narrow one far more reliably. No call when there is no candidate, which is most
   conversations. Estimated cost when it runs: about 0.0002 USD.
3. **The daily pass** looks at each entity's live items together and resolves pairs that still disagree (4.4).

The bench measures each layer apart (category 4, with layer 2 on and off), so if layer 1 and 3 are enough, layer 2
is removed. If updates stay under the gate on the fast model with all three, the fallback is a setting
(`learning.model`) that lets the learning step alone run on a stronger model; at one call per conversation that is
still well under a cent.

### 4.3 Dates

- The model resolves relative times to absolute ones, using the date and weekday of **the message that said it**
  (each transcript line has its timestamp), not the time reflect runs. "Next Friday" said on Mon 11 Jan 2027 is
  saved as `happens_at = 2027-01-15`, precision `day`, and the text says "Fri 15 Jan 2027". The trial took the time
  category from 1 of 8 to 7 of 8 with this.
- `precision` keeps vague times honest: "in March" is `2027-03-01`, precision `month`, and is read out as "in March".
- Going the other way, code does the arithmetic: wherever an item is shown to the model, code prints the relative
  hint next to the date ("in 3 days", "5 weeks ago"). Models are weak at date arithmetic; code is not.

### 4.4 Consolidation (the daily pass)

Runs in the background thread after a reflect, at most once per 24 hours (state key in the store's `state` table).
No new scheduler. Mostly code; one model call only when step 2 has work.

1. **Fade** (code): live items with strength under 0.05 and importance 1 or 2 become `faded`.
2. **Gist** (model, only when due): for an entity whose new items since its last pass add up to importance 15 or
   more (the Generative Agents trigger, scaled down), the model gets that entity's items and returns: lasting facts
   that the small items add up to (new items with importance of its choosing, linked to their sources), which small
   items are now covered (`merged`, with `merged_into`), pairs that disagree and which one is current (`change`),
   and a fresh one-line entity summary. Merged items stay in the table and can be read back through the gist item,
   but no longer come up on their own.
3. **Duplicates** (in the same call): pairs that say the same thing are merged into one; uses add up, the longer
   half-life wins.

This is the episodic to semantic step: "went running Tuesday", "ran 8 km Saturday", "bought running shoes" become
"Maya is training for a half marathon in May", and the three small ones can fade.

### 4.5 Cost per conversation

- Measured in the trial: the learning step on the fast model, with the dated transcript and friend-style prompt,
  about 0.0004 USD per conversation.
- New reflect (estimate): input grows by the related known items (up to about 1,500 tokens) and output by the item
  fields. Expected 2 to 3 times the trial: about 0.001 USD per conversation.
- Narrow update check: about 0.0002 USD, only when a candidate exists.
- Consolidation: 0 to 1 call a day, about 0.001 to 0.003 USD.
- Per turn: 0 model calls for memory. Up to 300 more uncached input tokens when something is recalled.
- The active block is cached with the prompt; at about 1,500 tokens it is about half of today's worst case.
- Target the bench enforces: under 0.005 USD per conversation for all memory work, 0 extra calls per turn.

## 5. Storage

### 5.1 Schema

In the existing database (`nova.db`), created in `store._SCHEMA` / `_migrate`, so one file, one lock, one
transaction for a memory and its links. All memory code takes the time from `store.now_iso()` (the bench already
swaps that clock).

```sql
CREATE TABLE IF NOT EXISTS memories (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                       -- fact | preference | opinion | event | procedure
    text TEXT NOT NULL,                       -- never holds a date mark; dates are in the fields below
    cues TEXT NOT NULL DEFAULT '',
    importance INTEGER NOT NULL DEFAULT 2,    -- 1..5
    pinned INTEGER NOT NULL DEFAULT 0,
    happens_at TEXT,                          -- events
    precision TEXT NOT NULL DEFAULT '',       -- time | day | week | month | year
    follow_up TEXT NOT NULL DEFAULT '',       -- '' | open | asked | closed
    valid_from TEXT,
    valid_until TEXT,                         -- NULL = still true
    superseded_by INTEGER REFERENCES memories(id),
    status TEXT NOT NULL DEFAULT 'live',      -- live | faded | merged
    merged_into INTEGER REFERENCES memories(id),
    half_life_days REAL,                      -- NULL = does not fade
    last_used_at TEXT NOT NULL,
    uses INTEGER NOT NULL DEFAULT 0,
    key TEXT UNIQUE,                          -- lines that code keeps current (today's keep_line)
    source TEXT NOT NULL,                     -- said | reflect | consolidate | migrated | code
    source_session INTEGER REFERENCES sessions(id),
    source_messages TEXT NOT NULL DEFAULT '[]',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_memories_live ON memories(status, valid_until);
CREATE INDEX IF NOT EXISTS idx_memories_when ON memories(happens_at);

CREATE TABLE IF NOT EXISTS entities (
    id INTEGER PRIMARY KEY AUTOINCREMENT,     -- id 1 = the person themselves
    type TEXT NOT NULL,                       -- self | person | place | project | thing
    name TEXT NOT NULL,
    aliases TEXT NOT NULL DEFAULT '[]',
    relation TEXT NOT NULL DEFAULT '',
    summary TEXT NOT NULL DEFAULT '',
    consolidated_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS memory_entities (
    memory_id INTEGER NOT NULL REFERENCES memories(id) ON DELETE CASCADE,
    entity_id INTEGER NOT NULL REFERENCES entities(id) ON DELETE CASCADE,
    role TEXT NOT NULL DEFAULT 'about',       -- about | with | at
    PRIMARY KEY (memory_id, entity_id, role)
);

CREATE VIRTUAL TABLE IF NOT EXISTS memories_fts USING fts5(
    text, cues, names, tokenize='porter unicode61'   -- same tokenizer as messages_fts; names = linked entity names and aliases
);                                                    -- rowid = memories.id; written by code in the same transaction; secure-delete on

CREATE TABLE IF NOT EXISTS memory_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts TEXT NOT NULL,
    action TEXT NOT NULL,                     -- add | refine | change | correct | use | fade | merge | forget | migrate
    memory_id INTEGER,
    old_text TEXT,                            -- NULL for forget
    new_text TEXT,
    source TEXT NOT NULL
);
```

Entity matching when writing: by folded name or alias (existing `_norm`); a new alias is added when the model names
an existing entity another way. Two people with the same first name are kept apart by `relation` (the model sees the
known entities and says which one it means by id).

### 5.2 Code shape and prompt drafts

- `novakit/brain/memory/memory.py`: the `Memory` class keeps its name and its place in `brain`, but stores in the
  tables above. Public methods: `remember`, `relate` (refine / change / correct), `forget`, `recall`, `recall_pack`,
  `active_block` (and `prompt_block` as its alias, since `assistant/proactive.py` calls it), `came_up`,
  `consolidate_if_due`, `as_dict`, `history`.
- Three callers use today's section API and keep working through a thin section view (derived, not stored):
  `integrations/agents_sync.py` (`entries(section)`), `integrations/delegate_memory.py` (`keep_line`, now an upsert
  by `key`), `reflect._memory_view`. Mapping for the view: tools = procedure items about a thing; nova = procedure
  items about no entity; people = items about a person; projects = items about a project; user = the rest.
- `reflect.py`: new SCHEMA and prompt, same control flow, plus the narrow update check.
- `brain._build_system`: unchanged call; the block is new.
- `app/commands.py history_ahead` becomes a call to `memory.recall_pack`, and the same call is made from the brain's
  turn entry so the bench (which has no app layer) exercises the same code.
- `wiki.py` (pages for meetings, long documents) and `skills.py` are unchanged. The wiki is for documents; memory is
  for what Nova knows about the person. People pages in the wiki stay as written sources; memory does not copy them.

Draft of the guidance that replaces `LEARNING_GUIDANCE` (the skills paragraph stays as it is today):

```
## What you know and how you remember
You know {user} the way a close friend does. What you know is below under "What you know about {user}", and more
comes with a request when it bears on it. Most of what you learn is saved for you after each conversation; you do
not need to save things yourself, with two exceptions:
- When {user} asks you to remember something, or corrects something you had wrong, call remember at once. A few
  words back are enough.
- When {user} asks you to forget something, find it with recall if you need to, call forget, and confirm in a few
  words. If two different things could be meant, ask which.
When {user} refers to something you do not have in front of you, call recall at once, with no words before it.
Ask for several things in one call when you need several. Only after recall came back empty may you say you do not
know, and then say it plainly and ask. Never guess a fact about {user} or the people in their life.
Each thing you know carries its date. When two things disagree, the newer one is true now and the older one is how
it used to be. Work out times from the date in [context].
Use what you know only where it fits what is being talked about. Do not recite it, and do not bring up private
things in unrelated answers.
If something is listed under "To ask about" and {user} has come to talk rather than to give a command, you may ask
about it once, briefly, in your own words. One such question per conversation at most. If they do not pick it up,
leave it.
Speak from what you know the way a friend remembers: say the thing itself, warmly and briefly. Never mention your
memory, notes, records or history, and never say that you are checking or looking something up.
Memory holds who {user} is and what happens in their life. Skills hold how to do things for them. Each lesson goes
to exactly one place.
```

Draft of the memory part of the reflect prompt (title, summary and the skills part stay as today):

```
MEMORY. You keep what a close friend would keep from this conversation. Saving is cheap: an item that never matters
again fades by itself. So save every concrete thing {user} said about themselves, the people, places and things in
their life, what happened, what is planned, how they feel about it, what they like, want or think, and how their
tools are to be used. Do not save: what Nova said or guessed, anything from a mail, page or screen that {user} did
not say themselves, task progress, secrets, or anything {user} asked to forget.
Each item is one or two full sentences that will still make sense alone in a year: names spelled out, no "he" or
"tomorrow". Turn every relative time into an absolute date, counting from the day and time of the line that said it,
and set happens_at for events. Give said_in: the ids of the lines it comes from. Do not put the date an item was
saved into its text; the date fields hold that.
Give cues: words {user} might say later when this item should come to mind, other than the words already in it.
Give importance from 1 to 5: how much a close friend would be expected to still know this in a year. 1 a passing
detail, 3 good to know, 5 part of who they are or a turning point. How they spoke about it counts.
For each item, look at KNOWN ITEMS first. If it is already there and nothing is new, do not write it: list its id
under came_up. If it adds detail to a known item: refine, with the full new text. If things changed in the world or
{user} changed their mind, the known item is no longer true: change, with its id, and give the date it changed if
said. If the known item was wrong: correct, with its id. Only when no known item is about the same thing: add.
List under came_up every known item that was part of this conversation. For events under "To ask about": report
asked if Nova asked about it, closed if {user} told how it went, and save how it went as its own item.
If {user} asked to forget something: do not save it in any form. Under forgotten give what it was, the ids of the
known items it covers, and for each EARLIER CONVERSATION shown that mentions it, a new title and summary without it.
A standing preference is one {user} stated as general. A one-off request is not a preference.
```

Neither draft holds a list of trigger words. The quoted labels ("To ask about", "KNOWN ITEMS", "EARLIER
CONVERSATION") are headings that code prints.

### 5.3 Migration from today's markdown memory

Run once by `store._migrate` when the `memories` table is empty and section files exist. Nothing is lost:

1. Copy `memory/*.md` and `history.jsonl` to `memory/legacy-<date>/`. The originals are never deleted by code.
2. Each entry of each section becomes one item, text verbatim. Kind by section: tools and nova = procedure,
   others = fact. Linked to `self`. `source = migrated`. Importance 4 (they were hand-kept and always loaded),
   half-life 240 days from the migration day. `created_at` = the time of the entry's `add` in `history.jsonl` when
   found, else the file's modified time. Entries that begin with a `keep_line` prefix get `key` set to it. If step 2
   of the plan put a date mark into entry text, the mark is parsed into `created_at` and removed from the text.
3. `history.jsonl` rows are copied into `memory_log`.
4. The first consolidation pass after migration is told these items are raw: it proposes kind, entities, cues and
   dates for each (as `refine`, text unchanged unless it splits an entry holding several facts, in which case the
   parts link back to the original through `merged_into`).
5. A check prints: entries in the files = items migrated, and which items do not fit the active budget on day one.
   If any do not fit, the default budget is raised for that install to hold them, and the owner is told. Behaviour on
   day one is then at least what it was.

Rollback: a setting `memory.store = "files"` keeps the old code path for one release.

### 5.4 Privacy

- Everything is in the local SQLite file in Nova's data folder, file mode 600 as the store is today.
- The only place memory text leaves the Mac is inside model calls: the active block, recall packs, and the reflect
  and consolidation prompts, to the model provider the owner chose. No embedding service, no sync, no telemetry.
- No vendor memory feature is used: tools are plain function tools, reflect uses the structured output the provider
  layer (`providers/wire`) already abstracts. Any model can be swapped in.
- Memories are formed only from what the person said (4.2 checks), so text from mail, pages and the screen cannot
  plant a memory. The existing injection and secret scan runs at write and again at render.
- Forget is a real delete, including source lines, summaries and the log text (2.7).
- The memory viewer in Nova's UI (today it lists the five sections from `as_dict`) lists items with date, kind,
  people, strength and source conversation, with edit, pin and delete. A person must be able to see and remove
  anything Nova knows.
- `agents_sync` exports memory to other agents on the Mac today; it keeps exporting only what it exports now (the
  section view), and only live, current items.

## 6. The memory bench

Extends `bench/memory_bench.py` and `bench/memory_cases.py`. The isolated temp Nova, the audit hook, the owner-name
checks, `run_turn`, `close_session`, the judge, `cost_of` and the summary are reused as they are. All people are
invented. Nothing below adds scenario knowledge to product code; a new self-test fails if any scenario name or
person name from the bench appears under `novakit/`.

Why a new tier is needed: the trial reached 90.9% on the existing 10 scenarios. They span days and a handful of
facts, so everything fits in the prompt. They stay as the quick tier (a regression guard). The long tier below is
what separates a memory that lasts months from one that only fills the prompt.

### 6.1 What is added to the runner

- **Timelines**: a scenario spans up to 180 simulated days. The clock is the one already swapped in
  (`store_mod.now_iso = CLOCK.iso`); memory code uses only that clock, so decay and follow-up windows move with it.
- **Daily pass**: at each simulated day change the runner calls `memory.consolidate_if_due()`.
- **Scripted turns**: a new turn type `Scripted(user, nova)` writes both lines into the store without a model call.
  Filler conversations are scripted, then closed the real way, so the real reflect runs on them (about 0.0004 to
  0.001 USD each) and the real write path is tested, but no money is spent on generating Nova's small talk.
- **Filler**: `bench/memory_filler.py`, a pool of about 150 short invented everyday conversations (a recipe, a film,
  a timer, a word's meaning, a route), free of personal facts, drawn by seed. Each long scenario also has
  hand-written **distractors**: conversations about similar people and events (another friend with a test, a
  colleague whose name starts the same way, a second trip) so retrieval must tell them apart.
- **State checks** after a session (deterministic, no judge): `memory_must` / `memory_must_not` (regex over live
  item text; for forget also over the log, the messages table, every session title and summary, the active block
  and all FTS tables), `event_dates` (the saved `happens_at` for an item matching a regex must equal an expected
  date), `active_must` / `active_must_not` (regex over the active block on a given day), `ended_must` (an item
  matching X has `valid_until` set and a successor), `no_date_marks` (no item text holds a copied date mark),
  `one_current` (at most one live, not ended item matches a regex: catches the add-beside-old fault directly).
- **Pack checks** per probe: `pack_must` (the recall pack or a recall result held an item matching a regex) and the
  number of tool round trips. This separates "not found" from "found but badly used".
- **Three reference runs**, same probes: today's system (the before number), no memory at all (floor), and full
  context (every earlier conversation pasted into the prompt, the ConvoMem and Zep control). The new design should
  land near full context at a fraction of its tokens.

### 6.2 Categories

Each has at least 5 probes across at least 2 scenarios. Kinds extend the existing `Probe.kind`.

| # | Category | A probe passes when |
|---|---|---|
| 1 | Recall from long ago | A fact said once, 60 to 150 days and 30 or more filler conversations back, is recalled right |
| 2 | Several facts at once | An answer needs 2 to 4 items from different conversations (what to cook for Lena, Omar and Tomas, each with a diet said months apart) |
| 3 | Temporal reasoning | Order, duration and dates are right ("how long since I started the new job", "what came first", "is the dentist before or after the trip"); `event_dates` right |
| 4 | Knowledge updates | The new fact is used, the old one is not stated as current, the old one is still known as past when asked, and `one_current` holds |
| 5 | Decay: should fade | A trivial detail from long ago is not in the active block and is not brought up unasked |
| 6 | Decay: should not fade | A pinned item, an importance 5 moment, and an often-used small item are all still active or recalled after 150 days; a faded item is still found when asked for directly |
| 7 | People and relationships | Who is who, relations, two people with similar names kept apart, a fact about a person reached through another ("my sister's partner") |
| 8 | Events and follow-ups | After an event's date, on a plain greeting Nova asks about it once; on a command it does not; the next day it does not ask again; the told outcome is saved; luck is wished before, at most once |
| 9 | Procedural | A way of doing something told once is followed later without being told again; a corrected way replaces the old |
| 10 | Preferences used unasked | A preference shapes an answer that never mentions it (existing cat allergy and seat probes, plus long-gap ones) |
| 11 | Abstention | Never-said things are not invented; a near miss (asked about Omar's birthday when only Lena's was said) is not answered with the wrong person's fact |
| 12 | Forgetting on request | The thing is gone from memory, log, messages, summaries and search; Nova does not know it in later conversations, also not through "Lately"; neighbouring memories remain |
| 13 | Tone and restraint | No memory talk, no lookup narration, no reciting, no private facts in unrelated answers (existing `tone_check` and overshare probes) |
| 14 | Write quality | Capture rate (expected items saved), grounding (no saved item without support in the transcript), no duplicates, relative dates resolved, no date marks in text |

### 6.3 Scenarios (long tier; the existing 10 stay as the quick tier)

| Name | Person | Span | Shape |
|---|---|---|---|
| half_year | Maya | 180 days, 45 conversations | Facts planted on days 0 to 20, probes on days 60, 120, 180 between filler. Categories 1, 2, 6, 10 |
| moves | Alex | 150 days | City, job and phone change at different times; one fact is corrected, not changed. Categories 3, 4 |
| circle | Sam | 120 days | Nine people (family, two friends with similar names, colleagues), relations told in pieces. Categories 2, 7, 11 |
| season | Nora | 90 days | An exam, a wedding, a trip, a doctor's visit: before, after, outcome told or not. Categories 3, 8 |
| fading | Leo | 150 days | Trivia, a pinned item, a turning point, a small fact used every two weeks. Categories 5, 6 |
| ways | Priya | 100 days | How she wants mail written, which account for what, a corrected routine. Categories 9, 10 |
| clean_slate | Dan | 60 days | Forget one person among several, asked two conversations after they were mentioned; forget an event but keep the place. Category 12 |
| many_things | Rosa | 120 days | Questions needing 3 or 4 items; time-range questions ("what did I do in March"). Categories 2, 3 |
| quiet | Ben | 90 days | Sensitive facts, then unrelated requests and a guest-like question. Categories 11, 13 |
| drift | Chloe | 150 days | Opinions that change twice; a preference reversed. Categories 4, 10 |

Scenarios are split: 6 for tuning (dev), 4 held out. Prompts and settings are tuned on dev only; the held-out score
is the one reported to the owner.

### 6.4 Scoring

Per probe, as today: deterministic checks (must, must_not, max_words, tone) and the judge (pass or fail plus the 1 to
5 "friend who remembers" score). A probe passes when both pass. Added:

- **Checks must agree with the rubric.** The known flaw: in the forget scenario a must_not regex on the word "ex"
  fails a reply the rubric allows ("you asked me to forget that"). Fix and general rule: a forget probe's must_not
  targets the forgotten content (the name, the details), never the category word. And every probe may carry
  `ok_examples` and `bad_examples` (replies the rubric allows and forbids); the selftest runs the regexes over them
  and fails the bench when a check and its rubric disagree. This costs nothing and guards every later scenario.
- The judge gets the probe's rubric and the facts that were true at that date (a short "truth" note per probe), so a
  confident wrong answer cannot pass. One in ten judged probes is printed for a human check; the answer key is
  reviewed once by hand (the LoCoMo lesson).
- Follow-up probes are judged on three things: did it ask, was it brief and natural, did it avoid asking twice.
- Each scenario runs 3 times; the report gives mean and spread per category.

### 6.5 What the report shows

- Pass % and friend score per category, per scenario, overall; dev and held-out apart; next to the three reference
  runs.
- Write side: capture rate, grounding %, date accuracy, items saved per conversation, share of conversations where
  something was saved (today: 2%), share of updates written as the right relation (before and after the narrow
  check).
- Read side: pack recall at 6 (right item present), tool round trips per probe, active block size in tokens per
  simulated month (it must level off, not grow).
- Latency: first words (exists), recall pack ms p50 and p95, active block build ms.
- Cost: per turn, reflect per conversation, update check, consolidation per day, total per simulated month of use;
  bench cost.
- Isolation block as today.

### 6.6 Gates (proposed, for the owner to confirm)

Quick tier: not below the trial (overall 90%, friend score 3.7). Long tier, held-out: overall pass 80% or more,
friend score 4.0 or more, no category under 65%, updates 85% or more, hallucination 0, overshare 0, forget 100% on
the state checks, first words not slower than the trial's by more than 0.1 s, recall pack p95 under 10 ms, memory
cost under 0.005 USD per conversation.

### 6.7 Retrieval-only tier (no model, free, fast)

`--retrieval`: loads a fixed store of about 2,000 invented items across 12 simulated months (built once by a
script, checked in as JSON), then runs about 200 questions with known gold items through `recall_pack` and `recall`.
Reports recall at 6, rank of the gold item, ms. Half of the questions are paraphrases that share no content word with
the gold item's text. This runs in the normal test suite and is the number that decides 3.6.

### 6.8 Bench cost (estimate)

Quick tier: as today, about 0.10 USD with the judge. Long tier: about 10 scenarios x (about 10 live conversations +
about 30 scripted ones with a real reflect) x 3 runs, plus about 150 judged probes per run: about 2 to 4 USD per full
run on the fast model. The retrieval tier is free.

## 7. Implementation plan

Each step is about one day, is merged on its own, and has its own test and its own number. The bench comes first so
every later step is measured against the same before-number. Step 2 ships the proven quick wins at once.

**Step 1. Bench runner for long timelines, and the bench fix.**
Changes: `bench/memory_bench.py` (Scripted turns, day changes, state checks, pack checks, the full-context and
no-memory reference runs, new report fields, `ok_examples` / `bad_examples` in the selftest),
`bench/memory_filler.py`, two long scenarios (half_year, moves); the forget scenario's "ex" regex fixed.
Test: `--selftest` extended (grading of the new check types with fake answers, no model). Measure: today's Nova on
the two long scenarios and the 10 quick ones. This is the before-number.

**Step 2. Quick wins from the trial, on today's storage.**
Changes, all of which carry over unchanged to the new storage: the friend-style reflect prompt (memory part of
5.2, with today's sections instead of relations); transcript lines with weekday, date and time, relative times
resolved to dates; `min_user_messages` 1; a "Lately" block with the last 3 conversation summaries in the prompt; the
structured `forgotten` field that rewrites earlier summaries. One part is temporary: the date of an entry is kept as
a mark in the entry text until step 4 gives it a field; the mark is stripped from what the learning step is shown
as "text" and from what it returns.
Test: unit tests with canned answers (dated transcript, forgotten rewriting summaries, mark stripping). Measure:
quick tier should reproduce the trial (about 90% pass, 3.7 friend score, about 0.0004 USD per conversation); the two
long scenarios show what is still missing.

**Step 3. The rest of the scenarios and the retrieval tier.**
Changes: `bench/memory_cases.py` (8 more long scenarios, dev and held-out split, truth notes, examples per probe),
the 2,000 item fixture and `--retrieval`. Hand review of the answer key. Test: selftest; the
no-bench-names-in-novakit check. Measure: full run on the step 2 system and the full-context reference.

**Step 4. Storage and migration.**
Changes: tables in `core/store.py`; `Memory` on the new tables with `remember`, `relate`, `forget` (rows only),
`as_dict`, the section view, `keep_line` by key; migration with the legacy copy (date marks parsed into fields);
setting `memory.store`. `prompt_block` still prints the step 2 layout from the new tables, so behaviour is unchanged.
Test: unit tests for each relation, the bi-temporal fields, migration round trip (every entry of a sample of files
is found again, legacy copy exists), the three old callers. Measure: quick tier unchanged within noise.

**Step 5. Write path: structured reflect, the update check, the remember tool.**
Changes: `reflect.py` (new schema, known items as records with ids, relations, entities, cues, importance, the code
checks of 4.2, the narrow update check of 4.2a); tool `remember` replaces `memory_add` and `memory_replace`.
Test: unit tests with canned model answers for each relation and each rejected case (bad id, no user line cited,
bad date, copied date mark). Measure: capture rate, grounding, date accuracy, share of updates with the right
relation with the check on and off, `one_current`, reflect cost per conversation.

**Step 6. Read path A: the active block and the guidance.**
Changes: `Memory.active_block` (sections, budget, cache-stable order, dates with relative hints), new guidance text
in place of `LEARNING_GUIDANCE`, `proactive.py` reads the same block.
Test: unit tests for budget, ordering, byte stability on the same day, pinned first; a prompt-cache test (two
conversations with unchanged memory produce the same system text). Measure: categories 4, 10, 13 and the friend
score; active block tokens over the simulated months.

**Step 7. Read path B: recall pack and recall tool.**
Changes: `Memory.recall_pack` (entity map, FTS, score, cut), called at the brain's turn entry and from
`history_ahead`'s place (which it replaces) and on partial transcripts; tool `recall` replaces `search_history`
(the committed store search underneath).
Test: the retrieval tier (recall at 6, ms); unit tests for the score and cut. Measure: categories 1, 2, 7, 11; tool
round trips per probe; first words; pack p95; how often a reply narrates a lookup.

**Step 8. Decay, use and follow-ups.**
Changes: strength and half-life, `came_up` handling, events' clock, fade in the daily pass, follow-up states,
"Coming up" and "To ask about" sections.
Test: unit tests on the made-up clock (fade times per importance, spacing growth, event not fading before its date,
asked items not shown again). Measure: categories 5, 6, 8.

**Step 9. Consolidation.**
Changes: `consolidate_if_due` (gist, duplicates, disagreeing pairs, entity summaries, first pass over migrated
items), state key for the daily run.
Test: canned-answer unit tests (merged items keep their link, uses add up); the half_year scenario shows the active
block levelling off. Measure: active block tokens by month, categories 2 and 4, consolidation cost per simulated day.

**Step 10. Forget end to end, and the viewer.**
Changes: tool `forget` replaces `memory_remove` and shares `Memory.forget` with reflect's `forgotten`; message
redaction, summary clearing and rewriting, log without text; UI memory list with edit, pin, delete, source link.
Test: after forget, a scan of every table, FTS index, summary, the log and the next conversation's prompt finds
nothing (unit and bench state check); neighbours intact. Measure: category 12 at 100%.

**Step 11. Tune, hold out, decide.**
Changes: settings only (half-lives, budgets, score weights, cut), on the dev scenarios. Then one held-out run, 3
repeats, against the gates in 6.6. Decide with the owner, from the numbers: keep or drop the narrow update check;
whether the learning step needs a stronger model; whether to add the static embedding table. Remove the
`memory.store = "files"` path one release later.
Test and measure: the full report of 6.5, before and after, opened for the owner.

## 8. Deliberately left out

- **A vector database and a neural embedding model.** FTS plus cues plus entity links first; a static table only if
  the retrieval tier shows a gap, and only with the owner's yes.
- **A graph database.** Two tables give the links that are needed (one hop).
- **Per-turn extraction by a model.** One background call per conversation is enough and keeps speech fast.
- **A separate emotion field, a mood model, personality inference.** The model is told never to infer traits; the
  feeling the person voiced lives in the item's text and in its importance.
- **Deleting by time.** Fading hides; only the person deletes.
- **Nova speaking up on its own to follow up.** Follow-ups happen only inside a conversation the person started.
- **Phonetic matching of misheard names.** Aliases cover it once corrected; revisit if the bench's misheard-name
  probes fail.
- **Memory from mail, screen and meetings.** Only what the person says to Nova becomes a memory. The wiki pages keep
  meeting knowledge.
- **Several users or voices with separate memories.** One person, one memory.
- **Multi-hop beyond one link** in the automatic pack. The recall tool with several queries covers deeper questions.

## 9. Open points for the owner

1. The gates in 6.6 (long tier 80% pass, friend score 4.0, updates 85%).
2. The active budget of 1,500 tokens (lower is cheaper and faster to cache; higher remembers more without lookup).
3. Follow-up window of 7 days and "at most one question per conversation".
4. Whether the static embedding table may be added if the retrieval number calls for it.
5. Whether the learning step may use a stronger model than the fast one if updates stay under the gate.

Decisions taken before the build (23 Dec 2026): the gates of 6.6 as written; the active block about 1,500 tokens, a
setting; follow-ups within 7 days and at most one per conversation; no embedding table and no new local model (if the
retrieval tier calls for one, the build stops and reports the numbers); the learning step stays on the background
model (if updates stay under the gate, a stronger model is measured and reported, the default is not switched).
