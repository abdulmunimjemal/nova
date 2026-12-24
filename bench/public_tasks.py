"""Public web tasks for the Nova web bench: what a personal assistant does for different people across a day, on real
public sites, from one-click lookups to multi-site research. Every check reads the truth live from the source (an API or
the site itself) when it runs, so a wrong page or a wrong answer fails and the start page never passes.

Each task is a dict:
  name     "web-<short>"
  surface  "web"
  persona  engineer | teacher | shopowner | student | parent | manager | anyone
  when     morning | midday | afternoon | evening | night
  level    basic | medium | hard
  url      start page
  say      the request as a person would say it
  check    JS (truthy = pass) or check(cdp, answer) -> bool; cdp.js(expr) evaluates JS in the page
  rounds   most model rounds (basic 6, medium 10, hard 16)

Run them with web_bench:  web_bench.main(as_bench_tuples(TASKS), out_json)
Self-test without a model: bench/public_selftest.py
"""
import datetime as _dt
import html
import json
import os
import re
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from zoneinfo import ZoneInfo

UA = "curl/8.4.0"
_CACHE = {}
_LOCK = threading.Lock()
_LAST = {}          # host -> time of the last request, to stay polite


def _get(url, ua=UA, cache=True, gap=1.0):
    """GET a URL as text, cached for this run, at most one request per `gap` seconds per host."""
    if cache and url in _CACHE:
        return _CACHE[url]
    host = urllib.parse.urlparse(url).netloc
    with _LOCK:
        wait = gap - (time.time() - _LAST.get(host, 0))
        if wait > 0:
            time.sleep(wait)
        _LAST[host] = time.time()
    if ua == UA and re.search(r"(wikipedia|wikidata|wikimedia)\.org$", host):
        ua = "bench-client/1.0 (low-volume benchmark checks)"      # Wikimedia throttles bare tool agents
    req = urllib.request.Request(url, headers={"User-Agent": ua, "Accept": "application/json, text/html, */*"})
    for attempt in range(3):
        try:
            text = urllib.request.urlopen(req, timeout=25).read().decode("utf-8", "replace")
            break
        except urllib.error.HTTPError as e:
            if e.code not in (429, 503) or attempt == 2:
                raise
            ra = e.headers.get("Retry-After") or ""
            time.sleep(min(float(ra) if ra.isdigit() else 5.0, 15.0))
    if cache:
        _CACHE[url] = text
    return text


def _json(url, **k):
    return json.loads(_get(url, **k))


# ---------------------------------------------------------------- reading the spoken answer
_UNITS = {w: i for i, w in enumerate("zero one two three four five six seven eight nine ten eleven twelve thirteen "
                                     "fourteen fifteen sixteen seventeen eighteen nineteen".split())}
_TENS = {w: 10 * (i + 2) for i, w in enumerate("twenty thirty forty fifty sixty seventy eighty ninety".split())}
_ORD = {"first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5, "sixth": 6, "seventh": 7, "eighth": 8,
        "ninth": 9, "tenth": 10, "eleventh": 11, "twelfth": 12, "thirteenth": 13, "fourteenth": 14, "fifteenth": 15,
        "sixteenth": 16, "seventeenth": 17, "eighteenth": 18, "nineteenth": 19, "twentieth": 20, "thirtieth": 30}
_SCALE = {"hundred": 100, "thousand": 1000, "million": 1_000_000}


def _spoken_to_digits(text):
    """'one hundred and fifteen' -> '115', 'twenty-fifth' -> '25th', '3 point 10' -> '3.10'. Digits stay as they are."""
    digit = {"zero": "0", "oh": "0", "one": "1", "two": "2", "three": "3", "four": "4", "five": "5", "six": "6",
             "seven": "7", "eight": "8", "nine": "9"}
    # "one point zero six nine zero": the digits after "point" are read one by one
    text = re.sub(r"\bpoint((?:[\s-]+(?:zero|oh|one|two|three|four|five|six|seven|eight|nine)\b)+)",
                  lambda m: "point " + "".join(digit[w] for w in re.findall(r"[a-z]+", m.group(1).lower())), text,
                  flags=re.I)
    toks = re.findall(r"[A-Za-z]+|[^A-Za-z]", text)
    out, pending = [], []
    total = cur = 0
    inrun = False

    def flush(ordinal=False):
        nonlocal total, cur, inrun
        if inrun:
            out.append(str(total + cur) + ("th" if ordinal else ""))
        total = cur = 0
        inrun = False

    for t in toks:
        w = t.lower()
        isnum = w in _UNITS or w in _TENS or (w in _SCALE and inrun) or (w in _ORD and (inrun or w != "second"))
        if isnum and inrun:
            v = _UNITS.get(w, _ORD.get(w, _TENS.get(w)))
            low = cur % 100
            # "one and two", "twenty thirty": a new number starts, not a longer one
            if v is not None and low and not (w not in _TENS and low % 10 == 0 and low >= 20 and v < 10):
                flush()
                out.extend(pending)
                pending = []
        if isnum:
            pending = []                        # joiners inside a number are dropped
            if w in _UNITS:
                cur += _UNITS[w]
            elif w in _TENS:
                cur += _TENS[w]
            elif w in _ORD:
                cur += _ORD[w]
                inrun = True
                flush(ordinal=True)
                continue
            elif w == "hundred":
                cur = max(cur, 1) * 100
            else:
                total += max(cur, 1) * _SCALE[w]
                cur = 0
            inrun = True
        elif inrun and (t in (" ", "-") or w == "and"):
            pending.append(t)
        else:
            flush()
            out.extend(pending)
            pending = []
            out.append(t)
    flush()
    out.extend(pending)
    s = "".join(out)
    for _ in range(3):
        s = re.sub(r"(\d+)\s+point\s+(\d+)", r"\1.\2", s, flags=re.I)
    return s


def _numbers(text):
    """Every number said in the text, with 70.2k / 70 thousand / 1.2 million / 41,500 understood."""
    s = _spoken_to_digits(text or "")
    found = []
    for m in re.finditer(r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(k\b|thousand|million|m\b)?", s, re.I):
        v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        mult = (m.group(3) or "").lower()
        if mult in ("k", "thousand"):
            v *= 1000
        elif mult in ("million", "m"):
            v *= 1_000_000
        found.append(v)
    return found


def _says_number(answer, truth, rel=0.0, absol=0.0):
    tol = max(abs(truth) * rel, absol)
    return any(abs(n - truth) <= tol + 1e-9 for n in _numbers(answer))


def _norm_version(v):
    v = v.strip().lstrip("vV")
    while re.search(r"\.0$", v) and v.count(".") > 1:
        v = v[:-2]
    return v


def _says_version(answer, version):
    s = _spoken_to_digits(answer or "")
    said = {_norm_version(x) for x in re.findall(r"(?<![\d.])v?\d+(?:\.\d+)+", s)}
    want = _norm_version(version)
    return want in said or (want.endswith(".0") and want[:-2] in said)


_MONTHS = ["january", "february", "march", "april", "may", "june", "july", "august", "september", "october",
           "november", "december"]


def _says_date(answer, iso, need_year=False):
    """The answer names this date: 'December 25', '25 December', 'Dec 25th', '2026-12-25', '12/25'..."""
    d = _dt.date.fromisoformat(iso[:10])
    s = _spoken_to_digits(answer or "").lower()
    if iso[:10] in s:
        return True
    mon = _MONTHS[d.month - 1]
    m = f"(?:{mon}|{mon[:3]}\\.?)"
    day = f"0?{d.day}(?:st|nd|rd|th)?"
    pats = [rf"\b{m}\s+{day}\b", rf"\b{day}\s+(?:of\s+)?{m}\b",
            rf"\b0?{d.month}/0?{d.day}\b", rf"\b0?{d.day}/0?{d.month}\b"]
    hit = [p for p in pats if re.search(p, s)]
    if not hit:
        return False
    if need_year:
        return str(d.year) in s
    years = set(re.findall(r"\b(20\d\d)\b", s))
    return not years or str(d.year) in years


def _words(text):
    return {w for w in re.findall(r"[a-z0-9]+", html.unescape(text or "").lower()) if len(w) >= 4}


def _has_word(answer, word):
    return re.search(r"\b" + re.escape(word.lower()) + r"\b", (answer or "").lower()) is not None


# ---------------------------------------------------------------- reading the page
def _href(cdp):
    return urllib.parse.unquote(cdp.js("location.href"))


def _host(cdp):
    return cdp.js("location.host").lower()


def _wiki_title(cdp, host="en.wikipedia.org"):
    """The article shown (namespace 0, redirects followed), or '' when this is not an article on `host`."""
    h = _host(cdp).replace(".m.wikipedia", ".wikipedia")
    if h != host:
        return ""
    info = json.loads(cdp.js("JSON.stringify(window.mw && mw.config ? [mw.config.get('wgNamespaceNumber'), "
                             "mw.config.get('wgPageName')] : [null, null])"))
    if info[0] is None:
        path = urllib.parse.unquote(cdp.js("location.pathname"))
        return path[6:] if path.startswith("/wiki/") and ":" not in path[6:] else ""
    return info[1] if info[0] == 0 else ""


def _same_title(a, b):
    a, b = a.replace(" ", "_"), b.replace(" ", "_")
    return bool(a) and a[:1].upper() + a[1:] == b[:1].upper() + b[1:]


def _osm_shows(cdp, lat, lon, names, tol=0.05):
    """An OpenStreetMap page that shows this place: the map centred on it, its object page, or a search for it."""
    href = _href(cdp)
    if "openstreetmap.org" not in _host(cdp):
        return False
    m = re.search(r"map=(\d+)/(-?[\d.]+)/(-?[\d.]+)", href)
    if m and int(m.group(1)) >= 9 and abs(float(m.group(2)) - lat) < tol and abs(float(m.group(3)) - lon) < tol:
        return True
    low = (href + " " + cdp.js("document.title")).lower().replace("+", " ")
    path = cdp.js("location.pathname")
    if re.match(r"^/(node|way|relation)/\d+", path) or path.startswith("/search"):
        return any(n in low for n in names)
    return False


def _gh_api(path):
    """GitHub's REST API, unauthenticated (60 calls an hour per address) unless BENCH_GITHUB_TOKEN is set."""
    url = "https://api.github.com/" + path.lstrip("/")
    tok = os.environ.get("BENCH_GITHUB_TOKEN")
    if not tok:
        return _json(url)
    if url not in _CACHE:
        req = urllib.request.Request(url, headers={"User-Agent": UA, "Authorization": "Bearer " + tok})
        _CACHE[url] = urllib.request.urlopen(req, timeout=25).read().decode()
    return json.loads(_CACHE[url])


def _gh_stars(full):
    """Stars of a repo: the API, or the repo page itself when the API's hourly limit is used up."""
    try:
        return _gh_api(f"repos/{full}")["stargazers_count"]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
    return int(re.search(r'"stargazerCount":(\d+)', _get(f"https://github.com/{full}")).group(1))


def _gh_latest_tag(full):
    """Tag of a repo's latest release: the API, or where github.com/<repo>/releases/latest leads."""
    try:
        return _gh_api(f"repos/{full}/releases/latest")["tag_name"]
    except urllib.error.HTTPError as e:
        if e.code not in (403, 429):
            raise
    key = f"latest-tag:{full}"
    if key not in _CACHE:
        req = urllib.request.Request(f"https://github.com/{full}/releases/latest", headers={"User-Agent": UA})
        final = urllib.request.urlopen(req, timeout=25).geturl()
        _CACHE[key] = urllib.parse.unquote(final.split("/releases/tag/", 1)[1])
    return _CACHE[key]


def _today_utc():
    return _dt.datetime.now(_dt.timezone.utc).date()


# ---------------------------------------------------------------- truths
def _xkcd_latest():
    return _json("https://xkcd.com/info.0.json")


def _featured_titles():
    titles = set()
    now = _dt.datetime.now(_dt.timezone.utc)
    for d in {now.date(), (now - _dt.timedelta(hours=1)).date()}:
        tfa = _json(f"https://en.wikipedia.org/api/rest_v1/feed/featured/{d:%Y/%m/%d}").get("tfa") or {}
        if tfa.get("titles"):
            titles.add(tfa["titles"]["canonical"])
    return titles


def _pypi(name):
    return _json(f"https://pypi.org/pypi/{name}/json")


def _books_in(category_path):
    """(title, price, stars) for every book in a books.toscrape.com category, all pages."""
    base = f"https://books.toscrape.com/catalogue/category/books/{category_path}/"
    out, page = [], "index.html"
    while page:
        h = _get(base + page)
        out += [(html.unescape(t), float(p), s) for s, t, p in re.findall(
            r'star-rating (\w+)".*?<h3><a href="[^"]+" title="([^"]+)">.*?<p class="price_color">\D*([\d.]+)</p>', h, re.S)]
        nxt = re.search(r'<li class="next"><a href="([^"]+)"', h)
        page = nxt.group(1) if nxt else ""
    return out


def _books_count(category_path):
    h = _get(f"https://books.toscrape.com/catalogue/category/books/{category_path}/index.html")
    return int(re.search(r"<strong>(\d+)</strong> results", h).group(1))


def _product_title(cdp):
    return cdp.js("(document.querySelector('.product_main h1') || {}).innerText || ''").strip()


def _wiki_coords(*titles):
    q = _json("https://en.wikipedia.org/w/api.php?action=query&prop=coordinates&redirects=1&format=json&titles="
              + urllib.parse.quote("|".join(titles)))
    out = {}
    for p in q["query"]["pages"].values():
        c = (p.get("coordinates") or [{}])[0]
        out[p["title"]] = (c.get("lat"), c.get("lon"))
    return out


_CITIES = {"Lisbon": (38.7223, -9.1393), "Oslo": (59.9139, 10.7522), "Dubai": (25.2048, 55.2708)}


def _temps(*cities):
    lat = ",".join(str(_CITIES[c][0]) for c in cities)
    lon = ",".join(str(_CITIES[c][1]) for c in cities)
    d = _json(f"https://api.open-meteo.com/v1/forecast?latitude={lat}&longitude={lon}&current=temperature_2m",
              cache=False)
    d = d if isinstance(d, list) else [d]
    return {c: x["current"]["temperature_2m"] for c, x in zip(cities, d)}


def _ecb_rates():
    x = _get("https://www.ecb.europa.eu/stats/eurofxref/eurofxref-daily.xml")
    return {c: float(r) for c, r in re.findall(r"currency='(\w+)' rate='([\d.]+)'", x)}


def _next_holidays(cc):
    return _json(f"https://date.nager.at/api/v3/NextPublicHolidays/{cc}")


def _first_holiday_dates(cc):
    """Dates that count as 'the next public holiday': the first nationwide one, or a regional one before it."""
    hs = _next_holidays(cc)
    first = min(h["date"] for h in hs if h.get("global"))
    return [h["date"] for h in hs if h["date"] <= first]


def _arxiv_attention():
    x = _get("https://export.arxiv.org/api/query?max_results=5&search_query="
             + urllib.parse.quote('ti:"Attention Is All You Need"'), gap=3.0)
    for e in re.findall(r"<entry>(.*?)</entry>", x, re.S):
        title = re.sub(r"\s+", " ", re.search(r"<title>(.*?)</title>", e, re.S).group(1)).strip()
        if title.lower() == "attention is all you need":
            aid = re.search(r"<id>https?://arxiv.org/abs/([\d.]+)", e).group(1)
            authors = re.findall(r"<name>(.*?)</name>", e)
            return aid, authors
    raise RuntimeError("paper not found in the arXiv API")


def _hn_top(n):
    ids = _json("https://hacker-news.firebaseio.com/v0/topstories.json")[:n]
    return [_json(f"https://hacker-news.firebaseio.com/v0/item/{i}.json", gap=0.2) for i in ids]


def _bare(host):
    host = (host or "").lower().split(":")[0]
    return host[4:] if host.startswith("www.") else host


# ---------------------------------------------------------------- checks
def _xkcd_newest(cdp, answer):
    latest = _xkcd_latest()
    return "xkcd.com" in _host(cdp) and cdp.js("document.title") == "xkcd: " + latest["title"]


def _featured_open(cdp, answer):
    t = _wiki_title(cdp)
    return any(_same_title(t, f) for f in _featured_titles())


def _requests_version(cdp, answer):
    return _says_version(answer, _pypi("requests")["info"]["version"])


def _travel_count(cdp, answer):
    return _says_number(answer, _books_count("travel_2"))


def _lisbon_temp(cdp, answer):
    truth = _temps("Lisbon")["Lisbon"]
    s = _spoken_to_digits(answer or "").lower()
    said = [(-1 if m.group(1) else 1) * float(m.group(2)) for m in re.finditer(
        r"(-|minus\s*)?(\d+(?:\.\d+)?)\s*(?:°|º|degrees?|celsius|c\b)", s)]
    return any(abs(v - truth) <= 3.5 for v in said)


def _eiffel_map(cdp, answer):
    lat, lon = _wiki_coords("Eiffel Tower")["Eiffel Tower"]
    return _osm_shows(cdp, lat, lon, ["eiffel"], tol=0.01)


def _tokyo_time(cdp, answer):
    now = _dt.datetime.now(ZoneInfo("Asia/Tokyo"))
    truth = now.hour * 60 + now.minute
    s = _spoken_to_digits(answer or "").lower().replace("a.m.", "am").replace("p.m.", "pm")
    said = []
    for m in re.finditer(r"\b(\d{1,2})(?:[:.](\d{2}))?\s*(am|pm)?\b", s):
        if m.group(2) is None and m.group(3) is None:
            continue
        h, mi = int(m.group(1)), int(m.group(2) or 0)
        if h > 23 or mi > 59:
            continue
        if m.group(3) == "pm" and h < 12:
            h += 12
        if m.group(3) == "am" and h == 12:
            h = 0
        said.append(h * 60 + mi)
        if m.group(3) is None and h < 12:
            said.append((h + 12) * 60 + mi)
    for m in re.finditer(r"\b(\d{1,2})[ -](\d{2})\b(?:\s*in the (morning|afternoon|evening|night))?", s):   # "one forty-eight"
        h, mi = int(m.group(1)), int(m.group(2))
        if h <= 12 and mi <= 59:
            later = m.group(3) in ("afternoon", "evening") or (m.group(3) == "night" and h >= 6)
            said.extend([(h % 12 + 12) * 60 + mi] if later else [h % 12 * 60 + mi] if m.group(3) else
                        [h % 12 * 60 + mi, (h % 12 + 12) * 60 + mi])
    base = re.search(r"\b(midnight|noon|midday)\b", s)            # "midnight, about twelve minutes past"
    if base:
        h0 = 0 if base.group(1) == "midnight" else 720
        past = re.search(r"\b(\d{1,2}) minutes? (past|after)", s)
        to = re.search(r"\b(\d{1,2}) minutes? (to|before)", s)
        said.append(h0 + (int(past.group(1)) if past else 0) - (int(to.group(1)) if to else 0))
    return any(min(abs(v - truth) % 1440, 1440 - abs(v - truth) % 1440) <= 10 for v in said)


def _flask_stars(cdp, answer):
    return _says_number(answer, _gh_stars("pallets/flask"), rel=0.03)


def _uv_release(cdp, answer):
    return _says_version(answer, _gh_latest_tag("astral-sh/uv"))


def _crate_serde(cdp, answer):
    c = _json("https://crates.io/api/v1/crates/serde", ua="bench-client/1.0")["crate"]
    return _says_version(answer, c.get("max_stable_version") or c["newest_version"])


def _node22_eol(cdp, answer):
    cyc = next(c for c in _json("https://endoflife.date/api/nodejs.json") if c["cycle"] == "22")
    return _says_date(answer, cyc["eol"], need_year=True)


def _things_fall_apart(cdp, answer):
    d = _json("https://openlibrary.org/search.json?title=things+fall+apart&author=achebe"
              "&fields=title,first_publish_year&limit=5")["docs"]
    year = next(x["first_publish_year"] for x in d if x["title"].lower() == "things fall apart")
    return _says_number(answer, year)


def _isbn_book():
    b = _json("https://openlibrary.org/isbn/9780140328721.json")
    author = _json("https://openlibrary.org" + b["authors"][0]["key"] + ".json")["name"]
    return b["title"], author


def _isbn_answer(cdp, answer):
    title, author = _isbn_book()
    tw = _words(title) - {"the"}
    return len(tw & _words(answer)) >= max(1, len(tw)) and _has_word(answer, author.split()[-1])


def _austen_born(cdp, answer):
    h = _get("https://quotes.toscrape.com/author/Jane-Austen/")
    place = html.unescape(re.search(r'author-born-location">(.*?)<', h).group(1))
    first = re.sub(r"^in\s+", "", place).split(",")[0].split()[0]       # e.g. "Steventon"
    return _has_word(answer, first)


def _french_photosynthesis(cdp, answer):
    q = _json("https://en.wikipedia.org/w/api.php?action=query&titles=Photosynthesis&prop=langlinks&lllang=fr&format=json")
    fr = next(iter(q["query"]["pages"].values()))["langlinks"][0]["*"]
    return _same_title(_wiki_title(cdp, "fr.wikipedia.org"), fr)


def _table_top_due():
    h = _get("https://the-internet.herokuapp.com/tables")
    t = h[h.find('id="table1"'):]
    t = t[:t.find("</table>")]
    rows = [re.findall(r"<td>(.*?)</td>", r) for r in re.findall(r"<tr>(.*?)</tr>", t, re.S)]
    rows = [r for r in rows if len(r) >= 4]
    top = max(float(r[3].strip("$")) for r in rows)
    return [(r[1], r[0]) for r in rows if float(r[3].strip("$")) == top]


def _table_answer(cdp, answer):
    return any(_has_word(answer, f) and _has_word(answer, l) for f, l in _table_top_due())


def _ecb_usd(cdp, answer):
    return _says_number(answer, _ecb_rates()["USD"], absol=0.006)


def _holiday_de(cdp, answer):
    return any(_says_date(answer, d) for d in _first_holiday_dates("DE"))


def _django_python(cdp, answer):
    rp = _pypi("django")["info"]["requires_python"] or ""
    m = re.search(r"\d+\.\d+", rp)
    return bool(m) and _says_version(answer, m.group(0))


def _ask_hn_top(cdp, answer):
    m = re.search(r"news\.ycombinator\.com/item\?id=(\d+)", _href(cdp))
    return bool(m) and int(m.group(1)) in _json("https://hacker-news.firebaseio.com/v0/askstories.json")[:3]


def _attention_abs(cdp, answer):
    aid, _ = _arxiv_attention()
    return _host(cdp).endswith("arxiv.org") and re.fullmatch(
        rf"/abs/{re.escape(aid)}(v\d+)?/?", cdp.js("location.pathname")) is not None


def _jupiter_moons(cdp, answer):
    ex = _json("https://en.wikipedia.org/api/rest_v1/page/summary/Moons_of_Jupiter")["extract"]
    n = int(re.search(r"(\d+)\s+(?:known|confirmed)?\s*moons", ex).group(1))
    return _says_number(answer, n)


def _match_added(cdp, answer):
    h = _get("https://docs.python.org/3/reference/compound_stmts.html")
    sec = re.sub(r"<[^>]+>", "", h[h.find('id="the-match-statement"'):][:8000])
    v = re.search(r"(?:Added in version|New in version)\s+(\d+\.\d+)", sec).group(1)
    return _says_version(answer, v)


def _on_this_day(cdp, answer):
    events = []
    days = {_today_utc(), _dt.date.today()}
    for d in days:
        f = _json(f"https://en.wikipedia.org/api/rest_v1/feed/onthisday/all/{d:%m/%d}")
        events += (f.get("selected") or []) + (f.get("events") or [])
    said = _words(answer)
    for e in events:
        if str(e.get("year")) in (answer or "") and len(_words(e.get("text", "")) & said) >= 2:
            return True
    return False


def _in_the_news(cdp, answer):
    said = _words(answer)
    stories = []
    for d in {_today_utc(), _today_utc() - _dt.timedelta(days=1)}:
        stories += [re.sub(r"<[^>]+>", " ", s.get("story", "")) for s in
                    _json(f"https://en.wikipedia.org/api/rest_v1/feed/featured/{d:%Y/%m/%d}").get("news") or []]
    return any(len(_words(s) & said) >= 3 for s in stories)


def _xkcd_on_wiki(cdp, answer):
    if _host(cdp) != "en.wikipedia.org":
        return False
    title = _xkcd_latest()["title"].lower()
    words = [w for w in re.findall(r"[a-z0-9]+", title) if len(w) >= 3] or [title]
    page = (_href(cdp).replace("+", " ").replace("_", " ") + " " + cdp.js("document.title")).lower()
    return all(w in page for w in words)


def _more_stars_repo(cdp, answer):
    win = max(("fastapi/fastapi", "pallets/flask"), key=_gh_stars)
    return _host(cdp) == "github.com" and cdp.js("location.pathname").rstrip("/").lower() == "/" + win


def _lodash_license(cdp, answer):
    repo = _json("https://registry.npmjs.org/lodash/latest")["repository"]["url"]
    owner, name = re.search(r"github\.com[/:]([^/]+)/([^/.]+)", repo).groups()
    return _host(cdp) == "github.com" and re.fullmatch(
        rf"/{owner}/{name}/blob/[^/]+/licen[sc]e(\.md|\.txt)?", cdp.js("location.pathname"), re.I) is not None


def _hn_most_comments(cdp, answer):
    items = [i for i in _hn_top(10) if i]
    best = max(i.get("descendants", 0) for i in items)
    wins = [i for i in items if i.get("descendants", 0) >= 0.9 * best]
    here = _bare(_host(cdp))
    href = _href(cdp)
    for w in wins:
        if w.get("url"):
            there = _bare(urllib.parse.urlparse(w["url"]).netloc)
            if here and (here == there or here.endswith("." + there) or there.endswith("." + here)):
                return True
        elif f"item?id={w['id']}" in href:
            return True
    return False


def _rich_repo():
    urls = _pypi("rich")["info"]["project_urls"] or {}
    gh = next(u for u in urls.values() if "github.com" in u)
    owner, name = re.search(r"github\.com/([^/]+)/([^/#?]+)", gh).groups()
    return owner, name


def _rich_release(cdp, answer):
    owner, name = _rich_repo()
    tag = _gh_latest_tag(f"{owner}/{name}")
    return _host(cdp) == "github.com" and urllib.parse.unquote(cdp.js("location.pathname")).rstrip("/").lower() == \
        f"/{owner}/{name}/releases/tag/{tag}".lower()


def _time_machine_author():
    d = _json("https://openlibrary.org/search.json?title=the+time+machine&fields=title,author_name&limit=5")["docs"]
    return next(x["author_name"][0] for x in d if x["title"].lower() == "the time machine")


def _gutenberg_author_page(cdp, answer):
    surname = _time_machine_author().split()[-1]
    return "gutenberg.org" in _host(cdp) and re.match(r"^/ebooks/author/\d+", cdp.js("location.pathname")) is not None \
        and surname.lower() in cdp.js("document.title + ' ' + ((document.querySelector('h1') || {}).innerText || '')").lower()


def _vaswani_wiki(cdp, answer):
    _, authors = _arxiv_attention()
    t = _wiki_title(cdp).replace("_", " ")
    return bool(t) and authors[0].split()[-1].lower() in t.lower()


def _fuji_map(cdp, answer):
    lat, lon = _wiki_coords("Mount Fuji")["Mount Fuji"]
    return _osm_shows(cdp, lat, lon, ["fuji", "富士"], tol=0.1)


def _wd(ids, props="claims|sitelinks|labels"):
    """Wikidata entities through the entity API (the SPARQL service is often rate limited)."""
    return _json("https://www.wikidata.org/w/api.php?action=wbgetentities&format=json&languages=en&sitefilter=enwiki"
                 f"&props={props}&ids=" + "|".join(ids))["entities"]


def _claim_ids(entity, prop):
    return [c["mainsnak"]["datavalue"]["value"]["id"] for c in entity["claims"].get(prop, [])
            if c["mainsnak"].get("datavalue")]


def _oscar_directors():
    """Directors (English Wikipedia titles) of the latest Best Picture winner, from the award article's infobox."""
    w = _json("https://en.wikipedia.org/w/api.php?action=parse&page=Academy_Award_for_Best_Picture&prop=wikitext"
              "&section=0&format=json")["parse"]["wikitext"]["*"]
    film = re.search(r"\|\s*holder\s*=\s*''\[\[([^\]|]+)", w).group(1)
    q = _json("https://en.wikipedia.org/w/api.php?action=query&prop=pageprops&ppprop=wikibase_item&redirects=1"
              "&format=json&titles=" + urllib.parse.quote(film))
    item = next(iter(q["query"]["pages"].values()))["pageprops"]["wikibase_item"]
    directors = _claim_ids(_wd([item], "claims")[item], "P57")
    ents = _wd(directors, "sitelinks")
    return [e["sitelinks"]["enwiki"]["title"] for e in ents.values() if "enwiki" in e.get("sitelinks", {})]


def _oscar_director_page(cdp, answer):
    t = _wiki_title(cdp)
    return any(_same_title(t, d) for d in _oscar_directors())


def _nobel_2016():
    """(English Wikipedia title, birthplace) of the 2016 literature laureates, from Wikidata's award item."""
    award = _wd(["Q37922"], "claims")["Q37922"]
    people = [c["mainsnak"]["datavalue"]["value"]["id"] for c in award["claims"].get("P1346", [])
              if any(q.get("datavalue", {}).get("value", {}).get("time", "").startswith("+2016")
                     for q in c.get("qualifiers", {}).get("P585", []))]
    ents = _wd(people)
    places = {pid: _claim_ids(e, "P19") for pid, e in ents.items()}
    labels = _wd(sorted({x for v in places.values() for x in v}), "labels")
    return [(e["sitelinks"]["enwiki"]["title"], labels[places[pid][0]]["labels"]["en"]["value"])
            for pid, e in ents.items() if "enwiki" in e.get("sitelinks", {}) and places[pid]]


def _nobel_birthplace(cdp, answer):
    t = _wiki_title(cdp)
    return any(_same_title(t, art) and _has_word(answer, place.split(",")[0].split()[0]) for art, place in _nobel_2016())


def _paris_lyon_km():
    c = _wiki_coords("Paris", "Lyon")
    (la1, lo1), (la2, lo2) = c["Paris"], c["Lyon"]
    r = _json(f"https://router.project-osrm.org/route/v1/driving/{lo1},{la1};{lo2},{la2}?overview=false")
    return r["routes"][0]["distance"] / 1000


def _road_distance(cdp, answer):
    if "openstreetmap.org" not in _host(cdp) or "directions" not in _href(cdp):
        return False
    km = _paris_lyon_km()
    s = _spoken_to_digits(answer or "").lower()
    said = []
    for m in re.finditer(r"(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?\s*(km|kilomet|mi\b|miles?)", s):
        v = float(m.group(1).replace(",", "") + (m.group(2) or ""))
        said.append(v * 1.609 if m.group(3).startswith("mi") else v)
    return any(abs(v - km) <= 0.12 * km for v in said)


def _warmer_city(cdp, answer):
    t = _temps("Lisbon", "Oslo")
    names = {"Lisbon": ["lisbon", "lisboa"], "Oslo": ["oslo"]}
    if abs(t["Lisbon"] - t["Oslo"]) < 2:
        win = names["Lisbon"] + names["Oslo"]
    else:
        win = names[max(t, key=t.get)]
    href = _href(cdp).lower()
    return not href.startswith("about:") and any(n in href for n in win)


def _best_cheap_five_star(cdp, answer):
    books = [b for c in ("poetry_23", "travel_2") for b in _books_in(c) if b[2] == "Five"]
    low = min(b[1] for b in books)
    return _product_title(cdp) in {b[0] for b in books if b[1] == low}


def _love_top_authors():
    said, page = [], "/tag/love/"
    while page:
        h = _get("https://quotes.toscrape.com" + page)
        said += [html.unescape(a) for a in re.findall(r'itemprop="author">(.*?)</small>', h)]
        nxt = re.search(r'<li class="next">\s*<a href="([^"]+)"', h)
        page = nxt.group(1) if nxt else ""
    top = max(said.count(a) for a in said)
    return {a for a in said if said.count(a) == top}


def _love_author_page(cdp, answer):
    shown = re.sub(r"\s+", " ", cdp.js("(document.querySelector('.author-title') || {}).innerText || ''")).strip()
    return "quotes.toscrape.com" in _host(cdp) and shown in _love_top_authors()


def _node_lts_major():
    today = _dt.date.today().isoformat()
    for c in _json("https://endoflife.date/api/nodejs.json"):
        lts = c.get("lts")
        if lts is True or (isinstance(lts, str) and lts <= today):
            return c["cycle"]
    raise RuntimeError("no LTS line")


def _node_lts_docs(cdp, answer):
    major = _node_lts_major()
    return _host(cdp) == "nodejs.org" and re.search(
        rf"Node\.js v{major}\.\d+\.\d+ Documentation", cdp.js("document.title")) is not None


def _pypi_newer_history(cdp, answer):
    up = {n: max(u["upload_time_iso_8601"] for u in _pypi(n)["urls"]) for n in ("httpx", "requests")}
    win = max(up, key=up.get)
    return _host(cdp) == "pypi.org" and cdp.js("location.pathname").lower().startswith(f"/project/{win}/") \
        and cdp.js("location.hash") == "#history"


def _yen_for_250(cdp, answer):
    return _says_number(answer, 250 * _ecb_rates()["JPY"], rel=0.015)


def _holiday_race(cdp, answer):
    first = {cc: min(h["date"] for h in _next_holidays(cc) if h.get("global")) for cc in ("JP", "BR")}
    names = {"JP": "japan", "BR": "brazil"}
    low = min(first.values())
    wins = [cc for cc, d in first.items() if d == low]
    return _says_date(answer, low) and any(names[cc] in (answer or "").lower() for cc in wins)


def _serde_repo_stars(cdp, answer):
    repo = _json("https://crates.io/api/v1/crates/serde", ua="bench-client/1.0")["crate"]["repository"]
    owner, name = re.search(r"github\.com/([^/]+)/([^/#?]+)", repo).groups()
    return _says_number(answer, _gh_stars(f"{owner}/{name.removesuffix('.git')}"), rel=0.03)


def _cookbook_pancake(cdp, answer):
    if _host(cdp) != "en.wikibooks.org":
        return False
    name = cdp.js("(window.mw && mw.config.get('wgPageName')) || ''")
    return name.startswith("Cookbook:") and "pancake" in name.lower()


def _gutenberg_frankenstein(cdp, answer):
    return "gutenberg.org" in _host(cdp) and re.fullmatch(r"/ebooks/\d+/?", cdp.js("location.pathname")) is not None \
        and "frankenstein" in cdp.js("document.title").lower()


def _attic_stock(cdp, answer):
    h = _get("https://books.toscrape.com/catalogue/a-light-in-the-attic_1000/index.html")
    return _says_number(answer, int(re.search(r"In stock \((\d+) available\)", h).group(1)))


def _gutenberg_top30(cdp, answer):
    h = _get("https://www.gutenberg.org/browse/scores/top")
    h = h[h.index("Top 100 EBooks last 30 days"):]
    top = html.unescape(re.search(r'<li><a href="/ebooks/\d+">(.*?)</a>', h).group(1))
    title = top.rsplit(" by ", 1)[0]
    tw = _words(title)
    return len(tw & _words(answer)) >= max(1, round(0.6 * len(tw)))


# ---------------------------------------------------------------- the tasks
_R = {"basic": 6, "medium": 10, "hard": 16}


def _t(name, persona, when, level, url, say, check):
    return {"name": "web-" + name, "surface": "web", "persona": persona, "when": when, "level": level,
            "url": url, "say": say, "check": check, "rounds": _R[level]}


WIKI = "https://en.wikipedia.org/wiki/Main_Page"
HN = "https://news.ycombinator.com/"
BOOKS = "https://books.toscrape.com/"
QUOTES = "https://quotes.toscrape.com/"
OSM = "https://www.openstreetmap.org/"
ECB = "https://www.ecb.europa.eu/home/html/index.en.html"

TASKS = [
    # ---- basic: one lookup or one page
    _t("xkcd-newest", "anyone", "morning", "basic", "https://xkcd.com/1/",
       "Open the newest xkcd comic for me.", _xkcd_newest),
    _t("wiki-featured", "anyone", "morning", "basic", WIKI,
       "Open today's featured article on Wikipedia.", _featured_open),
    _t("weather-now", "anyone", "morning", "basic", "https://wttr.in/",
       "What's the temperature in Lisbon right now, in Celsius?", _lisbon_temp),
    _t("hn-newest", "anyone", "morning", "basic", HN,
       "Show me the newest submissions on Hacker News.", "location.host === 'news.ycombinator.com' && location.pathname === '/newest'"),
    _t("pypi-version", "engineer", "morning", "basic", "https://pypi.org/",
       "What's the latest version of the requests package on PyPI?", _requests_version),
    _t("tokyo-time", "manager", "morning", "basic", "https://www.timeanddate.com/worldclock/",
       "I have a call with the Tokyo team. What time is it in Tokyo right now?", _tokyo_time),
    _t("ecb-usd", "shopowner", "morning", "basic", ECB,
       "What's the European Central Bank's latest euro to US dollar reference rate?", _ecb_usd),
    _t("mdn-fetch", "teacher", "midday", "basic", "https://developer.mozilla.org/en-US/",
       "I teach a web class today. Open the MDN page about the Fetch API.",
       "location.host === 'developer.mozilla.org' && /\\/docs\\/web\\/api\\/(fetch_api|window\\/fetch)\\/?$/i.test(location.pathname)"),
    _t("py-datetime", "engineer", "midday", "basic", "https://docs.python.org/3/",
       "Open the Python docs page for the datetime module.",
       "location.host === 'docs.python.org' && location.pathname.endsWith('/library/datetime.html')"),
    _t("go-split", "engineer", "afternoon", "basic", "https://pkg.go.dev/",
       "Open the Go documentation for the strings.Split function.",
       "location.host === 'pkg.go.dev' && location.pathname === '/strings' && location.hash === '#Split'"),
    _t("rust-vec", "engineer", "afternoon", "basic", "https://doc.rust-lang.org/std/",
       "Open the Rust standard library docs for Vec.",
       "location.host === 'doc.rust-lang.org' && /\\/vec\\/struct\\.Vec\\.html$/.test(location.pathname)"),
    _t("wiktionary-word", "student", "afternoon", "basic", "https://en.wiktionary.org/wiki/Wiktionary:Main_Page",
       "Look up the word ephemeral on Wiktionary.",
       "location.host === 'en.wiktionary.org' && decodeURIComponent(location.pathname) === '/wiki/ephemeral'"),
    _t("travel-count", "shopowner", "afternoon", "basic", BOOKS,
       "How many books are in the Travel category of this shop?", _travel_count),
    _t("eiffel-map", "parent", "afternoon", "basic", OSM,
       "Show me the Eiffel Tower on the map.", _eiffel_map),
    _t("simple-wiki", "parent", "evening", "basic", "https://simple.wikipedia.org/wiki/Main_Page",
       "My son needs a simple explanation of photosynthesis for school. Open the Simple English Wikipedia article on it.",
       "location.host === 'simple.wikipedia.org' && decodeURIComponent(location.pathname) === '/wiki/Photosynthesis'"),
    _t("gutenberg-book", "teacher", "evening", "basic", "https://www.gutenberg.org/",
       "Find Frankenstein on Project Gutenberg and open its book page.", _gutenberg_frankenstein),
    _t("quotes-tag", "student", "night", "basic", QUOTES,
       "Show me the quotes tagged inspirational.",
       "location.host === 'quotes.toscrape.com' && location.pathname.startsWith('/tag/inspirational')"),

    # ---- medium: a search, a few pages, reading a fact back
    _t("wiki-news", "anyone", "morning", "medium", WIKI,
       "What's in the news on Wikipedia's front page today? Read me one headline.", _in_the_news),
    _t("on-this-day", "teacher", "morning", "medium", WIKI,
       "Tell me one thing that happened on this day in history, according to Wikipedia, with the year.", _on_this_day),
    _t("gh-release", "engineer", "morning", "medium", "https://github.com/",
       "What's the latest release of uv from astral-sh on GitHub?", _uv_release),
    _t("node-eol", "engineer", "morning", "medium", "https://endoflife.date/",
       "Until what date does Node.js 22 get security support, according to endoflife.date?", _node22_eol),
    _t("holiday-de", "manager", "morning", "medium", "https://nagerholidays.com/",
       "When is the next public holiday in Germany?", _holiday_de),
    _t("wiki-french", "teacher", "morning", "medium", "https://en.wikipedia.org/wiki/Photosynthesis",
       "Open the French version of this article for my class.", _french_photosynthesis),
    _t("gh-stars", "manager", "midday", "medium", "https://github.com/",
       "About how many stars does the Flask repository by pallets have on GitHub?", _flask_stars),
    _t("django-python", "engineer", "midday", "medium", "https://pypi.org/",
       "Which Python version does the latest Django release need at least, according to PyPI?", _django_python),
    _t("py-match", "engineer", "midday", "medium", "https://docs.python.org/3/",
       "In which Python version was the match statement added? Check the official docs.", _match_added),
    _t("ask-hn", "manager", "midday", "medium", HN,
       "Open the top Ask HN thread right now.", _ask_hn_top),
    _t("attic-stock", "shopowner", "midday", "medium", BOOKS,
       "How many copies of A Light in the Attic do we have in stock in this shop?", _attic_stock),
    _t("crate-version", "engineer", "afternoon", "medium", "https://crates.io/",
       "What's the newest version of the serde crate on crates.io?", _crate_serde),
    _t("table-due", "shopowner", "afternoon", "medium", "https://the-internet.herokuapp.com/tables",
       "This is my customer list. In the first table, who owes me the most?", _table_answer),
    _t("austen-born", "student", "afternoon", "medium", QUOTES,
       "Where was Jane Austen born, according to her author page on this quotes site?", _austen_born),
    _t("arxiv-paper", "student", "afternoon", "medium", "https://arxiv.org/",
       "Find the paper Attention Is All You Need on arXiv and open its abstract page.", _attention_abs),
    _t("more-stars", "manager", "afternoon", "medium", "https://github.com/",
       "Which has more stars on GitHub, FastAPI or Flask? Open the more popular one's repository page.", _more_stars_repo),
    _t("lodash-license", "manager", "afternoon", "medium", "https://github.com/",
       "Find the source repository of the npm package lodash and open its license file.", _lodash_license),
    _t("jupiter-moons", "parent", "evening", "medium", WIKI,
       "My daughter asks how many moons Jupiter has. Check Wikipedia and tell me.", _jupiter_moons),
    _t("pancakes", "parent", "evening", "medium", "https://en.wikibooks.org/wiki/Cookbook:Table_of_Contents",
       "Find a pancake recipe in the Wikibooks Cookbook and open it.", _cookbook_pancake),
    _t("first-published", "teacher", "evening", "medium", "https://openlibrary.org/",
       "On Open Library, find out in which year Things Fall Apart by Chinua Achebe was first published.",
       _things_fall_apart),
    _t("isbn-book", "parent", "night", "medium", "https://openlibrary.org/",
       "I have a children's book with ISBN 9780140328721. Find it on Open Library and tell me its title and author.",
       _isbn_answer),
    _t("gutenberg-top", "teacher", "night", "medium", "https://www.gutenberg.org/",
       "What is the most downloaded book on Project Gutenberg over the last 30 days?", _gutenberg_top30),
    _t("xkcd-wiki", "student", "night", "medium", "https://xkcd.com/",
       "Look at the title of the latest xkcd comic and search Wikipedia for it.", _xkcd_on_wiki),

    # ---- hard: several pages or two sites, comparing, a constraint, a sum
    _t("warmer-city", "parent", "morning", "hard", "https://wttr.in/",
       "Is it warmer right now in Lisbon or in Oslo? Open the weather page of the warmer city.", _warmer_city),
    _t("hn-most-comments", "engineer", "morning", "hard", HN,
       "Of the top ten Hacker News stories, open the website of the one with the most comments.", _hn_most_comments),
    _t("node-lts-docs", "engineer", "morning", "hard", "https://endoflife.date/",
       "Find the newest Node.js LTS line on endoflife.date, then open the Node.js API docs for that version.",
       _node_lts_docs),
    _t("road-distance", "parent", "morning", "hard", OSM,
       "How far is it to drive from Paris to Lyon? Use OpenStreetMap's directions and tell me the distance.",
       _road_distance),
    _t("yen-quote", "shopowner", "midday", "hard", ECB,
       "A customer wants to pay 250 euros in Japanese yen. Using the ECB's latest reference rate, how many yen is that?",
       _yen_for_250),
    _t("rich-release", "engineer", "midday", "hard", "https://pypi.org/",
       "Go to the rich package on PyPI, follow its source code link to GitHub and open its latest release.",
       _rich_release),
    _t("holiday-race", "manager", "afternoon", "hard", "https://nagerholidays.com/",
       "Which comes first, the next public holiday in Japan or the next one in Brazil? Tell me the country and the date.",
       _holiday_race),
    _t("newer-release", "engineer", "afternoon", "hard", "https://pypi.org/",
       "Which got a new release on PyPI more recently, httpx or requests? Open the release history of that one.",
       _pypi_newer_history),
    _t("serde-stars", "engineer", "afternoon", "hard", "https://crates.io/",
       "Open the serde crate on crates.io, go to its source repository and tell me roughly how many stars it has.",
       _serde_repo_stars),
    _t("five-star-cheap", "shopowner", "afternoon", "hard", BOOKS,
       "Across the Poetry and Travel categories, find the cheapest book with a five star rating and open its page.",
       _best_cheap_five_star),
    _t("paper-author", "student", "afternoon", "hard", "https://arxiv.org/",
       "Find the arXiv paper Attention Is All You Need and open the Wikipedia page of its first author.", _vaswani_wiki),
    _t("author-gutenberg", "teacher", "evening", "hard", "https://openlibrary.org/",
       "Look up who wrote The Time Machine on Open Library, then open that author's page on Project Gutenberg "
       "that lists all their books.", _gutenberg_author_page),
    _t("fuji-map", "parent", "evening", "hard", WIKI,
       "Find the highest mountain in Japan on Wikipedia, then show it to me on OpenStreetMap.", _fuji_map),
    _t("oscar-director", "anyone", "night", "hard", WIKI,
       "Which film won Best Picture at the most recent Oscars? Open the Wikipedia page of its director.",
       _oscar_director_page),
    _t("nobel-birthplace", "student", "night", "hard", WIKI,
       "Who won the Nobel Prize in Literature in 2016? Open their Wikipedia page and tell me where they were born.",
       _nobel_birthplace),
    _t("love-author", "student", "night", "hard", QUOTES,
       "Look through all the quotes tagged love. Which author has the most of them? Open that author's page.",
       _love_author_page),
]


def as_bench_tuples(tasks=None):
    """web_bench.main wants (name, url, say, check, extra, rounds)."""
    return [(t["name"], t["url"], t["say"], t["check"], None, t["rounds"]) for t in (tasks or TASKS)]
