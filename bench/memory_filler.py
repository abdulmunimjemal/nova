"""Everyday filler conversations for the long tier of the memory bench: a word's meaning, a timer, a conversion, a fact,
a film, a route. Free of personal facts, so they only add the noise a real half year of talk has. Drawn by seed.

Each conversation is two exchanges (a question and an answer, then a short thanks), written into the store without a
model call and learned from the real way.
"""
from __future__ import annotations

import random

WORDS = [
    ("ephemeral", "lasting a very short time"), ("ubiquitous", "found everywhere"), ("laconic", "using very few words"),
    ("sonder", "the feeling that every passer-by has a life as full as yours"), ("petrichor", "the smell of rain on dry "
     "ground"), ("serendipity", "finding something good by chance"), ("quixotic", "idealistic to the point of being "
     "impractical"), ("mellifluous", "sweet and smooth to hear"), ("obfuscate", "to make something unclear on purpose"),
    ("pragmatic", "dealing with things in a practical way"), ("ennui", "a dull, listless boredom"), ("halcyon", "calm "
     "and peaceful, usually about the past"), ("gregarious", "fond of company"), ("esoteric", "understood by only a "
     "few"), ("candor", "openness and honesty"), ("lethargic", "slow and without energy"), ("ineffable", "too great to "
     "be put into words"), ("verbose", "using more words than needed"), ("zeitgeist", "the spirit of a time"),
    ("juxtapose", "to place side by side to compare"), ("benevolent", "kind and meaning well"), ("cacophony", "a harsh "
     "mix of sounds"), ("hubris", "too much pride"), ("nostalgia", "a fond longing for the past"), ("paradigm", "a "
     "typical model or pattern"),
]
TIMERS = [("pasta", 10), ("eggs", 7), ("the laundry", 45), ("the oven", 25), ("a nap", 20), ("tea", 4), ("bread", 35),
          ("the rice", 15), ("a workout break", 5), ("the parking meter", 55), ("a meeting", 30), ("the pizza", 12),
          ("the bath", 15), ("stretching", 8), ("the soup", 40)]
FACTS = [
    ("how far away is the moon?", "About 384,000 kilometres on average."),
    ("why is the sky blue?", "Air scatters blue light more than red, so blue reaches your eyes from all over the sky."),
    ("how many bones are in the human body?", "An adult has 206."),
    ("what's the tallest mountain in Africa?", "Kilimanjaro, at about 5,895 metres."),
    ("how long does light from the sun take to reach us?", "About eight minutes and twenty seconds."),
    ("what's the biggest ocean?", "The Pacific."),
    ("who painted the Starry Night?", "Vincent van Gogh, in 1889."),
    ("how hot is the surface of the sun?", "About 5,500 degrees Celsius."),
    ("what's the speed of sound?", "About 343 metres a second in air at room temperature."),
    ("how many hearts does an octopus have?", "Three."),
    ("what's the longest river in the world?", "The Nile, by most counts, with the Amazon close behind."),
    ("why do cats purr?", "Mostly when content, but also to calm themselves; the reason is still debated."),
    ("how old is the universe?", "About 13.8 billion years."),
    ("what's the smallest country?", "Vatican City."),
    ("how deep is the Mariana Trench?", "About 11,000 metres at its deepest."),
    ("what's the capital of Canada?", "Ottawa."),
    ("how many keys does a piano have?", "88."),
    ("why do leaves change colour in autumn?", "The green chlorophyll breaks down and the yellows and reds show."),
    ("what's the boiling point of water at the top of Everest?", "About 70 degrees Celsius."),
    ("how many moons does Mars have?", "Two, Phobos and Deimos."),
    ("who wrote Pride and Prejudice?", "Jane Austen."),
    ("how fast does a cheetah run?", "Up to about 110 kilometres an hour, in short bursts."),
    ("what's the hardest natural material?", "Diamond."),
    ("how long is a marathon?", "42.195 kilometres."),
    ("why is the sea salty?", "Rivers carry minerals from rocks into it, and evaporation leaves the salt behind."),
    ("what's the most spoken language?", "English counting second-language speakers, Mandarin by native speakers."),
    ("how many time zones are there?", "About 38 in use, though the basic grid is 24."),
    ("what's a light year?", "The distance light travels in a year, about 9.5 trillion kilometres."),
    ("who invented the telephone?", "Alexander Graham Bell is credited, in 1876."),
    ("how many players are on a football team?", "Eleven on the pitch per side."),
]
CONVERSIONS = [
    ("how many cups in a litre?", "About four and a quarter US cups."), ("what's 30 degrees Celsius in Fahrenheit?",
     "86 degrees."), ("how many grams in a pound?", "About 454."), ("how many kilometres is 10 miles?", "About 16."),
    ("how many ounces in a cup?", "Eight fluid ounces."), ("what's 180 Celsius in Fahrenheit for baking?", "About "
     "356, so 350 on most ovens."), ("how many tablespoons in a quarter cup?", "Four."), ("how many feet in a metre?",
     "About 3.28."), ("what's 5 feet 10 in centimetres?", "About 178."), ("how many millilitres in a teaspoon?",
     "Five."), ("how many seconds in a day?", "86,400."), ("what's 100 kilometres an hour in miles?", "About 62."),
    ("how many square feet in a square metre?", "About 10.8."), ("how many litres in a gallon?", "About 3.8 for a US "
     "gallon."), ("what's minus 40 in Fahrenheit?", "Also minus 40; it is where the two scales meet."),
]
MATHS = [("what's 15 percent of 80?", "12."), ("what's 17 times 23?", "391."), ("what's the square root of 144?",
         "12."), ("what's 1,200 divided by 16?", "75."), ("what's a 20 percent tip on 46?", "9.20."),
         ("what's 2 to the power of 10?", "1,024."), ("what's 7 percent of 250?", "17.50."), ("what's 365 times 24?",
         "8,760."), ("what's half of 3 and three quarters?", "One and seven eighths."), ("what's 999 plus 1,001?",
         "2,000.")]
SPELLING = ["necessary", "rhythm", "accommodate", "conscientious", "definitely", "separate", "occurrence", "embarrass",
            "millennium", "questionnaire"]
FILMS = [("a good sci-fi film", "Arrival", "Moon"), ("a funny film", "Paddington 2", "The Grand Budapest Hotel"),
         ("a classic thriller", "Rear Window", "North by Northwest"), ("an animated film", "Spirited Away",
         "Ratatouille"), ("a heist film", "Ocean's Eleven", "Inside Man"), ("a good documentary", "My Octopus "
         "Teacher", "Free Solo"), ("a feel-good film", "The Intouchables", "Little Miss Sunshine"), ("a mystery "
         "film", "Knives Out", "Gosford Park"), ("an old western", "Rio Bravo", "Shane"), ("a space film", "Apollo 13",
         "Interstellar"), ("a musical", "Singin' in the Rain", "La La Land"), ("a short film to watch in a break",
         "Paperman", "Piper")]
ROUTES = [("London to Rome", "about two and a half hours"), ("Paris to Amsterdam by train", "about three and a "
          "quarter hours"), ("Madrid to Barcelona by train", "about two and a half hours"), ("New York to Boston by "
          "car", "about four hours"), ("Tokyo to Kyoto by bullet train", "about two hours fifteen"), ("Vienna to "
          "Prague by train", "about four hours"), ("Sydney to Melbourne by plane", "about an hour and a half"),
          ("Edinburgh to Glasgow by train", "under an hour"), ("Berlin to Hamburg by train", "under two hours"),
          ("Lisbon to Seville by car", "about four and a half hours")]
RECIPES = [("how long do I boil an egg for a runny yolk?", "About six minutes from boiling water."),
           ("how do I cook rice so it isn't mushy?", "Rinse it, use a bit less water than you think, simmer covered, "
            "then let it rest ten minutes."),
           ("how do I make roast potatoes crispy?", "Parboil, rough them up in the pan, then roast in hot oil."),
           ("how long do I roast carrots?", "About 25 to 30 minutes at 200 degrees."),
           ("how do I make a simple lentil soup?", "Soften onion and garlic, add red lentils, stock and cumin, simmer "
            "20 minutes."),
           ("how do I keep avocados from going brown?", "Lemon juice and cling film pressed onto the surface."),
           ("how do I make popcorn on the stove?", "A little oil, a lid, medium-high heat, shake until the popping "
            "slows."),
           ("how long does pasta keep in the fridge?", "Three to five days, covered."),
           ("how do I toast pine nuts?", "Dry pan, medium heat, keep them moving, a few minutes."),
           ("what's a quick tomato sauce?", "Garlic in olive oil, a tin of tomatoes, salt, simmer 15 minutes.")]
THANKS = [("thanks", "Any time."), ("cool, thanks", "Sure."), ("perfect", "Glad that helps."), ("got it", "Great."),
          ("nice, thank you", "You're welcome."), ("ok great", "Happy to help.")]


def pool() -> list[list[tuple[str, str]]]:
    """Every filler conversation: a list of (person, Nova) line pairs."""
    out: list[list[tuple[str, str]]] = []
    for i, (w, m) in enumerate(WORDS):
        out.append([(f"what does {w} mean?", f"{w.capitalize()} means {m}."), THANKS[i % len(THANKS)]])
    for i, (what, n) in enumerate(TIMERS):
        out.append([(f"set a timer for {n} minutes for {what}", f"Timer set for {n} minutes."), THANKS[i % len(THANKS)]])
    for i, (q, a) in enumerate(FACTS + CONVERSIONS + MATHS + RECIPES):
        out.append([(q, a), THANKS[(i + 2) % len(THANKS)]])
    for w in SPELLING:
        out.append([(f"how do you spell {w}?", " ".join(w.upper())), ("thanks", "Any time.")])
    for kind, first, second in FILMS:
        out.append([(f"recommend {kind} for tonight", f"Try {first}."), ("seen it, another one?", f"Then {second}.")])
    for route, how in ROUTES:
        out.append([(f"how long does it take to get from {route}?", f"{how.capitalize()}."), ("ok thanks", "Sure.")])
    return out


def draw(seed: str, count: int) -> list[list[tuple[str, str]]]:
    """count different conversations, the same ones for the same seed."""
    p = pool()
    return random.Random(seed).sample(p, min(count, len(p)))
