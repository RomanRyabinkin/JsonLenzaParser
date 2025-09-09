
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional, Tuple
import requests

UA = "LenzaDataParser/1.0 (+riabinkinroman826@gmail.com)"
HEADERS = {"User-Agent": UA, "Accept": "application/json"}

RM_PAREN = re.compile(r"\s*\(.*?\)\s*")
SPACE = re.compile(r"\s+")

try:
    import requests_cache
    requests_cache.install_cache("cache/http_esports", expire_after=60*60*24)
except Exception:
    pass


def _sess() -> requests.Session:
    session = requests.Session()
    session.headers.update(HEADERS)
    ad = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
    session.mount("https://", ad);
    session.mount("http://", ad)
    return session


def _clean_title(t: str) -> str:
    t = t.replace("_", " ")
    t = t.split("#")[0]
    t = t.strip().split("/")
    if len(t) > 1 and re.fullmatch(r"\d{4}|\d{2}", t[-1]):
        t = t[:-1]
    t = "/".join(t)
    t = RM_PAREN.sub("", t).strip()
    t = SPACE.sub(" ", t)
    return t


def _is_noise(title: str) -> bool:
    if not title or len(title) < 3:
        return True
    low = title.lower()
    if low.startswith("list of ") or low.startswith("timeline of "):
        return True
    if re.search(r"(?i)\b(player|players|team|teams|coach|coaches|season|seasons|roster|squad|organization|org)\b",
                 low):
        return True
    if re.search(r"(?i)\btemplate|module|category:|help:|talk:\b", low):
        return True
    return False


# --- Wikipedia (enwiki) ---
ENWIKI_API = "https://en.wikipedia.org/w/api.php"

WIKI_PREFIXES = [
    "Esports",
    "Video game tournaments",
    "Video game leagues",
    "Esports tournaments",
    "Esports leagues",
]


def _wiki_cat_members_page(sess, cmtitle, cont=None):
    params = {
        "action": "query", "list": "categorymembers", "cmtitle": cmtitle,
        "cmlimit": 500, "cmtype": "page|subcat", "cmprop": "title|ns", "format": "json"
    }
    if cont:
        params["cmcontinue"] = cont
    r = sess.get(ENWIKI_API, params=params, timeout=45)
    r.raise_for_status()
    return r.json()


def _wiki_allcategories(sess: requests.Session, prefix: str) -> List[str]:
    titles: List[str] = []
    cont = None
    while True:
        params = {
            "action": "query", "list": "allcategories", "acprefix": prefix,
            "aclimit": 500, "format": "json"
        }
        if cont:
            params["accontinue"] = cont
        r = sess.get(ENWIKI_API, params=params, timeout=35)
        r.raise_for_status()
        js = r.json()
        for row in js.get("query", {}).get("allcategories", []):
            name = row.get("*")
            if name:
                titles.append("Category:" + name)
        cont = js.get("continue", {}).get("accontinue")
        if not cont:
            break
        time.sleep(0.08 + random.random() * 0.1)
    return titles


def collect_enwiki_events(depth: int = 3, max_pages: int = 100_000, target_count: int | None = None) -> list[str]:
    import requests, time, random, re
    try:
        import requests_cache
        requests_cache.install_cache("cache/http_enwiki", expire_after=60*60*24)
    except Exception:
        pass

    ENWIKI_API = "https://en.wikipedia.org/w/api.php"

    roots = [
        "Category:Esports competitions",
        "Category:Esports tournaments",
        "Category:Esports leagues",
        "Category:Esports world championships",
        "Category:Esports events",
        "Category:Electronic sports tournaments",
        "Category:Electronic sports competitions",
    ]

    def _sess() -> requests.Session:
        s = requests.Session()
        s.headers.update({
            "User-Agent": "LenzaDataParser/1.0 (+https://example.com; contact@example.com)",
            "Accept": "application/json",
        })
        adapter = requests.adapters.HTTPAdapter(pool_connections=20, pool_maxsize=20, max_retries=0)
        s.mount("https://", adapter); s.mount("http://", adapter)
        return s

    def _wiki_cat_members_page(sess: requests.Session, cmtitle: str, cont: str | None = None) -> dict:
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
        r = sess.get(ENWIKI_API, params=params, timeout=45)
        r.raise_for_status()
        return r.json()

    def _clean_title(t: str) -> str:
        t = re.sub(r"\s*\(.*?\)\s*", "", t).strip()
        t = re.sub(r"\s+", " ", t)
        return t

    def _is_noise(t: str) -> bool:
        lt = t.lower()
        if lt.startswith("list of "):
            return True
        if re.fullmatch(r"\d{4}", lt):
            return True
        return False

    sess = _sess()
    queue: list[tuple[str, int]] = [(r, 0) for r in dict.fromkeys(roots)]
    seen_cats: set[str] = set(r for r, _ in queue)
    seen_pages: set[str] = set()
    pages: list[str] = []

    while queue and len(pages) < max_pages:
        if target_count and len(pages) >= target_count:
            break
        cat, lvl = queue.pop(0)
        cont: str | None = None
        while True:
            js = _wiki_cat_members_page(sess, cat, cont)
            for it in js.get("query", {}).get("categorymembers", []):
                title = (it.get("title") or "").strip()
                ns = it.get("ns")
                if ns == 14 and lvl < depth:
                    if title and title not in seen_cats:
                        seen_cats.add(title)
                        queue.append((title, lvl + 1))
                elif ns == 0:
                    ct = _clean_title(title)
                    if ct and not _is_noise(ct) and ct not in seen_pages:
                        seen_pages.add(ct)
                        pages.append(ct)
                        if target_count and len(pages) >= target_count:
                            return pages
            cont = js.get("continue", {}).get("cmcontinue")
            if not cont:
                break
            time.sleep(0.05 + random.random() * 0.05)
        time.sleep(0.06 + random.random() * 0.12)
    return pages


# --- Liquipedia ---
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

LP_ROOT_PREFIXES = [
    "Tournaments", "Leagues", "Events", "Competitions", "Cups",
    "Championships", "Majors", "Premier Tournaments"
]


def _lp_discover_api(base: str, sess: requests.Session) -> Optional[str]:
    for path in ("/api.php", "/w/api.php"):
        url = base.rstrip("/") + path
        try:
            r = sess.get(url, params={"action": "query", "meta": "siteinfo", "format": "json"}, timeout=20)
            if r.status_code == 200:
                return url
        except requests.RequestException:
            continue
    return None


def _lp_allcategories(sess: requests.Session, api: str, prefix: str) -> List[str]:
    titles: List[str] = []
    cont = None
    while True:
        params = {"action": "query", "list": "allcategories", "acprefix": prefix, "aclimit": 500, "format": "json"}
        if cont: params["accontinue"] = cont
        r = sess.get(api, params=params, timeout=30)
        if r.status_code != 200: break
        js = r.json()
        for row in js.get("query", {}).get("allcategories", []):
            name = row.get("*")
            if name:
                titles.append("Category:" + name)
        cont = js.get("continue", {}).get("accontinue")
        if not cont: break
        time.sleep(0.06 + random.random() * 0.1)
    return titles


def _lp_cat_members_page(sess, api, title, cont=None):
    params = {
        "action":"query","list":"categorymembers","cmtitle":title,
        "cmlimit":500,"cmtype":"page|subcat","cmprop":"title|ns","format":"json"
    }
    if cont: params["cmcontinue"] = cont
    r = sess.get(api, params=params, timeout=40)
    r.raise_for_status()
    return r.json()


def collect_liquipedia_events(depth: int = 3, max_total: int = 200_000, target_count: int | None = None) -> List[str]:
    sess = _sess()
    out: List[str] = []
    seen = set()
    for base in SITES:
        api = _lp_discover_api(base, sess)
        if not api:
            continue

        roots = set()
        for pref in LP_ROOT_PREFIXES:
            try:
                for cat in _lp_allcategories(sess, api, pref):
                    if re.search(r"(?i)players|teams|coaches|casters|staff|lists|leagues? by|tournaments? by", cat):
                        continue
                    roots.add(cat)
            except requests.RequestException:
                continue
        if not roots:
            roots = {"Category:Tournaments", "Category:Leagues"}

        queue: List[Tuple[str, int]] = [(r, 0) for r in roots]
        seen_cats = set(roots)

        while queue and len(out) < max_total:
            if target_count and len(out) >= target_count:
                return out

            cat, lvl = queue.pop(0)
            cont = None
            while True:
                try:
                    js = _lp_cat_members_page(sess, api, cat, cont)
                except requests.RequestException:
                    time.sleep(0.7 + random.random())
                    try:
                        js = _lp_cat_members_page(sess, api, cat, cont)
                    except requests.RequestException:
                        break

                for it in js.get("query", {}).get("categorymembers", []):
                    title, ns = it.get("title", ""), it.get("ns")
                    if ns == 14 and lvl < depth:
                        if title not in seen_cats:
                            seen_cats.add(title)
                            queue.append((title, lvl + 1))
                    elif ns == 0:
                        tt = _clean_title(title)
                        if not _is_noise(tt):
                            k = tt.lower()
                            if k not in seen:
                                seen.add(k)
                                out.append(tt)
                                if target_count and len(out) >= target_count:
                                    return out

                cont = js.get("continue", {}).get("cmcontinue")
                if not cont:
                    break
            time.sleep(0.05 + random.random() * 0.12)
        time.sleep(0.12 + random.random() * 0.25)

    return out


# --- итог: объединение + ранжирование ---
def collect_esports_events(target_count: int = 1000, enwiki_depth: int = 3, lp_depth: int = 3) -> List[Dict[str, Any]]:
    got: list[str] = []

    en = collect_enwiki_events(depth=enwiki_depth, max_pages=target_count*3, target_count=target_count)
    got.extend(en)

    if len(got) < target_count:
        need = target_count - len(got)
        lp = collect_liquipedia_events(depth=lp_depth, max_total=need*5, target_count=need*5)
        for t in lp:
            if t not in got:
                got.append(t)
            if len(got) >= target_count:
                break

    items = []
    for i, name in enumerate(got[:target_count], start=1):
        value = 2 if i <= 10 else (9999 if i == 9999 else i)
        items.append({
            "name": name,
            "rank": i,
            "value": value,
            "kind": "esports_events",
            "meta": {"source": "enwiki+liquipedia", "enwiki_depth": enwiki_depth, "liquipedia_depth": lp_depth}
        })
    return items
