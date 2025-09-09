
from __future__ import annotations
import os, csv, time, random, asyncio
from pathlib import Path
from typing import Iterable, Optional, List
import requests
import aiohttp

__all__ = [
    "collect_streamers",
    "load_twitch_live_streamers",
    "load_youtube_gaming_channels",
    "load_streamers_from_csvs",
]

# ---------- утилиты ----------
def uniq(names: Iterable[str]) -> List[str]:
    seen = set(); out: List[str] = []
    for n in names:
        n = str(n).strip()
        if not n: continue
        k = n.lower()
        if k not in seen:
            seen.add(k); out.append(n)
    return out

# ---------- Twitch ----------
def _twitch_get_app_token() -> Optional[str]:
    cid = os.getenv("TWITCH_CLIENT_ID")
    cs  = os.getenv("TWITCH_CLIENT_SECRET")
    if not cid or not cs:
        return None
    r = requests.post(
        "https://id.twitch.tv/oauth2/token",
        data={"client_id": cid, "client_secret": cs, "grant_type": "client_credentials"},
        timeout=30,
    )
    r.raise_for_status()
    return r.json().get("access_token")

async def load_twitch_live_streamers(
    *,
    max_pages: int = 200,
    languages: Optional[List[str]] = None,
    page_delay: float = 0.25,
) -> List[str]:
    token = _twitch_get_app_token()
    cid = os.getenv("TWITCH_CLIENT_ID")
    if not token or not cid:
        return []
    headers = {"Client-ID": cid, "Authorization": f"Bearer {token}"}
    base = "https://api.twitch.tv/helix/streams"
    params = {"first": "100"}
    out: List[str] = []

    async with aiohttp.ClientSession(headers=headers) as session:
        async def walk(lang: Optional[str]):
            after = None
            for _ in range(max_pages):
                q = dict(params)
                if after: q["after"] = after
                if lang:  q["language"] = lang
                async with session.get(base, params=q, timeout=30) as r:
                    if r.status != 200:
                        break
                    js = await r.json()
                    data = js.get("data", [])
                    if not data: break
                    for row in data:
                        out.append(row.get("user_login") or row.get("user_name") or "")
                    after = js.get("pagination", {}).get("cursor")
                    if not after: break
                await asyncio.sleep(page_delay + random.random() * 0.1)

        if languages:
            for lang in languages:
                await walk(lang)
        else:
            await walk(None)

    return uniq(out)

# ---------- YouTube ----------
def _yt_search_channels(query: str, region: str, max_pages: int, api_key: str) -> List[str]:
    base = "https://www.googleapis.com/youtube/v3/search"
    names: List[str] = []
    token = None
    for _ in range(max_pages):
        params = {
            "part": "snippet",
            "type": "channel",
            "maxResults": "50",
            "q": query,
            "regionCode": region,
            "key": api_key,
        }
        if token: params["pageToken"] = token
        r = requests.get(base, params=params, timeout=30)
        if r.status_code != 200:
            break
        js = r.json()
        items = js.get("items", [])
        for it in items:
            names.append(it.get("snippet", {}).get("channelTitle", ""))
        token = js.get("nextPageToken")
        if not token: break
        time.sleep(0.15)
    return names

def load_youtube_gaming_channels(
    *,
    queries: Optional[List[str]] = None,
    regions: Optional[List[str]] = None,
    max_pages_per_query: int = 5,
) -> List[str]:
    api_key = os.getenv("YT_API_KEY")
    if not api_key:
        return []
    if not queries:
        queries = ["gaming", "stream", "let's play", "gameplay",
                   "twitch highlights", "speedrun", "esports"]
    if not regions:
        regions = ["US","GB","DE","FR","RU","BR","JP","KR","ES","IT","PL","TR","UA","CA"]
    out: List[str] = []
    for q in queries:
        for rc in regions:
            out += _yt_search_channels(q, rc, max_pages_per_query, api_key)
    return uniq(out)

# ---------- CSV ----------
def load_streamers_from_csvs(globs: List[str]) -> List[str]:
    cols = {"name","channel","login","title"}
    out: List[str] = []
    for pattern in globs:
        for path in Path().glob(pattern):
            try:
                with path.open("r", encoding="utf-8-sig", newline="") as f:
                    try:
                        rdr = csv.DictReader(f)
                        if rdr.fieldnames:
                            norm = [c.strip().lower() for c in rdr.fieldnames]
                            idx = [i for i,c in enumerate(norm) if c in cols]
                            if idx:
                                for row in rdr:
                                    for i in idx:
                                        val = (list(row.values())[i] if i < len(row) else "").strip()
                                        if val: out.append(val)
                                continue
                    except csv.Error:
                        pass
                    f.seek(0)
                    rr = csv.reader(f)
                    for row in rr:
                        if row and row[0].strip():
                            out.append(row[0].strip())
            except Exception:
                continue
    return uniq(out)

# ---------- Композитный сборщик ----------
async def collect_streamers(
    *,
    seed: Optional[List[str]] = None,
    use_twitch: bool = True,
    use_youtube: bool = True,
    csv_patterns: Optional[List[str]] = None,
    twitch_pages: int = 300,
    twitch_languages: Optional[List[str]] = None,
    yt_queries: Optional[List[str]] = None,
    yt_regions: Optional[List[str]] = None,
    yt_pages: int = 5,
) -> List[str]:
    seed = seed or []
    csv_patterns = csv_patterns or ["data/streamers*.csv", "data/twitch/*.csv", "data/youtube/*.csv"]
    twitch_languages = twitch_languages or ["en","ru","es","pt","de","fr","ja","ko","tr","pl","it","uk","br"]

    parts: List[str] = []
    if seed:
        parts += seed

    twitch_task = None
    if use_twitch:
        twitch_task = asyncio.create_task(
            load_twitch_live_streamers(max_pages=twitch_pages, languages=twitch_languages)
        )

    if use_youtube:
        parts += load_youtube_gaming_channels(
            queries=yt_queries, regions=yt_regions, max_pages_per_query=yt_pages
        )
    parts += load_streamers_from_csvs(csv_patterns)

    if twitch_task:
        try:
            parts += await twitch_task
        except Exception:
            pass

    return uniq(parts)
