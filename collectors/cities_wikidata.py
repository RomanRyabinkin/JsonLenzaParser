from __future__ import annotations
import os, time, random, requests, re
from typing import List, Dict
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

WD_SPARQL = "https://query.wikidata.org/sparql"

HEADERS = {
    "User-Agent": "LenzaDataParser/0.2 (+contact: your-email@example.com)",
    "Accept": "application/sparql-results+json",
}


def _make_session() -> requests.Session:
    s = requests.Session()
    retry = Retry(
        total=6, connect=6, read=6,
        backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=["GET", "POST"],
        raise_on_status=False,
    )
    s.mount("https://", HTTPAdapter(max_retries=retry, pool_connections=10, pool_maxsize=20))
    s.headers.update(HEADERS)
    return s


SESS = _make_session()


def _safe_req(url: str, *, params=None, timeout=60):
    verify_flag = True
    for attempt in range(6):
        try:
            h = dict(SESS.headers);
            h.setdefault("Connection", "close")
            r = SESS.get(url, params=params, headers=h, timeout=timeout, verify=verify_flag)
            if r.status_code >= 400:
                raise requests.HTTPError(f"{r.status_code} {r.text[:200]}")
            return r
        except requests.exceptions.SSLError:
            if os.getenv("LENZA_INSECURE_SSL", "0") == "1" and attempt >= 2:
                verify_flag = False  # в крайнем случае
            time.sleep(0.6 * (attempt + 1))
        except requests.RequestException:
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError("WDQS request failed after retries")


def _paged_query(query_core: str, limit: int = 5000, max_pages: int = 200, sleep: float = 0.4):
    all_rows = []
    for page in range(max_pages):
        q = f"""{query_core}
LIMIT {limit} OFFSET {page * limit}"""
        r = _safe_req(WD_SPARQL, params={"query": q, "format": "json"}, timeout=120)
        js = r.json()
        rows = js.get("results", {}).get("bindings", [])
        if not rows:
            break
        all_rows.extend(rows)
        time.sleep(sleep + random.random() * 0.2)
    return all_rows



CITY_TYPES = ["wd:Q515", "wd:Q7930989", "wd:Q1549591", "wd:Q1637706"]


def _build_query(qtype: str) -> str:
    return f"""
SELECT ?item ?itemLabel ?countryLabel ?pop WHERE {{
  ?item wdt:P31/wdt:P279* {qtype} .
  OPTIONAL {{ ?item wdt:P1082 ?pop . }}
  OPTIONAL {{ ?item wdt:P17 ?country . }}
  SERVICE wikibase:label {{
    bd:serviceParam wikibase:language "en,ru" .
  }}
}}
"""


def collect_cities(max_pages_per_type: int = 80, per_page: int = 5000) -> List[Dict]:
    out = []
    seen = set()
    for qtype in CITY_TYPES:
        rows = _paged_query(_build_query(qtype), limit=per_page, max_pages=max_pages_per_type)
        for b in rows:
            name = (b.get("itemLabel", {}) or {}).get("value", "").strip()
            country = (b.get("countryLabel", {}) or {}).get("value", "").strip()
            pop_raw = (b.get("pop", {}) or {}).get("value")
            try:
                pop = int(float(pop_raw)) if pop_raw is not None else 0
            except Exception:
                pop = 0
            if not name:
                continue
            key = (name.lower(), country.lower())
            if key in seen:
                continue
            seen.add(key)
            out.append({"name": name, "country": country, "population": pop})
    return out


def normalize_and_rank(cities: List[Dict]) -> List[Dict]:
    cities = [c for c in cities if c.get("name")]
    cities.sort(key=lambda c: (-int(c.get("population", 0)), c["name"].lower()))
    items = []
    for i, c in enumerate(cities, start=1):
        value = 2 if i <= 10 else i
        items.append({
            "name": c["name"],
            "country": c.get("country", ""),
            "population": int(c.get("population", 0)),
            "rank": i,
            "value": value,
            "kind": "cities"
        })
    return items
