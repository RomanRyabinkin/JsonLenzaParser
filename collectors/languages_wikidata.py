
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

def _sparql_select(query: str, *, retries: int = 6, timeout: int = 30) -> Dict[str, Any]:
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

def fetch_languages(limit: int = 20000, step: int = 5000) -> List[Dict[str, Any]]:
    """
    Возвращает записи языков:
    qid, label_en, label_ru, endonym, iso1, iso2, iso3, wmcode, speakers (int)
    """
    out: List[Dict[str, Any]] = []
    offset = 0
    while True:
        q = f"""
        SELECT ?q ?label_en ?label_ru ?endonym ?iso1 ?iso2 ?iso3 ?wmcode (MAX(?speakersVal) AS ?speakers) WHERE {{
          ?q wdt:P31/wdt:P279* wd:Q34770 .

          OPTIONAL {{ ?q rdfs:label ?label_en FILTER (LANG(?label_en) = "en") }}
          OPTIONAL {{ ?q rdfs:label ?label_ru FILTER (LANG(?label_ru) = "ru") }}
          OPTIONAL {{ ?q wdt:P1705 ?endonym }}     # native label
          OPTIONAL {{ ?q wdt:P218 ?iso1 }}         # ISO 639-1
          OPTIONAL {{ ?q wdt:P219 ?iso2 }}         # ISO 639-2
          OPTIONAL {{ ?q wdt:P220 ?iso3 }}         # ISO 639-3
          OPTIONAL {{ ?q wdt:P424 ?wmcode }}       # Wikimedia code

          # speakers как amount (избегаем blank node от somevalue/novalue)
          OPTIONAL {{
            ?q p:P1098/psv:P1098 ?v .
            ?v wikibase:quantityAmount ?speakersVal .
          }}
        }}
        GROUP BY ?q ?label_en ?label_ru ?endonym ?iso1 ?iso2 ?iso3 ?wmcode
        LIMIT {step} OFFSET {offset}
        """
        js = _sparql_select(q)
        rows = js.get("results", {}).get("bindings", [])
        if not rows:
            break
        for b in rows:
            def gv(k: str) -> Optional[str]:
                v = b.get(k, {}).get("value"); return v if v else None
            out.append({
                "qid": (gv("q") or "").split("/")[-1] or None,
                "label_en": gv("label_en"),
                "label_ru": gv("label_ru"),
                "endonym": gv("endonym"),
                "iso1": gv("iso1"), "iso2": gv("iso2"), "iso3": gv("iso3"),
                "wmcode": gv("wmcode"),
                "speakers": _to_int(gv("speakers")),
            })
        offset += step
        if offset >= limit: break
        time.sleep(0.2 + random.random() * 0.3)

    seen = set(); uniq = []
    for r in out:
        qid = r.get("qid")
        if qid and qid not in seen:
            seen.add(qid); uniq.append(r)
    return uniq

def _pick_name(rec: Dict[str, Any]) -> str:
    for key in ("label_en", "label_ru", "endonym", "qid"):
        val = rec.get(key)
        if val:
            s = re.sub(r"\s*\(.*?\)\s*", "", str(val)).strip()
            return s
    return "unknown"

def normalize_and_rank(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def sort_key(r: Dict[str, Any]):
        has_iso1 = 1 if r.get("iso1") else 0
        return (-int(r.get("speakers", 0)), -has_iso1, _pick_name(r).lower())

    recs = sorted(recs, key=sort_key)
    items: List[Dict[str, Any]] = []
    for i, r in enumerate(recs, start=1):
        name = _pick_name(r)
        value = 2 if i <= 10 else i
        items.append({
            "name": name,
            "rank": i,
            "value": value,
            "kind": "languages",
            "score": int(r.get("speakers", 0)),
            "meta": {
                "qid": r.get("qid"),
                "label_en": r.get("label_en"),
                "label_ru": r.get("label_ru"),
                "endonym": r.get("endonym"),
                "codes": {
                    "iso639_1": r.get("iso1"),
                    "iso639_2": r.get("iso2"),
                    "iso639_3": r.get("iso3"),
                    "wmcode": r.get("wmcode"),
                }
            }
        })
    return items
