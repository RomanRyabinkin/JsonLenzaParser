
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

def _pick_name_en_first(rec: Dict[str, Any]) -> str:
    """Возвращает название валюты с приоритетом английского названия."""
    for key in ("label_en", "label_ru"):
        val = rec.get(key)
        if val:
            return re.sub(r"\s*\(.*?\)\s*", "", str(val)).strip()
    return rec.get("code") or rec.get("qid") or "unknown"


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

def _row_get(b: Dict[str, Any], key: str) -> Optional[str]:
    v = b.get(key, {}).get("value")
    return v if v else None

def _fetch_chunk(query: str) -> List[Dict[str, Any]]:
    js = _sparql_select(query)
    rows = js.get("results", {}).get("bindings", [])
    out: List[Dict[str, Any]] = []
    for b in rows:
        qid = (_row_get(b, "q") or "").split("/")[-1] or None
        out.append({
            "qid": qid,
            "label_en": _row_get(b, "label_en"),
            "label_ru": _row_get(b, "label_ru"),
            "code": _row_get(b, "code"),       # P498 — ISO 4217 / код крипты (BTC и т.п.)
            "symbol": _row_get(b, "symbol"),   # P487 — символ (₽, ₿, $...)
            "sitelinks": _to_int(_row_get(b, "sitelinks")),
        })
    return out

def fetch_all_currencies(limit: int = 25000, step: int = 5000) -> List[Dict[str, Any]]:
    """
    Возвращает список словарей:
    {qid, label_en, label_ru, code, symbol, sitelinks, is_crypto}
    Состоит из: фиатные валюты (instance of currency) + криптовалюты (subclass/instance of cryptocurrency).
    """
    out: List[Dict[str, Any]] = []

    # --- Фиатные ---
    offset = 0
    while True:
        q_fiat = f"""
        SELECT ?q ?label_en ?label_ru ?code ?symbol ?sitelinks WHERE {{
          ?q wdt:P31/wdt:P279* wd:Q8142 .   # currency
          OPTIONAL {{ ?q rdfs:label ?label_en FILTER (LANG(?label_en) = "en") }}
          OPTIONAL {{ ?q rdfs:label ?label_ru FILTER (LANG(?label_ru) = "ru") }}
          OPTIONAL {{ ?q wdt:P498 ?code }}
          OPTIONAL {{ ?q wdt:P487 ?symbol }}
          ?q wikibase:sitelinks ?sitelinks .
        }}
        LIMIT {step} OFFSET {offset}
        """
        rows = _fetch_chunk(q_fiat)
        if not rows: break
        for r in rows:
            r["is_crypto"] = False
        out += rows
        offset += step
        if offset >= limit: break
        time.sleep(0.25 + random.random()*0.25)

    # --- Криптовалюты ---
    offset = 0
    while True:
        q_crypto = f"""
        SELECT ?q ?label_en ?label_ru ?code ?symbol ?sitelinks WHERE {{
          ?q wdt:P31/wdt:P279* wd:Q13479982 .  # cryptocurrency
          OPTIONAL {{ ?q rdfs:label ?label_en FILTER (LANG(?label_en) = "en") }}
          OPTIONAL {{ ?q rdfs:label ?label_ru FILTER (LANG(?label_ru) = "ru") }}
          OPTIONAL {{ ?q wdt:P498 ?code }}     # BTC, ETH и т.д.
          OPTIONAL {{ ?q wdt:P487 ?symbol }}   # ₿ и т.п.
          ?q wikibase:sitelinks ?sitelinks .
        }}
        LIMIT {step} OFFSET {offset}
        """
        rows = _fetch_chunk(q_crypto)
        if not rows: break
        for r in rows:
            r["is_crypto"] = True
        out += rows
        offset += step
        if offset >= limit: break
        time.sleep(0.25 + random.random()*0.25)

    def key_fn(r: Dict[str, Any]) -> str:
        name_ru = (r.get("label_ru") or "").strip().lower()
        name_en = (r.get("label_en") or "").strip().lower()
        code = (r.get("code") or "").strip().lower()
        return code or name_ru or name_en or (r.get("qid") or "")

    seen = set(); uniq: List[Dict[str, Any]] = []
    for r in out:
        k = key_fn(r)
        if k and k not in seen:
            seen.add(k); uniq.append(r)


    uniq = [r for r in uniq if (r.get("code") or 0) or (int(r.get("sitelinks", 0)) >= 5)]
    return uniq

def _pick_name_ru_first(rec: Dict[str, Any]) -> str:
    for key in ("label_ru", "label_en"):
        val = rec.get(key)
        if val:
            return re.sub(r"\s*\(.*?\)\s*", "", str(val)).strip()
    return rec.get("code") or rec.get("qid") or "unknown"

def normalize_and_rank(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    Сортировка:
      1) фиат выше крипты,
      2) по числу сителинков (desc),
      3) наличие кода (есть — выше),
      4) по имени (asc, EN).
    Поле value: 1–10 -> 2, иначе value=rank.
    """
    def sort_key(r: Dict[str, Any]):
        fiat_first = 0 if (not r.get("is_crypto")) else 1
        sitelinks = int(r.get("sitelinks", 0))
        has_code = 1 if r.get("code") else 0
        name = _pick_name_en_first(r).lower()
        return (fiat_first, -sitelinks, -has_code, name)

    recs = sorted(recs, key=sort_key)

    items: List[Dict[str, Any]] = []
    for i, r in enumerate(recs, start=1):
        name = _pick_name_en_first(r)
        value = 2 if i <= 10 else i
        items.append({
            "name": name,
            "rank": i,
            "value": value,
            "kind": "currencies_all",
            "score": int(r.get("sitelinks", 0)),
            "meta": {
                "qid": r.get("qid"),
                "is_crypto": bool(r.get("is_crypto")),
                "code": r.get("code"),
                "symbol": r.get("symbol"),
                "labels": {
                    "ru": r.get("label_ru"),
                    "en": r.get("label_en"),
                }
            }
        })
    return items
