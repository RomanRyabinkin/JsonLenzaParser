
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional, Tuple
import requests

UA = "LenzaDataParser/1.0 (+contact@example.com)"
HEADERS = {"User-Agent": UA, "Accept": "application/json"}

SITES = [
    "https://liquipedia.net/dota2",
    "https://liquipedia.net/counterstrike",
    "https://liquipedia.net/valorant",
    "https://liquipedia.net/leagueoflegends",
    "https://liquipedia.net/rainbowsix",
    "https://liquipedia.net/rocketleague",
    "https://liquipedia.net/callofduty",
    "https://liquipedia.net/apexlegends",
    "https://liquipedia.net/pubg",
    "https://liquipedia.net/pubgmobile",
    "https://liquipedia.net/fortnite",
    "https://liquipedia.net/overwatch",
    "https://liquipedia.net/starcraft2",
    "https://liquipedia.net/starcraft",
    "https://liquipedia.net/hearthstone",
    "https://liquipedia.net/heroes",
    "https://liquipedia.net/mobilelegends",
    "https://liquipedia.net/freefire",
    "https://liquipedia.net/smite",
    "https://liquipedia.net/brawlstars",
    "https://liquipedia.net/wildrift",
    "https://liquipedia.net/clashroyale",
    "https://liquipedia.net/ageofempires",
    "https://liquipedia.net/halo",
    "https://liquipedia.net/arenaofvalor",
    "https://liquipedia.net/tekken",
    "https://liquipedia.net/streetfighter",
    "https://liquipedia.net/splatoon",
    "https://liquipedia.net/tft",
]

RM_PAREN = re.compile(r"\s*\(.*?\)\s*")
SPACE = re.compile(r"\s+")


def _sess() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    ad = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
    s.mount("https://", ad);
    s.mount("http://", ad)
    return s


def _discover_api(base: str, sess: requests.Session) -> Optional[str]:
    for path in ("/api.php", "/w/api.php"):
        url = base.rstrip("/") + path
        try:
            r = sess.get(url, params={"action": "query", "meta": "siteinfo", "format": "json"}, timeout=25)
            if r.status_code == 200:
                return url
        except requests.RequestException:
            continue
    return None


def _allcategories(sess: requests.Session, api: str, prefix: str, limit: int = 500) -> List[str]:
    titles: List[str] = []
    cont = None
    while True:
        params = {"action": "query", "list": "allcategories", "acprefix": prefix, "aclimit": limit, "format": "json"}
        if cont: params["accontinue"] = cont
        r = sess.get(api, params=params, timeout=35)
        if r.status_code != 200: break
        js = r.json()
        for row in js.get("query", {}).get("allcategories", []):
            # в ответе поле называется "*" (звёздочка)
            name = row.get("*")
            if name: titles.append("Category:" + name)
        cont = js.get("continue", {}).get("accontinue")
        if not cont:
            break
        time.sleep(0.08 + random.random() * 0.1)
    return titles


def _find_roots(sess: requests.Session, api: str) -> List[str]:
    roots = set()
    for pref in ("Teams", "Team", "Organizations", "Esports teams", "Clans"):
        for title in _allcategories(sess, api, pref):
            if re.search(r"(?i)players|coaches|lists|tournaments|leagues", title or ""):
                continue
            roots.add(title)
    return list(roots) or ["Category:Teams", "Category:Organizations"]


def _cat_members_page(sess: requests.Session, api: str, cmtitle: str, cont: Optional[str] = None) -> Dict[str, Any]:
    params = {
        "action": "query",
        "list": "categorymembers",
        "cmtitle": cmtitle,
        "cmlimit": 500,
        "cmtype": "page|subcat",
        "format": "json",
    }
    if cont:
        params["cmcontinue"] = cont
    r = sess.get(api, params=params, timeout=45)
    r.raise_for_status()
    return r.json()


def _bfs(sess: requests.Session, api: str, roots: List[str], depth: int = 2) -> List[str]:
    queue: List[Tuple[str, int]] = [(r, 0) for r in roots]
    seen_cats = set(roots)
    seen_pages = set()
    pages: List[str] = []
    while queue:
        cat, lvl = queue.pop(0)
        cont = None
        while True:
            try:
                js = _cat_members_page(sess, api, cat, cont)
            except requests.RequestException:
                time.sleep(0.8 + random.random());
                try:
                    js = _cat_members_page(sess, api, cat, cont)
                except requests.RequestException:
                    break
            for it in js.get("query", {}).get("categorymembers", []):
                title, ns = it.get("title", ""), it.get("ns")
                if ns == 14 and lvl < depth:
                    if title not in seen_cats:
                        seen_cats.add(title);
                        queue.append((title, lvl + 1))
                elif ns == 0:
                    if title not in seen_pages:
                        seen_pages.add(title);
                        pages.append(title)
            cont = js.get("continue", {}).get("cmcontinue")
            if not cont:
                break
        time.sleep(0.06 + random.random() * 0.12)
    return pages


def _clean(t: str) -> str:
    t = t.split("/")[0]
    t = RM_PAREN.sub("", t).strip()
    t = SPACE.sub(" ", t)
    return t


def collect_liquipedia_teams(depth: int = 3, max_total: int = 100000) -> List[str]:
    sess = _sess()
    out: List[str] = []
    seen = set()
    for base in SITES:
        api = _discover_api(base, sess)
        if not api:
            continue
        roots = _find_roots(sess, api)
        names = _bfs(sess, api, roots, depth=depth)
        cleaned = []
        for t in names:
            if t.lower().startswith("list of "):
                continue
            tt = _clean(t)
            if not tt:
                continue
            if re.search(r"(?i)\b(players?|season|league|cup|tournament|qualifier|series)\b", tt):
                continue
            cleaned.append(tt)
        for n in cleaned:
            k = n.lower()
            if k not in seen:
                seen.add(k);
                out.append(n)
        if len(out) >= max_total:
            break
        time.sleep(0.15 + random.random() * 0.25)
    return out


def normalize_and_rank(names: List[str]) -> List[Dict[str, Any]]:
    items = []
    for i, name in enumerate(names, start=1):
        value = 2 if i <= 10 else i
        items.append({
            "name": name, "rank": i, "value": value, "kind": "esports_teams",
            "meta": {"source": "Liquipedia (multi-wiki, auto-discovered roots)"}
        })
    return items
