# collectors/brands_wikidata.py
from __future__ import annotations

import json
import random
import re
import string
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# --- опциональный http-кэш (ускоряет повторы) ---
try:
    import requests_cache

    requests_cache.install_cache("cache/http_enwiki_brands", expire_after=60 * 60 * 24)
except Exception:
    pass

# ---------------------- Константы ----------------------
_UA_POOL = [
    "LenzaDataParser/1.0 (+contact@example.com) Python-requests",
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/124 Safari/537.36",
    "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Version/17 Safari/605.1.15",
]
ENWIKI_API = "https://en.wikipedia.org/w/api.php"

# Больше корней = шире охват
WIKI_BRAND_ROOTS = [
    "Category:Brands",
    "Category:Brand name products",
    "Category:Corporate brands",
    "Category:Clothing brands",
    "Category:Footwear brands",
    "Category:Cosmetics brands",
    "Category:Skincare brands",
    "Category:Luxury brands",
    "Category:Jewellery brands",
    "Category:Watch brands",
    "Category:Sportswear brands",
    "Category:Eyewear brands",
    "Category:Toy brands",
    "Category:Retail brands",
    "Category:Electronics brands",
    "Category:Mobile phone brands",
    "Category:Home appliance brands",
    "Category:Audio equipment manufacturers",
    "Category:Computer hardware companies",
    "Category:Software companies",
    "Category:Video game companies",
    "Category:Automobile marques",
    "Category:Motorcycle manufacturers",
    "Category:Bicycle manufacturers",
    "Category:Sports equipment brands",
    "Category:Pharmaceutical brands",
    "Category:Brand name drugs",
    "Category:Food brands",
    "Category:Snack food brands",
    "Category:Confectionery brands",
    "Category:Breakfast cereals",
    "Category:Soft drink brands",
    "Category:Energy drink brands",
    "Category:Tea brands",
    "Category:Coffee brands",
    "Category:Beer brands",
    "Category:Wine brands",
    "Category:Whisky brands",
    "Category:Vodka brands",
    "Category:Rum brands",
    "Category:Gin brands",
    "Category:Tequila brands",
    "Category:Supermarket brands",
    "Category:Financial services companies",
    "Category:Bank brands",
    "Category:Insurance companies",
    "Category:Airline brands",
    "Category:Hotel chains",
    "Category:Restaurant chains",
    "Category:Fast-food chains",
]

# ---------------------- HTTP клиент с ретраями ----------------------
def _http() -> requests.Session:
    s = requests.Session()
    s.headers.update({"User-Agent": random.choice(_UA_POOL), "Accept": "application/json"})
    retry = Retry(
        total=8,
        connect=8,
        read=8,
        backoff_factor=0.6,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=True,
    )
    ad = HTTPAdapter(max_retries=retry, pool_connections=64, pool_maxsize=64)
    s.mount("https://", ad)
    s.mount("http://", ad)
    return s


def _wiki_cat_members_page(sess: requests.Session, cmtitle: str, cont: Optional[str] = None, *, retries: int = 4) -> dict:
    params = {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": cmtitle,
        "cmlimit": 500,
        "cmtype": "page|subcat",
        "cmprop": "title|ns",
        "format": "json",
    }
    if cont:
        params["cmcontinue"] = cont

    for i in range(retries):
        try:
            r = sess.get(ENWIKI_API, params=params, timeout=45)
            r.raise_for_status()
            return r.json()
        except (requests.exceptions.ConnectionError, requests.exceptions.Timeout, requests.exceptions.ChunkedEncodingError) as e:
            sleep = 0.8 * (i + 1) + random.random()
            print(f"[WARN] enwiki transient error ({type(e).__name__}), retry {i+1}/{retries} in {sleep:.1f}s")
            time.sleep(sleep)
            continue
    print(f"[WARN] enwiki page failed for {cmtitle}, skipping this window")
    return {"query": {"categorymembers": []}}


# ---------------------- Нормализация названий брендов ----------------------
# убираем скобки, множественные пробелы
_RE_PAREN = re.compile(r"\s*\(.*?\)\s*")
_RE_WS = re.compile(r"\s+")

# список юридических суффиксов (якорим по концу имени)
# покрывает англо-, евро- и азиатские варианты: Inc., Ltd, LLC, PLC, AG, GmbH, S.A., S.p.A., BV, NV, Oy, AB, ASA, AS,
# OÜ, KK/株式会社, Pty Ltd, Pte Ltd, Sdn Bhd, BVBA, SARL, SAS, SE, SRL, Kft., Rt., Zrt., Sp. z o.o., OOO, SA de CV ...
_SUFFIXES = [
    r"inc\.?|incorporated",
    r"corp\.?|corporation",
    r"co\.?|company",
    r"ltd\.?|limited",
    r"llc",
    r"llp",
    r"plc",
    r"ag",
    r"gmbh",
    r"s\.?a\.?(?: de c\.?v\.?)?",
    r"s\.?p\.?a\.?",
    r"sarl",
    r"sas",
    r"se",
    r"bv|b\.?v\.?",
    r"nv|n\.?v\.?",
    r"oy",
    r"ab",
    r"asa",
    r"as",
    r"oü",
    r"kk|k\.?k\.?|kabushiki\s+kaisha",
    r"pty\.?\s+ltd\.?",
    r"pte\.?\s+ltd\.?",
    r"sdn\s+bhd",
    r"bvba",
    r"srl|s\.?r\.?l\.?",
    r"kft\.?",
    r"rt\.?|zrt\.?",
    r"sp\.?\s*z\.?\s*o\.?\s*o\.?",
    r"ooo",
]
_SUFFIX_RE = re.compile(
    r"(?:,|\s)+(?:" + "|".join(_SUFFIXES) + r")\.?$",
    flags=re.IGNORECASE,
)

_LEADING_ARTICLES = re.compile(r"^(the|a|an)\s+", re.IGNORECASE)

def _strip_legal_suffixes(name: str) -> str:
    # удаляем юридические хвосты цепочкой (могут встретиться два подряд)
    prev = None
    cur = name.strip().rstrip(",.;·•|")
    while prev != cur:
        prev = cur
        cur = _SUFFIX_RE.sub("", cur).strip().rstrip(",.;·•|")
    return cur

def _normalize_brand_title(title: str) -> str:
    # 1) убираем подчёркивания, подстраницы "#", приводим пробелы
    t = title.replace("_", " ").split("#", 1)[0].strip()
    # 2) выбрасываем содержимое скобок "(...)" — часто регионы/тип юрлица
    t = _RE_PAREN.sub("", t).strip()
    t = _RE_WS.sub(" ", t).strip()
    # 3) режем юридические окончания: Inc., Ltd, LLC, PLC, GmbH, ...
    t = _strip_legal_suffixes(t)
    # 4) удаляем артикль "The " в начале (если дальше ещё что-то осмысленное)
    t2 = _LEADING_ARTICLES.sub("", t).strip()
    if len(t2) >= 3:
        t = t2
    # 5) финальный клинап
    t = _RE_WS.sub(" ", t).strip(" ,.;·•|-")
    return t


# ---------------------- Генератор брендов с enwiki ----------------------
def iter_wikipedia_brands(depth: int = 5, max_pages: int = 900_000):
    """BFS по категориям брендов; генератор устойчив к сетевым сбоям, просто пропускает неудачные окна."""
    sess = _http()
    roots = list(dict.fromkeys(WIKI_BRAND_ROOTS))
    queue: List[Tuple[str, int]] = [(r, 0) for r in roots]
    seen_cats: set[str] = set(r for r, _ in queue)
    seen_pages: set[str] = set()

    while queue and len(seen_pages) < max_pages:
        cat, lvl = queue.pop(0)
        cont: Optional[str] = None
        while True:
            js = _wiki_cat_members_page(sess, cat, cont)
            cms = js.get("query", {}).get("categorymembers", []) if isinstance(js, dict) else []
            for it in cms:
                title = (it.get("title") or "").strip()
                ns = it.get("ns")
                if ns == 14 and lvl < depth:
                    if title and title not in seen_cats:
                        seen_cats.add(title)
                        queue.append((title, lvl + 1))
                elif ns == 0:
                    norm = _normalize_brand_title(title)
                    if norm and norm.lower() not in seen_pages:
                        seen_pages.add(norm.lower())
                        yield norm
                        if len(seen_pages) >= max_pages:
                            return
            cont = js.get("continue", {}).get("cmcontinue") if isinstance(js, dict) else None
            if not cont:
                break
            time.sleep(0.05 + random.random() * 0.07)
        time.sleep(0.06 + random.random() * 0.12)


# ---------------------- Шардинг с авто-резюмом ----------------------
def build_brands_streaming(
    target_total: int = 1_000_000,
    shard_size: int = 50_000,
    out_dir: Path = Path("out"),
    basename: str = "brands",
    depth: int = 5,
) -> None:
    """Стримит бренды с enwiki, пишет JSON-файлы шардами, резюмируется по уже созданным шард-файлам."""
    out_dir.mkdir(parents=True, exist_ok=True)

    # резюм: прочитаем уже записанные шарды и восстановим seen + счётчики
    seen: set[str] = set()
    total_written = 0
    part_idx = 1
    while True:
        p = out_dir / f"{basename}_part_{part_idx:03d}.json"
        if not p.exists():
            break
        try:
            with p.open("r", encoding="utf-8") as f:
                data = json.load(f)
            for r in data:
                nm = _normalize_brand_title((r.get("name") or "").strip())
                if nm:
                    seen.add(nm.lower())
            total_written += len(data)
            part_idx += 1
        except Exception:
            # повреждённый/частично записанный файл — прекращаем резюм дальше
            break

    buf: List[Dict[str, Any]] = []

    def flush():
        nonlocal buf, part_idx, total_written
        if not buf:
            return
        path = out_dir / f"{basename}_part_{part_idx:03d}.json"
        with path.open("w", encoding="utf-8") as f:
            json.dump(buf, f, ensure_ascii=False, indent=2)
        print(f"[OK] {basename}: {len(buf)} → {path}")
        for r in buf:
            seen.add(r["name"].lower())
        total_written += len(buf)
        buf = []
        part_idx += 1

    print("[INFO] streaming enwiki…")
    try:
        for title in iter_wikipedia_brands(depth=depth, max_pages=target_total * 2):
            name = _normalize_brand_title(title)
            if not name:
                continue
            key = name.lower()
            if key in seen:
                continue

            i = total_written + len(buf) + 1
            value = 2 if i <= 10 else (9999 if i == 9999 else i)

            buf.append(
                {
                    "name": name,
                    "rank": i,
                    "value": value,
                    "kind": "brands",
                    "score": 0,
                    "meta": {"source": "enwiki"},
                }
            )

            n = total_written + len(buf)
            if n % 5000 == 0:
                print(f"[PROGRESS] enwiki {n}…")

            if len(buf) >= shard_size:
                flush()

            if total_written >= target_total:
                break
    except Exception as e:
        print(f"[WARN] streaming interrupted: {e}")
    finally:
        flush()
        print(f"[DONE] wrote ~{total_written} brands")


# ---------------------- (опционально) WDQS — ядро + ранжирование ----------------------
# Оставлено на случай, если захочешь дополнить списки из Wikidata:
# (Brand Q431289, House brand Q16686448, Trademark Q167270) — можно объединить с enwiki-стримом.
WD_SPARQL = "https://query.wikidata.org/sparql"
BUCKETS = list(string.digits) + list(string.ascii_lowercase) + ["other"]

CORE_TEMPLATE = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX wikibase: <http://wikiba.se/ontology#>
PREFIX bd: <http://www.bigdata.com/rdf#>

SELECT ?q ?qLabel (COALESCE(?sl, 0) AS ?sitelinks) WHERE {
  VALUES ?cls { wd:Q431289 wd:Q16686448 wd:Q167270 }
  ?q wdt:P31/wdt:P279* ?cls .
  OPTIONAL { ?q wikibase:sitelinks ?sl }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en,ru". }
  BIND(LCASE(STR(?qLabel)) AS ?label_lc)
  %FILTER%
}
LIMIT %LIMIT% OFFSET %OFFSET%
"""

UNBUCKETED_TEMPLATE = """
PREFIX wd: <http://www.wikidata.org/entity/>
PREFIX wdt: <http://www.wikidata.org/prop/direct/>
PREFIX wikibase: <http://wikiba.se/ontology#>
PREFIX bd: <http://www.bigdata.com/rdf#>

SELECT ?q ?qLabel (COALESCE(?sl, 0) AS ?sitelinks) WHERE {
  VALUES ?cls { wd:Q431289 wd:Q16686448 wd:Q167270 }
  ?q wdt:P31/wdt:P279* ?cls .
  OPTIONAL { ?q wikibase:sitelinks ?sl }
  SERVICE wikibase:label { bd:serviceParam wikibase:language "[AUTO_LANGUAGE],en,ru". }
  BIND(LCASE(STR(?qLabel)) AS ?label_lc)
}
LIMIT %LIMIT% OFFSET %OFFSET%
"""

def _sess_wd() -> requests.Session:
    s = requests.Session()
    s.headers.update(
        {
            "User-Agent": random.choice(_UA_POOL),
            "Accept": "application/sparql-results+json, application/json;q=0.9, */*;q=0.1",
        }
    )
    retry = Retry(
        total=6,
        connect=6,
        read=6,
        backoff_factor=0.7,
        status_forcelist=[429, 500, 502, 503, 504],
        allowed_methods=frozenset(["GET"]),
        respect_retry_after_header=True,
    )
    ad = HTTPAdapter(max_retries=retry, pool_connections=32, pool_maxsize=32)
    s.mount("https://", ad)
    s.mount("http://", ad)
    return s

def _sparql_select(query: str, *, retries: int = 6, timeout: int = 67) -> Dict[str, Any]:
    sess = _sess_wd()
    last_exc: Optional[Exception] = None
    for i in range(retries):
        try:
            r = sess.get(WD_SPARQL, params={"query": query, "format": "json"}, timeout=timeout)
            if r.status_code in (429, 502, 503, 504):
                time.sleep(1.0 * (i + 1) + random.random())
                continue
            r.raise_for_status()
            return r.json()
        except Exception as e:
            last_exc = e
            time.sleep(1.0 * (i + 1) + random.random())
            sess.headers["User-Agent"] = random.choice(_UA_POOL)
    raise RuntimeError(f"SPARQL request failed after retries: {last_exc!r}")

def _bucket_filter(b: str) -> str:
    if b == "other":
        return 'FILTER ( !REGEX(?label_lc, "^[a-z0-9].*", "i") )'
    else:
        return f'FILTER ( STRSTARTS(?label_lc, "{b}") )'

def _to_int(x: Optional[str]) -> int:
    if x is None:
        return 0
    try:
        return int(float(x))
    except Exception:
        return 0

def fetch_brand_core_bucketed(limit_per_bucket: int = 120_000, step: int = 1000) -> List[Dict[str, Any]]:
    out: List[Dict[str, Any]] = []
    seen: set[str] = set()
    for b in BUCKETS:
        offset = 0
        empty_hits = 0
        cur_step = step
        first_page_tried = False

        while offset < limit_per_bucket:
            q = (
                CORE_TEMPLATE.replace("%FILTER%", _bucket_filter(b))
                .replace("%LIMIT%", str(cur_step))
                .replace("%OFFSET%", str(offset))
            )
            try:
                js = _sparql_select(q)
            except RuntimeError:
                if cur_step > 150:
                    cur_step = max(100, int(cur_step * 0.6))
                    time.sleep(0.9 + random.random())
                    continue
                else:
                    break

            rows = js.get("results", {}).get("bindings", [])
            if not rows and not first_page_tried and offset == 0:
                first_page_tried = True
                try:
                    _sparql_select("SELECT * WHERE { VALUES ?x { wd:Q431289 } } LIMIT 1")
                except Exception:
                    break
                break

            if not rows:
                empty_hits += 1
                if empty_hits >= 2:
                    break
                offset += cur_step
                continue

            empty_hits = 0
            for bnd in rows:
                qid_raw = (bnd.get("q", {}) or {}).get("value") or ""
                qid = qid_raw.split("/")[-1] if qid_raw else None
                if not qid or qid in seen:
                    continue
                seen.add(qid)
                qlabel = (bnd.get("qLabel", {}) or {}).get("value")
                sl = (bnd.get("sitelinks", {}) or {}).get("value")
                out.append(
                    {
                        "qid": qid,
                        "qLabel": qlabel,
                        "sitelinks": _to_int(sl),
                    }
                )

            offset += cur_step
            time.sleep(0.12 + random.random() * 0.18)

        time.sleep(0.2 + random.random() * 0.3)

    if not out:
        offset = 0
        cur_step = step
        while offset < 200_000:
            q = UNBUCKETED_TEMPLATE.replace("%LIMIT%", str(cur_step)).replace("%OFFSET%", str(offset))
            try:
                js = _sparql_select(q)
            except RuntimeError:
                if cur_step > 150:
                    cur_step = max(100, int(cur_step * 0.6))
                    time.sleep(1.0 + random.random())
                    continue
                else:
                    break
            rows = js.get("results", {}).get("bindings", [])
            if not rows:
                break
            for bnd in rows:
                qid_raw = (bnd.get("q", {}) or {}).get("value") or ""
                qid = qid_raw.split("/")[-1] if qid_raw else None
                if not qid or qid in seen:
                    continue
                seen.add(qid)
                qlabel = (bnd.get("qLabel", {}) or {}).get("value")
                sl = (bnd.get("sitelinks", {}) or {}).get("value")
                out.append({"qid": qid, "qLabel": qlabel, "sitelinks": _to_int(sl)})
            offset += cur_step
            time.sleep(0.12 + random.random() * 0.2)

    return out

def normalize_and_rank_wd(recs: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    def sort_key(r: Dict[str, Any]):
        nm = _normalize_brand_title(r.get("qLabel") or r.get("qid") or "")
        has_name = 1 if nm else 0
        return (-int(r.get("sitelinks", 0)), -has_name, nm.lower())

    recs = sorted(recs, key=sort_key)
    items: List[Dict[str, Any]] = []
    for i, r in enumerate(recs, start=1):
        name = _normalize_brand_title(r.get("qLabel") or r.get("qid") or "")
        if not name:
            continue
        value = 2 if i <= 10 else (9999 if i == 9999 else i)
        items.append(
            {
                "name": name,
                "rank": i,
                "value": value,
                "kind": "brands",
                "score": int(r.get("sitelinks", 0)),
                "meta": {"qid": r.get("qid"), "source": "wikidata"},
            }
        )
    return items


# ---------------------- Точка входа (по желанию) ----------------------
if __name__ == "__main__":
    # по умолчанию — стримим только enwiki; можно поднять глубину/таргет
    OUT = Path("out")
    build_brands_streaming(
        target_total=1_000_000,
        shard_size=50_000,
        out_dir=OUT,
        basename="brands",
        depth=5,
    )

    # Если нужно дополнить Wikidata'ой:
    # core = fetch_brand_core_bucketed(limit_per_bucket=120_000, step=1000)
    # wd_items = normalize_and_rank_wd(core)
    # Path("out/brands_wd.json").write_text(json.dumps(wd_items, ensure_ascii=False, indent=2), encoding="utf-8")
