"""Live model catalogs (OpenRouter) filtered to models that can run Nova's brain:
they call tools, and for screen work they take images.

Ported from Freefall src/freefall/catalog.py. The catalog request is a plain GET of the public model
list: no key, no cookie, no prompt, no screen, no proxy credentials from the environment. It goes to
the provider's base URL + "/models". The result is cached in ~/Library/Application Support/Nova/
catalog/<vendor>.json with its fetch date for 24 hours; when the network fails, the cache is used
whatever its age and its date is shown.
"""
from __future__ import annotations

import json
import os
import re
import tempfile
import time
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlsplit

import requests
from novakit.core import paths
from novakit.brain import providers

CATALOG_VENDORS = ("openrouter",)
TTL_S = 24 * 3600
TIMEOUT = 15.0
USER_AGENT = "nova-catalog/1"
TESTED_FILE = Path(__file__).with_name("tested_models.json")
MAX_BYTES = 16 * 1024 * 1024
DEFAULT_DIR = paths.DATA / "catalog"


class CatalogError(RuntimeError):
    pass


@dataclass
class Model:
    id: str
    name: str
    vision: bool
    tools: bool
    context: int = 0
    tested: bool = False
    price_in: float = -1.0       # $ per 1M input tokens (-1 = not listed)
    price_out: float = -1.0      # $ per 1M output tokens

    def runs_nova(self) -> bool:
        return self.vision and self.tools

    @property
    def maker(self) -> str:
        return self.id.split("/", 1)[0] if "/" in self.id else ""

    def tag(self) -> str:
        """One plain word for setup's model list: fast, cheap or smart (or "" when nothing stands out).
        From the catalog's own data: the name, and the listed price."""
        low = f"{self.id} {self.name}".lower()
        if re.search(r"(?<![a-z])(flash|mini|haiku|lite|nano|luna|fast|instant|small|turbo|speed)(?![a-z])", low):
            return "fast"
        if self.id.endswith(":free") or 0 <= self.price_in <= 0.15:
            return "cheap"
        if re.search(r"opus|sonnet|\bpro\b|-pro|ultra|large|max|thinking|reason", low) or self.price_in >= 2:
            return "smart"
        return ""


@dataclass
class Catalog:
    vendor: str
    models: list
    fetched_at: float
    source: str

    @property
    def date(self) -> str:
        return datetime.fromtimestamp(self.fetched_at, timezone.utc).strftime("%Y-%m-%d %H:%M UTC")

    def filtered(self, *, vision: bool = False, tools: bool = False) -> list:
        return [m for m in self.models if (m.vision or not vision) and (m.tools or not tools)]


def _openrouter(entry: dict) -> Model | None:
    arch = entry.get("architecture") or {}
    inputs = arch.get("input_modalities") or []
    outputs = arch.get("output_modalities") or ["text"]
    if "text" not in outputs:
        return None
    params = entry.get("supported_parameters") or []
    pr = entry.get("pricing") or {}
    return Model(id=str(entry["id"]), name=str(entry.get("name") or entry["id"]), vision="image" in inputs,
                 tools="tools" in params, context=int(entry.get("context_length") or 0),
                 price_in=_per_million(pr.get("prompt")), price_out=_per_million(pr.get("completion")))


def _per_million(v) -> float:
    """OpenRouter lists $ per token as a string ("0.0000001"); -1 when missing or odd."""
    try:
        f = float(v)
    except (TypeError, ValueError):
        return -1.0
    return round(f * 1e6, 4) if f >= 0 else -1.0


PARSERS: dict[str, Callable[[dict], Model | None]] = {"openrouter": _openrouter}


def parse(vendor: str, body: Any) -> list:
    data = body.get("data") if isinstance(body, dict) else None
    if not isinstance(data, list):
        raise CatalogError(f"{vendor} catalog: no model list in the answer")
    out = []
    for entry in data:
        if not isinstance(entry, dict) or not entry.get("id"):
            continue
        try:
            m = PARSERS[vendor](entry)
        except (TypeError, ValueError):
            continue
        if m:
            out.append(m)
    return sorted(out, key=lambda m: m.id)


def tested_ids(vendor: str, path: Path | None = None) -> set:
    try:
        data = json.loads((path or TESTED_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    models = data.get("models") if isinstance(data, dict) else None
    ids = models.get(vendor) if isinstance(models, dict) else None
    return {i for i in ids if isinstance(i, str)} if isinstance(ids, list) else set()


def catalog_url(vendor: str, base_url: str | None = None) -> str:
    if vendor not in CATALOG_VENDORS:
        raise CatalogError(f"no public catalog for {vendor!r}; pick one of: {', '.join(CATALOG_VENDORS)}")
    return f"{providers.base_url_for(vendor, base_url)}/models"


def fetch(url: str, get=None) -> Any:
    """GET the public model list with only user-agent and accept headers: a fresh session with no
    cookie jar, no ~/.netrc and no proxy credentials (trust_env off), redirects refused."""
    host = urlsplit(url).hostname
    if get is None:
        s = requests.Session()
        s.trust_env = False
        get = s.get
    try:
        resp = get(url, timeout=TIMEOUT, allow_redirects=False,
                   headers={"user-agent": USER_AGENT, "accept": "application/json"})
    except requests.RequestException as e:
        raise CatalogError(f"could not reach {host} ({type(e).__name__})") from None
    if resp.status_code >= 400:
        raise CatalogError(f"HTTP {resp.status_code} from {host}")
    if len(resp.content) > MAX_BYTES:
        raise CatalogError(f"catalog from {host} is larger than {MAX_BYTES // 2**20} MB")
    try:
        return json.loads(resp.content)
    except ValueError:
        raise CatalogError(f"catalog from {host} is not JSON") from None


def cache_path(vendor: str, folder: Path | None = None) -> Path:
    return (folder or DEFAULT_DIR) / f"{vendor}.json"


def _valid_row(row: Any) -> bool:
    return (isinstance(row, dict) and isinstance(row.get("id"), str) and bool(row["id"].strip())
            and isinstance(row.get("name"), str) and isinstance(row.get("vision"), bool)
            and isinstance(row.get("tools"), bool) and type(row.get("context")) is int and row["context"] >= 0)


def _read_cache(path: Path):
    try:
        data = json.loads(path.read_text())
        if not isinstance(data["models"], list) or not all(_valid_row(r) for r in data["models"]):
            return None
        return float(data["fetched_at"]), [
            Model(**{k: m[k] for k in ("id", "name", "vision", "tools", "context")},
                  **{k: float(m[k]) for k in ("price_in", "price_out") if isinstance(m.get(k), (int, float))})
            for m in data["models"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def _write_cache(path: Path, fetched_at: float, models: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    rows = [{k: v for k, v in asdict(m).items() if k != "tested"} for m in models]
    tmp = tempfile.NamedTemporaryFile("w", dir=path.parent, encoding="utf-8", delete=False)
    try:
        with tmp:
            json.dump({"fetched_at": fetched_at, "models": rows}, tmp)
        os.replace(tmp.name, path)
    except OSError:
        Path(tmp.name).unlink(missing_ok=True)
        raise


def load(vendor: str, *, refresh: bool = False, now: Callable[[], float] = time.time, get=None,
         folder: Path | None = None, base_url: str | None = None, tested_path: Path | None = None) -> Catalog:
    """From the cache when under 24 h old (unless `refresh`), else the network, else the stale cache."""
    url = catalog_url(vendor, base_url)
    path = cache_path(vendor, folder)
    cached = _read_cache(path)
    t = now()
    if cached and not refresh and 0 <= t - cached[0] < TTL_S:
        cat = Catalog(vendor, cached[1], cached[0], "cache")
    else:
        try:
            models = parse(vendor, fetch(url, get))
        except CatalogError as exc:
            if not cached:
                raise CatalogError(f"could not fetch the {vendor} catalog ({exc}) and there is no cached copy") from None
            cat = Catalog(vendor, cached[1], cached[0], f"stale cache (network failed: {exc})")
        else:
            cat = Catalog(vendor, models, t, "network")
            try:
                _write_cache(path, t, models)
            except OSError:
                cat.source = "network (cache write failed)"
    tested = tested_ids(vendor, tested_path)
    for m in cat.models:
        m.tested = m.id in tested
    return cat


def to_json(cat: Catalog, models: list) -> dict:
    return {"vendor": cat.vendor, "fetched_at": cat.date, "source": cat.source, "models": [asdict(m) for m in models]}
