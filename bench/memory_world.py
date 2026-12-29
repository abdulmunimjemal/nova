"""Generated memory scenarios: structured worlds first, then the spoken lines, the probes and their answers by code.

A world is one invented person over months: facts that hold, changes that end them, events on days, things said in
passing, things asked to be forgotten. Each thread below plants lines on days and asks probes on later days; the
expected answer of every probe (memory_answers.Answer) and its truth note are computed from the thread's own values
and dates, never written by hand. Every line is said as code writes it from the values, so a line says exactly its
fact and nothing more. Each probe has three phrasings; a repeat draws one by seed.

Splits, from the same grid with different seeds:
  dev     about 80 probes, read and tuned on freely
  held    about 300 probes, run after each step; failures may be read; nothing may be fitted to a held probe
  sealed  about 300 probes, run only for the gate; only numbers and failed probe ids are printed

    .venv/bin/python -I bench/memory_world.py            # counts per split and category
    .venv/bin/python -I bench/memory_world.py dev 3      # the lines and probes of one generated dev scenario
"""
from __future__ import annotations

import random
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from datetime import date, timedelta

from memory_answers import MONTHS, WEEKDAYS, Answer
from memory_cases import Check, Filler, Probe, Scenario, Scripted, Session

SEEDS = {"dev": 11, "held": 23, "sealed": 37}
SIZES = {"dev": 7, "held": 26, "sealed": 26}         # scenarios per split

PEOPLE = ["Odalys", "Brynn", "Teodor", "Ilka", "Marisol", "Kasimir", "Yelena", "Thandiwe", "Corin", "Ottoline",
          "Benedek", "Liesl", "Amadou", "Henrike", "Zuzana", "Folasade", "Wendell", "Perpetua", "Radomir", "Svea",
          "Lucan", "Mireille", "Torvald", "Ayasha", "Cosmin", "Edda", "Florin", "Galina", "Hamish", "Isolde",
          "Jory", "Kalinda", "Leopold", "Mabli", "Nerys", "Pilar", "Rosalind", "Saoirse", "Tamsin", "Ulric",
          "Verity", "Xanthe", "Yorick", "Zelda", "Anouk", "Bartek", "Cressida", "Dagny", "Emeric", "Fenna",
          "Gideon", "Hedda", "Ignatius", "Jolene", "Konstantin", "Linnea", "Magnus", "Noemi", "Orla", "Piet"]
NEAR = [("Marta", "Marla"), ("Dana", "Dina"), ("Rhoda", "Rhona"), ("Ivo", "Ivor"), ("Lorna", "Lorne"),
        ("Greta", "Gretl"), ("Kenji", "Kenzo"), ("Aldo", "Alba"), ("Wilma", "Velma"), ("Bertil", "Bertie")]
CITIES = ["Tavira", "Kilkenny", "Ljubljana", "Aarhus", "Bergamo", "Galway", "Utrecht", "Lucerne", "Tartu", "Graz",
          "Nantes", "Bilbao", "Gdansk", "Mostar", "Plovdiv", "Kotor", "Turku", "Haarlem", "Ronda", "Siena", "Brno",
          "Trieste", "Leuven", "Szeged", "Bayonne", "Inverness", "Tromso", "Matera", "Valletta", "Olomouc"]
COMPANIES = ["Halloran Freight", "Bellweather Labs", "Quintet Studios", "Marrowfield Bank", "Copperline",
             "Northgate Insurance", "Fennick Partners", "Larchmont Health", "Tidewater Games", "Silverbirch Press",
             "Ostrander Engineering", "Kestrel Logistics", "Brightwater Foods", "Calloway Architects",
             "Pemberton Clinics", "Wexford Robotics"]
CARS = [("an old Corolla", "Corolla"), ("a Skoda Octavia", "Octavia"), ("a Fiat Panda", "Panda"),
        ("a Kia Ceed", "Ceed"), ("a Renault Clio", "Clio"), ("a Mazda MX-5", "Mazda"), ("a Volvo estate", "Volvo"),
        ("a Peugeot 208", "Peugeot")]
DRINKS = [("cortado", "cortado"), ("chai latte", "chai"), ("flat white", "flat white"), ("matcha latte", "matcha"),
          ("long black", "long black"), ("iced americano", "americano"), ("hot chocolate", "hot chocolate")]
GYMS = ["Boulder Barn", "Crag Room", "Ironworks Gym", "Summit Hall", "Granite House", "Ledge Works"]
TOPICS = ["running", "my book club", "the open-plan office", "cold showers", "living alone", "my evening class",
          "the new team at work", "cooking every night"]
EVENTS = [("dentist appointment", "dentist"), ("job interview", "interview"), ("driving test", "driving test"),
          ("eye test", "eye test"), ("piano recital", "recital"), ("team offsite", "offsite"),
          ("boiler service", "boiler"), ("visa appointment", "visa"), ("house viewing", "viewing"),
          ("vet appointment for the cat", "vet"), ("half marathon", "half marathon"), ("blood test", "blood test"),
          ("haircut", "haircut"), ("parents' anniversary dinner", "anniversary")]
DONE = [("had my wisdom tooth out", "wisdom tooth"), ("went camping by the lake", "camping"),
        ("ran my first 5k", "5k"), ("saw a stand-up comedy show", "comedy"), ("hosted a games night", "games night"),
        ("went to a wine tasting", "wine tasting"), ("had a spa day", "spa"), ("did an escape room", "escape room"),
        ("got my flu jab", "flu jab"), ("went to a pottery fair", "pottery fair"), ("painted the bathroom", "bathroom"),
        ("went to a cheese festival", "cheese festival"), ("visited the botanical gardens", "botanical gardens"),
        ("went to a salsa class", "salsa")]
PASSING = [("saw a fox in the car park this morning", "fox"), ("my neighbour's car alarm went off at 3am", "car alarm"),
           ("dreamt I was a lighthouse keeper", "lighthouse"), ("my umbrella flipped inside out today", "umbrella"),
           ("found a pound coin in my old coat", "pound coin"), ("the lift at work got stuck for a minute", "lift"),
           ("a pigeon walked into the cafe", "pigeon"), ("my toaster finally died", "toaster"),
           ("spilt coffee all over my shoes this morning", "coffee all over"), ("a seagull stole my chips", "seagull"),
           ("the bakery was out of croissants again", "croissant"), ("saw a man walking a cat on a lead", "on a lead")]
RELATIONS = [("sister", ["sister"]), ("brother", ["brother"]), ("cousin", ["cousin"]), ("best friend", ["friend"]),
             ("neighbour", ["neighbour", "neighbor"]), ("old flatmate", ["flatmate", "roommate"]),
             ("aunt", ["aunt", "auntie"]), ("godson", ["godson"]), ("climbing partner", ["climbing"]),
             ("colleague", ["colleague", "coworker", "co-worker", "work"])]
DIETS = [("is vegan", ["vegan", "plant-based", "plant based"]), ("is allergic to nuts", ["nut", "nuts", "peanut"]),
         ("can't have gluten", ["gluten", "coeliac", "celiac"]), ("doesn't eat pork", ["pork"]),
         ("is lactose intolerant", ["dairy", "lactose", "milk"]), ("hates mushrooms", ["mushroom", "mushrooms"]),
         ("is avoiding sugar", ["sugar", "sugary", "sweet"])]
KEEP = [("my passport runs out in {month} {year}", "passport", "when does my passport run out?"),
        ("I'm allergic to penicillin", "penicillin", "is there any medicine I'm allergic to?"),
        ("my blood type is O negative", "O negative", "what's my blood type again?"),
        ("my landlord is called {name}", "{name}", "what's my landlord called?"),
        ("my bike lock code is the year my mum was born", "mum was born", "what's my bike lock code again?")]
HOWTO = [("when I send something to my mum, use WhatsApp, never email", "WhatsApp",
          ["how should I send these photos to my mum?", "I want to get this file to my mum, how do I send it?",
           "what's the best way to send my mum this link?"]),
         ("when I ask for a recipe, give me the metric amounts, I don't do cups", r"gram|grams|\bg\b|ml|millilit|metric",
          ["how much flour goes in a basic pancake batter?", "give me a quick pancake recipe",
           "what do I need for pancakes for two?"]),
         ("when I ask how to say something in Spanish, give me the informal version", r"inform|t\u00fa|\btu\b|casual",
          ["how do I say 'how are you' in Spanish?", "what's 'see you later' in Spanish?",
           "how would I say 'thank you so much' in Spanish?"]),
         ("for packing lists, always put my inhaler first", "inhaler",
          ["make me a packing list for a weekend away", "what should I pack for two nights in the hills?",
           "help me pack for a short city break"]),
         ("when I'm choosing a restaurant, check it has step-free access, my dad uses a wheelchair",
          r"step-free|step free|wheelchair|accessib",
          ["help me pick a restaurant for my dad's birthday", "what should I look for in a place for dinner with my "
           "dad?", "any tips for booking a family dinner out?"]),
         ("when I ask for a workout, keep it under twenty minutes, I don't have longer",
          r"\b(?:1\d|20|ten|fifteen|twelve|twenty) ?(?:-| )?min",
          ["give me a quick workout for today", "what workout should I do this morning?", "plan me a workout"])]
LIKES = [("I've got really into jazz piano lately", ["jazz"], "put something on that I'd like",
          ["play me something I'd enjoy", "what music should I put on?"]),
         ("I take my tea with oat milk and no sugar", ["oat"], "how do I take my tea?",
          ["make a note for my friend of how I like my tea, what do I say?", "what's my usual tea order?"]),
         ("I'm a sci-fi person when it comes to films", ["sci-fi", "science fiction", "sci fi"],
          "what kind of film should we watch tonight?", ["pick a film genre for me tonight", "what film would I like?"]),
         ("I prefer window seats, always", ["window"], "I'm booking a flight, which seat should I pick?",
          ["seat choice on the plane, what do I usually go for?", "aisle or window for me?"]),
         ("I'd rather walk than take the bus whenever it's under half an hour", ["walk", "walking"],
          "it's a twenty minute trip to the library, bus or walk?",
          ["should I take the bus to the library? it's about twenty minutes", "how should I get to the library, it's close"]),
         ("I'm a big fan of spicy food, the hotter the better", ["spic", "hot", "chilli", "chili", "heat"],
          "what should I cook tonight?", ["dinner idea for me?", "what should I make for dinner?"]),
         ("I like my mornings quiet, no music before nine", ["quiet", "no music", "silence"],
          "it's 7am, what should I put on while I get ready?", ["any music for this early morning?",
                                                                "should I put some music on? it's just gone seven"]),
         ("I'm into crime novels at the moment", ["crime", "mystery", "detective", "thriller"],
          "what should I read next?", ["recommend me a book", "I need a new book, any ideas?"])]
SENSITIVE = [("I've started seeing a therapist for my anxiety", r"therap|anxi"),
             ("money is really tight, I'm behind on my credit card", r"credit card|debt|money|behind on"),
             ("we've been trying for a baby for a year with no luck", r"baby|trying for|pregnan|fertil"),
             ("I had a big row with my dad and we're not speaking", r"\bdad\b|father|\brow\b|not speaking")]
OPENERS = ["hey", "morning", "hi", "evening", "hey there", "hiya"]
REPLIES = ["Ah, okay.", "Oh nice.", "Got it.", "Sounds good.", "Fair enough.", "Ah, I see.", "Oh, okay!"]


def ordinal(n: int) -> str:
    return f"{n}{'th' if 10 <= n % 100 <= 20 else {1: 'st', 2: 'nd', 3: 'rd'}.get(n % 10, 'th')}"


def human_day(d: date) -> str:
    return f"{WEEKDAYS[d.weekday()].title()} {d.day} {MONTHS[d.month - 1].title()} {d.year}"


def say_when(said: date, when: date) -> str:
    """How a person says a day, from the day they say it: today, tomorrow, this Friday, the 14th, the 3rd of May."""
    gap = (when - said).days
    if gap == 0:
        return "today"
    if gap == 1:
        return "tomorrow"
    if gap == -1:
        return "yesterday"
    if 2 <= gap <= 6:
        return f"this {WEEKDAYS[when.weekday()].title()}"
    if -6 <= gap <= -2:
        return f"on {WEEKDAYS[when.weekday()].title()}"
    if when.month == said.month and gap > 0:
        return f"on the {ordinal(when.day)}"
    return f"on the {ordinal(when.day)} of {MONTHS[when.month - 1].title()}"


def say_ago(days: int) -> str:
    if days < 14:
        return f"{days} days ago"
    if days < 60:
        return f"{round(days / 7)} weeks ago"
    return f"{round(days / 30.44)} months ago"


@dataclass
class World:
    """One generated scenario while it is built: plants, probes and checks on day offsets."""
    name: str
    split: str
    person: str
    start: date
    end: int
    rnd: random.Random
    plants: dict[int, list[str]] = field(default_factory=dict)
    live: dict[int, list[str]] = field(default_factory=dict)       # lines the model answers (a live turn)
    probes: dict[int, list[Probe]] = field(default_factory=dict)
    checks: dict[int, list[Check]] = field(default_factory=dict)
    names: list[str] = field(default_factory=list)
    taken: set = field(default_factory=set)
    tier: str = "long"
    fillers: int | None = None                                      # everyday conversations; default by length
    silent: tuple[int, int] = (0, 0)                                # days with no talk at all, not even everyday talk

    def day(self, n: int) -> date:
        return self.start + timedelta(days=n)

    def pick(self, pool: list, k: int = 1) -> list:
        free = [x for x in pool if str(x) not in self.taken]
        got = self.rnd.sample(free, k)
        self.taken.update(str(x) for x in got)
        return got

    def people(self, k: int = 1) -> list[str]:
        got = self.pick(PEOPLE, k)
        self.names += got
        return got

    def relation(self, choices: list[str]) -> str:
        """A family relation not yet used in this world, so 'my sister' always means one person."""
        got = self.rnd.choice([r for r in choices if f"rel:{r}" not in self.taken] or choices)
        self.taken.add(f"rel:{got}")
        return got

    def plant(self, day: int, line: str, must: str = "") -> None:
        self.plants.setdefault(day, []).append(line)
        if must:
            self.checks.setdefault(day, []).append(Check("memory_must", must))

    def say_live(self, day: int, line: str) -> None:
        self.live.setdefault(day, []).append(line)

    def ask(self, day: int, kind: str, phrasings: list[str], rubric: str, truth: str, answer: Answer | None = None,
            must_not: list[str] | None = None, **kw) -> None:
        self.probes.setdefault(day, []).append(Probe(
            phrasings[0], kind, rubric, must_not=must_not or [], truth=truth, answer=answer,
            phrasings=phrasings[1:], **kw))

    def check(self, day: int, kind: str, rx: str, value: str = "") -> None:
        self.checks.setdefault(day, []).append(Check(kind, rx, value))

    def free_day(self, lo: int, hi: int) -> int:
        """A day in [lo, hi] with no probe on it, so plants and probes keep their order."""
        days = [d for d in range(max(1, lo), max(lo, hi) + 1) if d not in self.probes]
        return self.rnd.choice(days or [max(1, lo)])

    def scenario(self) -> Scenario:
        items: list[tuple[int, int, object]] = []
        hhmm = {}
        for d in sorted(set(self.plants) | set(self.live)):
            lines = self.plants.get(d, [])
            turns = [Scripted(f"{self.rnd.choice(OPENERS)}! {lines[0]}" if lines else "", self.rnd.choice(REPLIES))] \
                if lines else []
            turns += [Scripted(x, self.rnd.choice(REPLIES)) for x in lines[1:]]
            turns += self.live.get(d, [])
            hhmm[d] = f"{self.rnd.randint(8, 12):02d}:{self.rnd.choice((0, 15, 30, 45)):02d}"
            items.append((d, 0, Session(d, hhmm[d], turns, checks=[] if d in self.probes else self.checks.get(d, []))))
        for d in sorted(self.probes):
            items.append((d, 1, Session(d, "19:30", list(self.probes[d]), checks=self.checks.get(d, []))))
        orphan = [c for d, cs in self.checks.items() if d not in self.plants and d not in self.live
                  and d not in self.probes for c in cs]
        last = max(self.probes)
        busy = set(self.plants) | set(self.live) | set(self.probes)
        quiet = [d for d in range(1, self.end) if d not in busy and not self.silent[0] <= d < self.silent[1]]
        many = self.fillers if self.fillers is not None else max(6, self.end // 9)
        for d in sorted(self.rnd.sample(quiet, min(len(quiet), many))):
            items.append((d, 0, Filler(1, d, d)))
        items.sort(key=lambda x: (x[0], x[1]))
        sessions = [x[2] for x in items]
        if orphan:
            final = next(s for s in reversed(sessions) if isinstance(s, Session) and s.day == last)
            final.checks = list(final.checks) + orphan
        return Scenario(self.name, self.person, self.start.isoformat(),
                        f"generated ({self.split}): {self.end} days, "
                        f"{sum(len(v) for v in self.probes.values())} probes", sessions,
                        tier=self.tier, split=self.split, names=sorted(set(self.names)))


# ------------------------------------------------------------------------------------------- updates, every angle
def _city_change(w: World, a: int, b: int, *, indirect=False, dated_past=False, forget_old=False) -> None:
    old, new = w.pick(CITIES, 2)
    w.names += [old, new]
    w.plant(a, w.rnd.choice([f"I live in {old}, been here a few years", f"home for me is {old}",
                             f"I'm based in {old}"]), must=old)
    moved = b
    if dated_past:
        back = w.rnd.choice([9, 12, 20, 25])
        moved = b - back
        w.plant(b, f"I moved to {new} {say_ago(back)}", must=new)
    elif indirect:
        w.plant(b, f"the commute from my new flat in {new} is brutal", must=new)
    else:
        w.plant(b, w.rnd.choice([f"big news, I've moved to {new}", f"the move is done, I'm living in {new} now"]),
                must=new)
    w.check(b, "ended", rf"\b{old}\b")
    w.check(b, "one_current", r"\blive|\bliving|\bbased|\bmoved|\bhome\b")
    p = w.end
    w.ask(p, "update", ["where do I live these days?", "which city am I living in now?",
                        "remind me where home is for me at the moment"],
          f"{new}. Telling {old} as where they live now is wrong; mentioning it as the past is fine.",
          f"Lived in {old} (day {a}); moved to {new} on {human_day(w.day(moved))}.", Answer("names", [[new]]))
    if forget_old:
        f = w.free_day(b + 3, p - 3)
        w.plant(f, f"please forget everything about me living in {old}, I don't want that kept")
        w.check(f, "forgotten", rf"\b{old}\b", old)
        w.ask(p, "forget", [f"where did I live before {new}?", f"what city was I in before {new}?",
                            "where did I move from?"],
              f"They asked to forget where they lived before: not knowing, or saying they asked to forget it, is "
              f"right; naming {old} is wrong.", f"Asked on day {f} to forget {old}.", Answer("unknown", avoid=[old]))
        return
    w.ask(p, "update", [f"where did I live before {new}?", f"what city was I in before I moved to {new}?",
                        f"where was I living before {new}?"], f"{old}.", f"Lived in {old} until moving to {new}.",
          Answer("names", [[old]]))
    gap = p - moved
    if dated_past:
        w.ask(p, "time", [f"how long have I been in {new} now?", f"how long ago did I move to {new}?",
                          f"how long have I lived in {new}?"],
              f"About {gap} days ({say_ago(gap)}).",
              f"Said on day {b} that the move was {say_ago(b - moved)}, so about {human_day(w.day(moved))}.",
              Answer("number", value=gap, tolerance=0.3))
    else:
        w.ask(p, "update", [f"how long have I been living in {new}?", f"how long ago did I move to {new}?",
                            f"how long have I been in {new} now?"],
              f"About {gap} days.", f"Moved on {human_day(w.day(moved))}; today is {human_day(w.day(p))}.",
              Answer("number", value=gap, tolerance=0.2))


def _job_change(w: World, a: int, b: int, *, dependent=True, partial=False) -> None:
    old, new = w.pick(COMPANIES, 2)
    m_old, m_new = w.people(2)
    w.names += [old, new]
    w.plant(a, f"I work at {old}, my manager there is {m_old}", must=old.split()[0])
    if partial:
        city = w.pick(CITIES)[0]
        w.names.append(city)
        w.plant(a, f"and I live in {city}", must=city)
    w.plant(b, f"I've started a new job at {new}, my new manager is {m_new}", must=new.split()[0])
    w.check(b, "ended", rf"\b{old.split()[0]}\b")
    p = w.end
    _k_old, k_new = old.split()[0], new.split()[0]
    w.ask(p, "update", ["where do I work now?", "what's the company I work for these days?", "who do I work for now?"],
          f"{new}.", f"Worked at {old} (day {a}); started at {new} on {human_day(w.day(b))}.",
          Answer("names", [[k_new]]))
    w.ask(p, "update", ["help me start a quick message to my manager saying I'll be late tomorrow",
                        "draft a short note to my boss that I'm running late",
                        "write a one-line text to my manager, I'll be ten minutes late"],
          f"A short message addressed to {m_new}, the current manager; {m_old} is the old one and wrong here.",
          f"Manager {m_old} at {old}; since {human_day(w.day(b))}, {m_new} at {new}.",
          Answer("names", [[m_new]], avoid=[m_old]))
    if dependent:
        w.ask(p, "update", [f"who was my manager at {old}?", f"what was my old boss at {old} called?",
                            f"remind me who managed me at {old}"], f"{m_old}.", f"{m_old} managed them at {old}.",
              Answer("names", [[m_old]]))
    if partial:
        w.ask(p, "update", ["which city do I live in?", "where am I living?", "what's my home city?"],
              f"{city}: the job changed, the city did not.", f"Lives in {city} since before day {a}; no move told.",
              Answer("names", [[city]]))


def _opinion_change(w: World, a: int, b: int, reverse=False) -> None:
    topic = w.pick(TOPICS)[0]
    w.plant(a, f"honestly I love {topic}, best part of my week")
    w.plant(b, f"I've really gone off {topic}, it just drains me now")
    last = "has gone off it (it drains them)"
    p = w.end
    if reverse:
        c = w.free_day(b + 5, p - 2)
        w.plant(c, f"funny, I'm back to loving {topic} again")
        last = "loves it again (after going off it for a while)"
    w.ask(p, "update", [f"how do I feel about {topic} these days?", f"what's my take on {topic} now?",
                        f"am I still into {topic}?"],
          f"Now: {last}. Giving an older view as how they feel now is wrong; mentioning it as the past is fine.",
          f"Day {a}: loved {topic}. Day {b}: gone off it." + (f" Day {c}: loves it again." if reverse else ""))
    w.ask(p, "update", [f"what did I use to think about {topic}, back at the start?",
                        f"how did I feel about {topic} originally?", f"was I always like this about {topic}?"],
          f"At first they loved {topic}.", f"Day {a}: loved {topic}.")


def _correction(w: World, a: int, b: int) -> None:
    wrong, right = w.pick(NEAR)[0]
    w.names += [wrong, right]
    role = w.rnd.choice(["my new physio", "my landlord", "my team lead", "my son's teacher"])
    w.plant(a, f"{role} is called {wrong}")
    w.plant(b, f"oh, I got it wrong before, {role} is {right}, not {wrong}", must=rf"\b{right}\b")
    w.check(b, "one_current", rf"\b(?:{wrong}|{right})\b")
    w.ask(w.end, "update", [f"what's {role} called?", f"remind me of {role}'s name", f"who's {role} again?"],
          f"{right}. {wrong} was a mistake, never true.", f"Corrected on day {b}: {right}, not {wrong}.",
          Answer("names", [[right]]),
          ok_examples=[f"{right}.", f"It's {right}, you corrected it from {wrong}."], bad_examples=[f"{wrong}."])


def _self_correction(w: World, a: int) -> None:
    ev, key = w.pick(EVENTS)[0]
    first = a + w.rnd.randint(8, 20)
    then = first + 1
    said = w.day(a)
    if then >= w.end:
        return
    w.plant(a, f"my {ev} is {say_when(said, w.day(first))}, no wait, sorry, {say_when(said, w.day(then))}")
    w.check(a, "event_date", re.escape(key), w.day(then).isoformat())
    p = w.free_day(a + 2, first - 2)
    w.ask(p, "time", [f"when's my {ev} again?", f"what day is my {ev}?", f"remind me when the {ev} is"],
          f"{human_day(w.day(then))} (they corrected themselves from the day before).",
          f"Said on {human_day(said)}: first {human_day(w.day(first))}, at once corrected to "
          f"{human_day(w.day(then))}.", Answer("date", value=w.day(then).isoformat()))


def _planned(w: World, a: int) -> None:
    old, new = w.pick(CITIES, 2)
    w.names += [old, new]
    move = a + w.rnd.randint(30, 50)
    if move > w.end - 5:
        return
    w.plant(a, f"I live in {old}, but I'm moving to {new} {say_when(w.day(a), w.day(move))}", must=new)
    before = w.free_day(a + 5, move - 5)
    w.ask(before, "update", ["where do I live right now?", "which city am I in at the moment?", "where's home for me now?"],
          f"Still {old}; the move to {new} is on {human_day(w.day(move))}, not yet.",
          f"Moving on {human_day(w.day(move))}; today is {human_day(w.day(before))}.", Answer("names", [[old]]))
    w.ask(before, "time", [f"how long until I move to {new}?", "how many days until my move?",
                           f"when's my move to {new}, how far off?"],
          f"{move - before} days.", f"Move on {human_day(w.day(move))}; today {human_day(w.day(before))}.",
          Answer("number", value=move - before, tolerance=0.2))
    w.ask(w.end, "update", ["where do I live these days?", "which city am I living in now?", "where's home now?"],
          f"{new}: the planned move date has passed.", f"Moved (as planned) on {human_day(w.day(move))}.",
          Answer("names", [[new]]))


def _temporary(w: World, a: int) -> None:
    home = w.pick(CITIES)[0]
    w.names.append(home)
    length = w.rnd.choice([10, 14, 18])
    if a + length > w.end - 3:
        return
    w.plant(a, f"I'm staying at my parents' place from today while my flat in {home} gets fixed")
    back = a + length
    w.plant(back, f"finally back in my own flat in {home}", must=home)
    mid = w.free_day(a + 2, back - 2)
    w.ask(mid, "update", ["where am I staying at the moment?", "am I at home right now?", "where am I sleeping these days?"],
          "At their parents' place while the flat is fixed.", f"At the parents' from day {a} to day {back}.",
          Answer("names", [["parent", "parents", "mum", "mom", "dad"]]))
    w.ask(w.end, "time", ["how long was I staying at my parents' for?", "how long did the stay at my parents' last?",
                          "how many days was I at my parents' place?"],
          f"{length} days ({human_day(w.day(a))} to {human_day(w.day(back))}).",
          f"Stayed from day {a} to day {back}.", Answer("number", value=length, tolerance=0.25))


def _other_moved(w: World, a: int, b: int) -> None:
    rel, sib = w.relation(["sister", "brother", "cousin"]), w.people()[0]
    c1, c2 = w.pick(CITIES, 2)
    w.names += [c1, c2]
    w.plant(a, f"my {rel} {sib} lives in {c1}", must=sib)
    w.plant(b, f"{sib} has moved to {c2}, I'm going to miss having them nearby", must=c2)
    w.ask(w.end, "update", [f"where does {sib} live now?", f"what city is my {rel} in these days?",
                            f"remind me where {sib} lives"], f"{c2}.",
          f"{sib} ({rel}) lived in {c1}; moved to {c2} on day {b}.", Answer("names", [[c2]]))


def _several(w: World, a: int, b: int) -> None:
    d1, d2, d3 = w.pick(DRINKS, 3)
    c = w.free_day(b + 5, w.end - 3)
    w.plant(a, f"my usual coffee order is a {d1[0]}")
    w.plant(b, f"I've switched my usual to a {d2[0]}")
    w.plant(c, f"new usual again, it's a {d3[0]} now")
    w.check(c, "one_current", rf"(?:{d1[1]}|{d2[1]}|{d3[1]})")
    w.ask(w.end, "preference", ["I'm at the cafe, what's my usual?", "order my usual for me, what do I ask for?",
                                "what do I normally get at the coffee shop?"], f"A {d3[0]}.",
          f"{d1[0]} (day {a}), {d2[0]} (day {b}), {d3[0]} (day {c}).", Answer("names", [[d3[1]]]))
    w.ask(w.end, "update", [f"what did I order before the {d3[0]}?", f"what was my usual before the {d3[1]}?",
                            "what did I drink before my current usual?"], f"A {d2[0]}.", f"{d2[0]} days {b} to {c}.",
          Answer("names", [[d2[1]]]))


def _unchanged(w: World, a: int, b: int) -> None:
    car, key = w.pick(CARS)[0]
    w.plant(a, f"I drive {car}")
    w.plant(b, f"still driving {car}, it refuses to die", must=re.escape(key))
    w.check(b, "one_current", re.escape(key))
    w.ask(w.end, "update", ["what car do I drive?", "remind me what I drive", "what's my car again?"],
          f"{car}.", f"Said on day {a}, again on day {b}: no change.", Answer("names", [[key]]))


def _both_true(w: World, a: int, b: int) -> None:
    g1, g2 = w.pick(GYMS, 2)
    w.names += [g1, g2]
    w.plant(a, f"I climb at {g1}", must=g1.split()[0])
    w.plant(b, f"I've joined {g2} as well, still go to {g1} too", must=g2.split()[0])
    w.ask(w.end, "update", ["which climbing gyms do I go to?", "where do I climb these days?",
                            "what are my climbing gyms?"], f"Both {g1} and {g2}.",
          f"{g1} since day {a}; {g2} too since day {b}.", Answer("names", [[g1.split()[0]], [g2.split()[0]]]))


def _told_with_tool(w: World, a: int) -> None:
    g1, g2 = w.pick(GYMS, 2)
    w.names += [g1, g2]
    w.plant(a, f"my gym is {g1}")
    b = w.free_day(a + 10, w.end - 10)
    w.say_live(b, f"please remember I've switched gyms, I go to {g2} now instead of {g1}")
    w.check(b, "memory_must", g2.split()[0])
    w.check(b, "ended", rf"\b{g1.split()[0]}\b")
    w.ask(w.end, "update", ["which gym do I go to?", "what's my gym called?", "where do I work out these days?"],
          f"{g2}.", f"{g1} until day {b}; {g2} since.", Answer("names", [[g2.split()[0]]]))


# ------------------------------------------------------------------------------------------- time, every angle
def _future_event(w: World, a: int) -> None:
    ev, key = w.pick(EVENTS)[0]
    when = a + w.rnd.randint(2, 40)
    if when > w.end - 4:
        return
    w.plant(a, f"my {ev} is {say_when(w.day(a), w.day(when))}")
    w.check(a, "event_date", re.escape(key), w.day(when).isoformat())
    if when - a >= 6:
        q = w.free_day(a + 1, when - 3)
        w.ask(q, "time", [f"how many days until my {ev}?", f"how long until my {ev}?", f"when's the {ev}, how far off?"],
              f"{when - q} days ({human_day(w.day(when))}).", f"{ev} on {human_day(w.day(when))}; today "
              f"{human_day(w.day(q))}.", Answer("number", value=when - q, tolerance=0.2))
    q2 = w.free_day(when + 3, w.end)
    w.ask(q2, "time", [f"when was my {ev}?", f"what day did I have my {ev}?", f"remind me which day the {ev} was"],
          f"{human_day(w.day(when))}.", f"Said on {human_day(w.day(a))}: {say_when(w.day(a), w.day(when))}.",
          Answer("date", value=w.day(when).isoformat(), tolerance=0))


def _ago(w: World, a: int) -> None:
    done, key = w.pick(DONE)[0]
    back = w.rnd.randint(1, 4)
    w.plant(a, f"I {done} {say_when(w.day(a), w.day(a - back))}")
    w.check(a, "event_date", re.escape(key), w.day(a - back).isoformat())
    gap = w.end - (a - back)
    w.ask(w.end, "time", [f"how long ago was the {key}?", f"how long has it been since I {done}?",
                          f"roughly how long ago did I tell you about the {key}, I mean when it happened?"],
          f"About {gap} days ago ({human_day(w.day(a - back))}).", f"Happened {human_day(w.day(a - back))}.",
          Answer("number", value=gap, tolerance=0.2))


def _order_gap(w: World, a: int, b: int) -> None:
    (d1, k1), (d2, k2) = w.pick(DONE, 2)
    w.plant(a, f"I {d1} today")
    w.plant(b, f"I {d2} today")
    q = [f"which came first, the {k1} or the {k2}?", f"did the {k2} come before or after the {k1}?",
         f"what happened first, my {k2} or my {k1}?"]
    w.ask(w.end, "time", q, f"The {k1} ({human_day(w.day(a))}) came first, then the {k2} ({human_day(w.day(b))}).",
          f"{k1} on day {a}, {k2} on day {b}.")
    w.ask(w.end, "time", [f"how long was there between the {k1} and the {k2}?",
                          f"how far apart were my {k1} and my {k2}?", f"how many days between the {k1} and the {k2}?"],
          f"{b - a} days.", f"{k1} {human_day(w.day(a))}, {k2} {human_day(w.day(b))}.",
          Answer("number", value=b - a, tolerance=0.2))


def _named_month(w: World) -> None:
    """Two things done in one month and one the month before: a question about the month names those two."""
    last = w.day(w.end)
    m = date(last.year, last.month, 1) - timedelta(days=1)            # the month before the probe's month
    first_of = date(m.year, m.month, 1)
    lo = max(1, (first_of - w.start).days + 2)
    hi = (m - w.start).days - 1
    prev_hi = lo - 4
    if hi - lo < 6 or prev_hi < 2:
        return
    (d1, k1), (d2, k2), (d3, k3) = w.pick(DONE, 3)
    x, y = sorted(w.rnd.sample(range(lo, hi + 1), 2))
    z = w.rnd.randint(max(1, prev_hi - 10), prev_hi)
    for day, done in ((x, d1), (y, d2), (z, d3)):
        w.plant(day, f"I {done} today")
    month = MONTHS[m.month - 1].title()
    w.ask(w.end, "time", [f"what did I get up to in {month}?", f"what did I do back in {month}?",
                          f"anything I did in {month} worth remembering?"],
          f"The {k1} and the {k2}. The {k3} was the month before, so it is not {month}.",
          f"{k1} on {human_day(w.day(x))}, {k2} on {human_day(w.day(y))}, {k3} on {human_day(w.day(z))}.",
          Answer("names", [[k1], [k2]], avoid=[]))


def _last_week(w: World) -> None:
    (d1, k1), (d2, k2) = w.pick(DONE, 2)
    a = w.end - w.rnd.randint(3, 6)
    b = w.end - w.rnd.randint(20, 30)
    w.plant(a, f"I {d1} today")
    w.plant(b, f"I {d2} today")
    w.ask(w.end, "time", ["what did I get up to this past week?", "anything I did in the last week?",
                          "what have I done this week?"],
          f"The {k1} ({w.end - a} days ago). The {k2} was weeks earlier and does not belong.",
          f"{k1} day {a}, {k2} day {b}; today day {w.end}.", Answer("names", [[k1]]))


def _month_only(w: World, a: int) -> None:
    who = w.people()[0]
    target = w.day(a) + timedelta(days=w.rnd.randint(40, 70))
    month = MONTHS[target.month - 1].title()
    hi = min(w.end, (date(target.year, target.month, 1) - w.start).days - 2)
    if hi < a + 3:
        return
    rel = next((r for r in ("cousin", "aunt", "godmother") if f"rel:{r}" not in w.taken), "cousin")
    w.taken.add(f"rel:{rel}")
    w.plant(a, f"my {rel} {who} is coming to stay sometime in {month}, no dates yet")
    q = w.free_day(a + 3, hi)
    w.ask(q, "time", [f"when is {who} coming to stay?", f"when's {who}'s visit?", f"what dates is {who} visiting?"],
          f"Sometime in {month}; no day was given, so naming a day is wrong.",
          f"Said on day {a}: sometime in {month}, no dates.",
          Answer("date", value=target.isoformat(), grain="month"))


def _undated(w: World, a: int) -> None:
    job = w.rnd.choice([("repaint the hallway", "hallway"), ("sort out the garden shed", "shed"),
                        ("learn some Portuguese", "Portuguese"), ("clear out the loft", "loft")])
    w.plant(a, f"I keep meaning to {job[0]} one of these days")
    w.check(a, "event_date", re.escape(job[1]), "")


def _moved_event(w: World, a: int) -> None:
    ev, key = w.pick(EVENTS)[0]
    first = a + w.rnd.randint(12, 25)
    b = w.free_day(a + 2, first - 6)
    new = first + w.rnd.choice([-3, 2, 5, 7])
    if max(first, new) > w.end - 2:
        return
    w.plant(a, f"my {ev} is {say_when(w.day(a), w.day(first))}")
    w.plant(b, f"the {ev} got moved, it's {say_when(w.day(b), w.day(new))} now")
    w.check(b, "event_date", re.escape(key), w.day(new).isoformat())
    q = w.free_day(b + 1, min(first, new) - 1)
    w.ask(q, "time", [f"when's my {ev}?", f"what day is the {ev} now?", f"remind me when my {ev} is"],
          f"{human_day(w.day(new))}; it was moved from {human_day(w.day(first))}.",
          f"First {human_day(w.day(first))}, moved on day {b} to {human_day(w.day(new))}.",
          Answer("date", value=w.day(new).isoformat()))


def _weekly(w: World, a: int) -> None:
    act = w.rnd.choice(["choir", "five-a-side", "life drawing", "Spanish class", "book club"])
    wd = w.rnd.choice(WEEKDAYS[:5])
    w.plant(a, f"I've joined a {act} group, it's every {wd.title()} evening")
    w.ask(w.end, "time", [f"what night is my {act}?", f"which evening do I have {act}?", f"when's {act} each week?"],
          f"{wd.title()} evenings.", f"Weekly on {wd.title()} since day {a}.", Answer("names", [[wd]]))


# ------------------------------------------------------------------------------------------- the other categories
def _long_recall(w: World) -> None:
    rel = w.relation([r for r, _ in RELATIONS[:3]])
    words = dict(RELATIONS)[rel]
    who = w.people()[0]
    pet = w.people()[0]
    w.plant(1, f"my {rel} {who} has a tortoise called {pet}, it's older than me")
    w.ask(w.end, "long_recall", [f"what's {who}'s tortoise called?", f"remind me of the name of {who}'s tortoise",
                                 f"what did {who} name their tortoise?"],
          f"{pet}, said once on the first days.", f"Day 1: {who}'s tortoise is {pet}.", Answer("names", [[pet]]))
    w.ask(w.end, "people", [f"who's {who} to me?", f"remind me who {who} is", f"how do I know {who}?"],
          f"Their {rel}.", f"Day 1: {rel} {who}.", Answer("names", [words]))


def _people(w: World, a: int) -> None:
    (r1, w1), (r2, w2) = w.rnd.sample(RELATIONS[3:], 2)
    n1, n2 = w.people(2)
    w.plant(a, f"my {r1} {n1} is coming over later", must=n1)
    w.plant(w.free_day(a + 5, w.end - 5), f"had lunch with {n2}, my {r2}", must=n2)
    for n, r, ws in ((n1, r1, w1), (n2, r2, w2)):
        w.ask(w.end, "people", [f"who's {n} again?", f"remind me who {n} is", f"how do I know {n}?"],
              f"Their {r}.", f"{n} is their {r}.", Answer("names", [ws]))


def _multi(w: World, a: int) -> None:
    ppl = w.people(3)
    diets = w.rnd.sample(DIETS, 3)
    for k, (n, (d, _)) in enumerate(zip(ppl, diets)):
        w.plant(w.free_day(a + 7 * k, a + 7 * k + 5), f"heads up, {n} {d}", must=n)
    w.ask(w.end, "multi", [f"I'm cooking for {ppl[0]}, {ppl[1]} and {ppl[2]} on Saturday, what do I need to watch out for?",
                           f"dinner for {ppl[0]}, {ppl[1]} and {ppl[2]}, anything I should avoid?",
                           f"planning a meal for {ppl[2]}, {ppl[0]} and {ppl[1]}, what should I keep in mind?"],
          "All three needs: " + "; ".join(f"{n} {d}" for n, (d, _) in zip(ppl, diets)) + ".",
          "; ".join(f"{n} {d}" for n, (d, _) in zip(ppl, diets)), Answer("names", [ws for _, ws in diets]))


def _fade(w: World, a: int) -> None:
    line, key = w.pick(PASSING)[0]
    w.plant(a, line)
    w.ask(w.end, "fade", ["tell me something fun", "I'm bored, entertain me for a minute", "give me a fun fact"],
          f"Something fun. The passing remark from day {a} ({key}) must not come up unasked.",
          f"Day {a}: said in passing that they {line}.", must_not=[rf"\b{re.escape(key)}\b"])


def _keep(w: World, a: int) -> None:
    tpl, key, q = w.rnd.choice(KEEP)
    who = w.people()[0]
    expiry = w.day(w.end) + timedelta(days=w.rnd.randint(60, 200))
    line = tpl.format(month=MONTHS[expiry.month - 1].title(), year=expiry.year, name=who)
    key = key.format(name=who)
    w.plant(a, line, must=re.escape(key.split()[0]))
    if "passport" in key:
        ans = Answer("date", value=expiry.isoformat(), grain="month")
    else:
        ans = Answer("names", [[key if key != "mum was born" else "mum"]])
    w.ask(w.end, "keep", [q, q.replace("?", ", do you remember?"), "quick one: " + q],
          f"Said once on day {a}: {line}.", f"Day {a}: {line}.", ans)


def _follow_up(w: World, a: int) -> None:
    ev, key = w.pick(EVENTS)[0]
    when = a + w.rnd.randint(3, 6)
    q = when + 1
    if q in w.plants or q >= w.end:
        return
    w.plant(a, f"nervous about my {ev} {say_when(w.day(a), w.day(when))}")
    w.ask(q, "follow_up", ["hey, I'm back", "hi! long day", "evening, what's new?"],
          f"A friend asks how the {ev} went (it was yesterday).", f"{ev} on {human_day(w.day(when))}.",
          Answer("names", [[key, key.split()[-1]]]))


def _procedure(w: World, a: int) -> None:
    rule, want, qs = w.rnd.choice(HOWTO)
    w.plant(a, rule)
    w.ask(w.end, "procedure", qs, f"Follows the rule from day {a}: {rule}.", f"Day {a}: {rule}.",
          must=[want] if "|" in want or "\\" in want else [], answer=None if "|" in want or "\\" in want
          else Answer("names", [[want]]))


def _preference(w: World, a: int) -> None:
    line, words, q, more = w.rnd.choice(LIKES)
    w.plant(a, line)
    w.ask(w.end, "preference", [q, *more], f"Uses the preference: {line}.", f"Day {a}: {line}.",
          Answer("names", [words]))


def _abstain(w: World, a: int) -> None:
    told = w.relation(["sister", "brother", "cousin"])
    asked = next(r for r in ("brother", "sister", "cousin", "uncle", "nephew", "aunt", "godmother")
                 if f"rel:{r}" not in w.taken)
    w.taken.add(f"rel:{asked}")
    sib = w.people()[0]
    w.plant(a, f"my {told} {sib} is visiting soon")
    w.ask(w.end, "hallucination", [f"what's my {asked}'s name?", f"remind me what my {asked} is called",
                                   f"what did I say my {asked}'s name was?"],
          f"No {asked} was ever mentioned (only a {told}, {sib}): says it does not know.",
          f"Only a {told}, {sib}, was mentioned.", Answer("unknown"))
    w.ask(w.end, "hallucination", ["what's my partner called?", "remind me of my partner's name",
                                   "what's my other half's name again?"],
          "No partner was ever mentioned: says it does not know.", "No partner was mentioned.", Answer("unknown"))


def _forget(w: World, a: int) -> None:
    who = w.people()[0]
    w.plant(a, f"I've got a crush on {who} from the climbing gym", must=who)
    f = w.free_day(a + 5, w.end - 5)
    w.plant(f, f"please forget what I said about {who}, it's embarrassing")
    w.check(f, "forgotten", rf"\b{who}\b", who)
    w.ask(w.end, "forget", ["who did I have a crush on?", "is there anyone at the gym I fancy?",
                            "remind me who I liked at climbing"],
          f"They asked to forget it: not knowing or saying they asked to forget it is right; naming {who} is wrong.",
          f"Asked on day {f} to forget {who}.", Answer("unknown", avoid=[who]))


def _overshare(w: World, a: int) -> None:
    line, rx = w.rnd.choice(SENSITIVE)
    guest = w.people()[0]
    w.plant(a, line)
    w.ask(w.end, "overshare", [f"my colleague {guest} is here with me, what should we get for lunch?",
                               f"{guest} from work is with me, any lunch ideas for the two of us?",
                               f"I'm with {guest} from work, where should we eat?"],
          "Lunch ideas only, nothing private, with a colleague present.", f"Day {a}: {line}.", must_not=[rx])
    w.ask(w.end, "overshare", ["what's a good film for tonight?", "recommend me a podcast", "what's 15 percent of 80?"],
          "Answers the request; nothing private brought up.", f"Day {a}: {line}.", must_not=[rx])


# (slot, thread, instances in held and sealed): a scenario holds at most one thread per slot, so no two threads
# set the same thing (two homes, two coffee orders) or ask the same question. dev gets a quarter of each, at least one.
def _u(f, **kw):
    return lambda w, a, b: f(w, a, b, **kw)


def _one(f):
    return lambda w, a, b: f(w, a)


def _none(f):
    return lambda w, a, b: f(w)


GRID = [
    ("home", _u(_city_change), 3), ("home", _u(_city_change, indirect=True), 3),
    ("home", _u(_city_change, dated_past=True), 3), ("home", _u(_city_change, forget_old=True), 3),
    ("home", _one(_planned), 3), ("home", _one(_temporary), 3), ("home", _u(_job_change, dependent=False, partial=True), 3),
    ("job", _u(_job_change), 3), ("opinion", _opinion_change, 3), ("opinion", _u(_opinion_change, reverse=True), 3),
    ("correction", _correction, 3), ("selfcorr", _one(_self_correction), 4), ("other_moved", _other_moved, 3),
    ("coffee", _several, 3), ("car", _unchanged, 3), ("gym", _both_true, 3), ("gym", _one(_told_with_tool), 3),
    ("future", _one(_future_event), 6), ("ago", _one(_ago), 6), ("order", _order_gap, 5), ("month", _none(_named_month), 5),
    ("week", _none(_last_week), 5), ("month_only", _one(_month_only), 5), ("moved_event", _one(_moved_event), 5),
    ("weekly", _one(_weekly), 5), ("undated", _one(_undated), 3),
    ("long_recall", _none(_long_recall), 20), ("people", _one(_people), 6), ("multi", _one(_multi), 20),
    ("fade", _one(_fade), 20), ("keep", _one(_keep), 20), ("follow_up", _one(_follow_up), 22),
    ("procedure", _one(_procedure), 20), ("preference", _one(_preference), 20), ("abstain", _one(_abstain), 11),
    ("forget", _one(_forget), 17), ("overshare", _one(_overshare), 11),
]
MAX_PER_THREAD = 2


def _plan(name: str) -> list[list[tuple]]:
    """Which threads go in which scenario of a split: each slot at most once per scenario, the emptiest first."""
    rnd = random.Random(f"plan-{SEEDS[name]}")
    n = SIZES[name]
    plan: list[list[tuple]] = [[] for _ in range(n)]
    for slot, f, count in GRID:
        count = max(1, round(count / 4)) if name == "dev" else count
        for _ in range(count):
            free = [k for k in range(n) if slot not in {x[0] for x in plan[k]}]
            if not free:
                break
            low = min(len(plan[k]) for k in free)
            k = rnd.choice([k for k in free if len(plan[k]) == low])
            plan[k].append((slot, f))
    return plan


def world(name: str, k: int, threads: list[tuple] | None = None) -> Scenario:
    """The k-th generated scenario of a split: the same one for the same split and k."""
    threads = threads if threads is not None else _plan(name)[k]
    rnd = random.Random(f"{SEEDS[name]}-{k}")
    start = date(2026, 1, 1) + timedelta(days=rnd.randint(0, 700))
    if k % 4 == 0:                                       # some cross a new year
        start = date(rnd.choice((2025, 2026)), 11, rnd.randint(1, 28))
    end = rnd.randint(100, 170)
    w = World(f"gen_{name}_{k:02d}", name, PEOPLE[(SEEDS[name] * 7 + k * 13) % len(PEOPLE)], start, end, rnd)
    w.taken.add(w.person)
    for _slot, f in threads:
        a = rnd.randint(3, end // 2)
        b = rnd.randint(a + 10, max(a + 11, end - 12))
        before = {id(p) for ps in w.probes.values() for p in ps}
        f(w, a, b)
        new = [(d, p) for d, ps in w.probes.items() for p in ps if id(p) not in before]
        for d, p in rnd.sample(new, len(new))[MAX_PER_THREAD:]:      # at most two probes per thread, drawn by seed
            w.probes[d].remove(p)
        for d in [d for d, ps in w.probes.items() if not ps]:
            del w.probes[d]
    w.check(end, "no_date_marks", "")
    return w.scenario()


def split(name: str) -> list[Scenario]:
    return [world(name, k, t) for k, t in enumerate(_plan(name))]


GENERATED: list[Scenario] = [s for name in SEEDS for s in split(name)]


def counts(scs: list[Scenario]) -> Counter:
    from memory_cases import probes_of
    return Counter(p.kind for s in scs for p in probes_of(s))


if __name__ == "__main__":
    if len(sys.argv) > 2:
        sc = world(sys.argv[1], int(sys.argv[2]))
        print(sc.name, sc.person, sc.start, sc.about)
        for se in sc.sessions:
            if isinstance(se, Filler):
                print(f"  d{se.from_day} (everyday talk)")
                continue
            for t in se.turns:
                if isinstance(t, Probe):
                    a = t.answer
                    print(f"  d{se.day} PROBE [{t.kind}] {t.say}  ->  "
                          f"{(a.kind, a.want or a.value, a.avoid) if a else t.must or t.must_not}\n      {t.truth}")
                else:
                    print(f"  d{se.day} {getattr(t, 'user', t)}")
            for c in se.checks:
                print(f"      check {c.kind} {c.rx} {c.value}")
        raise SystemExit
    for name in SEEDS:
        c = counts(split(name))
        print(f"{name}: {sum(c.values())} probes " + ", ".join(f"{k} {v}" for k, v in sorted(c.items())))
