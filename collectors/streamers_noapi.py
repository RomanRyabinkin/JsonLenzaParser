from __future__ import annotations
import requests, time, random, re
from typing import Iterable, List

WD_ENDPOINT = "https://query.wikidata.org/sparql"
HEADERS = {
    "User-Agent": "LenzaDataParser/0.1 (+contact: @riabinkinroman826@gmail.com)",
    "Accept": "application/sparql-results+json",
}


def _wd_query_paged(query_core: str, *, page_size: int = 10000, max_pages: int = 20, sleep: float = 1.0):
    """Постранично забираем результаты SPARQL.
       Не жадничаем: лимиты WDQS — общие для всех."""
    all_rows = []
    for page in range(max_pages):
        q = f"{query_core}\nLIMIT {page_size} OFFSET {page * page_size}"
        r = requests.get(
            WD_ENDPOINT,
            params={"query": q, "format": "json"},
            headers=HEADERS,
            timeout=60,
        )
        r.raise_for_status()
        rows = r.json()["results"]["bindings"]
        if not rows:
            break
        all_rows.extend(rows)
        time.sleep(sleep + random.random() * 0.3)
    return all_rows


def _clean_handle(s: str) -> str:
    s = re.sub(r"\s+", "", s)
    return s


def wikidata_twitch_handles(max_pages: int = 10) -> list[str]:
    query = """
    SELECT ?handle WHERE {
      ?item wdt:P5797 ?handle .
    }
    """
    rows = _wd_query_paged(query, max_pages=max_pages)
    out = []
    seen = set()
    for b in rows:
        h = _clean_handle(b["handle"]["value"])
        key = h.lower()
        if h and key not in seen:
            seen.add(key)
            out.append(h)
    return out


def wikidata_youtube_handles(max_pages: int = 10) -> list[str]:
    query = """
    SELECT ?handle ?channel WHERE {
      ?item wdt:P2397 ?channel .
      OPTIONAL { ?item wdt:P11245 ?handle. }
      ?item wdt:P106 wd:Q17125263 .
    }
    """
    rows = _wd_query_paged(query, max_pages=max_pages)
    out = []
    seen = set()
    for b in rows:
        h = b.get("handle", {}).get("value") or b.get("channel", {}).get("value")
        h = _clean_handle(h)
        key = h.lower()
        if h and key not in seen:
            seen.add(key)
            out.append(h)
    return out


def collect_streamers_noapi(
        seed: Iterable[str] | None = None,
        *, twitch_pages: int = 10, youtube_pages: int = 10
) -> list[str]:
    names = []
    try:
        names += wikidata_twitch_handles(max_pages=twitch_pages)
    except Exception as e:
        print(f"[WARN] wikidata_twitch_handles failed: {e}")
    try:
        names += wikidata_youtube_handles(max_pages=youtube_pages)
    except Exception as e:
        print(f"[WARN] wikidata_youtube_handles failed: {e}")
    if seed:
        names += list(seed)

    # Дедуп и лёгкая нормализация
    seen = set()
    out = []
    for n in names:
        key = n.strip().lower()
        if key and key not in seen:
            seen.add(key)
            out.append(n.strip())
    return out
