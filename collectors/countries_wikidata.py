
from __future__ import annotations
import os, time, random, requests
from typing import List, Dict
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

WD_SPARQL = "https://query.wikidata.org/sparql"

HEADERS = {
    "User-Agent": "LenzaDataParser/0.4 (+contact: you@example.com)",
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

def _safe_post(query: str, *, timeout=90):
    verify_flag = True
    data = {"query": query, "format": "json"}
    for attempt in range(6):
        try:
            h = dict(SESS.headers); h.setdefault("Connection", "close")
            r = SESS.post(WD_SPARQL, data=data, headers=h, timeout=timeout, verify=verify_flag)
            if r.status_code >= 400:
                # WDQS иногда возвращает 200 с сообщением об ошибке в тексте, но тут покрываем явные коды.
                raise requests.HTTPError(f"{r.status_code} {r.text[:200]}")
            return r
        except requests.exceptions.SSLError:
            if os.getenv("LENZA_INSECURE_SSL", "0") == "1" and attempt >= 2:
                verify_flag = False
            time.sleep(0.6 * (attempt + 1))
        except requests.RequestException:
            time.sleep(0.6 * (attempt + 1))
    raise RuntimeError("SPARQL request failed after retries")

LIST_QIDS = """
SELECT DISTINCT ?item WHERE {
  { ?item wdt:P31 wd:Q3624078 . }        # sovereign state
  UNION { ?item wdt:P463 wd:Q1065 . }    # member of UN
  UNION { ?item wdt:P31 wd:Q6256 . }     # country (подстраховка)
}
"""

DETAILS_TEMPLATE = """
SELECT ?item ?itemLabel ?itemLabel_ru ?alpha2 ?alpha3 ?numeric ?population ?capitalLabel ?regionLabel WHERE {
  VALUES ?item { %ITEMS% }
  OPTIONAL { ?item wdt:P297 ?alpha2 . }      # ISO 3166-1 alpha-2
  OPTIONAL { ?item wdt:P298 ?alpha3 . }      # ISO 3166-1 alpha-3
  OPTIONAL { ?item wdt:P299 ?numeric . }     # ISO 3166-1 numeric
  OPTIONAL { ?item wdt:P1082 ?population . } # population
  OPTIONAL { ?item wdt:P36 ?capital . }      # capital
  OPTIONAL { ?item wdt:P30 ?region . }       # continent
  SERVICE wikibase:label { bd:serviceParam wikibase:language "en,ru"; }
}
"""

def _parse_rows(rows) -> List[Dict]:
    out = []
    seen = set()
    for b in rows:
        def val(col):
            v = (b.get(col) or {}).get("value", "")
            return v.strip() if isinstance(v, str) else v
        name_en = val("itemLabel")
        name_ru = val("itemLabel_ru") or name_en
        alpha2  = (val("alpha2") or "").upper()
        alpha3  = (val("alpha3") or "").upper()
        numeric = val("numeric")
        capital = val("capitalLabel")
        region  = val("regionLabel")
        pop_raw = val("population")
        try:
            population = int(float(pop_raw)) if pop_raw else 0
        except Exception:
            population = 0
        key = (alpha2 or alpha3 or name_en).lower()
        if not name_en or key in seen:
            continue
        seen.add(key)
        out.append({
            "name": name_en,
            "name_ru": name_ru,
            "alpha2": alpha2,
            "alpha3": alpha3,
            "numeric": numeric,
            "capital": capital,
            "region": region,
            "population": population,
        })
    return out

def fetch_countries_batched(batch_size: int = 70, sleep: float = 0.35) -> List[Dict]:
    # Получаем QIDs
    qids_resp = _safe_post(LIST_QIDS, timeout=120)
    q_rows = qids_resp.json().get("results", {}).get("bindings", [])
    qids = []
    for r in q_rows:
        uri = r["item"]["value"]  # e.g. https://www.wikidata.org/entity/Q159
        qids.append("wd:" + uri.rsplit("/", 1)[-1])

    out: List[Dict] = []
    for i in range(0, len(qids), batch_size):
        chunk = qids[i:i+batch_size]
        q = DETAILS_TEMPLATE.replace("%ITEMS%", " ".join(chunk))
        resp = _safe_post(q, timeout=120)
        rows = resp.json().get("results", {}).get("bindings", [])
        out.extend(_parse_rows(rows))
        time.sleep(sleep + random.random()*0.2)
    return out

def rank_countries(countries: List[Dict]) -> List[Dict]:
    countries = [c for c in countries if c.get("name")]
    countries.sort(key=lambda c: (-int(c.get("population", 0)), c["name"].lower()))
    items = []
    for i, c in enumerate(countries, start=1):
        value = 2 if i <= 10 else i
        items.append({
            "name": c["name"],
            "name_ru": c.get("name_ru") or c["name"],
            "alpha2": c.get("alpha2", ""),
            "alpha3": c.get("alpha3", ""),
            "numeric": c.get("numeric", ""),
            "capital": c.get("capital", ""),
            "region": c.get("region", ""),
            "population": int(c.get("population", 0)),
            "rank": i,
            "value": value,
            "kind": "countries"
        })
    return items
