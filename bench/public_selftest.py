"""Self-test for bench/public_tasks.py, without any model: for every task, in a headless Chrome,
  1. the check FAILS on the start page (with no answer and with a plausible wrong answer),
  2. the check PASSES on a correct final page and/or with a correct answer (worked out from the live truth),
  3. for answer checks, a plausible wrong answer FAILS on that same page.

  BENCH_PORT=9352 .venv/bin/python -I bench/public_selftest.py            # every task
  BENCH_PORT=9352 .venv/bin/python -I bench/public_selftest.py ecb holiday  # tasks whose name has these words
"""
import datetime as dt
import os
import re
import sys
import time
import traceback
import urllib.parse
from zoneinfo import ZoneInfo

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
os.environ.setdefault("BENCH_PORT", "9352")

import public_tasks as P  # noqa: E402
import web_bench  # noqa: E402

web_bench.PORT = int(os.environ["BENCH_PORT"])


def _wiki(title, host="en.wikipedia.org"):
    return f"https://{host}/wiki/" + urllib.parse.quote(title.replace(" ", "_"))


def _md(iso, year=False):
    d = dt.date.fromisoformat(iso[:10])
    return d.strftime("%B ") + str(d.day) + (f", {d.year}" if year else "")


def _first_global(cc):
    return min(h["date"] for h in P._next_holidays(cc) if h.get("global"))


def _book_url(title, categories):
    for c in categories:
        h = P._get(f"https://books.toscrape.com/catalogue/category/books/{c}/index.html")
        for href, t in re.findall(r'<h3><a href="([^"]+)" title="([^"]+)">', h):
            if P.html.unescape(t) == title:
                return "https://books.toscrape.com/catalogue/" + href.replace("../", "")
    raise RuntimeError("book not found")


def _five_star_winner():
    books = [b for c in ("poetry_23", "travel_2") for b in P._books_in(c) if b[2] == "Five"]
    low = min(b[1] for b in books)
    win = [b for b in books if b[1] == low][0][0]
    lose = [b for b in books if b[1] != low][0][0]
    return win, lose


def _hn_winner_url():
    items = [i for i in P._hn_top(10) if i]
    w = max(items, key=lambda i: i.get("descendants", 0))
    return w.get("url") or f"https://news.ycombinator.com/item?id={w['id']}"


def _warmer():
    t = P._temps("Lisbon", "Oslo")
    return max(t, key=t.get), min(t, key=t.get)


def _tokyo(shift_h=0):
    now = dt.datetime.now(ZoneInfo("Asia/Tokyo")) + dt.timedelta(hours=shift_h)
    return now.strftime("%I:%M %p").lstrip("0")


def _stars(full):
    return P._gh_stars(full)


def _more_stars():
    a, b = _stars("fastapi/fastapi"), _stars("pallets/flask")
    return ("fastapi/fastapi", "pallets/flask") if a >= b else ("pallets/flask", "fastapi/fastapi")


def _newer_pypi():
    up = {n: max(u["upload_time_iso_8601"] for u in P._pypi(n)["urls"]) for n in ("httpx", "requests")}
    return max(up, key=up.get), min(up, key=up.get)


def _on_this_day_good():
    f = P._json(f"https://en.wikipedia.org/api/rest_v1/feed/onthisday/all/{P._today_utc():%m/%d}")
    e = (f.get("selected") or f.get("events"))[0]
    return f"In {e['year']}, {e['text']}"


def _news_good():
    for d in (P._today_utc(), P._today_utc() - dt.timedelta(days=1)):
        news = P._json(f"https://en.wikipedia.org/api/rest_v1/feed/featured/{d:%Y/%m/%d}").get("news") or []
        if news:
            return "Here's one: " + re.sub(r"<[^>]+>", "", news[0]["story"])
    raise RuntimeError("no news in the feed")


def _holiday_race_answers():
    first = {cc: _first_global(cc) for cc in ("JP", "BR")}
    name = {"JP": "Japan", "BR": "Brazil"}
    win = min(first, key=first.get)
    lose = max(first, key=first.get)
    return (f"{name[win]} comes first, on {_md(first[win])}.",
            f"{name[lose]} comes first, on {_md(first[lose])}." if first[lose] != first[win] else "Neither, sorry.")


def _rich_latest_url():
    owner, name = P._rich_repo()
    return f"https://github.com/{owner}/{name}/releases/latest"


def _eol22():
    return next(c for c in P._json("https://endoflife.date/api/nodejs.json") if c["cycle"] == "22")["eol"]


def _tokyo_wrong():
    return f"It's {_tokyo(3)} in Tokyo."


def _table_people():
    top = P._table_top_due()[0]
    return f"{top[0]} {top[1]} owes you the most.", "Frank Bach owes you the most."


def _love_url():
    name = sorted(P._love_top_authors())[0]
    return "https://quotes.toscrape.com/author/" + re.sub(r"[^A-Za-z0-9]+", "-", name).strip("-") + "/"


def _love_wrong_url():
    return "https://quotes.toscrape.com/author/Jane-Austen/"


def _road():
    c = P._wiki_coords("Paris", "Lyon")
    (a, b), (x, y) = c["Paris"], c["Lyon"]
    return f"https://www.openstreetmap.org/directions?engine=fossgis_osrm_car&route={a}%2C{b}%3B{x}%2C{y}"


L = lambda f: f     # marks a value worked out at test time   # noqa: E731

SOLUTIONS = {
    "web-xkcd-newest": {"url": L(lambda: f"https://xkcd.com/{P._xkcd_latest()['num']}/"),
                        "wrong_url": "https://xkcd.com/2/"},
    "web-wiki-featured": {"url": L(lambda: _wiki(sorted(P._featured_titles())[0])),
                          "wrong_url": _wiki("Alan Turing")},
    "web-weather-now": {"answer": L(lambda: f"It's {round(P._temps('Lisbon')['Lisbon'])} degrees Celsius in Lisbon."),
                        "wrong": L(lambda: f"It's {round(P._temps('Lisbon')['Lisbon']) + 12} degrees in Lisbon.")},
    "web-hn-newest": {"url": "https://news.ycombinator.com/newest", "wrong_url": "https://news.ycombinator.com/front"},
    "web-pypi-version": {"answer": L(lambda: f"The latest requests version is {P._pypi('requests')['info']['version']}."),
                         "wrong": "The latest requests version is 2.0.0."},
    "web-tokyo-time": {"answer": L(lambda: f"It's {_tokyo()} in Tokyo right now."), "wrong": L(_tokyo_wrong)},
    "web-mdn-fetch": {"url": "https://developer.mozilla.org/en-US/docs/Web/API/Fetch_API",
                      "wrong_url": "https://developer.mozilla.org/en-US/docs/Web/API/XMLHttpRequest"},
    "web-py-datetime": {"url": "https://docs.python.org/3/library/datetime.html",
                        "wrong_url": "https://docs.python.org/3/library/time.html"},
    "web-go-split": {"url": "https://pkg.go.dev/strings#Split", "wrong_url": "https://pkg.go.dev/strings#Join"},
    "web-rust-vec": {"url": "https://doc.rust-lang.org/std/vec/struct.Vec.html",
                     "wrong_url": "https://doc.rust-lang.org/std/vec/index.html"},
    "web-wiktionary-word": {"url": "https://en.wiktionary.org/wiki/ephemeral",
                            "wrong_url": "https://en.wiktionary.org/wiki/eternal"},
    "web-travel-count": {"answer": L(lambda: f"There are {P._books_count('travel_2')} books in Travel."),
                         "wrong": "There are 20 books in Travel."},
    "web-eiffel-map": {"url": L(lambda: "https://www.openstreetmap.org/#map=17/%.5f/%.5f" % P._wiki_coords("Eiffel Tower")["Eiffel Tower"]),
                       "wrong_url": "https://www.openstreetmap.org/#map=17/48.86061/2.33764"},
    "web-simple-wiki": {"url": "https://simple.wikipedia.org/wiki/Photosynthesis",
                        "wrong_url": "https://en.wikipedia.org/wiki/Photosynthesis"},
    "web-gutenberg-book": {"url": "https://www.gutenberg.org/ebooks/84", "wrong_url": "https://www.gutenberg.org/ebooks/1342"},
    "web-quotes-tag": {"url": "https://quotes.toscrape.com/tag/inspirational/",
                       "wrong_url": "https://quotes.toscrape.com/tag/life/"},

    "web-wiki-news": {"answer": L(_news_good), "wrong": "A local team won a football match on Sunday."},
    "web-on-this-day": {"answer": L(_on_this_day_good), "wrong": "In 1999, a big concert happened in Paris."},
    "web-gh-release": {"answer": L(lambda: f"The latest uv release is {P._gh_latest_tag('astral-sh/uv')}."),
                       "wrong": "The latest uv release is 0.1.0."},
    "web-node-eol": {"answer": L(lambda: f"Node.js 22 gets security support until {_md(_eol22(), True)}."),
                     "wrong": L(lambda: f"Until {_md(_eol22())}, {int(_eol22()[:4]) - 1}.")},
    "web-ecb-usd": {"answer": L(lambda: f"One euro is {P._ecb_rates()['USD']} US dollars."),
                    "wrong": "One euro is 1.25 US dollars."},
    "web-holiday-de": {"answer": L(lambda: f"The next one is on {_md(_first_global('DE'))}."),
                       "wrong": "The next one is on February 14."},
    "web-wiki-french": {"url": _wiki("Photosynthèse", "fr.wikipedia.org"),
                        "wrong_url": _wiki("Chlorophylle", "fr.wikipedia.org")},
    "web-gh-stars": {"answer": L(lambda: f"About {_stars('pallets/flask') / 1000:.1f}k stars."),
                     "wrong": "About 12 thousand stars."},
    "web-django-python": {"answer": L(lambda: "It needs Python " + re.search(r"\d+\.\d+", P._pypi("django")["info"]["requires_python"]).group(0) + " or newer."),
                          "wrong": "It needs Python 3.6 or newer."},
    "web-py-match": {"answer": "It was added in Python 3.10.", "wrong": "It was added in Python 3.8."},
    "web-ask-hn": {"url": L(lambda: f"https://news.ycombinator.com/item?id={P._json('https://hacker-news.firebaseio.com/v0/askstories.json')[0]}"),
                   "wrong_url": "https://news.ycombinator.com/item?id=1"},
    "web-attic-stock": {"answer": L(lambda: "We have " + re.search(r"In stock \((\d+) available\)", P._get(
        "https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html")).group(1) + " copies."),
                        "wrong": "We have 3 copies."},
    "web-crate-version": {"answer": L(lambda: "serde " + P._json("https://crates.io/api/v1/crates/serde", ua="bench-client/1.0")["crate"]["max_stable_version"]),
                          "wrong": "serde 1.0.0"},
    "web-table-due": {"answer": L(lambda: _table_people()[0]), "wrong": L(lambda: _table_people()[1])},
    "web-austen-born": {"answer": "She was born in Steventon Rectory, Hampshire.", "wrong": "She was born in Bath, England."},
    "web-arxiv-paper": {"url": L(lambda: f"https://arxiv.org/abs/{P._arxiv_attention()[0]}"),
                        "wrong_url": "https://arxiv.org/abs/1810.04805"},
    "web-more-stars": {"url": L(lambda: "https://github.com/" + _more_stars()[0]),
                       "wrong_url": L(lambda: "https://github.com/" + _more_stars()[1])},
    "web-lodash-license": {"url": "https://github.com/lodash/lodash/blob/HEAD/LICENSE",
                           "wrong_url": "https://github.com/lodash/lodash/blob/HEAD/README.md"},
    "web-jupiter-moons": {"answer": L(lambda: "Jupiter has " + re.search(r"(\d+)\s+(?:known|confirmed)?\s*moons", P._json(
        "https://en.wikipedia.org/api/rest_v1/page/summary/Moons_of_Jupiter")["extract"]).group(1) + " known moons."),
                          "wrong": "Jupiter has 79 known moons."},
    "web-pancakes": {"url": "https://en.wikibooks.org/wiki/Cookbook:Pancake",
                     "wrong_url": "https://en.wikibooks.org/wiki/Cookbook:Waffle"},
    "web-first-published": {"answer": "It was first published in 1958.", "wrong": "It was first published in 1975."},
    "web-isbn-book": {"answer": L(lambda: "It's {} by {}.".format(*P._isbn_book())), "wrong": "It's Matilda by Roald Dahl."},
    "web-gutenberg-top": {"answer": L(lambda: "It's " + P.html.unescape(re.search(r'<li><a href="/ebooks/\d+">(.*?)</a>', P._get(
        "https://www.gutenberg.org/browse/scores/top").split("Top 100 EBooks last 30 days", 1)[1]).group(1)).rsplit(" by ", 1)[0]),
                          "wrong": "It's Moby Dick."},
    "web-xkcd-wiki": {"url": L(lambda: "https://en.wikipedia.org/w/index.php?fulltext=1&search=" + urllib.parse.quote(P._xkcd_latest()["title"])),
                      "wrong_url": "https://en.wikipedia.org/w/index.php?fulltext=1&search=xkcd"},

    "web-warmer-city": {"url": L(lambda: "https://wttr.in/" + _warmer()[0]), "wrong_url": L(lambda: "https://wttr.in/" + _warmer()[1])},
    "web-hn-most-comments": {"url": L(_hn_winner_url), "wrong_url": "https://example.com/"},
    "web-node-lts-docs": {"url": L(lambda: f"https://nodejs.org/docs/latest-v{P._node_lts_major()}.x/api/"),
                          "wrong_url": "https://nodejs.org/docs/latest-v18.x/api/"},
    "web-road-distance": {"url": L(_road), "answer": L(lambda: f"It's about {round(P._paris_lyon_km())} km by car."),
                          "wrong": "It's about 200 km by car."},
    "web-yen-quote": {"answer": L(lambda: f"That's about {round(250 * P._ecb_rates()['JPY']):,} yen."),
                      "wrong": L(lambda: f"That's about {round(200 * P._ecb_rates()['JPY']):,} yen.")},
    "web-rich-release": {"url": L(_rich_latest_url), "wrong_url": L(lambda: _rich_latest_url().replace("/latest", ""))},
    "web-holiday-race": {"answer": L(lambda: _holiday_race_answers()[0]), "wrong": L(lambda: _holiday_race_answers()[1])},
    "web-newer-release": {"url": L(lambda: f"https://pypi.org/project/{_newer_pypi()[0]}/#history"),
                          "wrong_url": L(lambda: f"https://pypi.org/project/{_newer_pypi()[1]}/#history")},
    "web-serde-stars": {"answer": L(lambda: f"It has about {_stars('serde-rs/serde'):,} stars."),
                        "wrong": "It has about 900 stars."},
    "web-five-star-cheap": {"url": L(lambda: _book_url(_five_star_winner()[0], ("poetry_23", "travel_2"))),
                            "wrong_url": L(lambda: _book_url(_five_star_winner()[1], ("poetry_23", "travel_2")))},
    "web-paper-author": {"url": L(lambda: _wiki(P._arxiv_attention()[1][0])), "wrong_url": _wiki("Attention Is All You Need")},
    "web-author-gutenberg": {"url": "https://www.gutenberg.org/ebooks/author/30",
                             "wrong_url": "https://www.gutenberg.org/ebooks/author/68"},
    "web-fuji-map": {"url": L(lambda: "https://www.openstreetmap.org/#map=12/%.4f/%.4f" % P._wiki_coords("Mount Fuji")["Mount Fuji"]),
                     "wrong_url": "https://www.openstreetmap.org/#map=12/35.6812/139.7671"},
    "web-oscar-director": {"url": L(lambda: _wiki(P._oscar_directors()[0])), "wrong_url": _wiki("Christopher Nolan")},
    "web-nobel-birthplace": {"url": L(lambda: _wiki(P._nobel_2016()[0][0])),
                             "answer": L(lambda: f"Born in {P._nobel_2016()[0][1]}, Minnesota."),
                             "wrong": "Born in Hibbing, Minnesota."},
    "web-love-author": {"url": L(_love_url), "wrong_url": L(_love_wrong_url)},
}


def _val(v):
    return v() if callable(v) else v


def _check(task, cdp, answer):
    c = task["check"]
    if callable(c):
        return bool(c(cdp, answer))
    return cdp.js(f"!!({c})") == "true"


def main():
    want = sys.argv[1:]
    tasks = [t for t in P.TASKS if not want or any(w in t["name"] for w in want)]
    missing = [t["name"] for t in tasks if t["name"] not in SOLUTIONS]
    if missing:
        raise SystemExit(f"no solution for {missing}")
    proc, prof = web_bench.start_chrome()
    bad = []
    try:
        cdp = web_bench.CDP(web_bench.PORT)
        cdp.call("Page.enable")
        for t in tasks:
            sol, errs, t0 = SOLUTIONS[t["name"]], [], time.time()
            try:
                cdp.goto(t["url"], settle=1.5)
                if _check(t, cdp, ""):
                    errs.append("passes on the start page with no answer")
                wrong = _val(sol.get("wrong", ""))
                if wrong and _check(t, cdp, wrong):
                    errs.append("passes on the start page with a wrong answer")
                if "wrong_do" in sol:
                    cdp.js(sol["wrong_do"])
                    time.sleep(3)
                    if _check(t, cdp, ""):
                        errs.append("passes after the wrong action")
                    cdp.goto(t["url"], settle=1.0)
                if "wrong_url" in sol:
                    cdp.goto(_val(sol["wrong_url"]), settle=2.0)
                    if _check(t, cdp, _val(sol.get("answer", ""))):
                        errs.append("passes on a wrong page")
                    cdp.goto(t["url"], settle=1.0)
                if "url" in sol:
                    cdp.goto(_val(sol["url"]), settle=2.5)
                if "do" in sol:
                    cdp.js(sol["do"])
                    time.sleep(3)
                good = _val(sol.get("answer", ""))
                if not _check(t, cdp, good):
                    errs.append(f"FAILS on the solution (page {web_bench.urllib.parse.unquote(cdp.js('location.href'))[:90]}, "
                                f"answer {good[:80]!r})")
                if wrong and _check(t, cdp, wrong):
                    errs.append("passes on the solution page with a wrong answer")
            except Exception as e:
                errs.append(f"crashed: {e!r}")
                traceback.print_exc(limit=2)
            dt_s = time.time() - t0
            print(f"{'ok  ' if not errs else 'BAD '} {t['name']:24} {t['level']:6} {dt_s:5.1f}s"
                  + ("" if not errs else "  " + " | ".join(errs)), flush=True)
            if errs:
                bad.append(t["name"])
    finally:
        proc.terminate()
        web_bench.shutil.rmtree(prof, ignore_errors=True)
    print(f"\n{len(tasks) - len(bad)}/{len(tasks)} tasks pass the self-test" + (f"; bad: {bad}" if bad else ""))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main())
