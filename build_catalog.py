from __future__ import annotations
import os, json, math, asyncio, re
from pathlib import Path
from dataclasses import dataclass, asdict
from typing import Iterable, Callable, Any
import pandas as pd
import aiohttp
from unidecode import unidecode
from tenacity import retry, wait_exponential, stop_after_attempt
import time, random, requests
from io import StringIO
from collectors.streamers import collect_streamers
from collectors.streamers_noapi import collect_streamers_noapi
from collectors.wiki_sources import collect_wiki_streamers, compute_popularity_scores
from collectors.cities_wikidata import collect_cities, normalize_and_rank as rank_cities
from collectors.countries_wikidata import fetch_countries_batched, rank_countries
from collectors.languages_wikidata import fetch_languages as fetch_languages_wd, normalize_and_rank as normalize_langs
from collectors.currencies_all import fetch_all_currencies, normalize_and_rank as rank_currencies_all
from collectors.regions_wikidata import fetch_regions as fetch_regions_wd, normalize_and_rank as normalize_regions
from collectors.names_wikidata import (
    fetch_given_names, fetch_surnames, normalize_and_rank as normalize_names
)
from collectors.esports_teams import collect_esports_teams, normalize_and_rank as rank_esports_enwiki
from collectors.liquipedia_teams import collect_liquipedia_teams, normalize_and_rank as rank_esports_lp
from collectors.esports_events import collect_esports_events
from collectors.brands_wikidata import build_brands_streaming
from collectors.products_services_wiki import collect_products_services_10k
from pathlib import Path
import json

OUT = Path("out")
OUT.mkdir(exist_ok=True)
TLD_PRIORITY = [".com", ".io", ".gg", ".app", ".club", ".ru"]

try:
    from dotenv import load_dotenv

    load_dotenv()
except Exception:
    pass

try:
    import requests_cache

    requests_cache.install_cache("cache/http_cache", expire_after=86400, allowable_methods=("GET", "POST"))
except Exception:
    pass


def fetch_html(url: str, *, retries: int = 5, timeout: int = 30) -> str:
    headers = {
        "User-Agent": ("Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                       "AppleWebKit/537.36 (KHTML, like Gecko) "
                       "Chrome/123.0.0.0 Safari/537.36"),
        "Accept-Language": "en-US,en;q=0.9",
        "Referer": "https://en.wikipedia.org/"
    }
    last_status = None
    for attempt in range(retries):
        r = requests.get(url, headers=headers, timeout=timeout)
        last_status = r.status_code
        if r.status_code == 200:
            return r.text
        # 403/429 — подождать и попробовать ещё
        if r.status_code in (403, 429):
            time.sleep(2 * (attempt + 1) + random.random())
            continue
        r.raise_for_status()
    raise RuntimeError(f"GET {url} failed with HTTP {last_status}")


def read_html_tables(
        url: str,
        *,
        flavor: str = 'lxml',
) -> list[pd.DataFrame]:
    html = fetch_html(url)
    for fl in (flavor, 'html5lib' if flavor != 'html5lib' else 'lxml'):
        try:
            return pd.read_html(StringIO(html), flavor=fl, displayed_only=False)
        except (ValueError, ImportError):
            continue
    return []


def _norm_cols(df: pd.DataFrame) -> list[str]:
    def norm(x):
        s = " ".join(x) if isinstance(x, tuple) else str(x)
        s = re.sub(r"\s+", " ", s).strip().lower()
        return s

    return [norm(c) for c in df.columns]


def _pick_col(df: pd.DataFrame, candidates: list[str]) -> str | None:
    cols = _norm_cols(df)
    for want in candidates:
        for i, c in enumerate(cols):
            if re.search(want, c, re.I):
                return df.columns[i]
    return None


def _clean_names(series: pd.Series) -> list[str]:
    names = series.dropna().astype(str).tolist()
    names = [re.sub(r"\[[^\]]*\]", "", x) for x in names]
    names = [re.sub(r"\s*\(.*?\)\s*", "", x).strip() for x in names]
    names = [re.sub(r"\s+", " ", x) for x in names]
    return [x for x in names if x]


def rank_items(names: Iterable[str]) -> list[dict]:
    clean = []
    seen = set()
    for n in names:
        n = re.sub(r"\s+", " ", str(n)).strip()
        if not n: continue
        key = n.lower()
        if key not in seen:
            seen.add(key)
            clean.append(n)
    out = []
    for i, name in enumerate(clean, start=1):
        value = i if i > 10 else 2  # 1..10 -> 2; иначе == rank
        out.append({"name": name, "rank": i, "value": value})
    return out


def rank_items_by_score(names: Iterable[str], scores: dict[str, int]) -> list[dict]:
    names = list(dict.fromkeys([str(n).strip() for n in names if str(n).strip()]))
    idx = {n: i for i, n in enumerate(names)}
    names.sort(key=lambda n: (-int(scores.get(n, 0)), idx[n]))
    items = []
    for i, name in enumerate(names, start=1):
        value = i if i > 10 else 2
        items.append({"name": name, "rank": i, "value": value, "score": int(scores.get(name, 0))})
    return items


def write_json(kind: str, items: list[dict], extra_meta: dict[str, Any] | None = None):
    for it in items:
        it["kind"] = kind
        it.setdefault("meta", {})
    if extra_meta:
        for it in items:
            it["meta"].update(extra_meta)
    path = OUT / f"{kind}.json"
    path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[OK] {kind}: {len(items)} → {path}")


# ---------- загрузчики данных (источники) ----------

def load_countries_iso() -> list[str]:
    urls = [
        "https://en.wikipedia.org/wiki/ISO_3166-1_alpha-2",
        "https://en.wikipedia.org/wiki/List_of_ISO_3166_country_codes",
    ]
    best: list[str] = []
    for url in urls:
        tables = read_html_tables(url)
        for t in tables:
            name_col = _pick_col(t, [r"^country name$", r"^short name.*$", r"^country$", r"^name$"])
            if name_col is None:
                continue
            names = _clean_names(t[name_col])
            if len(names) >= 180 and len(names) > len(best):
                best = names
    return best


def load_languages_iso639() -> list[str]:
    url = "https://en.wikipedia.org/wiki/List_of_ISO_639-1_codes"
    tables = read_html_tables(url)
    best: list[str] = []
    for t in tables:
        code_col = _pick_col(t, [r"iso.*639-1"])
        name_col = _pick_col(t, [r"^english name$", r"^language name$", r"^language$", r"^name$"])
        if code_col is None or name_col is None:
            continue
        names = _clean_names(t[name_col])
        if len(names) >= 120 and len(names) > len(best):
            best = names
    return best


def load_currencies_iso4217() -> list[str]:
    url = "https://en.wikipedia.org/wiki/ISO_4217"
    tables = read_html_tables(url)
    best: list[str] = []
    for t in tables:
        code_col = _pick_col(t, [r"^code$", r"iso ?4217", r"alphabetic code"])
        curr_col = _pick_col(t, [r"^currency$", r"currency name"])
        if code_col is None or curr_col is None:
            continue
        df = t[[code_col, curr_col]].dropna()
        df = df[df[code_col].astype(str).str.fullmatch(r"[A-Z]{3}")]
        if len(df) > len(best):
            best = _clean_names(df[curr_col])
    return best


def load_russia_regions() -> list[str]:
    url = "https://en.wikipedia.org/wiki/Federal_subjects_of_Russia"
    tables = read_html_tables(url, flavor="bs4")
    best: list[str] = []
    for t in tables:
        name_col = _pick_col(t, [r"^name$", r"^federal subject$", r"^subject$", r"name \(english\)"])
        if name_col is None:
            continue
        names = _clean_names(t[name_col])
        # Отбрасываем мелкие таблицы; субъектов РФ ~85
        if len(names) >= 60 and len(names) > len(best):
            best = names
    return best


def load_twitch_top() -> list[str]:
    url = "https://en.wikipedia.org/wiki/List_of_most-followed_Twitch_channels"
    tables = read_html_tables(url)
    items: list[str] = []
    for t in tables:
        for col in ("Channel", "Owner"):
            if col in t.columns:
                items += [str(x) for x in t[col].dropna().tolist()]
    return items


def load_youtube_top() -> list[str]:
    url = "https://en.wikipedia.org/wiki/List_of_most-subscribed_YouTube_channels"
    tables = read_html_tables(url)
    for t in tables:
        for col in ("Name", "Channel", "channel", "Link"):
            if col in t.columns:
                return [str(x) for x in t[col].dropna().tolist()]
    return []


def load_esports_tournaments() -> list[str]:
    url = "https://en.wikipedia.org/wiki/List_of_esports_leagues_and_tournaments"
    tables = read_html_tables(url)
    names: list[str] = []
    for t in tables:
        # Ищем столбцы с названиями турниров/лиг
        for col in t.columns:
            series = t[col]
            # фильтруем слишком короткое/техслужебное
            names += [str(x) for x in series.dropna().tolist() if len(str(x)) > 3]
    # Слегка вычистим мусор в скобках
    names = [re.sub(r"\s*\(.*?\)\s*", "", n).strip() for n in names]
    return names


def load_emotions() -> list[str]:

    base = ["anger", "anticipation", "disgust", "fear", "joy", "sadness", "surprise", "trust"]
    url = "https://simple.wikipedia.org/wiki/List_of_emotions"
    tables = read_html_tables(url)
    ext: list[str] = []
    for t in tables:
        for col in t.columns:
            ext += [str(x) for x in t[col].dropna().tolist()]
    ext = [re.sub(r"[^A-Za-z\s\-]", "", unidecode(x)).strip().lower() for x in ext]
    ext = [x for x in ext if x and len(x) < 30]
    return list(dict.fromkeys([*base, *ext]))[:1000]


# ---------- генерация доменных вариантов ----------
def slugify(name: str) -> str:
    s = unidecode(name).lower()
    s = re.sub(r"[^a-z0-9]+", "", s)
    return s


def domain_candidates(name: str, extras: list[str] | None = None) -> list[str]:
    base = slugify(name)
    if not base: return []
    parts = [base]
    if extras:
        parts += [base + x for x in extras]
    return [p + tld for p in parts for tld in TLD_PRIORITY]


# ---------- асинхронные чекеры доменов ----------
class NamecheapChecker:

    ENDPOINT = "https://api.namecheap.com/xml.response"

    def __init__(self, api_user: str, api_key: str, client_ip: str, username: str | None = None):
        self.api_user = api_user
        self.api_key = api_key
        self.client_ip = client_ip
        self.username = username or api_user

    @retry(wait=wait_exponential(min=1, max=20), stop=stop_after_attempt(5))
    async def check_bulk(self, session: aiohttp.ClientSession, domains: list[str]) -> dict[str, bool]:
        if not domains: return {}
        params = {
            "ApiUser": self.api_user,
            "ApiKey": self.api_key,
            "UserName": self.username,
            "ClientIp": self.client_ip,
            "Command": "namecheap.domains.check",
            "DomainList": ",".join(domains[:100])  # Namecheap позволяет батчи
        }
        async with session.get(self.ENDPOINT, params=params, timeout=30) as r:
            text = await r.text()
            # Очень грубый парсинг Available="true/false"
            res = {}
            for m in re.finditer(r'DomainCheckResult Domain="([^"]+)" Available="(true|false)"', text):
                res[m.group(1).lower()] = (m.group(2) == "true")
            return res


class PorkbunChecker:
    ENDPOINT = "https://porkbun.com/api/json/v3/domain/check"

    def __init__(self, api_key: str, api_secret: str):
        self.api_key = api_key;
        self.api_secret = api_secret

    @retry(wait=wait_exponential(min=1, max=20), stop=stop_after_attempt(5))
    async def check_one(self, session: aiohttp.ClientSession, domain: str) -> bool:
        payload = {"apikey": self.api_key, "secretapikey": self.api_secret, "domain": domain}
        async with session.post(self.ENDPOINT, json=payload, timeout=20) as r:
            js = await r.json(content_type=None)
            return js.get("status") == "SUCCESS" and js.get("response", {}).get("available") == "1"


async def bulk_availability(domains: list[str]) -> dict[str, bool]:
    res: dict[str, bool] = {}
    namecheap = None
    if os.getenv("NC_API_USER"):
        namecheap = NamecheapChecker(
            api_user=os.environ["NC_API_USER"],
            api_key=os.environ["NC_API_KEY"],
            client_ip=os.environ["NC_CLIENT_IP"],
            username=os.getenv("NC_USERNAME")
        )
    porkbun = None
    if os.getenv("PB_API_KEY"):
        porkbun = PorkbunChecker(
            api_key=os.environ["PB_API_KEY"],
            api_secret=os.environ["PB_API_SECRET"]
        )
    sem = asyncio.Semaphore(10)
    async with aiohttp.ClientSession() as session:
        tasks = []

        if namecheap:
            for i in range(0, len(domains), 100):
                batch = domains[i:i + 100]
                tasks.append(namecheap.check_bulk(session, batch))
            for chunk in await asyncio.gather(*tasks):
                res.update(chunk)

        if porkbun:
            async def one(d):
                async with sem:
                    res[d.lower()] = await porkbun.check_one(session, d)

            tasks = [one(d) for d in domains if d.lower() not in res]
            await asyncio.gather(*tasks)
    return res


def build_and_save(kind: str, names: list[str], meta: dict[str, Any]):
    print(f"[INFO] {kind}: fetched {len(names)} raw names")
    items = rank_items(names)
    write_json(kind, items, extra_meta=meta)


# async def main():
#     try:
#         build_brands_streaming(target_total=1_000_000, shard_size=50_000)
    # try:
    #     items = collect_products_services_10k()
    #     (OUT / "products_services_10k.json").write_text(
    #         json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8"
    #     )
    #     print(f"[OK] products_services_10k: {len(items)} → {OUT / 'products_services_10k.json'}")
    # except Exception as e:
    #     print(f"[WARN] products_services_10k failed: {e}")
    # try:
    #     brands = collect_brands_10k()
    #     (OUT / "brands_10k.json").write_text(
    #         json.dumps(brands, ensure_ascii=False, indent=2), encoding="utf-8"
    #     )
    #     print(f"[OK] brands_10k: {len(brands)} → {OUT / 'brands_10k.json'}")
    # except Exception as e:
    #     print(f"[WARN] brands collection failed: {e}")

    # # === ESPORTS EVENTS / TOURNAMENTS & LEAGUES (1000+) ===
    # try:
    #     events_items = collect_esports_events(target_count=1000, enwiki_depth=2, lp_depth=2)
    #     (OUT / "esports_events.json").write_text(
    #         json.dumps(events_items, ensure_ascii=False, indent=2), encoding="utf-8"
    #     )
    #     print(f"[OK] esports_events: {len(events_items)} → {OUT / 'esports_events.json'}")
    # except Exception as e:
    #     print(f"[WARN] esports_events collection failed: {e}")
    # try:
    #     enwiki = collect_esports_teams(depth=5, max_items=50000)
    #     print(f"[INFO] esports_teams (enwiki): {len(enwiki)}")
    #     lp = collect_liquipedia_teams(depth=3, max_total=120000)
    #     print(f"[INFO] esports_teams (liquipedia): {len(lp)}")
    #
    #     merged = list(dict.fromkeys([*enwiki, *lp]))
    #     print(f"[INFO] esports_teams (merged dedup): {len(merged)}")
    #
    #     items = [{"name": n, "rank": i + 1, "value": 2 if i < 10 else i + 1, "kind": "esports_teams"}
    #              for i, n in enumerate(merged)]
    #     (OUT / "esports_teams.json").write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    #     print(f"[OK] esports_teams: {len(items)} → {OUT / 'esports_teams.json'}")
    # except Exception as e:
    #     print(f"[WARN] esports_teams collection failed: {e}")

    # try:
    #     given = fetch_given_names(limit=400000, step=2000)
    #     # surn = fetch_surnames(limit=400000, step=2000)  # можно включить позже
    #     name_items = normalize_names(given)  # или normalize_names(given, surn)
    #     (OUT / "names.json").write_text(
    #         json.dumps(name_items, ensure_ascii=False, indent=2),
    #         encoding="utf-8"
    #     )
    #     print(f"[OK] names: {len(name_items)} → {OUT / 'names.json'}")ё
    # except Exception as e:
    #     print(f"[WARN] names collection failed: {e}")

    # # === REGIONS (все регионы/области 1-го уровня) ===
    # try:
    #     raw_regions = fetch_regions_wd(limit=200000, step=20000)
    #     print(f"[INFO] regions_wd: fetched {len(raw_regions)} raw records")
    #     region_items = normalize_regions(raw_regions)
    #     (OUT / "regions.json").write_text(
    #         json.dumps(region_items, ensure_ascii=False, indent=2), encoding="utf-8"
    #     )
    #     print(f"[OK] regions: {len(region_items)} → {OUT / 'regions.json'}")
    # except Exception as e:
    #     print(f"[WARN] regions collection failed: {e}")

    # # === Все валюты + криптовалюты (Wikidata) ===
    # try:
    #     raw_all = fetch_all_currencies(limit=25000, step=5000)
    #     print(f"[INFO] currencies_all_wd: fetched {len(raw_all)} raw records")
    #     items_all = rank_currencies_all(raw_all)
    #     (OUT / "currencies_all.json").write_text(
    #         json.dumps(items_all, ensure_ascii=False, indent=2),
    #         encoding="utf-8"
    #     )
    #     print(f"[OK] currencies_all: {len(items_all)} → {OUT / 'currencies_all.json'}")
    # except Exception as e:
    #     print(f"[WARN] currencies_all (wikidata) failed: {e}")
    # # === COUNTRIES (Wikidata batched) ===
    # try:
    #     raw_countries = fetch_countries_batched(batch_size=70, sleep=0.35)
    #     print(f"[INFO] countries_wd: fetched {len(raw_countries)} raw records")
    #     countries_items = rank_countries(raw_countries)
    #     (OUT / "countries_wd.json").write_text(
    #         json.dumps(countries_items, ensure_ascii=False, indent=2),
    #         encoding="utf-8"
    #     )
    #     print(f"[OK] countries_wd: {len(countries_items)} → {OUT / 'countries_wd.json'}")
    # except Exception as e:
    #     print(f"[WARN] countries_wd failed: {e}")
    #
    # iso_names = load_countries_iso()
    # print(f"[INFO] countries_iso: fetched {len(iso_names)} raw names")
    # write_json("countries_iso", [{"name": n} for n in iso_names], {"source": "wikipedia"})

    # # === LANGUAGES (Wikidata → languages.json, без перезаписи позже) ===
    # try:
    #     raw_langs = fetch_languages_wd(limit=20000, step=5000)
    #     print(f"[INFO] languages_wd: fetched {len(raw_langs)} raw records")
    #     lang_items = normalize_langs(raw_langs)
    #     (OUT / "languages.json").write_text(
    #         json.dumps(lang_items, ensure_ascii=False, indent=2), encoding="utf-8"
    #     )
    #     print(f"[OK] languages: {len(lang_items)} → {OUT / 'languages.json'}")
    # except Exception as e:
    #     print(f"[WARN] languages (wikidata) failed: {e}")
    #
    # # ISO-вариант сохраняем ОТДЕЛЬНО, чтобы не трогать languages.json
    # iso_list = load_languages_iso639()
    # if iso_list:
    #     write_json("languages_iso", rank_items(iso_list), {"source": "wikipedia"})
    # wiki_seed = load_twitch_top() + load_youtube_top()
    # build_and_save("countries", load_countries_iso(), {"source": "wikipedia"})
    # build_and_save("languages", load_languages_iso639(), {"source": "wikipedia"})
    # build_and_save("currencies", load_currencies_iso4217(), {"source": "wikipedia"})
    # build_and_save("russia_regions", load_russia_regions(), {"source": "wikipedia"})
    # # === STREAMERS ===
    # # 1) Wikidata (без API ключей) — как было
    # wd_streamers = collect_streamers_noapi(
    #     seed=[],  # можешь подмешать wiki_seed при желании
    #     twitch_pages=100,
    #     youtube_pages=100,
    # )
    #
    # # 2) Wikipedia категории (без ключей)
    # # wiki_streamers = collect_wiki_streamers(depth=2)  # глубина 2 обычно даёт 5–10k+ страниц
    #
    # # 3) Склейка и дедуп
    # all_streamers = list(dict.fromkeys([*wd_streamers]))
    #
    # # 4) Популярность по просмотрам Википедии (последние 60 дней)
    # #    Для маппинга хэндлов → enwiki использует Wikidata внутри
    # twitch_like_handles = [s for s in all_streamers if " " not in s and s.isascii()]
    # scores = compute_popularity_scores(all_streamers, twitch_handles=twitch_like_handles, days=60)
    #
    # # 5) Сортировка и сохранение
    # items = rank_items_by_score(all_streamers, scores)
    # for it in items:
    #     it["kind"] = "streamers"
    #     it.setdefault("meta", {}).update({"source": "wikidata+wiki_categories", "popularity_window_days": 60})
    # path = OUT / "streamers.json"
    # path.write_text(json.dumps(items, ensure_ascii=False, indent=2), encoding="utf-8")
    # print(f"[OK] streamers (ranked): {len(items)} → {path}")
    # build_and_save("esports_tournaments", load_esports_tournaments(), {"source": "wikipedia"})
    # build_and_save("emotions", load_emotions(), {"source": "wikipedia + Plutchik"})
    #
    #
    # domains: list[str] = []
    # for kind in ("esports_tournaments", "streamers"):
    #     data = json.loads((OUT / f"{kind}.json").read_text(encoding="utf-8"))
    #     top = data[:100]
    #     for it in top:
    #         variants = domain_candidates(it["name"], extras=["", "club", "fans"])
    #         domains += variants
    # domains = list(dict.fromkeys(domains))
    # avail = await bulk_availability(domains)
    # (OUT / "domains_availability.json").write_text(json.dumps(avail, indent=2), encoding="utf-8")
    # print(f"[OK] domain availability → {OUT / 'domains_availability.json'}")


if __name__ == "__main__":
    build_brands_streaming(target_total=1_000_000, shard_size=50_000)
    # asyncio.run(main())
