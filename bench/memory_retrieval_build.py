"""Builds bench/memory_retrieval.json, the fixed store of the memory bench's retrieval tier: about 2,000 invented memory
items over twelve months (people, places, events, likes, how-tos, with distractors that look alike) and about 200
questions with their gold item. Half the questions are paraphrases that share no content word with the gold item's text.

Run once; the JSON is checked in. Items and questions come from templates with a fixed seed. Cue words (the words a
person might say later when an item matters) are written by the background model, in batches, with the same instruction
the learning step gives, so retrieval is measured on cues the way Nova writes them, not on cues made to fit the questions.

    .venv/bin/python -I bench/memory_retrieval_build.py            # model writes the cues (about 0.05 USD)
    .venv/bin/python -I bench/memory_retrieval_build.py --no-cues  # items and questions only, empty cues
"""
from __future__ import annotations

import json
import random
import re
import sys
from datetime import date, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "bench" / "memory_retrieval.json"
SEED = 20261223
START = date(2026, 1, 1)
TODAY = "2027-01-04T10:00:00+00:00"

FIRST = ["Lior", "Ada", "Bea", "Cato", "Dara", "Eli", "Fenna", "Gil", "Hesper", "Ivo", "Joss", "Kit", "Lark", "Mabel",
         "Nils", "Ona", "Pax", "Quill", "Rhea", "Soren", "Tamsin", "Ugo", "Vesna", "Wim", "Xia", "Yusuf", "Zelda",
         "Arlo", "Brin", "Cleo", "Dov", "Edda", "Faro", "Greta", "Hugo", "Isla", "Jory", "Kaja", "Lenz", "Marit",
         "Nico", "Odie", "Pim", "Rasmus", "Saskia", "Teo", "Ulla", "Vito", "Willa", "Yann", "Zora", "Ansel", "Birk",
         "Coralie", "Dag", "Elin", "Floris", "Gwen", "Hector2", "Inge"]
FIRST = [n for n in FIRST if n.isalpha()]
RELATIONS = (["sister", "brother", "mother", "father", "cousin", "aunt", "uncle", "grandmother", "niece", "nephew"]
             + ["friend"] * 18 + ["colleague"] * 14 + ["neighbour"] * 5 + ["manager", "dentist", "doctor", "landlord",
                                                                             "trainer", "teacher", "flatmate"])
JOBS = ["nurse", "architect", "plumber", "teacher", "pilot", "baker", "lawyer", "vet", "electrician", "translator",
        "accountant", "journalist", "firefighter", "pharmacist", "carpenter", "chef", "dentist", "librarian",
        "geologist", "florist"]
CITIES = ["Porto", "Bergen", "Ghent", "Lyon", "Turin", "Graz", "Tartu", "Cork", "Malmo", "Utrecht", "Bilbao", "Krakow",
          "Ljubljana", "Aarhus", "Basel", "Leipzig", "Seville", "Galway", "Brno", "Riga"]
PETS = [("dog", ["Pepper", "Biscuit", "Otis", "Juno2", "Mochi", "Rufus"]), ("cat", ["Tofu", "Ziggy", "Luna", "Pickle"]),
        ("rabbit", ["Clover", "Hops"]), ("parrot", ["Kiwi", "Rio"]), ("tortoise", ["Shelly", "Atlas"])]
DIETS = ["vegetarian", "vegan", "gluten free", "allergic to nuts", "lactose intolerant", "allergic to shellfish"]
SPORTS = ["tennis", "football", "badminton", "volleyball", "climbing", "chess", "squash", "table tennis"]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]
PLACES = [("restaurant", "Casa Lume"), ("restaurant", "The Copper Pot"), ("cafe", "Bean There"), ("cafe", "Little Fern"),
          ("gym", "Ironworks Gym"), ("bar", "The Quiet Owl"), ("bakery", "Crumb and Co"), ("cinema", "Picturehouse "
          "Nine"), ("bookshop", "Paper Lantern"), ("park", "Willow Park"), ("market", "Saturday Market"),
          ("climbing hall", "Boulder Barn"), ("restaurant", "Saffron House"), ("cafe", "Grindstone"),
          ("pool", "Lido Blue")]

SELF = [
    ("preference", "Prefers aisle seats on flights.", "where should I sit on the plane?", "what seat do I like when I fly?"),
    ("preference", "Wants short spoken answers, no long explanations.", "how much detail do I like in a reply?",
     "do I like long explanations?"),
    ("fact", "Is allergic to cats.", "should I get a kitten?", "am I allergic to cats?"),
    ("preference", "Drinks oat milk, never cow's milk.", "what goes in my coffee?", "what milk do I drink?"),
    ("preference", "Hates cilantro.", "any herbs I should leave out of the salsa?", "do I like cilantro?"),
    ("procedure", "Uses the work account for invoices and the personal account for family mail.",
     "which login do I use when billing a client?", "which account do I use for invoices?"),
    ("procedure", "Wants weekly reports as three bullets: blocked, done, next.", "how do I lay out my Friday update?",
     "what order do my weekly report bullets go in?"),
    ("preference", "Likes to run before work, around six in the morning.", "when do I usually go jogging?",
     "what time do I like to run?"),
    ("fact", "Is afraid of heights.", "would a glass skywalk be fun for me?", "am I afraid of heights?"),
    ("preference", "Prefers trains to planes for anything under six hours.", "how should I travel to a city four hours "
     "away?", "do I prefer trains or planes?"),
    ("opinion", "Thinks open-plan offices are too loud to focus in.", "how do I feel about where I sit at the "
     "company?", "what do I think of open-plan offices?"),
    ("fact", "Takes medication for high blood pressure every morning.", "what pills do I need with breakfast?",
     "what medication do I take?"),
    ("preference", "Likes jazz, especially piano trios.", "what music would put me in a good mood?",
     "what kind of jazz do I like?"),
    ("fact", "Is learning Portuguese, lessons on Tuesdays.", "what language class do I have this week?",
     "when are my Portuguese lessons?"),
    ("procedure", "Signs emails with just the first initial.", "how do I end a message to someone?",
     "how do I sign my emails?"),
    ("opinion", "Finds horror films unbearable.", "should we watch something scary tonight?",
     "do I like horror films?"),
    ("preference", "Wants reminders the evening before, not on the day.", "when should you nudge me about "
     "appointments?", "when do I want my reminders?"),
    ("fact", "Has a mortgage with fixed payments until 2031.", "when does my home loan rate change?",
     "until when is my mortgage fixed?"),
    ("preference", "Prefers window tables in restaurants.", "where do I like to be seated when eating out?",
     "what table do I like in restaurants?"),
    ("fact", "Is colourblind between red and green.", "can I tell apart the lights on the charger?",
     "am I colourblind?"),
]


def content_words(text: str) -> set[str]:
    """Words that carry meaning, cut to a crude stem (bench-side only: this checks the questions, not Nova)."""
    stop = {"the", "a", "an", "is", "are", "was", "be", "to", "of", "in", "on", "at", "for", "and", "or", "my", "i",
            "do", "does", "did", "what", "when", "where", "who", "which", "how", "with", "has", "have", "it", "that",
            "this", "me", "you", "your", "should", "would", "can", "any", "there", "these", "days", "like", "about",
            "from", "up", "so", "if", "just", "us", "we", "will", "go", "get", "s", "much", "some", "into", "no",
            "not", "never", "every", "all", "one", "out", "its", "his", "her", "their", "them", "he", "she", "they",
            "again", "know", "tell", "now", "still", "ever", "usually", "remind", "anything", "something", "too",
            "really", "very", "am", "as", "by", "than", "then", "also", "only", "back"}
    return {w[:5] for w in re.findall(r"[a-z]+", text.lower()) if w not in stop and len(w) > 1}


def build(seed: int = SEED) -> dict:
    rnd = random.Random(seed)
    items, questions, entities = [], [], []

    def when(day: int) -> str:
        return (START + timedelta(days=day)).isoformat() + "T12:00:00+00:00"

    def add(kind, text, about, day, importance=3, happens_at=None):
        items.append({"id": len(items) + 1, "kind": kind, "text": text, "cues": "", "importance": importance,
                      "happens_at": happens_at, "created_at": when(day), "about": about})
        return items[-1]["id"]

    def ask(gold, direct, para, today=TODAY):
        text = items[gold - 1]["text"]
        if content_words(para) & content_words(text):     # a paraphrase must share no content word: skip the pair
            return
        questions.append({"q": direct, "gold": [gold], "paraphrase": False, "today": today})
        questions.append({"q": para, "gold": [gold], "paraphrase": True, "today": today})

    names = rnd.sample(FIRST, len(FIRST))
    people = []
    for i, rel in enumerate(RELATIONS):
        if i >= len(names):
            break
        p = {"name": names[i], "type": "person", "relation": rel, "aliases": [f"my {rel}"] if rel not in (
            "friend", "colleague", "neighbour") else []}
        people.append(p)
        entities.append(p)
    for kind, name in PLACES:
        entities.append({"name": name, "type": "place", "relation": kind, "aliases": []})

    # facts about people: each person gets several, most get a job, a city, a pet or a diet
    for p in people:
        who = [{"name": p["name"], "type": "person", "relation": p["relation"], "role": "about"}]
        day = rnd.randint(0, 330)
        job, city = rnd.choice(JOBS), rnd.choice(CITIES)
        j = add("fact", f"{p['name']} works as {an(job)}.", who, day)
        c = add("fact", f"{p['name']} lives in {city}.", who, day + rnd.randint(0, 20))
        sport, wd = rnd.choice(SPORTS), rnd.choice(DAYS)
        s = add("fact", f"{p['name']} plays {sport} on {wd}s.", who, day + rnd.randint(0, 30), 2)
        pet = d = b = None
        if rnd.random() < 0.6:
            kind, pnames = rnd.choice(PETS)
            pet = add("fact", f"{p['name']} has {an(kind)} called {rnd.choice(pnames).rstrip('0123456789')}.", who,
                      day + rnd.randint(0, 40), 2)
        if rnd.random() < 0.6:
            d = add("fact", f"{p['name']} is {rnd.choice(DIETS)}.", who, day + rnd.randint(0, 40), 3)
        if rnd.random() < 0.7:
            bd = date(2027, rnd.randint(1, 12), rnd.randint(1, 28))
            b = add("fact", f"{p['name']}'s birthday is on {bd.day} {bd:%B}.", who, day + rnd.randint(0, 60), 3)
        for _ in range(rnd.randint(12, 22)):      # events in their life, the bulk of the store
            ed = rnd.randint(0, 360)
            ev = rnd.choice([f"{p['name']} moved flat within {city}", f"{p['name']} ran a half marathon",
                             f"{p['name']} had surgery on a knee", f"{p['name']} started a pottery class",
                             f"{p['name']} got a promotion", f"{p['name']} went camping in the hills",
                             f"{p['name']} bought a second-hand car", f"{p['name']} hosted a barbecue",
                             f"{p['name']} lost a phone on the tram", f"{p['name']} passed a driving test",
                             f"{p['name']} visited family abroad", f"{p['name']} painted the kitchen yellow"])
            dd = START + timedelta(days=ed)
            add("event", f"{ev} on {dd.day} {dd:%b} {dd.year}.", who, min(ed + 1, 364), rnd.randint(1, 3),
                dd.isoformat())
        if p["relation"] not in ("friend", "colleague", "neighbour"):
            r = p["relation"]
            ask(j, f"what does {p['name']} do for a living?", f"how does my {r} earn money?")
            ask(c, f"where does {p['name']} live?", f"which town is my {r} based in?")
            if pet:
                ask(pet, f"what's {p['name']}'s pet called?", f"does my {r} keep any animals?")
            if d:
                ask(d, f"what does {p['name']} eat or not eat?", f"what should I cook when my {r} visits?")
            if b:
                ask(b, f"when is {p['name']}'s birthday?", f"when should I buy my {r} a present?")
        elif rnd.random() < 0.25:                  # a friend is reached by name: direct questions only
            questions.append({"q": f"which evening is {p['name']}'s weekly game?", "gold": [s], "paraphrase": False,
                              "today": TODAY})

    # places, and what was done there
    for kind, name in PLACES:
        at = [{"name": name, "type": "place", "relation": kind, "role": "at"}]
        day = rnd.randint(0, 300)
        add("fact", f"{name} is {an(kind)} near the flat.", at, day, 2)
        opinion = add("opinion", f"Loved the {rnd.choice(['service', 'quiet corner', 'view', 'prices'])} at {name}.",
                      at, day + 5, 2)
        for _ in range(rnd.randint(2, 5)):
            ed = rnd.randint(0, 360)
            dd = START + timedelta(days=ed)
            friend = rnd.choice(people)
            add("event", f"Met {friend['name']} at {name} on {dd.day} {dd:%b} {dd.year}.",
                at + [{"name": friend["name"], "type": "person", "relation": friend["relation"], "role": "with"}],
                min(ed + 1, 364), 1, dd.isoformat())
        if rnd.random() < 0.4:
            questions.append({"q": f"what did I think of {name}?", "gold": [opinion], "paraphrase": False,
                              "today": TODAY})

    # who they are: likes, habits, how-tos
    me = [{"name": "", "type": "self", "relation": "", "role": "about"}]
    for kind, text, para, direct in SELF:
        g = add(kind, text, me, rnd.randint(0, 300), 4)
        ask(g, direct, para)
    for _ in range(520):                          # small everyday things they mentioned
        ed = rnd.randint(0, 362)
        dd = START + timedelta(days=ed)
        thing = rnd.choice(["had a headache", "tried a new ramen place", "watched a documentary about whales",
                            "repotted the basil", "fixed the bike's chain", "baked banana bread",
                            "slept badly", "cleaned the oven", "found a nice scarf at the market", "missed the bus",
                            "did a long video call with the team", "walked ten kilometres", "sorted out the taxes",
                            "bought new running shoes", "tried cold-water swimming", "made a curry from scratch"])
        add("event", f"{thing.capitalize()} on {dd.day} {dd:%b} {dd.year}.", me, min(ed + 1, 364), rnd.choice((1, 1, 2)),
            dd.isoformat())
    return {"seed": seed, "today": TODAY, "entities": entities, "items": items, "questions": questions}


CUE_SCHEMA = {"type": "object", "properties": {"cues": {"type": "array", "items": {
    "type": "object", "properties": {"id": {"type": "integer"}, "cues": {"type": "string"}},
    "required": ["id", "cues"], "additionalProperties": False}}}, "required": ["cues"], "additionalProperties": False}
def an(word: str) -> str:
    return ("an " if word[:1].lower() in "aeiou" else "a ") + word


def cue_prompt() -> str:
    """The learning step's own cue rule (novakit/brain/memory/reflect_prompts.py CUE_RULE), so the fixture measures its cues."""
    sys.path.insert(0, str(ROOT))
    from novakit.brain.memory.reflect_prompts import CUE_RULE
    return ("For each memory item below, give " + CUE_RULE.replace("{user}", "the person")
            + " Plain words separated by spaces.")


def write_cues(data: dict) -> float:
    """Cue words for every item, from the background model. Returns the cost in USD."""
    import isolated  # noqa: F401  (a temp Nova; the key is read the way Nova reads it)
    from isolated import bench_keys
    from novakit.brain.providers import wire
    from novakit.brain import providers
    import memory_bench
    keys = bench_keys()
    model = providers.background_model({})
    client, cost = keys.client, 0.0
    by_id = {i["id"]: i for i in data["items"]}
    batch = 60
    for k in range(0, len(data["items"]), batch):
        part = data["items"][k:k + batch]
        lines = "\n".join(json.dumps({"id": i["id"], "kind": i["kind"], "text": i["text"],
                                      "about": [a["relation"] or a["type"] for a in i["about"]]}) for i in part)
        resp = client.messages.create(model=model, max_tokens=8000, system=cue_prompt(),
                                      messages=[{"role": "user", "content": lines}],
                                      output_config={"effort": "low", "format": {"type": "json_schema",
                                                                                 "schema": CUE_SCHEMA}})
        cost += memory_bench.cost_of(model, memory_bench.usage_dict(resp.usage))
        text = next((b.text for b in resp.content if getattr(b, "type", "") == "text"), "")
        for c in wire.loads_json(text).get("cues", []):
            if c.get("id") in by_id:
                by_id[c["id"]]["cues"] = " ".join(str(c.get("cues") or "").split())[:300]
        print(f"cues {k + len(part)}/{len(data['items'])}, {cost:.4f} USD", flush=True)
    return cost


def main() -> int:
    sys.path.insert(0, str(ROOT / "bench"))
    data = build()
    cost = 0.0 if "--no-cues" in sys.argv else write_cues(data)
    OUT.write_text(json.dumps(data, indent=0, ensure_ascii=False))
    para = sum(q["paraphrase"] for q in data["questions"])
    print(f"wrote {OUT}: {len(data['items'])} items, {len(data['entities'])} entities, {len(data['questions'])} "
          f"questions ({para} paraphrases), cues {cost:.4f} USD")
    return 0


if __name__ == "__main__":
    sys.exit(main())
