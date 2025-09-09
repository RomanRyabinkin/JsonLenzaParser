
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional
import requests

WD_SPARQL = "https://query.wikidata.org/sparql"

_UA_POOL = [
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/124 Safari/537.36",
    "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/123 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17 Safari/605.1.15",
]

def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update({
        "User-Agent": random.choice(_UA_POOL),
        "Accept": "application/sparql-results+json, application/json;q=0.9, */*;q=0.1",
    })
    adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0)
    s.mount("https://", adapter); s.mount("http://", adapter)
    return s

def _sparql_select(query: str, *, retries: int = 6, timeout: int = 40) -> Dict[str, Any]:
    sess = _session(); last_exc: Optional[Exception] = None
    for i in range(retries):
        try:
            r = sess.get(WD_SPARQL, params={"query": query, "format": "json"}, timeout=timeout)
            if r.status_code == 429:
                time.sleep(2.0 * (i + 1) + random.random()); continue
            r.raise_for_status(); return r.json()
        except Exception as e:
            last_exc = e
            time.sleep(1.2 * (i + 1) + random.random())
            sess.headers["User-Agent"] = random.choice(_UA_POOL)
    raise RuntimeError(f"SPARQL request failed after retries: {last_exc!r}")

def _to_int(x: Optional[str]) -> int:
    if x is None: return 0
    try:
        return int(float(x))
    except Exception:
        return 0

def fetch_regions(limit: int = 200000, step: int = 20000) -> List[Dict[str, Any]]:
    """
    Тянет все админ-единицы 1-го уровня (states, provinces, oblasts, SAR и т.п.)
    Поля: qid, label_en, label_ru, country_qid, country_en, iso2, population, area, sitelinks
    """
    out: List[Dict[str, Any]] = []
    offset = 0

    while True:
        q = f"""
        SELECT ?q ?label_en ?label_ru ?country ?country_en ?iso2
               (MAX(?pop) AS ?population)
               (SAMPLE(?area) AS ?area)
               (SAMPLE(?slinks) AS ?sitelinks)
        WHERE {{
          # Первый уровень админ-деления
          ?q wdt:P31/wdt:P279* wd:Q10864048 .

          OPTIONAL {{ ?q rdfs:label ?label_en FILTER (LANG(?label_en) = "en") }}
          OPTIONAL {{ ?q rdfs:label ?label_ru FILTER (LANG(?label_ru) = "ru") }}

          OPTIONAL {{
            ?q wdt:P17 ?country .
            OPTIONAL {{ ?country rdfs:label ?country_en FILTER (LANG(?country_en) = "en") }}
          }}

          OPTIONAL {{ ?q wdt:P300 ?iso2 }}       # ISO 3166-2
          OPTIONAL {{ ?q wdt:P1082 ?pop }}       # population
          OPTIONAL {{ ?q wdt:P2046 ?area }}      # area
          OPTIONAL {{ ?q wikibase:sitelinks ?slinks }}
        }}
        GROUP BY ?q ?label_en ?label_ru ?country ?country_en ?iso2
        LIMIT {step} OFFSET {offset}
        """
        js = _sparql_select(q)
        rows = js.get("results", {}).get("bindings", [])
        if not rows:
            break

        for b in rows:
            gv = lambda k: (b.get(k) or {}).get("value")
            qid = (gv("q") or "").split("/")[-1] or None
            out.append({
                "qid": qid,
                "label_en": gv("label_en"),
                "label_ru": gv("label_ru"),
                "country_qid": (gv("country") or "").split("/")[-1] or None,
                "country_en": gv("country_en"),
                "iso2": gv("iso2"),
                "population": _to_int(gv("population")),
                "area": _to_int(gv("area")),
                "sitelinks": _to_int(gv("sitelinks")),
            })

        offset += step
        if offset >= limit:
            break
        time.sleep(0.25 + random.random() * 0.35)

    seen = set(); uniq = []
    for r in out:
        qid = r.get("qid")
        if qid and qid not in seen:
            seen.add(qid); uniq.append(r)
    return uniq

def _pick_name_en_first(rec: Dict[str, Any]) -> str:
    for key in ("label_en", "label_ru"):
        val = rec.get(key)
        if val:
            return re.sub(r"\\s*\\(.*?\\)\\s*", "", str(val)).strip()
    return rec.get("iso2") or rec.get("qid") or "unknown"

def normalize_and_rank(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Сортировка:
      1) по населению desc (если есть),
      2) по числу sitelinks desc (как прокси значимости),
      3) по имени asc (EN).
    value: 1–10 -> 2; иначе value = rank.
    """
    def sort_key(r: Dict[str, Any]):
        return (-int(r.get("population", 0)),
                -int(r.get("sitelinks", 0)),
                _pick_name_en_first(r).lower())

    recs = sorted(recs, key=sort_key)

    items: List[Dict[str, Any]] = []
    for i, r in enumerate(recs, start=1):
        name = _pick_name_en_first(r)
        value = 2 if i <= 10 else i
        items.append({
            "name": name,
            "rank": i,
            "value": value,
            "kind": "regions",
            "score": int(r.get("population", 0)),
            "meta": {
                "qid": r.get("qid"),
                "country": {
                    "qid": r.get("country_qid"),
                    "name_en": r.get("country_en"),
                },
                "codes": {
                    "iso3166_2": r.get("iso2"),
                },
                "stats": {
                    "population": r.get("population"),
                    "area_km2": r.get("area"),
                    "sitelinks": r.get("sitelinks"),
                },
                "labels": {
                    "en": r.get("label_en"),
                    "ru": r.get("label_ru"),
                }
            }
        })
    return items
