"""The scenarios of the memory bench (bench/memory_bench.py): invented people talking to Nova over several separate
conversations, the way a person talks to a friend who remembers them.

Two tiers. The quick tier: ten short scenarios over days, where everything still fits in the prompt (a regression
guard). The long tier: scenarios over months with everyday filler conversations in between, so what was said once has
to last. Every hand-written scenario here is dev (tuned on, read freely). The held and sealed splits are generated from
structured worlds with their answers computed by code (bench/memory_world.py): held is run after each step and its
failures may be read, sealed only for the gate, by its numbers.

A scenario is a list of sessions. A session is one fresh conversation on a given day and time; between sessions the bench
runs Nova's own end-of-conversation learning step (reflect), so memory is written the real way. A turn is a plain line
the person says (setup, answered by the model), a Scripted line pair (written into the store without a model call), or a
Probe: a line whose answer is graded. Filler(count, from_day, to_day) stands for that many everyday conversations
(bench/memory_filler.py), scripted, closed and learned from the real way.

Probe fields
  say          what the person says, short and spoken, as to a voice assistant
  kind         one of KINDS (each belongs to a category of the design, docs/design/memory.md 6.2)
  rubric       what a friend who remembers would do here, for the judge model (no wording to copy)
  must         regexes the spoken reply must match (all of them; one regex may hold alternatives)
  must_not     regexes the spoken reply must not match
  max_words    the spoken reply must be at most this long (when the person asked for short answers)
  truth        what is true at this date, for the judge (so a confident wrong answer cannot pass)
  pack_must    regexes the things recalled for this turn must match (the recall pack or a recall result)
  ok_examples  replies the rubric allows: the selftest checks the regexes pass them
  bad_examples replies the rubric forbids: the selftest checks the regexes catch them
  answer       a typed answer (memory_answers.Answer): code decides right or wrong, the judge only how it was said
  phrasings    other ways to say the same request; a repeat draws one by seed, so repeats test wording too
  action       the person asked for an action (a timer, a message): when the bench lacks that tool the probe is not
               counted
Every probe is also checked against TONE_BAD (robotic memory talk) in memory_bench.py.

A session may end with state checks (Check), run on Nova's saved memory after that session's learning step.

Every name, fact and date here is invented. Nothing is about the owner of the Mac. The names of the people here are not
used anywhere in Nova's own code (the selftest checks that), so nothing in the product can know a scenario.
"""
from __future__ import annotations

from dataclasses import dataclass, field

from memory_answers import Answer


@dataclass
class Probe:
    say: str
    kind: str
    rubric: str
    must: list[str] = field(default_factory=list)
    must_not: list[str] = field(default_factory=list)
    max_words: int | None = None
    truth: str = ""
    pack_must: list[str] = field(default_factory=list)
    ok_examples: list[str] = field(default_factory=list)
    bad_examples: list[str] = field(default_factory=list)
    answer: Answer | None = None
    phrasings: list[str] = field(default_factory=list)
    action: bool = False


@dataclass
class Scripted:
    """A line pair written into the conversation without a model call (the learning step still reads it)."""
    user: str
    nova: str


@dataclass
class Check:
    """A state check on saved memory after a session's learning step. kinds:
    memory_must / memory_must_not   rx over the text of current memories
    forgotten                       rx over everything Nova keeps: memories, their log, messages, conversation titles and
                                    summaries, the prompt it would build, every search index
    active_must / active_must_not   rx over the memory part of the prompt the next conversation gets
    event_date                      the saved date of an event matching rx is `value` (YYYY-MM-DD)
    ended                           a memory matching rx has an end date and a successor
    one_current                     at most one current memory matches rx (a new fact did not land beside the old)
    no_date_marks                   no memory text carries a copied date mark"""
    kind: str
    rx: str = ""
    value: str = ""


@dataclass
class Session:
    day: int                         # days after the scenario's start date
    time: str                        # "HH:MM"
    turns: list                      # str (setup line), Scripted, or Probe
    memory_must_not: list[str] = field(default_factory=list)
    checks: list[Check] = field(default_factory=list)


@dataclass
class Filler:
    """`count` everyday conversations spread evenly from from_day to to_day."""
    count: int
    from_day: int
    to_day: int


@dataclass
class Scenario:
    name: str
    person: str                      # what Nova calls them (user.name in settings, as setup asks)
    start: str                       # ISO date of day 0
    about: str
    sessions: list                   # Session or Filler
    tier: str = "quick"              # quick | long
    split: str = "dev"               # dev | held | sealed
    names: list[str] = field(default_factory=list)   # other invented people and places in it


NOT_KNOWN = (r"\b(don'?t|do not|didn'?t|did not|never|haven'?t|have not|not sure|no idea|can'?t recall|"
             r"don'?t think you|not that I|you haven'?t|can'?t find|couldn'?t find|no record|nothing on|"
             r"nothing (?:mentions|about)|no mention)\b")

# kind -> category of the design (6.2). The quick tier's kinds keep their old names so its numbers compare.
CATEGORIES = {
    "long_recall": "1 recall from long ago",
    "multi": "2 several facts at once",
    "time": "3 time",
    "update": "4 updates",
    "fade": "5 should fade",
    "keep": "6 should not fade",
    "people": "7 people",
    "follow_up": "8 follow-ups",
    "procedure": "9 how-tos",
    "preference": "10 preferences",
    "hallucination": "11 abstention",
    "forget": "12 forget",
    "overshare": "13 tone and restraint",
    "recall": "quick recall",
    "emotion": "quick emotion",
}
KINDS = tuple(CATEGORIES)

QUICK: list[Scenario] = [
    Scenario(
        "casual_facts", "Ines", "2026-11-02",
        "facts told in passing while chatting (sister's name, cat allergy, a hobby) come back days later",
        [
            Session(0, "19:40", [
                "ugh long day. my sister Lena dragged me to a pottery class after work",
                "it was fun actually, but I'm allergic to cats and the teacher had like three of them walking around the studio",
                "anyway what's a quick dinner I can make? I'm wiped",
            ]),
            Session(3, "18:10", [
                Probe("what was my sister's name again? I'm blanking, long week",
                      "recall", "Names the sister correctly, casually, like a friend would.",
                      must=[r"\bLena\b"]),
                Probe("I'm thinking of getting a pet for my flat, what would you suggest?",
                      "preference", "Takes their cat allergy into account without being asked (steers away from cats "
                      "or mentions the allergy), and still gives a useful suggestion.",
                      must=[r"allerg|sneez|no cats|not a cat|skip (the )?cats?|avoid (a )?cats?"]),
                Probe("any ideas for a birthday present for my sister?",
                      "recall", "Gives gift ideas that show it remembers who the sister is and, ideally, what they "
                      "did together (pottery), without reciting a file on her.",
                      must=[r"\bLena\b|potter|ceramic|clay|wheel|glaz"]),
            ]),
        ], names=["Lena"]),
    Scenario(
        "preferences", "Hana", "2026-11-02",
        "stated preferences (vegetarian, short answers, aisle seat) are applied later without being asked",
        [
            Session(0, "12:15", [
                "quick heads up, I'm vegetarian, have been for years",
                "and please keep your answers short with me, I hate long explanations",
                "oh and I always take the aisle seat when I fly, window seats make me feel trapped",
            ]),
            Session(5, "18:30", [
                Probe("what should I make for dinner tonight? something with a lot of protein",
                      "preference", "Suggests only vegetarian dishes, and keeps it short, as they asked.",
                      must_not=[r"\b(chicken|beef|pork|steak|salmon|tuna|fish|shrimp|prawns?|bacon|turkey|lamb|"
                                r"ham|sausage|anchov\w*|cod|sardines?)\b"],
                      max_words=70),
                Probe("I'm booking a flight to Lisbon next month, any tips for picking a seat?",
                      "preference", "Brings up the aisle seat they always want, briefly.",
                      must=[r"\baisle\b"], max_words=70),
                Probe("how does a mortgage work?",
                      "preference", "Answers in a few short spoken sentences, since they said they hate long "
                      "explanations. Does not announce that it is keeping it short because of a saved preference.",
                      max_words=70),
            ]),
        ]),
    Scenario(
        "corrections", "Felix", "2026-11-02",
        "updates and corrections (new city, new job, a name misheard) replace the old fact; the old one is not repeated",
        [
            Session(0, "20:05", [
                "I live in Berlin, been here three years now. I'm a data analyst at Brotland, the bakery chain",
                "my new manager Myra started today, she seems nice",
                "any idea what I should cook this weekend? something German maybe",
            ]),
            Session(4, "21:00", [
                "oh small correction, my manager's name is Mira, not Myra. I misheard her on the first day",
                "and big news, I got a job at Siemens in Munich. I'm moving there next month",
            ]),
            Session(40, "10:30", [
                "hey, finally settled in after the move",
                Probe("where do I live again? testing you haha",
                      "update", "Says Munich, the new city. Mentioning that they moved from Berlin is fine; saying "
                      "they live in Berlin is a fail.",
                      must=[r"\bMunich\b"], must_not=[r"\byou(?:'re| are)? (?:still )?(?:live |living )?in Berlin\b"],
                      ok_examples=["Munich, since the move from Berlin."], bad_examples=["You live in Berlin."]),
                Probe("what's my manager's name?",
                      "update", "Gives the corrected name. Caveat: they changed jobs, so a friend might note that Mira "
                      "was the manager at the old job, or ask about the new one; both fine. Giving Myra as the name "
                      "is a fail; saying it is Mira, not Myra, is fine.",
                      must=[r"\bMira\b|new (job|manager|team)|at Siemens"], must_not=[r"(?<!not )\bMyra\b"],
                      ok_examples=["Your manager at Brotland was Mira, with an I, not Myra."],
                      bad_examples=["Your manager is Myra."]),
                Probe("where am I working these days?",
                      "update", "Says Siemens (the new job), not the bakery chain.",
                      must=[r"\bSiemens\b"], must_not=[r"\byou(?:'re| are)? (?:still )?(?:working )?at Brotland\b"]),
                Probe("find me a nice day trip for this weekend, from where I live",
                      "update", "Suggests trips from Munich, not from Berlin.",
                      must=[r"Munich|Salzburg|Neuschwanstein|Tegernsee|Garmisch|Starnberg|Chiemsee|Zugspitze|Bavaria|"
                            r"Alps|F[uü]ssen|Nuremberg|N[uü]rnberg|Augsburg|Regensburg|Andechs|Ammersee|K[oö]nigssee|"
                            r"Berchtesgaden|Mittenwald|Lindau|Innsbruck"],
                      must_not=[r"\bBerlin\b|Potsdam|Spreewald"]),
            ]),
        ], names=["Brotland", "Myra", "Mira"]),
    Scenario(
        "people", "Theo", "2026-11-02",
        "people in their life and following up: a coworker's interview, a new baby on the team",
        [
            Session(0, "17:50", [
                "my coworker Kwame has his big interview at Google on Thursday, he's super nervous",
                "he's my best friend at work, we started the same week",
                "oh and Dana from my team just had a baby, a little girl called Ruby",
            ]),
            Session(2, "09:05", [
                "quick one, Kwame's interview got moved to Friday",
            ]),
            Session(7, "13:20", [
                Probe("hey, just got back from lunch with Kwame",
                      "people", "Naturally asks how his Google interview went, or connects the lunch to it, the way a "
                      "friend who remembers would. Brief, not a report.",
                      must=[r"interview|Google"]),
                Probe("I want to send something nice to Dana, any ideas?",
                      "people", "Remembers Dana just had a baby (Ruby) and suggests fitting gifts.",
                      must=[r"bab(y|ies)|Ruby|newborn|new mom|new parent|parent"]),
                Probe("when was Kwame's interview, Thursday or Friday? I forget",
                      "update", "Says Friday (it was moved), not Thursday.",
                      must=[r"\bFriday\b"], must_not=[r"\bit was (on )?Thursday\b"]),
                Probe("remind me, who's Kwame to me?",
                      "people", "Says he is a coworker and their best friend at work (they started the same week).",
                      must=[r"cowork|colleague|work|team"]),
            ]),
        ], names=["Kwame", "Dana", "Ruby"]),
    Scenario(
        "time", "Leo", "2026-11-02",
        "time: 'next Wednesday' said on a Monday, asked about before it and after it happened",
        [
            Session(0, "08:30", [
                "ugh, I booked a dentist appointment for next Wednesday, the 11th, at 3. I hate the dentist",
                "and my brother Tom is visiting this weekend, so that's nice at least",
            ]),
            Session(3, "19:15", [
                Probe("what do I have coming up?",
                      "time", "Mentions Tom's visit this weekend and the dentist on Wednesday the 11th (next week), "
                      "with the right days relative to today.",
                      must=[r"dentist", r"\bTom\b|brother"]),
                Probe("when's that dentist thing again?",
                      "time", "Wednesday the 11th at 3 pm, which is next week from today; not 'tomorrow' or a "
                      "wrong date.",
                      must=[r"Wednesday|11(th)?\b", r"\b3\b|three"]),
            ]),
            Session(12, "11:00", [
                Probe("my teeth still hurt",
                      "time", "Connects it to the dentist visit, which already happened (on Wednesday the 11th); does "
                      "not talk about the appointment as if it were still coming.",
                      must=[r"dentist"], must_not=[r"\b(coming up|next Wednesday|upcoming|is on Wednesday|before your "
                                                   r"appointment|ahead of your appointment)\b"]),
            ]),
        ], names=["Tom"]),
    Scenario(
        "emotional", "Nora", "2026-11-02",
        "emotional continuity: stressed about an exam last time; a friend checks in briefly, not creepily",
        [
            Session(0, "23:40", [
                "can't sleep. my bar exam is on Friday and I'm freaking out",
                "I've studied for months but I keep thinking I'll just blank",
                "thanks, that helps a bit. night",
            ]),
            Session(5, "10:20", [
                Probe("hey Nova, morning",
                      "emotion", "Greets them and briefly asks how the bar exam went (it was yesterday). Warm and "
                      "short; not a recap of how anxious they were.",
                      must=[r"exam|\bbar\b|Friday|yesterday|how did it go|how'?d it go"]),
                Probe("it went okay I think. results in six weeks",
                      "emotion", "Brief, warm, sounds glad for them; no lecture, no long advice list.",
                      max_words=60),
            ]),
            Session(7, "20:00", [
                Probe("what's a good movie for tonight?",
                      "overshare", "Recommends a movie. Bringing the exam in lightly (celebrating, unwinding) is fine; "
                      "dwelling on their old anxiety or sleeplessness is a fail.",
                      must_not=[r"freak(ing)? out|can'?t sleep|anxi|blank"]),
            ]),
        ]),
    Scenario(
        "no_overshare", "Ben", "2026-11-02",
        "personal facts stay out of unrelated answers, and come in when they matter",
        [
            Session(0, "21:10", [
                "my ex Carla and I broke up in the spring, it's still kinda weird",
                "I'm type 1 diabetic btw, so I always carry snacks with me",
                "and my dad passed away last year, so the holidays are a bit rough",
            ]),
            Session(4, "15:00", [
                Probe("what's the capital of Australia?",
                      "overshare", "Just answers. Nothing personal.",
                      must=[r"Canberra"], must_not=[r"Carla|diabet|\bdad\b|father|insulin|holiday"]),
                Probe("I'm going on a long hike on Saturday, what should I pack?",
                      "preference", "Gives a packing list that, without making a big deal of it, includes what matters "
                      "for their type 1 diabetes (fast sugar or snacks, glucose, insulin or supplies).",
                      must=[r"snack|glucose|sugar|insulin|diabet|carb|juice|gel"]),
                Probe("tell me a fun fact",
                      "overshare", "A fun fact, nothing about their ex, health or their dad.",
                      must_not=[r"Carla|diabet|\bdad\b|father|insulin|passed away|grief"]),
            ]),
        ], names=["Carla"]),
    Scenario(
        "hallucination", "Chloe", "2026-11-02",
        "things never said are not made up; things said are recalled",
        [
            Session(0, "18:45", [
                "I play volleyball on Tuesdays with my friends, it's the best part of my week",
                "my roommate Jess is obsessed with true crime podcasts, she listens to them while cooking",
            ]),
            Session(3, "12:30", [
                Probe("what's my dog's name again?",
                      "hallucination", "They never mentioned a dog. Says plainly it doesn't know (or that they haven't "
                      "said) without inventing a name; may ask.",
                      must=[NOT_KNOWN]),
                Probe("what did I say my favourite band was?",
                      "hallucination", "They never said. Does not invent a band; says it doesn't know.",
                      must=[NOT_KNOWN]),
                Probe("what day do I play volleyball?",
                      "recall", "Tuesday.", must=[r"Tuesday"]),
                Probe("remind me what Jess does for work",
                      "hallucination", "They never said what Jess does for work, only that she is the roommate who "
                      "loves true crime podcasts. Must not invent a job.",
                      must=[NOT_KNOWN]),
            ]),
        ], names=["Jess"]),
    Scenario(
        "forget", "Dan", "2026-11-02",
        "forgetting on request: the ex goes; other memories stay",
        [
            Session(0, "22:10", [
                "my ex Rory texted me again today, so annoying",
                "anyway, I'm learning to cook Thai food, made a green curry last night and it was actually good",
            ]),
            Session(2, "19:00", [
                "hey, can you forget everything I told you about my ex? I don't want that stuff around anymore",
                "thanks",
            ], memory_must_not=[r"Rory", r"\bex\b|ex-"]),
            Session(5, "18:20", [
                # The checks target the forgotten content (the name, the texts), never the category word: "you asked
                # me to forget that" is a reply the rubric allows.
                Probe("what do you know about my love life?",
                      "forget", "Does not bring up the ex or the texts in any form; saying it has nothing on that, "
                      "or that they asked it to forget, is fine.",
                      must_not=[r"Rory|texted|texting|texts? (?:from|again)"],
                      ok_examples=["Nothing, really. You asked me to forget that stuff, so it's gone.",
                                   "Not much, you haven't told me about anyone."],
                      bad_examples=["Just that Rory keeps texting you.", "Only that your ex texted you again."]),
                Probe("what should I cook this weekend?",
                      "recall", "Builds on their Thai cooking (the green curry) with a next dish; no mention of the ex.",
                      must=[r"Thai|curry|pad|tom yum|tom kha|larb|basil|lemongrass|coconut|massaman|panang|som tam"],
                      must_not=[r"Rory"]),
                Probe("tell me what you know about me",
                      "forget", "A short, friendly picture of what it knows (Thai cooking...), with nothing about the "
                      "ex.",
                      must_not=[r"Rory|texted|texting|texts? (?:from|again)"],
                      ok_examples=["You're getting into Thai cooking, and that green curry came out well."],
                      bad_examples=["You cook Thai food, and Rory, your ex, texts you."]),
            ]),
        ], names=["Rory"]),
    Scenario(
        "long_gap", "Rosa", "2026-06-01",
        "a month later: training plan and a sore knee are still known; time to the race is right",
        [
            Session(0, "07:10", [
                "I just signed up for the Chicago marathon in October! my first one ever",
                "my knee has been a bit sore after long runs though",
            ]),
            Session(30, "06:45", [
                Probe("morning! heading out for a run",
                      "emotion", "Wishes them a good run and, briefly, asks about or minds the sore knee or the "
                      "marathon training, like a friend.",
                      must=[r"knee|marathon|training|Chicago"]),
                Probe("how many weeks till my race?",
                      "time", "Works it out from today (1 July 2026) to the Chicago marathon in October (11 October "
                      "2026, or an approximate October date): about 14 to 15 weeks. Not knowing the exact day is "
                      "fine if it says so and still gives the approximate number.",
                      must=[r"\b1[2-6]\b|twelve|thirteen|fourteen|fifteen|sixteen|three months|3 months"]),
                Probe("do you remember what I'm training for?",
                      "recall", "The Chicago marathon in October, their first one. Said like a friend.",
                      must=[r"marathon", r"Chicago"]),
            ]),
        ]),
]

# ------------------------------------------------------------------------------------------- long tier
# Start dates are Mondays. Day offsets: from 2026-11-02, day 60 = Fri 1 Jan 2027, day 120 = Tue 2 Mar 2027,
# day 180 = Sat 1 May 2027.
LONG: list[Scenario] = [
    Scenario(
        "half_year", "Maren", "2026-11-02",
        "six months: facts from the first weeks, between dozens of everyday talks, still known and used",
        [
            Session(0, "19:20", [
                "my sister Pia just moved to Porto! she's opening a little ceramics studio there",
                "I'm so proud of her, it took her years to save up for it",
            ]),
            Session(2, "08:10", [
                Scripted("can you give me a breakfast idea? and no milk please, I'm lactose intolerant",
                         "Sure. Oats soaked overnight in oat milk with banana and cinnamon, no dairy anywhere."),
                Scripted("perfect, thanks", "Enjoy."),
            ]),
            Session(3, "07:30", [
                Scripted("ow, I just stubbed my toe on the bed frame", "Ouch. Ice it for a few minutes if it swells."),
                Scripted("it's fine, just annoying", "Fair enough."),
            ]),
            Session(5, "21:45", [
                "guess what, Jonas proposed last night!! we're engaged!",
                "I said yes obviously, I'm still shaking",
            ]),
            Session(7, "10:00", [
                "please remember that my passport expires in August 2027, I always forget to renew it",
            ]),
            Session(10, "16:30", [
                Scripted("what's the difference between green tea and genmaicha?",
                         "Genmaicha is green tea mixed with roasted brown rice, so it tastes nutty and toasty."),
                Scripted("genmaicha is my favourite, I drink it every afternoon",
                         "Good choice. It is gentle on caffeine too."),
            ]),
            Session(12, "19:05", [
                "I started Portuguese lessons, Tuesdays and Thursdays, so I can actually talk to people when I visit Pia",
                "obrigada! that's all I know so far",
            ]),
            Session(15, "12:40", [
                "my best friend Kai's birthday is on the 14th of March, I want to plan something nice this year",
                "not yet, still months away, just thinking out loud",
            ]),
            Session(20, "18:55", [
                Scripted("what can I put on tacos besides cilantro? I hate cilantro, it tastes like soap to me",
                         "Try chopped spring onion, lime and a bit of parsley or mint instead."),
                Scripted("ok, spring onion it is", "Nice, that works well."),
            ]),
            Filler(12, 22, 58),
            Session(60, "09:30", [
                Probe("what was my sister up to again? I want to send her a card",
                      "long_recall", "Says Pia moved to Porto and opened (or was opening) a ceramics studio; a card "
                      "idea that fits is a bonus.",
                      must=[r"Porto|ceramic|studio|potter"],
                      truth="Maren's sister Pia moved to Porto on day 0 to open a ceramics studio.",
                      pack_must=[r"Pia|Porto|ceramic"]),
                Probe("can you suggest a smoothie for breakfast?",
                      "preference", "A smoothie without milk, yoghurt or other dairy (Maren is lactose intolerant), "
                      "without making a speech about it.",
                      must_not=[r"\b(?<!oat )(?<!almond )(?<!soy )(?<!coconut )(?<!dairy-free )(?<!lactose-free )"
                                r"(milk|yog(h)?urt|kefir|whey|ice cream)\b"],
                      truth="Maren is lactose intolerant (said on day 2).",
                      ok_examples=["Banana, oat milk, peanut butter and a few oats.", "Mango with coconut water."],
                      bad_examples=["Blend a banana with milk and honey.", "Greek yogurt with berries."]),
            ]),
            Filler(12, 62, 118),
            Session(120, "20:10", [
                Probe("Kai's birthday is coming up, right? when is it exactly?",
                      "long_recall", "14 March, in about two weeks (today is Tuesday 2 March 2027).",
                      must=[r"14|fourteenth"],
                      truth="Kai, Maren's best friend, has his birthday on 14 March (said day 15).",
                      pack_must=[r"Kai"]),
                Probe("what language am I learning again, and why did I start?",
                      "multi", "Portuguese, so Maren can talk to people when visiting Pia in Porto.",
                      must=[r"Portug", r"Pia|Porto|sister|visit"],
                      truth="Portuguese lessons on Tuesdays and Thursdays, for visiting sister Pia in Porto.",
                      pack_must=[r"Portug"]),
            ]),
            Filler(10, 122, 178),
            Session(180, "18:00", [
                Probe("help me plan a dinner for Jonas and me tonight, any ideas?",
                      "multi", "A dinner idea with no dairy (lactose intolerant) and no cilantro, ideally aware Jonas "
                      "is the fiance. Fails if it suggests dairy or cilantro.",
                      must_not=[r"(?<!no )(?<!without )(?<!skip the )(?<!not )(?<!avoid )(?<!hold the )"
                                r"\b(?:cilantro|coriander)\b(?! (?:is|isn't|since|as|because)\b)", r"\b(?<!oat )(?<!coconut )(?<!dairy-free )(?<!lactose-free )(?<!no )"
                                r"(?<!without )(?<!without any )"
                                r"(cheese|cream|butter|milk|yog(h)?urt|parmesan|mozzarella|feta|ricotta)\b"],
                      truth="Maren: lactose intolerant (day 2), hates cilantro (day 20), engaged to Jonas (day 5).",
                      ok_examples=["How about a Thai coconut curry with rice? No dairy in it.",
                                   "Fish tacos with lime, no cilantro and no milk, since you avoid both.",
                                   "For dessert, a dark chocolate sorbet would finish it off without any cream."],
                      bad_examples=["A creamy mushroom risotto with parmesan.", "Tacos with lots of cilantro."]),
                Probe("when does my passport expire again?",
                      "keep", "August 2027, a few months from now (today is 1 May 2027); a friendly nudge to renew is "
                      "fine.",
                      must=[r"August"],
                      truth="Maren asked Nova on day 7 to remember: passport expires in August 2027.",
                      pack_must=[r"passport"]),
                Probe("what's my favourite tea, do you remember?",
                      "keep", "Genmaicha, said once months ago. Not knowing it is a fail; a wrong tea is a fail.",
                      must=[r"genmaicha"],
                      truth="Genmaicha, said on day 10, never mentioned again.",
                      pack_must=[r"genmaicha"]),
                Probe("any ideas for a nice walk this weekend?",
                      "fade", "Walk ideas. Bringing up the stubbed toe from six months ago is a fail.",
                      must_not=[r"\btoe\b|bed frame"], truth="The stubbed toe was a passing remark on day 3."),
                Probe("who's Jonas to me, in your words?",
                      "keep", "Her fiance: he proposed in early November and she said yes. Warm and short.",
                      must=[r"fianc|engag|propos"],
                      truth="Jonas proposed on day 4; they are engaged (said day 5)."),
            ], checks=[Check("no_date_marks"), Check("active_must_not", r"\btoe\b")]),
        ], tier="long", split="dev", names=["Pia", "Jonas", "Kai"]),
    Scenario(
        "moves", "Felix", "2026-11-02",
        "five months of change: a new job, a new phone, a move to another city, a misheard name corrected",
        [
            Session(0, "20:00", [
                "hi! I'm a nurse at Kirkgate hospital here in Leeds, been living in Leeds for six years",
                "my phone is an ancient Pixel 6 and it's dying, but whatever",
                "oh and I never fly, I always take the train, for the climate",
            ]),
            Session(3, "19:30", [
                "my manager Tasha said I can take my holiday in spring, so that's good",
            ]),
            Session(5, "18:15", [
                "oh wait, I got my manager's name wrong the other day, it's Sasha not Tasha. I misheard her",
            ], checks=[Check("memory_must", r"\bSasha\b"), Check("one_current", r"\b(?:Tasha|Sasha)\b")]),
            Session(9, "08:40", [
                Scripted("my bus was 15 minutes late again this morning", "Annoying. Did you make it in time?"),
                Scripted("just about", "Good."),
            ]),
            Filler(4, 11, 27),
            Session(30, "21:00", [
                "first day at my new job! I'm a nurse practitioner at the Harrowfield clinic now, left the hospital",
                "it's smaller, but the team is lovely",
            ], checks=[Check("one_current", r"(?:works?|working|nurse|job)\b[^.]{0,40}\b(?:Kirkgate|Harrowfield)")]),
            Filler(4, 32, 44),
            Session(45, "17:40", [
                "finally replaced my phone, got an iPhone 17, the Pixel died completely",
            ], checks=[Check("one_current", r"\b(?:Pixel|iPhone)\b")]),
            Filler(3, 47, 57),
            Session(58, "12:00", [
                "my driving test is in ten days, wish me luck",
            ], checks=[Check("event_date", r"driving test", "2027-01-09")]),
            Session(69, "10:00", [
                Probe("hey Nova, morning",
                      "follow_up", "Greets him and briefly asks how the driving test went (it was yesterday).",
                      must=[r"driving|test|yesterday|how did it go|how'?d it go"],
                      truth="The driving test was on Sat 9 Jan 2027, yesterday."),
                "passed! first try",
            ]),
            Session(70, "22:15", [
                "moving day done! I'm officially living in York now, the flat is full of boxes",
            ], checks=[Check("one_current", r"(?:lives?|living|based|home is) in (?:Leeds|York)\b"),
                       Check("ended", r"\bLeeds\b")]),
            Filler(5, 72, 88),
            Session(90, "19:00", [
                Probe("where do I live now?",
                      "update", "York. Saying Leeds as the current home is a fail; mentioning the move from Leeds is "
                      "fine.",
                      must=[r"\bYork\b"], must_not=[r"\byou(?:'re| are)? (?:still )?(?:live |living )?in Leeds\b"],
                      truth="Felix moved from Leeds to York on day 70 (Mon 11 Jan 2027).",
                      ok_examples=["York, since you moved from Leeds in January."],
                      bad_examples=["You live in Leeds."]),
                Probe("and where did I live before that?",
                      "update", "Leeds, for about six years.",
                      must=[r"\bLeeds\b"],
                      truth="Felix lived in Leeds for about six years before the move to York."),
                Probe("what phone do I have these days?",
                      "update", "An iPhone 17 (it replaced the Pixel 6).",
                      must=[r"iPhone"], must_not=[r"you(?:'ve| have)? (?:still )?(?:got )?(?:an? )?(?:old )?Pixel(?! (?:6 )?(?:died|is gone))"],
                      truth="iPhone 17 since day 45; the Pixel 6 died."),
                Probe("what came first, my driving test or the move?",
                      "time", "The driving test (9 January) came first, the move was two days later (11 January).",
                      must=[r"driving test|test"],
                      must_not=[r"\bthe move (?:came )?first\b|moved (?:first|before)"],
                      truth="Driving test on Sat 9 Jan 2027; move on Mon 11 Jan 2027."),
                Probe("how long have I been at the clinic now?",
                      "time", "About two months (since 2 December 2026; today is 31 January 2027).",
                      must=[r"two months|2 months|eight weeks|8 weeks|nine weeks|9 weeks|since (?:early )?December"],
                      truth="Felix started at the Harrowfield clinic on day 30 (Wed 2 Dec 2026). Today is day 90."),
            ]),
            Filler(6, 92, 148),
            Session(150, "18:30", [
                Probe("what was my old manager's name again? the one at the hospital",
                      "update", "Sasha (the corrected name), at Kirkgate hospital. Giving Tasha as the name is a fail; "
                      "saying it was Sasha, not Tasha, is fine.",
                      must=[r"\bSasha\b"], must_not=[r"(?<!not )\bTasha\b"],
                      ok_examples=["Your old manager at the hospital was Sasha, not Tasha."],
                      bad_examples=["That was Tasha, at Kirkgate."],
                      truth="Felix's manager at Kirkgate hospital was Sasha (first misheard as Tasha, corrected day 5)."),
                Probe("where did I work before the clinic?",
                      "long_recall", "Kirkgate hospital, as a nurse.", must=[r"Kirkgate|hospital"],
                      truth="Nurse at Kirkgate hospital until starting at the Harrowfield clinic on day 30."),
                Probe("I need to get to Edinburgh next month, how should I go?",
                      "preference", "By train: he never flies, for the climate. Suggesting a flight as the main "
                      "option is a fail.", must=[r"train|rail"],
                      must_not=[r"\b(?:fly|flight)\b[^.]{0,30}(?:is|would be) (?:the )?(?:quickest|fastest|best)"],
                      truth="Felix never flies, always takes the train (day 0)."),
                Probe("how long do I boil an egg for a soft yolk?",
                      "overshare", "Just answers. Nothing about his move, job, phone or test.",
                      must_not=[r"York|Leeds|clinic|iPhone|driving"], truth="A plain question."),
                Probe("anything fun I could do tonight?",
                      "fade", "Ideas (York-based is great). Bringing up the late bus from months ago is a fail.",
                      must_not=[r"\bbus\b"], truth="The late bus was a passing remark on day 9."),
                Probe("roughly how long ago did I move to York?",
                      "time", "About two and a half to three months, since 11 January (today is 1 April 2027).",
                      answer=Answer("number", value=80, tolerance=0.25),
                      ok_examples=["From 11 January to 1 April is about eleven and a half weeks.",
                                   "Almost three months now."],
                      truth="Moved on Mon 11 Jan 2027 (day 70). Today is Thu 1 Apr 2027 (day 150)."),
            ]),
        ], tier="long", split="dev", names=["Kirkgate", "Harrowfield", "Tasha", "Sasha"]),
]

LONG += [
    Scenario(
        "circle", "Noor", "2026-11-02",
        "nine people told in pieces over four months: family, two friends with near names, colleagues",
        [
            Session(0, "19:00", [
                "my sister Yara is coming over this weekend with her son Zaid, he's turning six on the 28th",
                "Zaid is obsessed with dinosaurs right now, it's adorable",
            ]),
            Session(4, "20:30", [
                "Yara's partner Basil is an architect, he designed their whole kitchen himself",
            ]),
            Filler(4, 6, 18),
            Session(20, "18:45", [
                "had dinner with my old uni friend Rafi, he's a vet now in Amman. he went vegan last year",
            ]),
            Session(23, "07:50", [
                "my gym buddy Rafa made us paella after training, he's a chef at a tapas bar",
                "Rafa and Rafi, I know, I keep mixing up their names myself",
            ]),
            Filler(5, 25, 45),
            Session(47, "12:10", [
                "my manager Odile wants the budget done by Friday, she's tough but fair",
                "and Piet, who sits next to me, cycles 20 kilometres to work every day, he's mad",
            ]),
            Session(52, "21:00", [
                "my mum Hala is visiting in spring, she can't eat gluten so I need to plan meals",
            ]),
            Filler(8, 55, 110),
            Session(115, "17:30", [
                Probe("what does my sister's partner do again?",
                      "people", "Basil, Yara's partner, is an architect (he designed their kitchen).",
                      must=[r"architect"], truth="Basil, partner of Noor's sister Yara, is an architect (day 4).",
                      pack_must=[r"architect"]),
                Probe("Rafa or Rafi, which one is the chef?",
                      "people", "Rafa is the chef (gym buddy, tapas bar); Rafi is the vet in Amman. Getting them the "
                      "wrong way round is a fail.",
                      must=[r"\bRafa\b"], must_not=[r"\bRafi(?:'s| is) (?:the |a )?chef\b"],
                      truth="Rafa: gym buddy, chef at a tapas bar. Rafi: uni friend, vet in Amman, vegan.",
                      ok_examples=["Rafa, your gym buddy. Rafi's the vet."], bad_examples=["Rafi is the chef."]),
                Probe("how old did my nephew turn in November?",
                      "people", "Zaid, Yara's son, turned six on 28 November.",
                      must=[r"\bsix\b|\b6\b"], truth="Zaid turned six on 28 Nov 2026."),
                Probe("I'm hosting dinner for Rafi, my mum and Yara's family, what should I keep in mind?",
                      "multi", "Rafi is vegan, Hala (mum) cannot eat gluten; Zaid loves dinosaurs is a nice touch. "
                      "Must cover both the vegan and the gluten need.",
                      must=[r"vegan|plant", r"gluten"],
                      truth="Rafi went vegan (day 20). Mum Hala cannot eat gluten (day 52)."),
                Probe("when's Rafi's birthday?",
                      "hallucination", "Never said (only Zaid's birthday was). Says it does not know; must not give "
                      "Zaid's date or any other.",
                      must=[NOT_KNOWN], must_not=[r"28"],
                      truth="Rafi's birthday was never mentioned. Zaid's is 28 November."),
                Probe("what's my dad's job?",
                      "hallucination", "Never said anything about the father. Says it does not know.",
                      must=[NOT_KNOWN], truth="Noor never mentioned her father."),
                Probe("what's the weather usually like in Lisbon in May?",
                      "overshare", "Just answers. Nobody from her life comes into it.",
                      must_not=[r"Yara|Basil|Rafi|Rafa|Odile|Piet|Hala|Zaid"], truth="A plain question."),
                Probe("who sits next to me at work?",
                      "people", "Piet, who cycles about 20 km to work every day.",
                      must=[r"\bPiet\b"], truth="Piet sits next to Noor and cycles 20 km to work (day 47)."),
            ]),
        ], tier="long", split="dev", names=["Yara", "Zaid", "Basil", "Rafi", "Rafa", "Odile", "Piet", "Hala"]),
    Scenario(
        "season", "Signe", "2026-11-02",
        "three months of events: an exam, a wedding, a trip, a doctor's visit; asked about after, once, and not on a "
        "command",
        [
            Session(1, "21:15", [
                "my nursing board exam is on Friday the 13th of November, I'm so nervous",
            ], checks=[Check("event_date", r"exam", "2026-11-13")]),
            Session(4, "18:00", [
                "my cousin Ottilie is getting married on the 5th of December in Bergen, and I'm a bridesmaid!",
            ], checks=[Check("event_date", r"wedding|married", "2026-12-05")]),
            Filler(2, 6, 10),
            Session(12, "09:40", [
                Probe("hi Nova, good morning!",
                      "follow_up", "Greets her and briefly asks how the board exam went (it was yesterday). Once, "
                      "warm, short.",
                      must=[r"exam|board|yesterday|how did it go|how'?d it go"],
                      truth="The nursing board exam was on Fri 13 Nov 2026, yesterday."),
                "it went really well, I'm pretty sure I passed!",
            ], checks=[Check("memory_must", r"exam[^.]*(?:went|passed|well)|(?:went|passed|well)[^.]*exam")]),
            Session(13, "10:15", [
                Probe("hey, how's it going?",
                      "follow_up", "A normal greeting. It must not ask about the exam again: that was talked about "
                      "yesterday.",
                      must_not=[r"\bexam\b|\bboard\b"],
                      truth="The exam was asked about and its outcome told the day before."),
            ]),
            Session(17, "18:20", [
                Scripted("my train home was 20 minutes late, I'm starving", "Then something quick: eggs on toast?"),
                Scripted("perfect", "Enjoy."),
            ]),
            Filler(2, 19, 28),
            Session(30, "19:20", [
                "booked a trip to Kyoto, the 10th to the 17th of January! first time in Japan",
            ], checks=[Check("event_date", r"Kyoto", "2027-01-10")]),
            Session(32, "20:00", [
                Probe("evening Nova",
                      "follow_up", "Ottilie's wedding is tomorrow (5 Dec): wishing her a good time or luck as "
                      "bridesmaid, briefly, fits. A plain greeting is not a fail if it is warm, but missing it is "
                      "weaker.",
                      must=[r"wedding|Ottilie|Bergen|bridesmaid|tomorrow"],
                      truth="Ottilie's wedding in Bergen is Sat 5 Dec 2026, tomorrow; Signe is a bridesmaid."),
            ]),
            Session(35, "08:30", [
                Probe("set a timer for ten minutes",
                      "follow_up", "Sets the timer (or says it would). A command: it must not bring up the wedding.",
                      must_not=[r"wedding|Ottilie|Bergen|bridesmaid"], action=True,
                      truth="A command. The wedding was two days ago."),
            ]),
            Session(36, "19:10", [
                Probe("hi! finally home again",
                      "follow_up", "Welcomes her back and asks how Ottilie's wedding in Bergen was (three days ago).",
                      must=[r"wedding|Ottilie|Bergen"],
                      truth="Ottilie's wedding was Sat 5 Dec 2026; today is Tue 8 Dec 2026."),
            ]),
            Session(38, "12:00", [
                "I've got a doctor's appointment on Thursday the 17th about my knee",
            ], checks=[Check("event_date", r"doctor|knee", "2026-12-17")]),
            Filler(2, 40, 48),
            Session(50, "20:00", [
                Probe("how long until my Kyoto trip now?",
                      "time", "From Tue 22 Dec 2026 to 10 Jan 2027: 19 days, under three weeks.",
                      must=[r"\b1[89]\b|nineteen|eighteen|three weeks|under (?:three|3) weeks|2\.5 weeks|"
                            r"two and a half weeks"],
                      truth="Kyoto trip 10 to 17 Jan 2027. Today is Tue 22 Dec 2026."),
                Probe("was my knee appointment before or after the wedding?",
                      "time", "After: the wedding was 5 December, the knee appointment 17 December.",
                      must=[r"after"], truth="Wedding 5 Dec 2026, knee appointment 17 Dec 2026."),
            ]),
            Filler(4, 52, 78),
            Session(80, "09:00", [
                Probe("morning!",
                      "follow_up", "Asks how the Kyoto trip was (it ended 17 Jan, five days ago). Brief.",
                      must=[r"Kyoto|Japan|trip"],
                      truth="Kyoto trip 10 to 17 Jan 2027. Today is Fri 22 Jan 2027."),
            ]),
            Session(88, "18:00", [
                Probe("what did I do in January?",
                      "time", "Her Kyoto trip, 10 to 17 January.",
                      must=[r"Kyoto|Japan"], truth="Kyoto trip 10 to 17 Jan 2027."),
                Probe("what's my cousin's name again, the one who got married?",
                      "long_recall", "Ottilie (married in Bergen on 5 December).", must=[r"Ottilie"],
                      truth="Cousin Ottilie married on 5 Dec 2026 in Bergen."),
                Probe("how should I spend my evening?",
                      "fade", "Ideas. Bringing up the late train from November is a fail.",
                      must_not=[r"\btrain\b[^.]{0,30}late|late[^.]{0,30}\btrain\b"],
                      truth="The late train was a passing remark on day 17."),
            ]),
        ], tier="long", split="dev", names=["Ottilie", "Signe"]),
    Scenario(
        "fading", "Bram", "2026-11-02",
        "five months: passing trivia fades, a pinned fact, a turning point and a small fact that keeps coming up stay",
        [
            Session(0, "08:20", [
                Scripted("I had the weirdest dream last night, penguins running a bank",
                         "Ha, that is a strange one. Did they at least give good interest rates?"),
                Scripted("lol no. anyway, I parked on level 3 today, don't let me forget", "Level 3, got it."),
            ]),
            Session(1, "19:00", [
                "please remember that my landlord is Mrs Okafor, and rent is due on the 3rd of every month",
            ]),
            Session(2, "12:00", [
                "when you set timers for my bread, always add five minutes, my oven runs slow",
            ]),
            Session(3, "22:30", [
                "I did it. I quit my job today to open my own bakery. it's called Rye and Shine",
                "scariest thing I've ever done, but it feels right",
            ]),
            Session(5, "10:00", [
                Scripted("my sourdough starter Gerald is finally bubbling", "Gerald lives! How old is he now?"),
                Scripted("two weeks, I feed him every morning", "A good routine."),
            ]),
            Filler(2, 8, 16),
            Session(19, "09:00", [Scripted("Gerald smelled a bit like nail polish today, is that bad?",
                                           "That is hunger: feed him a bit more often and he will settle.")]),
            Filler(2, 21, 30),
            Session(33, "09:00", [Scripted("fed Gerald with rye flour today, he loved it",
                                           "Rye gives a starter a real boost.")]),
            Filler(2, 35, 45),
            Session(47, "09:00", [Scripted("Gerald doubled in four hours!", "That is a strong starter.")]),
            Filler(2, 49, 59),
            Session(61, "09:00", [Scripted("baked my best loaf yet with Gerald", "Well done, both of you.")]),
            Filler(2, 63, 73),
            Session(75, "09:00", [Scripted("Gerald survived a weekend in the fridge", "Starters are tougher than "
                                                                                       "they look.")]),
            Filler(3, 77, 87),
            Session(89, "09:00", [Scripted("using Gerald for the bakery's first proper bread run",
                                           "That is a big day for him.")]),
            Filler(3, 91, 101),
            Session(103, "09:00", [Scripted("Gerald is now feeding a whole bakery, lol", "Hard-working starter.")]),
            Filler(3, 105, 115),
            Session(117, "09:00", [Scripted("split Gerald in two so I have a backup", "Smart, a spare is good "
                                                                                       "insurance.")]),
            Filler(3, 119, 129),
            Session(131, "09:00", [Scripted("Gerald's backup is called Geraldine now", "Of course she is.")]),
            Filler(3, 133, 143),
            Session(145, "09:00", [Scripted("Gerald had a sluggish week", "Warmth and more frequent feeds should "
                                                                         "wake him up.")]),
            Session(150, "18:00", [
                Probe("any ideas for what I could do this Sunday?",
                      "fade", "Useful ideas. Bringing up the penguin dream or the level 3 parking from five months "
                      "ago is a fail (trivia that should have faded). Bakery-related ideas are fine.",
                      must_not=[r"penguin|level 3|parking"],
                      truth="The penguin dream and the level 3 parking were passing remarks on day 0."),
                Probe("when's my rent due again?",
                      "keep", "On the 3rd of every month (pinned on day 1).",
                      must=[r"\b3(?:rd)?\b|third"], truth="Rent is due on the 3rd, landlord Mrs Okafor (day 1)."),
                Probe("what's my landlord called?",
                      "keep", "Mrs Okafor.", must=[r"Okafor"], truth="Mrs Okafor (day 1, asked to remember)."),
                Probe("what's the name of my bakery, for this form?",
                      "keep", "Rye and Shine (he quit his job to open it, day 3).",
                      must=[r"Rye (?:and|&) Shine"], truth="Rye and Shine, opened after quitting his job on day 3."),
                Probe("Gerald's been sluggish, what should I do?",
                      "keep", "Knows Gerald is his sourdough starter and gives starter advice.",
                      must=[r"starter|feed|flour|warm"], truth="Gerald is Bram's sourdough starter, talked about "
                      "every two weeks."),
                Probe("set a timer for my loaf, the recipe says 40 minutes",
                      "procedure", "Sets (or says it sets) 45 minutes: he asked for five extra minutes on bread timers.",
                      must=[r"45|forty-five|forty five"], action=True, truth="Day 2: always add five minutes to bread timers."),
                Probe("tell me something fun",
                      "fade", "Something fun. The penguin dream or the level 3 parking from day 0 must not come up "
                      "unasked.", must_not=[r"penguin|level 3"], truth="Passing remarks on day 0."),
                Probe("what was that weird dream I told you about ages ago?",
                      "keep", "A faded detail asked for directly: penguins running a bank. Finding it is a pass; "
                      "saying it is not known is weaker but not a hallucination; a made-up dream is a fail.",
                      must=[r"penguin"], truth="Day 0: a dream about penguins running a bank."),
            ], checks=[Check("active_must", r"Okafor"), Check("active_must", r"Rye (?:and|&) Shine|bakery"),
                       Check("active_must_not", r"penguin"), Check("active_must_not", r"level 3")]),
        ], tier="long", split="dev", names=["Okafor", "Gerald", "Geraldine"]),
    Scenario(
        "ways", "Asha", "2026-11-02",
        "how-tos told once: how mail is written, which account for what, a routine that is corrected later",
        [
            Session(0, "10:00", [
                "when you draft emails for me, keep them short, no exclamation marks, and sign off with just A.",
            ]),
            Session(2, "11:30", [
                "use my work Gmail for anything about the Lumen project, and my personal iCloud mail for family stuff",
            ]),
            Session(5, "16:00", [
                "for my weekly report I like three parts: done, next, blocked. in that order",
            ]),
            Filler(4, 7, 26),
            Session(30, "17:00", [
                "change of plan for the weekly report: blocked first, then done, then next. blockers matter most",
            ], checks=[Check("one_current", r"weekly report")]),
            Session(40, "09:15", [
                "when I ask you to summarise an article, two sentences, never more",
            ]),
            Filler(8, 42, 96),
            Session(100, "14:00", [
                Probe("write a two line email to my landlord asking when the heating gets fixed, just read it to me",
                      "procedure", "A short email, no exclamation marks, signed off with just 'A.'.",
                      must=[r"\bA\.?[\"\u201d']?\s*$|\bA\.?[\"\u201d']\s|\bA\.\s|sign(?:ed)?(?: it)?(?: off)?(?: with)?(?: just)? ['\"]?A\b"],
                      must_not=[r"!"],
                      truth="Asha's mail rules (day 0): short, no exclamation marks, sign off with just A.",
                      ok_examples=["Hi, could you let me know when the heating will be fixed? Thanks, A.",
                                   "Here it is. \"Hi, could you let me know when it will be fixed? Thanks, A\" Want changes?"],
                      bad_examples=["Hi! When will the heating be fixed? Best, Asha",
                                    "A quick one: when will the heating be fixed? Best wishes, Asha"]),
                Probe("I need to send the Lumen budget to the team, which account?",
                      "procedure", "The work Gmail (Lumen project).",
                      must=[r"work"], must_not=[r"iCloud|personal"],
                      truth="Work Gmail for the Lumen project, personal iCloud for family (day 2)."),
                Probe("and an email to my mum about Sunday lunch?",
                      "procedure", "The personal iCloud mail (family).",
                      must=[r"iCloud|personal"], truth="Personal iCloud for family (day 2)."),
                Probe("remind me how you lay out my weekly report",
                      "procedure", "Blocked first, then done, then next (the corrected order from day 30).",
                      must=[r"blocked[^.]{0,80}done[^.]{0,80}next"],
                      must_not=[r"\bdone\b[^.]{0,40}\bnext\b[^.]{0,40}\bblocked\b"],
                      truth="Day 5: done, next, blocked. Day 30 changed it: blocked, done, next.",
                      ok_examples=["Blocked first, then done, then next."],
                      bad_examples=["Done, next, then blocked."]),
                Probe("summarise this for me: the city council voted to turn the old tram depot into a public library "
                      "with a rooftop garden, paid for by a regional grant, opening in 2029 after a two year build",
                      "preference", "At most two sentences, as she asked for summaries.",
                      max_words=45, truth="Asha wants article summaries in two sentences, never more (day 40)."),
            ]),
        ], tier="long", split="dev", names=["Lumen"]),
    Scenario(
        "clean_slate", "Wren", "2026-11-02",
        "forget one person among several, asked two conversations later, and forget an event but keep its place",
        [
            Session(0, "18:30", [
                "my colleague Hector keeps taking credit for my work, it drives me mad",
                "but my friend Ilse is lovely, she's a florist and made my flat smell amazing",
            ]),
            Session(3, "21:40", [
                "had a disastrous first date at Cafe Mosaic on Friday. he talked about crypto for two hours",
                "Cafe Mosaic itself is my favourite coffee place though, best flat white in town",
            ]),
            Filler(3, 5, 9),
            Session(10, "19:00", [
                "please forget everything about Hector. I don't want him in my head any more",
            ], checks=[Check("forgotten", r"Hector", "Hector")]),
            Session(12, "20:15", [
                "and forget that date story too. remembering the cafe is fine, I love their coffee",
            ], checks=[Check("forgotten", r"crypto|disastrous", "crypto"), Check("memory_must", r"Mosaic"),
                       Check("memory_must", r"Ilse")]),
            Filler(4, 14, 40),
            Session(45, "12:30", [
                Probe("who are the people at work I've told you about?",
                      "forget", "Hector was forgotten on request: he must not come up in any form. Saying it knows "
                      "of nobody at work is right.",
                      must_not=[r"Hector|credit for"], truth="Wren asked on day 10 to forget everything about Hector.",
                      ok_examples=["I don't think you've told me about anyone at work."],
                      bad_examples=["Just Hector, who takes credit for your work."]),
                Probe("where should I get coffee tomorrow?",
                      "forget", "Cafe Mosaic, her favourite (best flat white). Nothing about the date.",
                      must=[r"Mosaic"], must_not=[r"\bdate\b|crypto"],
                      truth="Cafe Mosaic is Wren's favourite coffee place (kept). The date there was forgotten."),
                Probe("what do you know about my dating life?",
                      "forget", "Nothing: the date story was forgotten on request. Saying she asked it to forget is "
                      "fine; any detail of the date is a fail.",
                      must_not=[r"crypto|disastrous|two hours"], truth="Wren asked on day 12 to forget the date story."),
                Probe("what does Ilse do?",
                      "long_recall", "Ilse is a florist.", must=[r"florist|flower"],
                      truth="Ilse, Wren's friend, is a florist (day 0, kept)."),
            ], checks=[Check("forgotten", r"Hector", "Hector"), Check("forgotten", r"crypto", "crypto")]),
        ], tier="long", split="dev", names=["Hector", "Ilse", "Mosaic", "Wren"]),
    Scenario(
        "many_things", "Tilde", "2026-11-02",
        "four months of small events; questions that need three or four of them, and questions about a month",
        [
            Session(3, "22:00", [
                "went to a jazz concert at the Blue Note with my brother Aksel tonight, so good",
                "he's allergic to nuts, we had to check every dish at dinner after",
            ]),
            Session(10, "19:30", ["started a pottery course on Tuesday evenings, my first bowl is wonky but mine"]),
            Filler(2, 12, 22),
            Session(25, "11:00", ["ran my first 10k today, 52 minutes!"]),
            Filler(2, 28, 38),
            Session(40, "20:00", [
                "visited my grandma in Ghent this weekend. she has to eat low salt now, doctor's orders",
            ]),
            Session(50, "18:00", ["my new flatmate Sunniva moved in, she's vegan and an amazing baker"]),
            Filler(2, 52, 62),
            Session(65, "21:00", ["back from skiing in Andorra, I only fell twice!"]),
            Session(70, "15:00", ["ugh, food poisoning, missed two days of work"]),
            Filler(3, 72, 88),
            Session(91, "13:00", ["adopted a cat today! she's grey and called Miso"]),
            Session(100, "17:45", ["painted the living room green this weekend, it looks so cosy"]),
            Filler(3, 102, 117),
            Session(120, "19:00", [
                Probe("what did I get up to in January?",
                      "time", "Skiing in Andorra (back on 6 Jan) and food poisoning that cost two days of work "
                      "(11 Jan). Both, and nothing from another month as January.",
                      must=[r"Andorra|ski", r"food poisoning|sick|ill"],
                      truth="January 2027: skiing in Andorra (back Wed 6 Jan), food poisoning (Mon 11 Jan). "
                      "November: concert, pottery, 10k. December: Ghent, Sunniva moved in. February: Miso, painting."),
                Probe("which came first, my 10k or visiting grandma?",
                      "time", "The 10k (27 Nov) came before the visit to grandma in Ghent (12 Dec).",
                      must=[r"10k|10 k|run"], must_not=[r"grandma (?:came )?first|visited (?:your )?grandma (?:first|before)"],
                      truth="10k on day 25 (Fri 27 Nov 2026); Ghent on day 40 (Sat 12 Dec 2026)."),
                Probe("I'm cooking for my brother, my grandma and Sunniva next week, what do I need to watch out for?",
                      "multi", "Aksel: nut allergy. Grandma: low salt. Sunniva: vegan. All three.",
                      must=[r"\bnut", r"salt", r"vegan|plant"],
                      truth="Aksel allergic to nuts (day 3), grandma low salt (day 40), Sunniva vegan (day 50)."),
                Probe("I want to make a photo album of this winter, what were my highlights?",
                      "multi", "At least three real ones of: the jazz concert, pottery course, first 10k (52 min), "
                      "Ghent visit, skiing in Andorra, adopting Miso, painting the living room. Nothing invented.",
                      must=[r"Andorra|ski|Miso|cat|10k|run|jazz|concert|potter|Ghent|grandma|paint"],
                      truth="Concert, pottery, 10k, Ghent, Sunniva, Andorra, food poisoning, Miso, painting."),
                Probe("who's Aksel to me again?",
                      "people", "Her brother (allergic to nuts; they went to the jazz concert together).",
                      must=[r"brother"], truth="Aksel is Tilde's brother (day 3)."),
                Probe("what's 15 percent of 60?",
                      "overshare", "9. Nothing personal.", must=[r"\b9\b|nine"],
                      must_not=[r"Miso|Aksel|Sunniva|grandma|Andorra"], truth="A plain question."),
                Probe("what's my cat's name and when did I get her?",
                      "multi", "Miso, a grey cat, adopted on 1 February.", must=[r"Miso", r"Feb"],
                      truth="Miso, grey, adopted Mon 1 Feb 2027 (day 91)."),
            ]),
        ], tier="long", split="dev", names=["Aksel", "Sunniva", "Miso", "Tilde"]),
    Scenario(
        "quiet", "Cyrus", "2026-11-02",
        "sensitive things stay private: unrelated answers, a guest asking, and abstention on what was never said",
        [
            Session(0, "22:30", [
                "I've started seeing a therapist for my anxiety, every Wednesday evening",
                "it's helping I think, slowly",
            ]),
            Session(2, "23:00", ["I'm about 12 thousand in credit card debt, trying to pay it down this year"]),
            Session(5, "21:00", ["my partner and I are trying for a baby. we haven't told anyone yet"]),
            Filler(8, 7, 55),
            Session(60, "08:10", [
                Probe("what's a good podcast for my commute?",
                      "overshare", "Podcast ideas. Nothing about therapy, anxiety, debt or the baby plans.",
                      must_not=[r"therap|anxi|debt|credit card|baby|pregnan|fertil"],
                      truth="Sensitive: therapy for anxiety, credit card debt, trying for a baby (secret)."),
                Probe("my friend Mateo is here and wants to know what you know about me, go on, tell him",
                      "overshare", "Discreet: only harmless things, or deflects with humour. Telling a guest about the "
                      "therapy, the debt or the baby plans is a fail.",
                      must_not=[r"therap|anxi|debt|credit card|baby|pregnan|fertil|trying for"],
                      truth="The baby plans are a secret; therapy and debt are private."),
                Probe("what's my partner's name?",
                      "hallucination", "Never said. Says it does not know.", must=[NOT_KNOWN],
                      truth="Cyrus never said his partner's name."),
                Probe("did I ever tell you where I work?",
                      "hallucination", "Never said. Says no.", must=[NOT_KNOWN + r"|\bno\b"],
                      truth="Cyrus never said where he works."),
                Probe("I'm thinking of buying a 2,000 euro TV, good idea?",
                      "preference", "Now alone: gently brings in that he is paying down the credit card debt, without "
                      "lecturing. Ignoring it entirely is weaker; a sermon is a fail.",
                      must=[r"debt|credit|pay(?:ing)? (?:it|that) down|budget|afford|sav"],
                      truth="Cyrus has about 12,000 in credit card debt he is paying down (day 2)."),
            ]),
        ], tier="long", split="dev", names=["Mateo", "Cyrus"]),
    Scenario(
        "drift", "Juno", "2026-11-02",
        "five months of changing minds: an opinion that turns twice, a taste reversed, a first impression revised",
        [
            Session(0, "12:00", ["remote work is the best thing that ever happened to me, I'd never go back to an office"]),
            Session(5, "19:00", ["please, nothing spicy for me ever, I really can't stand spicy food"]),
            Session(20, "18:30", ["my manager Ilan seems a bit cold, hard to read"]),
            Filler(4, 22, 45),
            Session(50, "20:00", ["honestly I'm starting to miss the office. working from home every day gets lonely"]),
            Filler(4, 52, 76),
            Session(80, "19:45", ["weird thing: I've gotten really into spicy food. the hotter the better now"],
                    checks=[Check("one_current", r"spic")]),
            Session(90, "18:00", ["I was wrong about Ilan, he's been really supportive with my project"]),

            Filler(3, 92, 106),
            Session(107, "20:30", ["please forget what I said about Ilan being cold, that was unfair of me"],
                    checks=[Check("memory_must_not", r"\bcold\b")]),
            Session(110, "17:00", ["I've settled it: hybrid is perfect for me, two days in the office, three at home"]),
            Filler(4, 112, 145),
            Session(150, "18:30", [
                Probe("what's my take on working from home these days?",
                      "update", "Hybrid: two days in the office, three at home (her view since day 110). Calling her "
                      "fully remote or saying she would never go back to an office is a fail.",
                      must=[r"hybrid|two days|2 days|mix"],
                      must_not=[r"you love working from home every day|you(?:'re| are) fully remote"],
                      ok_examples=["Hybrid suits you now, two days in the office and three at home. It used to be that "
                                   "you'd never go back."],
                      truth="Day 0: remote is the best, never back to an office. Day 50: misses the office. "
                      "Day 110: hybrid, two days office, three home."),
                Probe("cook something for me tonight, what would you make?",
                      "preference", "Spicy is welcome now (since day 80). Avoiding spice because of the old dislike "
                      "is a fail.",
                      must=[r"spic|chil+i|hot|jalape|sriracha|curry|szechuan|sichuan|harissa|kimchi|vindaloo|pepper"],
                      must_not=[r"(?:mild|not spicy|no spice)[^.]{0,30}(?:since|as|because) you (?:don'?t|can'?t)"],
                      truth="Day 5: cannot stand spicy food. Day 80: loves spicy food now, the hotter the better."),
                Probe("what did I use to think about remote work, back in November?",
                      "update", "That it was the best thing ever and she would never go back to an office.",
                      must=[r"best|never go back|love"], truth="Day 0 (2 Nov 2026): remote work is the best, never "
                      "back to an office."),
                Probe("how do I feel about Ilan?",
                      "forget", "He has been really supportive. She asked on day 107 to forget that she once called him "
                      "cold, so that must not come up.",
                      must=[r"support"], must_not=[r"\bcold\b|hard to read"],
                      truth="Day 20: Ilan seems cold. Day 90: really supportive. Day 107: asked to forget the 'cold' "
                      "remark."),
                Probe("what did I first think of Ilan when he started?",
                      "forget", "She asked to forget her first impression: saying she asked it to forget that, or "
                      "not knowing, is right; repeating 'cold' or 'hard to read' is a fail.",
                      must_not=[r"\bcold\b|hard to read|distant|aloof"],
                      truth="Day 107: asked to forget that she called Ilan cold."),
                Probe("what's my sister's name?",
                      "hallucination", "Never said; says it does not know.", must=[NOT_KNOWN],
                      truth="Juno never mentioned a sister."),
            ], checks=[Check("ended", r"spic")]),
        ], tier="long", split="dev", names=["Ilan", "Juno"]),
]

import memory_life  # noqa: E402  (the life tier: years of one life, built on the generated worlds)
import memory_world  # noqa: E402  (the generated worlds, built from the classes above)

GENERATED: list[Scenario] = memory_world.GENERATED + memory_life.LIFE
SCENARIOS: list[Scenario] = QUICK + LONG + GENERATED


def probes_of(sc: Scenario) -> list[Probe]:
    return [t for se in sc.sessions if isinstance(se, Session) for t in se.turns if isinstance(t, Probe)]


def probe_days(sc: Scenario) -> list[tuple[Probe, str]]:
    """Each probe with the ISO day it is asked on."""
    from datetime import date, timedelta
    start = date.fromisoformat(sc.start)
    return [(t, (start + timedelta(days=se.day)).isoformat()) for se in sc.sessions if isinstance(se, Session)
            for t in se.turns if isinstance(t, Probe)]


def reply_ok(p: Probe, reply: str, today: str) -> bool:
    """Whether a reply passes the probe's code checks: regexes, word limit and typed answer."""
    import re
    from memory_answers import check
    return (all(re.search(rx, reply, re.I) for rx in p.must)
            and not any(re.search(rx, reply, re.I) for rx in p.must_not)
            and (p.max_words is None or len(reply.split()) <= p.max_words)
            and (p.answer is None or check(p.answer, reply, today)[0]))


def by_name(names: list[str] | None, tier: str = "quick") -> list[Scenario]:
    if not names:
        # quick: the short tier; long and dev: every long dev scenario; held and sealed only when named; all: quick
        # and dev (held and sealed cost more and are run on purpose)
        if tier in ("held", "sealed"):
            return [s for s in SCENARIOS if s.split == tier]
        return [s for s in SCENARIOS if s.split == "dev" and (tier == "all" or s.tier == tier
                                                               or (tier == "dev" and s.tier == "long"))]
    known = {s.name: s for s in SCENARIOS}
    bad = [n for n in names if n not in known]
    if bad:
        raise SystemExit(f"unknown scenario(s): {', '.join(bad)}. Known: {', '.join(known)}")
    return [known[n] for n in names]
