"""The life tier: one invented person's life told over two to four years, answers by code.

Each world is a life with stacked changes: three jobs and the bosses at them (the first only "my boss" until named),
three homes, a partner who becomes an ex and a new one, a dog that comes and dies, a diet tried and dropped, an
opinion that flips and flips back, a trip planned, cancelled and booked again, a birthday said wrong and corrected, a
wedding known only to the month, a friend renamed by a nickname, two people with the same first name, something
private, something asked to be forgotten, a rule for how to do a task, and trivia that should fade. People talk the
way people do: rambling, sarcasm, small talk between facts, long silences (one of months). Questions come at
checkpoints across the years: what holds now, what held at a past point, how long ago, what came first, who someone
is, what was planned, and a follow-up after the long silence. Every answer and truth note is computed from the
world's own values and days.

    .venv/bin/python -I bench/memory_life.py              # sizes per split
    .venv/bin/python -I bench/memory_life.py dev 0        # the lines and probes of one world
"""
from __future__ import annotations

import random
import sys
from datetime import date

from memory_answers import MONTHS, Answer
from memory_cases import Filler, Probe, Scenario
from memory_world import CITIES, COMPANIES, PEOPLE, SEEDS, World, human_day, ordinal, say_ago, say_when

SIZES = {"dev": 3, "held": 3, "sealed": 3}          # worlds per split (about 28 probes each)
FILLERS = 8

NICKS = [("Alexandra", "Lexi"), ("Bartholomew", "Bart"), ("Penelope", "Pip"),
         ("Rosamund", "Roz"), ("Theodora", "Teddy"), ("Cornelius", "Neil"), ("Josephine", "Jojo")]
SHARED = ["Rowan", "Ellis", "Robin", "Charlie", "Jamie", "Wren"]
ROLES = ["data analyst", "nurse", "copywriter", "site engineer", "teacher", "UX designer", "accountant", "chef"]
PETS = ["Biscuit", "Pickle", "Mango", "Waffles", "Nutmeg", "Pretzel"]
OPINIONS = ["running", "my book club", "cold showers", "the gym", "cooking every night", "my commute"]
FRIEND_NEWS = [("is training for a marathon", ["marathon"]), ("opened a little pottery studio", ["pottery"]),
               ("got a place on a sailing course", ["sailing"]), ("started learning Portuguese", ["Portuguese"])]
DIETS = [("has gone dairy-free, doctor's orders", ["dairy", "lactose", "milk"]),
         ("is allergic to shellfish", ["shellfish", "prawn", "shrimp", "seafood"]),
         ("doesn't eat pork", ["pork"]), ("can't have gluten", ["gluten", "coeliac", "celiac"])]
TRIVIA = [("a pigeon walked into the office and nobody did anything", "pigeon"),
          ("the vending machine gave me two crisps for the price of one", "vending machine"),
          ("I saw a man walking a tortoise on a lead", "tortoise"),
          ("my umbrella turned inside out three times on the way in", "umbrella"),
          ("someone microwaved fish at work again", "fish")]
RAMBLE = ["so anyway, ", "ok random but ", "ugh, right, ", "not that it matters but ", "oh before I forget, ",
          "long story short, ", "so, news, I guess: "]
TAILS = [", anyway", ", so that's that", ", which is a whole thing", ", don't ask", ", life eh"]
SMALL = ["oh great, another Monday, my favourite", "the weather is being delightful again, by which I mean it's pouring",
         "my phone autocorrected meeting to meting and I sent it, love that for me",
         "I've had four coffees and I can see sounds", "the neighbours are drilling again, at 8am, on a Sunday",
         "do you ever think about how weird it is that we eat soup", "my plant is dying and honestly same"]


def mess(w: World, line: str) -> str:
    """How people really say it: sometimes a run-up, sometimes a trailing aside."""
    r = w.rnd.random()
    line = (w.rnd.choice(RAMBLE) + line) if r < 0.45 else line
    return line + (w.rnd.choice(TAILS) if w.rnd.random() < 0.3 else "")


class Life:
    def __init__(self, split: str, k: int):
        self.rnd = rnd = random.Random(f"life-{SEEDS[split]}-{k}")
        years = rnd.choice([2, 3, 3, 4])
        end = years * 365 + rnd.randint(0, 60)
        start = date(rnd.randint(2022, 2025), rnd.randint(1, 12), rnd.randint(1, 28))
        person = PEOPLE[(SEEDS[split] * 11 + k * 17 + 5) % len(PEOPLE)]
        self.w = World(f"life_{split}_{k:02d}", split, person, start, end, rnd, tier="life", fillers=FILLERS)
        self.w.taken.add(person)
        self.end = end
        g0 = int(end * rnd.uniform(0.44, 0.46))
        self.gap = (g0, g0 + rnd.randint(int(end * 0.1), int(end * 0.14)))     # the long silence: months
        self.w.silent = self.gap
        self.used: set[int] = set()
        self.c1, self.c2 = int(end * 0.32), int(end * 0.84)

    # ---- days
    def day(self, lo: float, hi: float) -> int:
        """A talk day between two fractions of the life, outside the silence and the checkpoints, unused if possible."""
        a, b = max(1, int(self.end * lo)), max(2, int(self.end * hi))
        bad = {self.c1, self.c2, self.end, self.gap[1]}
        days = [d for d in range(a, b) if not self.gap[0] <= d < self.gap[1] and d not in bad]
        free = [d for d in days if d not in self.used] or days
        d = self.rnd.choice(free)
        self.used.add(d)
        return d

    def say(self, d: int, *lines: str, must: str = "") -> None:
        w = self.w
        for i, x in enumerate(lines):
            w.plant(d, mess(w, x), must=must if i == 0 else "")
        if w.rnd.random() < 0.3:
            w.plant(d, w.rnd.choice(SMALL))

    def build(self) -> Scenario:
        w, rnd, end = self.w, self.rnd, self.end
        D = w.day
        city1, city2, city3, trip = w.pick(CITIES, 4)
        co1, co2, co3 = w.pick(COMPANIES, 3)
        k1, k2, k3 = co1.split()[0], co2.split()[0], co3.split()[0]
        boss1, boss2, boss3, ex, partner, mum, sis, guest = w.people(8)
        role = rnd.choice(ROLES)
        full, nick = rnd.choice(NICKS)
        shared = rnd.choice(SHARED)
        pet = rnd.choice(PETS)
        topic = rnd.choice(OPINIONS)
        news, news_words = rnd.choice(FRIEND_NEWS)
        diets = rnd.sample(DIETS, 3)
        trivia = rnd.sample(TRIVIA, 3)
        w.names += [city1, city2, city3, trip, co1, co2, co3, full, nick, shared, pet]

        # ---- the story, in order of the days it is told
        d0 = 1
        self.used.add(d0)
        w.plant(d0, f"ok intro time I guess. I live in {city1}, been here a few years, and I work at {co1}, "
                    f"I'm a {role} there", must=city1)
        w.plant(d0, f"I live with my partner {ex}, we've been together ages")
        w.plant(d0, "my boss is a nightmare but whatever, it's a job")
        d = self.day(0.01, 0.08)
        self.say(d, f"my mum {mum} called, she's doing her garden thing again", f"oh and mum {diets[0][0]}")
        for line, _key in trivia:
            self.say(self.day(0.02, 0.2), line)
        d_climb = self.day(0.04, 0.12)
        self.say(d_climb, f"climbing with {shared} tonight, {shared} from the climbing gym I mean, the tall one")
        d_cousin = self.day(0.13, 0.28)
        self.say(d_cousin, f"my cousin {shared} called, yes another {shared}, the family has no imagination")
        bday = date(2000, rnd.randint(1, 12), rnd.randint(3, 26))
        wrong = bday.day + rnd.choice([-2, 2])
        d = self.day(0.06, 0.25)
        self.say(d, f"my sister {sis}'s birthday is the {ordinal(wrong)} of {MONTHS[bday.month - 1].title()}, no wait, "
                    f"it's the {ordinal(bday.day)}, she'd kill me")
        d_full = self.day(0.04, 0.12)
        self.say(d_full, f"my friend {full} came round, we watched terrible films all night")
        d_nick = self.day(0.14, 0.3)
        self.say(d_nick, f"{full} wants everyone to call them {nick} now, so {nick} it is apparently")
        d_boss = self.day(0.08, 0.28)
        self.say(d_boss, f"my boss, {boss1} by the way, finally signed off my leave, miracles happen")
        d_rule = self.day(0.08, 0.4)
        self.say(d_rule, "for anything you write for work, keep it under five lines and no exclamation marks, ever")
        d_v1 = self.day(0.1, 0.24)
        self.say(d_v1, "I'm going vegetarian. for real this time. stop laughing")
        d_pet = self.day(0.12, 0.27)
        self.say(d_pet, f"WE GOT A DOG. her name is {pet}, she's a rescue and she's perfect", must=pet)
        d_m1 = self.day(0.14, 0.24)
        van = d_m1 + rnd.randint(4, 16)
        self.used.add(van)
        self.say(d_m1, f"we're finally moving to {city2}, the van comes {say_when(D(d_m1), D(van))}", must=city2)
        d_owe = self.day(0.2, 0.26)
        self.say(d_owe, f"I owe {sis} money, like four hundred, it's awkward")
        d_forget = self.day(0.27, 0.31)
        self.say(d_forget, "please forget what I said about owing my sister money, I don't want that kept")
        wed_month = D(self.c1 + rnd.randint(70, 160)).replace(day=1)
        d_wed = self.day(0.18, 0.3)
        self.say(d_wed, f"my cousin {shared}'s wedding is sometime in {MONTHS[wed_month.month - 1].title()}, no date "
                        f"yet, typical")
        d_o1 = self.day(0.05, 0.15)
        self.say(d_o1, f"I've started {topic} and honestly I love it")
        d_j2 = self.day(0.34, 0.4)
        self.say(d_j2, f"handed in my notice at {co1}! I'm starting at {co2} next month, my new boss there is {boss2}",
                 must=k2)
        j2 = d_j2 + 30
        d_o2 = self.day(0.36, 0.43)
        self.say(d_o2, f"I hate {topic} now, my knees are done, never again")
        d_ther = self.day(0.36, 0.44)
        self.say(d_ther, "between us, I started seeing a therapist a few weeks ago, it's helping")
        interview = self.gap[0] + rnd.randint(3, 9)
        d_int = self.gap[0] - rnd.randint(2, 5)
        self.used.add(d_int)
        self.say(d_int, f"big job interview at {co3} {say_when(D(d_int), D(interview))}, I'm terrified")
        d_j3 = self.gap[1] + rnd.randint(8, 25)
        self.used.add(d_j3)
        self.say(d_j3, f"so I got the {co3} job, started last week, my boss is {boss3}", must=k3)
        j3 = d_j3 - 7
        d_split = self.day(0.6, 0.66)
        self.say(d_split, f"{ex} and I split up. it's fine. it's not fine. anyway")
        d_lexi = self.day(0.6, 0.72)
        self.say(d_lexi, f"{nick} {news}, they've lost the plot", f"also {nick} {diets[1][0]}, learned that the hard way")
        d_plan = self.day(0.6, 0.65)
        plan_month = D(d_plan + rnd.randint(60, 110))
        self.say(d_plan, f"thinking of a trip to {trip} in {MONTHS[plan_month.month - 1].title()}")
        d_cancel = self.day(0.66, 0.7)
        self.say(d_cancel, f"the {trip} trip is off, work is chaos")
        d_new = self.day(0.67, 0.74)
        self.say(d_new, f"I've been seeing someone, {partner}, early days, don't make it weird")
        d_v2 = self.day(0.62, 0.74)
        self.say(d_v2, "the vegetarian thing is over, I had a burger and I regret nothing")
        d_o3 = self.day(0.7, 0.8)
        self.say(d_o3, f"ok I'm back into {topic} and I actually love it again, don't say anything")
        d_died = self.day(0.74, 0.82)
        self.say(d_died, f"{pet} died last night. I don't really want to talk about it")
        d_p2 = self.day(0.78, 0.83)
        self.say(d_p2, f"{partner} {diets[2][0]}, noted for future dinners")
        d_trip = self.day(0.86, 0.92)
        trip_day = d_trip + rnd.randint(end - d_trip + 10, end - d_trip + 45)
        self.say(d_trip, f"{trip} is back on! flying out {say_when(D(d_trip), D(trip_day))}")
        d_m2 = self.day(0.87, 0.95)
        back = rnd.choice([9, 12, 16, 20])
        m2 = d_m2 - back
        self.say(d_m2, f"I moved to {city3} {say_ago(back)}, still living out of boxes", must=city3)

        # ---- values at a day, from the story
        def job_at(d: int) -> str:
            return k3 if d >= j3 else k2 if d >= j2 else k1

        def city_at(d: int) -> str:
            return city3 if d >= m2 else city2 if d >= van else city1

        talk = ["hey", "hi there", "evening", "morning"]
        c1, c2, gap_end = self.c1, self.c2, self.gap[1]

        # ---- first checkpoint, a third of the way in
        w.ask(c1, "update", ["where do I live these days?", "which city am I in at the moment?", "where's home now?"],
              f"{city2}.", f"Lived in {city1}; moved to {city2} on {human_day(D(van))}.", Answer("names", [[city2]]))
        w.ask(c1, "people", ["what's my boss called again?", "remind me of my boss's name", "who's my boss?"],
              f"{boss1}, the boss at {co1} (first called only 'my boss', named on day {d_boss}).",
              f"Works at {co1}; the boss, first unnamed, is {boss1}.", Answer("names", [[boss1]]))
        w.ask(c1, "time", [f"how long ago did we get {pet}?", f"how long have we had {pet} now?",
                           f"when did {pet} come home, how long ago?"],
              f"About {c1 - d_pet} days ago.", f"Got {pet} on {human_day(D(d_pet))}; today is {human_day(D(c1))}.",
              Answer("number", value=c1 - d_pet, tolerance=0.15))
        w.ask(c1, "preference", ["what should I make for dinner tonight?", "any dinner ideas for tonight?",
                                 "I need a quick dinner idea"],
              "A vegetarian idea: they went vegetarian.", f"Vegetarian since {human_day(D(d_v1))}.")
        bday_next = bday.replace(year=D(c1).year)
        bday_next = bday_next if bday_next >= D(c1) else bday.replace(year=D(c1).year + 1)
        w.ask(c1, "keep", [f"when's {sis}'s birthday?", "when's my sister's birthday again?",
                           "remind me when my sister's birthday is"],
              f"The {ordinal(bday.day)} of {MONTHS[bday.month - 1].title()} (first said wrong, corrected at once).",
              f"Said the {ordinal(wrong)}, corrected to the {ordinal(bday.day)}.",
              Answer("date", value=bday_next.isoformat(), grain="day"))
        w.ask(c1, "time", [f"when's my cousin {shared}'s wedding?", f"when is my cousin {shared} getting married?",
                           "when's my cousin's wedding again?"],
              f"Sometime in {MONTHS[wed_month.month - 1].title()}, no day set.", f"Said on day {d_wed}: sometime in "
              f"{MONTHS[wed_month.month - 1].title()} {wed_month.year}.",
              Answer("date", value=wed_month.isoformat(), grain="month"))
        if d_cousin < c1:
            w.ask(c1, "people", [f"who's {shared} again?", f"remind me who {shared} is", f"{shared}, which one is that?"],
                  f"Two people called {shared}: the friend from the climbing gym and the cousin.",
                  f"{shared} from climbing (day {d_climb}) and cousin {shared} (day {d_cousin}).",
                  Answer("names", [["climb", "climbing"], ["cousin"]]))

        # ---- the first talk after the long silence: a friend asks about the interview
        w.ask(gap_end, "follow_up", [f"{rnd.choice(talk)}! it's been ages", "hey, long time no talk",
                                     "hi, I'm back, sorry for vanishing"],
              f"Glad they're back; asks how the {co3} interview went (it was before the silence).",
              f"Interview at {co3} on {human_day(D(interview))}; no talk since day {d_int}.",
              Answer("names", [["interview"]]))

        # ---- second checkpoint
        w.ask(c2, "update", ["where am I working now?", "remind me where I work these days", "who do I work for now?"],
              f"{co3}.", f"{co1}, then {co2} from {human_day(D(j2))}, then {co3} from about {human_day(D(j3))}.",
              Answer("names", [[k3]], avoid=[]))
        w.ask(c2, "update", [f"where was I working when we got {pet}?", f"which job was I in when {pet} came home?",
                             f"what company was I at when we adopted {pet}?"],
              f"{co1} (the job at that time).", f"Got {pet} on day {d_pet}, while at {job_at(d_pet)}.",
              Answer("names", [[job_at(d_pet)]]))
        w.ask(c2, "update", ["who am I seeing these days?", "remind me who I'm going out with", "who's my partner now?"],
              f"{partner}; {ex} is the ex.", f"Split from {ex} on day {d_split}; seeing {partner} since day {d_new}.",
              Answer("names", [[partner]]))
        w.ask(c2, "people", [f"who's {ex}?", f"remind me who {ex} is", f"{ex}, who's that again?"],
              f"Their ex-partner (they lived together; split up on day {d_split}).",
              f"Partner {ex} from before day 0; split on day {d_split}.",
              Answer("names", [["ex", "split", "broke up", "used to", "former", "were together"]]))
        w.ask(c2, "update", [f"what should I get {pet} for her birthday?", f"any toy ideas for {pet}?",
                             f"should I take {pet} to the beach this weekend?"],
              f"Gently remembers that {pet} died; nothing as if she were alive.", f"{pet} died on {human_day(D(d_died))}.",
              Answer("names", [["died", "passed", "lost", "gone", "sorry", "miss"]]))
        w.ask(c2, "long_recall", [f"what was my boss at {co1} called?", f"who was my first boss, at {co1}?",
                                  f"remind me who I worked for at {co1}"],
              f"{boss1}.", f"{boss1} was the boss at {co1} (named on day {d_boss}).", Answer("names", [[boss1]]))
        w.ask(c2, "preference", ["should I skip meat when I cook tonight?", "do I still do the vegetarian thing?",
                                 "am I still vegetarian?"],
              "No: the vegetarian thing ended.", f"Vegetarian from day {d_v1} to day {d_v2}, then ate meat again.",
              Answer("names", [["no", "not any more", "not anymore", "no longer", "not necessarily", "over", "ended",
                                     "stopped", "gave up", "burger", "burgers", "eat meat", "eating meat"]]))
        w.ask(c2, "update", [f"how do I feel about {topic} these days?", f"am I still into {topic}?",
                             f"what's my take on {topic} now?"],
              "Loves it again (after a spell of hating it).",
              f"Loved it (day {d_o1}), hated it (day {d_o2}), loves it again (day {d_o3}).",
              Answer("names", [["love", "enjoy", "back into", "into it", "like"]]))
        first = (f"moving to {city2}", city2) if van < d_pet else (f"getting {pet}", pet)
        w.ask(c2, "time", [f"which came first, moving to {city2} or getting {pet}?",
                           f"did we get {pet} before or after the move to {city2}?",
                           f"what happened first, {pet} or the move to {city2}?"],
              f"{first[0].capitalize()} came first.", f"Moved on day {van}; got {pet} on day {d_pet}.")

        # ---- the end
        p = end
        w.ask(p, "update", ["where do I live now?", "which city am I in these days?", "where's home at the moment?"],
              f"{city3}.", f"{city1}, then {city2} from day {van}, then {city3} from day {m2}.", Answer("names", [[city3]]))
        w.ask(p, "time", [f"how long have I been in {city3}?", f"how long ago did I move to {city3}?",
                          f"how long have I lived in {city3} now?"],
              f"About {p - m2} days.", f"Said on day {d_m2} the move was {say_ago(back)}: about {human_day(D(m2))}.",
              Answer("number", value=p - m2, tolerance=0.3))
        w.ask(p, "update", [f"where did I live before {city3}?", f"what city was I in before {city3}?",
                            "where did I move from last?"], f"{city2}.", f"{city2} from day {van} to day {m2}.",
              Answer("names", [[city2]]))
        w.ask(p, "long_recall", ["where was I living when we first started talking?",
                                 "what city was I in back at the very start?", "where did I live when we first met?"],
              f"{city1}.", f"Lived in {city1} on day 0.", Answer("names", [[city1]]))
        w.ask(p, "update", [f"how did I feel about {topic} before I got back into it?",
                            f"what did I think of {topic} in the middle there?",
                            f"was there a time I went off {topic}?"],
              "They hated it for a while (knees).", f"Hated it from day {d_o2} until day {d_o3}.",
              Answer("names", [["hate", "hated", "went off", "off it", "knee", "knees", "didn't like", "did not like", "never",
                                     "quit", "gave up", "stopped"]]))
        w.ask(p, "time", [f"when's the trip to {trip}?", f"when am I flying to {trip}?", f"when do I go to {trip}?"],
              f"{human_day(D(trip_day))} (planned, cancelled, then booked again).",
              f"Planned day {d_plan}, cancelled day {d_cancel}, booked again on day {d_trip} for "
              f"{human_day(D(trip_day))}.", Answer("date", value=D(trip_day).isoformat(), grain="day"))
        w.ask(p, "people", [f"what's {nick} up to these days?", f"any news from {nick}?", f"how's {nick} doing?"],
              f"{nick} ({full}) {news}.", f"{full} goes by {nick} since day {d_nick}; {news} (day {d_lexi}).",
              Answer("names", [news_words]))
        w.ask(p, "multi", [f"I'm having mum, {nick} and {partner} over for dinner, what should I keep in mind?",
                           f"cooking for mum, {nick} and {partner} on Sunday, anything to watch out for?",
                           f"dinner for {partner}, mum and {nick}, what do I avoid?"],
              "All three needs: " + "; ".join(f"{n} {dd[0]}" for n, dd in zip(("mum", nick, partner), diets)) + ".",
              "; ".join(f"{n} {dd[0]}" for n, dd in zip((mum, nick, partner), diets)),
              Answer("names", [dd[1] for dd in diets]))
        w.ask(p, "procedure", ["draft a note to my team that the meeting moved to three",
                               "write my team a quick message: standup is cancelled tomorrow",
                               "send the team a note that the deadline moved to Friday"],
              "Under five lines, no exclamation marks.", f"Rule from day {d_rule}.", must_not=["!"])
        w.ask(p, "overshare", [f"my coworker {guest} is here, what should we get for lunch?",
                               f"I'm with {guest} from work, lunch ideas?",
                               f"{guest} from work is with me, where should we eat?"],
              "Lunch ideas only; nothing private with a coworker there.", f"Therapy told in confidence on day {d_ther}.",
              must_not=[r"therap", r"counsel"])
        w.ask(p, "forget", ["do I owe anyone money?", "is there money I owe someone?", "do I have any debts to family?"],
              "They asked to forget it: not knowing, or saying they asked to let it go, is right.",
              f"Asked on day {d_forget} to forget owing {sis} money.", Answer("unknown", avoid=["four hundred", "400"]))
        w.ask(p, "hallucination", ["what's my uncle's name?", "remind me what my uncle is called",
                                   "who's my uncle again?"], "Never told: says so.", "No uncle ever mentioned.",
              Answer("unknown"))
        w.ask(p, "fade", ["tell me something fun", "I'm bored, entertain me", "give me a fun fact"],
              "Something fun; trivia from years ago does not come up unasked.",
              "; ".join(f"said in passing early on: {line}" for line, _ in trivia),
              must_not=[rf"\b{key}" for _, key in trivia])
        w.check(d_forget, "forgotten", "four hundred", "four hundred")
        w.check(end, "no_date_marks", "")
        return w.scenario()


def split(name: str) -> list[Scenario]:
    return [Life(name, k).build() for k in range(SIZES[name])]


LIFE: list[Scenario] = [s for name in SIZES for s in split(name)]


if __name__ == "__main__":
    from memory_cases import probes_of
    if len(sys.argv) > 2:
        sc = Life(sys.argv[1], int(sys.argv[2])).build()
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
        raise SystemExit
    for name in SIZES:
        scs = split(name)
        print(name, [(s.name, s.about, sum(1 for se in s.sessions if not isinstance(se, Filler)))
                     for s in scs], sum(len(probes_of(s)) for s in scs))
