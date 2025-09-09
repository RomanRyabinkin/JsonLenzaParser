
from __future__ import annotations
import time, random, re
from typing import List, Dict, Any, Optional, Tuple
import requests
from urllib.parse import quote

UA = "LenzaDataParser/1.0 (+contact@example.com)"
HEADERS = {"User-Agent": UA, "Accept": "application/json"}
ENWIKI_API = "https://en.wikipedia.org/w/api.php"

try:
    import requests_cache
    requests_cache.install_cache("cache/http_enwiki_products_services", expire_after=60*60*24)
except Exception:
    pass

ROOT_PREFIXES = [
    "Software", "Computer software", "Application software",
    "Web", "Websites", "Web services", "Web applications",
    "Online", "Online services",
    "Internet services", "Internet television", "Internet radio",
    "Mobile applications", "Mobile software", "iOS software", "Android software",
    "Streaming media", "Streaming services", "Video on demand services",
    "Cloud", "Cloud applications", "Cloud services", "Cloud storage",
    "Email", "Instant messaging", "Social networking services", "VoIP",
    "Maps services", "Navigation software", "Ride-hailing", "Food delivery",
    "Payment services", "Digital wallet",
    "Antivirus software", "Security software", "Password managers",
    "Office software", "Collaboration software", "Project management software",
    "Developer tools", "Code hosting", "CI/CD", "Issue tracking",
    "CRM software", "ERP software", "Marketing software",
    "Games as a service", "Game platforms", "Digital distribution platforms",
]

FALLBACK_ROOTS = [
    "Category:Software",
    "Category:Application software",
    "Category:Web services",
    "Category:Web applications",
    "Category:Online services",
    "Category:Websites",
    "Category:Mobile applications",
    "Category:Streaming media services",
    "Category:Video on demand services",
    "Category:Cloud applications",
    "Category:Cloud computing providers",
    "Category:Cloud storage",
    "Category:Email services",
    "Category:Instant messaging clients",
    "Category:Social networking services",
    "Category:Voice over IP services",
    "Category:Map services",
    "Category:Ride-hailing companies of the United States",
    "Category:Food delivery companies",
    "Category:Payment service providers",
    "Category:Digital distribution platforms",
]


def _sess() -> requests.Session:
    s = requests.Session()
    s.headers.update(HEADERS)
    ad = requests.adapters.HTTPAdapter(pool_connections=32, pool_maxsize=32, max_retries=0)
    s.mount("https://", ad); s.mount("http://", ad)
    return s


def _wiki_allcategories(sess: requests.Session, prefix: str) -> List[str]:
    """Возвращает список Category:... по префиксу (пагинация allcategories)."""
    out: List[str] = []
    cont = None
    while True:
        params = {
            "action": "query", "list": "allcategories",
            "acprefix": prefix, "aclimit": 500, "format": "json"
        }
        if cont: params["accontinue"] = cont
        r = sess.get(ENWIKI_API, params=params, timeout=35)
        r.raise_for_status()
        js = r.json()
        for row in js.get("query", {}).get("allcategories", []):
            name = row.get("*")
            if name:
                out.append("Category:" + name)
        cont = js.get("continue", {}).get("accontinue")
        if not cont: break
        time.sleep(0.06 + random.random()*0.1)
    return out


def _wiki_cat_members_page(sess: requests.Session, cmtitle: str, cont: Optional[str]) -> Dict[str, Any]:
    params = {
        "action": "query", "list": "categorymembers",
        "cmtitle": cmtitle, "cmlimit": 500,
        "cmtype": "page|subcat", "cmprop": "title|ns",
        "format": "json",
    }
    if cont: params["cmcontinue"] = cont
    r = sess.get(ENWIKI_API, params=params, timeout=45)
    r.raise_for_status()
    return r.json()


RM_PAREN = re.compile(r"\s*\(.*?\)\s*")
SPACE = re.compile(r"\s+")


def _clean_title(t: str) -> str:
    t = t.replace("_", " ").strip()
    t = t.split("#")[0]
    t = RM_PAREN.sub("", t).strip()
    t = SPACE.sub(" ", t)
    return t


NOISE_RX = re.compile(
    r"(?i)\b(List of|Timeline of|Comparison of|History of|Outline of|Index of)\b"
)
SYS_RX = re.compile(r"(?i)\b(Template:|Module:|Help:|Talk:|Portal:)\b")


def _is_noise(title: str) -> bool:
    if not title or len(title) < 3:
        return True
    if NOISE_RX.search(title):
        return True
    if SYS_RX.search(title):
        return True
    return False


def collect_enwiki_products_services(
    depth: int = 4,
    max_pages: int = 300_000,
    target_count: int = 10_000
) -> List[str]:
    """Широкий BFS по категориям, пока не наберём target_count страниц (ns==0)."""
    sess = _sess()

    roots: set[str] = set(FALLBACK_ROOTS)
    for pref in ROOT_PREFIXES:
        try:
            cats = _wiki_allcategories(sess, pref)
            for c in cats:
                lc = c.lower()
                if any(bad in lc for bad in ("players", "people", "companies", "organisations", "organizations")):
                    continue
                roots.add(c)
        except requests.RequestException:
            continue

    # 2) BFS
    queue: List[Tuple[str, int]] = [(r, 0) for r in sorted(roots)]
    seen_cats: set[str] = set(r for r, _ in queue)
    seen_pages: set[str] = set()
    pages: List[str] = []

    while queue and len(pages) < max_pages:
        if len(pages) >= target_count:
            break
        cat, lvl = queue.pop(0)
        cont: Optional[str] = None

        while True:
            try:
                js = _wiki_cat_members_page(sess, cat, cont)
            except requests.RequestException:

                time.sleep(0.7 + random.random())
                try:
                    js = _wiki_cat_members_page(sess, cat, cont)
                except requests.RequestException:
                    break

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
                        if len(pages) >= target_count:
                            break
            if len(pages) >= target_count:
                break
            cont = js.get("continue", {}).get("cmcontinue")
            if not cont:
                break
            time.sleep(0.05 + random.random()*0.07)

        time.sleep(0.06 + random.random()*0.12)

    return pages[:target_count]


def to_items(names: List[str]) -> List[Dict[str, Any]]:
    items: List[Dict[str, Any]] = []
    for i, name in enumerate(names, start=1):
        value = 2 if i <= 10 else (9999 if i == 9999 else i)
        items.append({
            "name": name,
            "rank": i,
            "value": value,
            "kind": "products_services",
            "meta": {"source": "enwiki_categories", "depth": 4}
        })
    return items


def collect_products_services_10k() -> List[Dict[str, Any]]:
    names = collect_enwiki_products_services(depth=4, target_count=10_000)
    return to_items(names)
