
from __future__ import annotations
import requests, time, random, re
from typing import Iterable, List, Dict, Tuple

WIKI_API = "https://en.wikipedia.org/w/api.php"
WD_SPARQL = "https://query.wikidata.org/sparql"
WIKI_REST = "https://wikimedia.org/api/rest_v1/metrics/pageviews/per-article/en.wikipedia.org/all-access/user/{title}/daily/{start}/{end}"

HEADERS_JSON = {
    "User-Agent": "LenzaDataParser/0.2 (+contact: your-email@example.com)",
    "Accept": "application/json",
}
HEADERS_SPARQL = {
    "User-Agent": "LenzaDataParser/0.2 (+contact: your-email@example.com)",
    "Accept": "application/sparql-results+json",
}


def _uniq(seq: Iterable[str]) -> List[str]:
    seen, out = set(), []
    for s in seq:
        s = (s or "").strip()
        if not s:
            continue
        k = s.lower()
        if k not in seen:
            seen.add(k);
            out.append(s)
    return out


# ---------- Wikipedia Category crawler ----------
def _cat_members_page(cat: str, cmcontinue: str | None) -> dict:
    params = {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": cat,
        "cmlimit": "500",
        "cmtype": "page|subcat",
        "format": "json",
    }
    if cmcontinue:
        params["cmcontinue"] = cmcontinue
    r = requests.get(WIKI_API, params=params, headers=HEADERS_JSON, timeout=30)
    r.raise_for_status()
    return r.json()


def wiki_category_members(categories: List[str], depth: int = 2, sleep: float = 0.2) -> Tuple[List[str], List[str]]:
    pages: set[str] = set()
    visited_cats: set[str] = set()
    queue: List[Tuple[str, int]] = [(c, 0) for c in categories]

    while queue:
        cat, d = queue.pop(0)
        if cat in visited_cats: continue
        visited_cats.add(cat)

        cont = None
        while True:
            js = _cat_members_page(cat, cont)
            for cm in js.get("query", {}).get("categorymembers", []):
                title = cm.get("title", "")
                if title.startswith("Category:"):
                    if d < depth:
                        queue.append((title, d + 1))
                else:
                    pages.add(title)
            cont = js.get("continue", {}).get("cmcontinue")
            if not cont: break
            time.sleep(sleep + random.random() * 0.1)
        time.sleep(sleep + random.random() * 0.1)

    return list(pages), list(visited_cats)


def collect_wiki_streamers(depth: int = 2) -> List[str]:
    base_cats = [
        "Category:Twitch (service) streamers",
        "Category:YouTubers",
    ]
    pages, cats = wiki_category_members(base_cats, depth=depth)
    return _uniq(pages)


# ---------- Wikidata: маппинг хэндлов -> enwiki title ----------
def _wd_query(query: str) -> dict:
    r = requests.get(WD_SPARQL, params={"query": query, "format": "json"}, headers=HEADERS_SPARQL, timeout=60)
    r.raise_for_status()
    return r.json()


def map_twitch_handles_to_enwiki(handles: List[str], batch: int = 200, sleep: float = 0.4) -> Dict[str, str]:
    """
    Возвращает {handle_lower: enwiki_title}. Только для тех, у кого есть статья на enwiki.
    """
    out: Dict[str, str] = {}
    for i in range(0, len(handles), batch):
        chunk = handles[i:i + batch]
        values = " ".join(f'("{h.replace(chr(34), "").replace(chr(39), "")}")' for h in chunk)
        q = f"""
        SELECT ?handle ?title WHERE {{
          VALUES ?handle {{ {values} }}
          ?item wdt:P5797 ?handle .
          ?sitelink schema:about ?item ;
                    schema:isPartOf <https://en.wikipedia.org/> ;
                    schema:name ?title .
        }}
        """
        try:
            js = _wd_query(q)
        except requests.HTTPError:
            time.sleep(1.5)
            continue
        rows = js.get("results", {}).get("bindings", [])
        for b in rows:
            h = b["handle"]["value"].strip().lower()
            t = b["title"]["value"].strip()
            out[h] = t
        time.sleep(sleep + random.random() * 0.2)
    return out


# ---------- Pageviews (Wikimedia REST) ----------
def _fmt_date_yyyymmdd(dt) -> str:
    return dt.strftime("%Y%m%d")


def _sum_pageviews(title: str, start: str, end: str) -> int:
    url = WIKI_REST.format(title=title.replace(" ", "_"), start=start, end=end)
    r = requests.get(url, headers=HEADERS_JSON, timeout=30)
    if r.status_code == 404:
        return 0
    r.raise_for_status()
    items = r.json().get("items", [])
    return sum(x.get("views", 0) for x in items)


def compute_popularity_scores(
        names: List[str],
        *,
        twitch_handles: List[str] | None = None,
        days: int = 60,
        sleep: float = 0.15,
) -> Dict[str, int]:
    """
    Строит score по просмотрам статей enwiki за N дней.
    names: общий список имён (из вики-страниц и/или хэндлов).
    twitch_handles: необязательный отдельный список хэндлов, чтобы искать им enwiki.
    Возвращает {name_original: score}.
    """
    from datetime import datetime, timedelta
    end = datetime.utcnow().date() - timedelta(days=1)
    start = end - timedelta(days=days - 1)
    s_end = _fmt_date_yyyymmdd(end)
    s_start = _fmt_date_yyyymmdd(start)
    wiki_titles: Dict[str, str] = {}
    for n in names:
        if " " in n or re.search(r"[A-Z][a-z]", n):
            wiki_titles[n] = n

    if twitch_handles:
        mapping = map_twitch_handles_to_enwiki(twitch_handles)
        for h, title in mapping.items():
            orig = next((n for n in names if n.lower() == h), None)
            if orig:
                wiki_titles[orig] = title

    scores: Dict[str, int] = {}
    for orig, title in wiki_titles.items():
        try:
            pv = _sum_pageviews(title, s_start, s_end)
        except Exception:
            pv = 0
        scores[orig] = pv
        time.sleep(sleep + random.random() * 0.1)

    for n in names:
        scores.setdefault(n, 0)

    return scores
