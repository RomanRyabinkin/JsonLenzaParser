
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional
import requests
from string import Template

try:
    import requests_cache
except Exception:
    requests_cache = None

WD_SPARQL = "https://query.wikidata.org/sparql"
_UA = "LenzaDataParser/1.0 (+https://example.invalid; contact@example.com)"

def _session() -> requests.Session:
    if requests_cache:
        sess = requests_cache.CachedSession(
            "http_cache",
            backend="sqlite",
            expire_after=6 * 3600,
            allowable_methods=("GET", "POST"),
            allowable_codes=(200,),
            stale_if_error=True,
        )
    else:
        sess = requests.Session()
    sess.headers.update({
        "User-Agent": _UA,
        "Accept": "application/sparql-results+json, application/json;q=0.9, */*;q=0.1",
    })
    adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0)
    sess.mount("https://", adapter); sess.mount("http://", adapter)
    return sess

def _sparql_select(query: str, *, timeout: int = 70, retries: int = 7) -> Dict[str, Any]:
    s = _session()
    last_exc: Optional[Exception] = None
    for i in range(retries):
        try:
            r = s.post(WD_SPARQL, data={"query": query, "format": "json"}, timeout=timeout)
            if r.status_code in (429, 502, 503, 504):
                retry_after = int((r.headers.get("Retry-After") or "0") or 0)
                delay = max(2 * (i + 1), retry_after) + random.uniform(0.2, 1.2)
                time.sleep(delay)
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last_exc = e
            time.sleep(1.2 * (i + 1) + random.uniform(0.4, 1.6))
    raise RuntimeError(f"SPARQL request failed after retries: {last_exc!r}")

def _page(query_tpl: str, *, limit: int, step: int) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    offset = 0
    cur_step = max(200, step)
    tpl = Template(query_tpl)
    while offset < limit:
        q = tpl.substitute(limit=cur_step, offset=offset)
        try:
            js = _sparql_select(q)
            rows = js.get("results", {}).get("bindings", [])
            if not rows:
                break
            out.extend(rows)
            offset += cur_step
        except Exception as e:
            if cur_step > 200:
                new_step = max(200, cur_step // 2)
                print(f"[WARN] page failed at offset={offset}; decreasing step to {new_step} and retry… ({e})")
                cur_step = new_step
                time.sleep(1.5 + random.random())
                continue
            print(f"[WARN] page failed at offset={offset} with minimal step; sleeping and retrying once… ({e})")
            time.sleep(5 + random.random()*2)
            js = _sparql_select(q)
            rows = js.get("results", {}).get("bindings", [])
            if not rows:
                break
            out.extend(rows)
            offset += cur_step
        time.sleep(0.3 + random.random() * 0.4)
    return out

def _gv(b: Dict[str, Any], key: str) -> Optional[str]:
    v = b.get(key, {}).get("value")
    return v if v else None

def fetch_given_names(*, limit: int = 400_000, step: int = 2_000) -> List[Dict[str, Any]]:
    query_tpl = """
    SELECT ?q ?label_en ?label_ru ?sitelinks WHERE {
      VALUES ?cls { wd:Q202444 }             # given name
      ?q wdt:P31 ?cls .
      OPTIONAL { ?q rdfs:label ?label_en FILTER (LANG(?label_en)="en") }
      OPTIONAL { ?q rdfs:label ?label_ru FILTER (LANG(?label_ru)="ru") }
      OPTIONAL { ?q wikibase:sitelinks ?sitelinks }
    }
    ORDER BY ?q
    LIMIT $limit OFFSET $offset
    """
    rows = _page(query_tpl, limit=limit, step=step)
    out: List[Dict[str, Any]] = []
    for b in rows:
        out.append({
            "qid": (_gv(b, "q") or "").split("/")[-1],
            "label_en": _gv(b, "label_en"),
            "label_ru": _gv(b, "label_ru"),
            "sitelinks": int(float(_gv(b, "sitelinks") or "0")),
            "kind": "given",
        })
    return out

def fetch_surnames(*, limit: int = 400_000, step: int = 2_000) -> List[Dict[str, Any]]:
    query_tpl = """
    SELECT ?q ?label_en ?label_ru ?sitelinks WHERE {
      VALUES ?cls { wd:Q101352 }             # family name (surname)
      ?q wdt:P31 ?cls .
      OPTIONAL { ?q rdfs:label ?label_en FILTER (LANG(?label_en)="en") }
      OPTIONAL { ?q rdfs:label ?label_ru FILTER (LANG(?label_ru)="ru") }
      OPTIONAL { ?q wikibase:sitelinks ?sitelinks }
    }
    ORDER BY ?q
    LIMIT $limit OFFSET $offset
    """
    rows = _page(query_tpl, limit=limit, step=step)
    out: List[Dict[str, Any]] = []
    for b in rows:
        out.append({
            "qid": (_gv(b, "q") or "").split("/")[-1],
            "label_en": _gv(b, "label_en"),
            "label_ru": _gv(b, "label_ru"),
            "sitelinks": int(float(_gv(b, "sitelinks") or "0")),
            "kind": "surname",
        })
    return out

def _pick_name(r: Dict[str, Any]) -> str:
    for k in ("label_en", "label_ru"):
        v = r.get(k)
        if v:
            s = re.sub(r"\s*\(.*?\)\s*", "", str(v)).strip()
            if s:
                return s
    return r.get("qid", "unknown")

def normalize_and_rank(given: List[Dict[str, Any]],
                       surnames: Optional[List[Dict[str, Any]]] = None) -> List[Dict[str, Any]]:
    combined: List[Dict[str, Any]] = []
    combined.extend(given or [])
    if surnames:
        combined.extend(surnames)

    seen = set()
    uniq: List[Dict[str, Any]] = []
    for r in combined:
        name = _pick_name(r)
        key = (name.lower(), r.get("kind", "given"))
        if key in seen:
            continue
        seen.add(key)
        uniq.append({**r, "name": name})

    uniq.sort(key=lambda r: (-int(r.get("sitelinks", 0)), r["name"].lower()))

    items: List[Dict[str, Any]] = []
    for i, r in enumerate(uniq, start=1):
        value = 2 if i <= 10 else i
        items.append({
            "name": r["name"],
            "rank": i,
            "value": value,
            "kind": "names",
            "meta": {
                "qid": r.get("qid"),
                "type": r.get("kind"),
                "label_en": r.get("label_en"),
                "label_ru": r.get("label_ru"),
                "sitelinks": int(r.get("sitelinks", 0)),
            }
        })
    return items