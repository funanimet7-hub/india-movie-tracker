#!/usr/bin/env python3
"""
Standalone OTT Tracker sync for CleanYourTV (India - IN).
ONLY tracks OTT movies and web series + platform availability & release dates.
NO theatrical trailers, teasers, or promotional videos are included here.

Outputs:
  data/ott_tracker_live.json
"""

import datetime as dt
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

TMDB_BASE = "https://api.themoviedb.org/3"
ROOT = Path(__file__).resolve().parent.parent
OUT_PATH = ROOT / "data" / "ott_tracker_live.json"

TARGET_LANGS = "hi|ta|te|ml|kn|mr|bn|pa|gu|en|ko|ja"
LANG_LABELS = {
    "hi": "HI", "en": "EN", "ta": "TA", "te": "TE", "ml": "ML",
    "kn": "KN", "mr": "MR", "bn": "BN", "pa": "PA", "gu": "GU",
    "ko": "KO", "ja": "JA",
}

PLATFORM_KEYS = ("netflix", "prime", "jiohotstar", "sonyliv", "zee5", "other")
MAX_PER_PLATFORM = 15


def load_auth() -> Tuple[str, bool]:
    key = os.environ.get("TMDB_API_KEY", "").strip()
    if not key:
        print("ERROR: TMDB_API_KEY is not set.", file=sys.stderr)
        sys.exit(1)
    return key, len(key) > 45


def tmdb_get(path: str, params: Dict[str, Any], key: str, is_bearer: bool) -> Optional[Dict[str, Any]]:
    query = dict(params)
    if not is_bearer:
        query["api_key"] = key
    url = f"{TMDB_BASE}{path}?{urllib.parse.urlencode(query)}"
    headers = {"Accept": "application/json", "User-Agent": "IndiaOTTTracker/1.0"}
    if is_bearer:
        headers["Authorization"] = f"Bearer {key}"
    req = urllib.request.Request(url, headers=headers)
    for attempt in range(3):
        try:
            with urllib.request.urlopen(req, timeout=15) as resp:
                if resp.status == 200:
                    return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            if e.code == 429 and attempt < 2:
                time.sleep(2.0 * (attempt + 1))
                continue
            return None
        except Exception:
            if attempt < 2:
                time.sleep(1.5)
                continue
            return None
    return None


def classify_platform(name: str) -> str:
    n = name.lower()
    if "netflix" in n:
        return "netflix"
    if "prime" in n or "amazon" in n:
        return "prime"
    if "hotstar" in n or "jiocinema" in n or "jiohotstar" in n or "disney" in n:
        return "jiohotstar"
    if "sonyliv" in n or "sony liv" in n:
        return "sonyliv"
    if "zee5" in n or "zee 5" in n:
        return "zee5"
    return "other"


def format_short_date(val: str) -> str:
    if not val or len(val) < 10:
        return ""
    try:
        d = dt.date.fromisoformat(val[:10])
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return val[:10]


def extract_in_digital_date(detail: Dict[str, Any], media_type: str, base_date: str) -> str:
    if media_type == "movie":
        dates: List[str] = []
        for c in detail.get("release_dates", {}).get("results", []):
            if c.get("iso_3166_1") != "IN":
                continue
            for item in c.get("release_dates", []):
                if item.get("type") == 4:  # Digital / OTT only
                    r = (item.get("release_date") or "")[:10]
                    if len(r) == 10:
                        dates.append(r)
        if dates:
            return min(dates)
        return base_date[:10] if len(base_date) >= 10 else ""
    else:
        # Web series: latest air date or first air date
        last_air = (detail.get("last_air_date") or "")[:10]
        first_air = (detail.get("first_air_date") or base_date or "")[:10]
        return last_air or first_air


def extract_providers(detail: Dict[str, Any]) -> Tuple[List[str], List[str]]:
    in_wp = detail.get("watch/providers", {}).get("results", {}).get("IN", {})
    raw_names: List[str] = []
    seen = set()
    for p in in_wp.get("flatrate", []):
        name = (p.get("provider_name") or "").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            raw_names.append(name)
    keys: List[str] = []
    for nm in raw_names:
        k = classify_platform(nm)
        if k not in keys:
            keys.append(k)
    return raw_names[:3], keys


def main() -> None:
    key, is_bearer = load_auth()
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    now_ist = dt.datetime.now(dt.timezone.utc).astimezone(ist)
    today = now_ist.date()
    d_past_60 = (today - dt.timedelta(days=60)).isoformat()
    today_iso = today.isoformat()

    print(f"Syncing OTT Tracker (India - IN) for {today_iso} ...")

    candidates: List[Tuple[str, Dict[str, Any]]] = []
    seen = set()

    def add_results(media_type: str, data: Optional[Dict[str, Any]]) -> None:
        if not data:
            return
        for item in data.get("results", []):
            mid = item.get("id")
            if not mid or (media_type, mid) in seen:
                continue
            if not item.get("poster_path"):
                continue
            seen.add((media_type, mid))
            candidates.append((media_type, item))

    # 1. OTT Movies in India (flatrate streaming OR digital release_type=4)
    for page in (1, 2):
        add_results("movie", tmdb_get("/discover/movie", {
            "watch_region": "IN",
            "with_watch_monetization_types": "flatrate",
            "with_original_language": TARGET_LANGS,
            "primary_release_date.gte": d_past_60,
            "primary_release_date.lte": today_iso,
            "sort_by": "popularity.desc",
            "language": "en-US",
            "page": page,
        }, key, is_bearer))

    add_results("movie", tmdb_get("/discover/movie", {
        "region": "IN",
        "with_release_type": "4",
        "with_original_language": TARGET_LANGS,
        "release_date.gte": d_past_60,
        "release_date.lte": today_iso,
        "sort_by": "release_date.desc",
        "language": "en-US",
        "page": 1,
    }, key, is_bearer))

    # 2. OTT Web Series in India (flatrate streaming)
    for page in (1, 2):
        add_results("tv", tmdb_get("/discover/tv", {
            "watch_region": "IN",
            "with_watch_monetization_types": "flatrate",
            "with_original_language": TARGET_LANGS,
            "air_date.gte": d_past_60,
            "air_date.lte": today_iso,
            "sort_by": "popularity.desc",
            "language": "en-US",
            "page": page,
        }, key, is_bearer))

    # Also specifically query key Indian OTT providers by TMDB India provider IDs
    # Netflix=8, Amazon Prime Video=119, JioHotstar=2336/122, SonyLIV=237, ZEE5=232
    for prov_id in ("8", "119", "2336", "122", "237", "232"):
        add_results("movie", tmdb_get("/discover/movie", {
            "watch_region": "IN",
            "with_watch_providers": prov_id,
            "sort_by": "primary_release_date.desc",
            "primary_release_date.lte": today_iso,
            "language": "en-US",
            "page": 1,
        }, key, is_bearer))
        add_results("tv", tmdb_get("/discover/tv", {
            "watch_region": "IN",
            "with_watch_providers": prov_id,
            "sort_by": "first_air_date.desc",
            "first_air_date.lte": today_iso,
            "language": "en-US",
            "page": 1,
        }, key, is_bearer))

    print(f"Discovered {len(candidates)} OTT candidate titles (movies + series).")

    # Sort by popularity & cap API detail calls for fast runner execution
    candidates.sort(key=lambda pair: float(pair[1].get("popularity") or 0.0), reverse=True)
    buckets: Dict[str, List[Dict[str, Any]]] = {k: [] for k in PLATFORM_KEYS}
    all_items: List[Dict[str, Any]] = []

    for media_type, base in candidates[:85]:
        mid = int(base["id"])
        append = "release_dates,watch/providers" if media_type == "movie" else "watch/providers"
        detail = tmdb_get(f"/{media_type}/{mid}", {"append_to_response": append, "language": "en-US"}, key, is_bearer)
        if not detail:
            continue
        provider_names, provider_keys = extract_providers(detail)
        if not provider_names:
            continue  # Strictly keep confirmed India OTT platform availability only

        title = detail.get("title") if media_type == "movie" else detail.get("name")
        if not title:
            continue
        base_date = (base.get("release_date") if media_type == "movie" else base.get("first_air_date")) or ""
        date_iso = extract_in_digital_date(detail, media_type, base_date)
        lang_code = (detail.get("original_language") or base.get("original_language") or "").lower()
        overview = (detail.get("overview") or base.get("overview") or "").strip()
        if len(overview) > 320:
            overview = overview[:317].rstrip() + "..."

        seasons = int(detail.get("number_of_seasons") or 0) if media_type == "tv" else 0
        rec = {
            "id": mid,
            "media_type": "SERIES" if media_type == "tv" else "MOVIE",
            "title": title,
            "poster_path": detail.get("poster_path") or base.get("poster_path") or "",
            "release_date_iso": date_iso,
            "release_date": format_short_date(date_iso),
            "lang": LANG_LABELS.get(lang_code, lang_code.upper() or "IN"),
            "platforms": provider_names,
            "platform_keys": provider_keys,
            "rating": round(float(detail.get("vote_average") or base.get("vote_average") or 0.0), 1),
            "seasons": seasons,
            "overview": overview,
            "popularity": round(float(detail.get("popularity") or base.get("popularity") or 0.0), 1),
        }
        all_items.append(rec)
        for pk in provider_keys:
            if pk in buckets:
                buckets[pk].append(rec)

    all_items.sort(key=lambda r: (r["release_date_iso"] or "", r["popularity"]), reverse=True)
    for pk in PLATFORM_KEYS:
        buckets[pk].sort(key=lambda r: (r["release_date_iso"] or "", r["popularity"]), reverse=True)
        buckets[pk] = buckets[pk][:MAX_PER_PLATFORM]

    payload = {
        "schema_version": 1,
        "feature": "ott_tracker",
        "region": "IN",
        "updated_at_iso": now_ist.isoformat(timespec="seconds"),
        "updated_label": now_ist.strftime("%d %b, %I:%M %p IST").lstrip("0"),
        "counts": {
            "all": min(len(all_items), 30),
            **{pk: len(buckets[pk]) for pk in PLATFORM_KEYS},
        },
        "platforms": {
            "all": all_items[:30],
            **buckets,
        },
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1024:.1f} KB) | counts={payload['counts']}")


if __name__ == "__main__":
    main()
