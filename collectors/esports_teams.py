
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional, Tuple
import requests

WIKI_API = "https://en.wikipedia.org/w/api.php"

UA = "LenzaDataParser/1.0 (+contact@example.com)"
HEADERS_JSON = {"User-Agent": UA, "Accept": "application/json"}

BASE_CATS = [
    "Category:Esports teams",
    "Category:Esports teams by country",
    "Category:Defunct esports teams",
    "Category:Esports organizations",
    "Category:Defunct esports organizations",

    "Category:Counter-Strike teams",
    "Category:Counter-Strike 2 teams",
    "Category:Dota 2 teams",
    "Category:League of Legends teams",
    "Category:Valorant teams",
    "Category:Overwatch League teams",
    "Category:Call of Duty teams",
    "Category:Rocket League teams",
    "Category:Tom Clancy's Rainbow Six Siege teams",
    "Category:Apex Legends teams",
    "Category:PUBG teams",
    "Category:Fortnite teams",
    "Category:Halo (franchise) teams",
    "Category:StarCraft teams",
    "Category:Heroes of the Storm teams",
    "Category:Mobile Legends: Bang Bang teams",
    "Category:Free Fire teams",
    "Category:Smite (video game) teams",
    "Category:Clans (video gaming)",
]

def _session() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS_JSON)
    ad = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
    s.mount("https://", ad); s.mount("http://", ad)
    return s

def _cat_members_page(sess: requests.Session, cat: str, cont: Optional[str] = None) -> Dict[str, Any]:
    params = {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": cat,
        "cmlimit": 500,
        "cmtype": "page|subcat",
        "format": "json",
    }
    if cont:
        params["cmcontinue"] = cont
    r = sess.get(WIKI_API, params=params, timeout=45)
    r.raise_for_status()
    return r.json()

def _collect_category_members(sess: requests.Session, base_cats: List[str], depth: int = 5) -> Tuple[List[str], List[str]]:
    pages, cats = [], []
    seen_pages, seen_cats = set(), set(base_cats)
    queue: List[Tuple[str, int]] = [(c, 0) for c in base_cats]

    while queue:
        cat, lvl = queue.pop(0)
        cont = None
        while True:
            try:
                js = _cat_members_page(sess, cat, cont)
            except Exception:
                time.sleep(1.2 + random.random())
                js = _cat_members_page(sess, cat, cont)

            for it in js.get("query", {}).get("categorymembers", []):
                title, ns = it.get("title", ""), it.get("ns")
                if ns == 14:
                    if title not in seen_cats and lvl < depth:
                        seen_cats.add(title); cats.append(title); queue.append((title, lvl + 1))
                elif ns == 0:
                    if title not in seen_pages:
                        seen_pages.add(title); pages.append(title)
            cont = js.get("continue", {}).get("cmcontinue")
            if not cont:
                break
        time.sleep(0.12 + random.random() * 0.2)
    return pages, cats

_rm_paren = re.compile(r"\s*\(.*?\)\s*")
NOISE = re.compile(r"(?i)\b(list of|season|tournament|league|cup|series|championship|qualifier|players?)\b")

def _clean_title(t: str) -> str:
    t = _rm_paren.sub("", t).strip()
    t = re.sub(r"\s+", " ", t)
    return t

def collect_esports_teams(depth: int = 5, max_items: int = 20000) -> List[str]:
    sess = _session()
    pages, _ = _collect_category_members(sess, BASE_CATS, depth=depth)

    seed = ["Natus Vincere","Team Spirit","G2 Esports","FaZe Clan","Team Liquid","Fnatic","T1","OG","Cloud9","Gen.G"]
    out, seen = [], set()

    for raw in seed + pages:
        name = _clean_title(raw)
        if not name or name.lower().startswith("list of "):
            continue
        if NOISE.search(name):
            continue
        k = name.lower()
        if k not in seen:
            seen.add(k); out.append(name)
        if len(out) >= max_items:
            break
    return out

def normalize_and_rank(names: List[str]) -> List[Dict[str, Any]]:
    items = []
    for i, name in enumerate(names, start=1):
        value = 2 if i <= 10 else i
        items.append({"name": name, "rank": i, "value": value, "kind": "esports_teams",
                      "meta": {"source": "enwiki categories (depth 5)"}})
    return items
