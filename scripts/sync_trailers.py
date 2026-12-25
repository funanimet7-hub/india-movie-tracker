#!/usr/bin/env python3
"""
Standalone Trailer Center sync for CleanYourTV (India - IN).
ONLY tracks official movie trailers, teasers, and promotional videos (YouTube).
NO OTT release listings or streaming availability are included here.

Categories:
  bollywood     - Hindi (hi)
  hollywood     - English (en)
  south_indian  - Tamil, Telugu, Malayalam, Kannada (ta, te, ml, kn)
  hindi_dubbed  - Non-Hindi movies (South / Hollywood) with confirmed Hindi translation/audio on TMDB

Outputs:
  data/trailer_center_live.json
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
OUT_PATH = ROOT / "data" / "trailer_center_live.json"

CAT_KEYS = ("bollywood", "hollywood", "south_indian", "hindi_dubbed")
MAX_PER_CAT = 15
SOUTH_LANGS = {"ta", "te", "ml", "kn"}
LANG_LABELS = {
    "hi": "HI", "en": "EN", "ta": "TA", "te": "TE", "ml": "ML",
    "kn": "KN", "mr": "MR", "bn": "BN", "pa": "PA", "gu": "GU",
}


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
    headers = {"Accept": "application/json", "User-Agent": "IndiaTrailerCenter/1.0"}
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


def pick_best_video(detail: Dict[str, Any]) -> Optional[Dict[str, str]]:
    videos = detail.get("videos", {}).get("results", [])
    allowed = {"Trailer": "TRAILER", "Teaser": "TEASER", "Featurette": "PROMO", "Clip": "PROMO"}
    scored: List[Tuple[int, str, Dict[str, str]]] = []
    for v in videos:
        if v.get("site") != "YouTube":
            continue
        vtype_raw = v.get("type") or ""
        if vtype_raw not in allowed:
            continue
        yt_key = (v.get("key") or "").strip()
        if not yt_key:
            continue
        official_score = 10 if v.get("official") else 0
        type_score = {"Trailer": 5, "Teaser": 4, "Featurette": 2, "Clip": 1}[vtype_raw]
        name = (v.get("name") or vtype_raw).strip()
        dub_bonus = 3 if "hindi" in name.lower() else 0
        pub = (v.get("published_at") or "")[:10]
        scored.append((
            official_score + type_score + dub_bonus,
            pub,
            {
                "video_key": yt_key,
                "video_title": name,
                "trailer_type": allowed[vtype_raw],
                "published_iso": pub,
                "thumbnail_url": f"https://i.ytimg.com/vi/{yt_key}/hqdefault.jpg",
            },
        ))
    if not scored:
        return None
    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return scored[0][2]


def is_hindi_dubbed(detail: Dict[str, Any], orig_lang: str, video_title: str) -> bool:
    if orig_lang == "hi":
        return False
    if "hindi" in video_title.lower():
        return True
    translations = detail.get("translations", {}).get("translations", [])
    for tr in translations:
        if tr.get("iso_639_1") == "hi":
            data = tr.get("data") or {}
            if data.get("overview") or data.get("title"):
                return True
    # Check if Hindi videos exist separately
    for v in detail.get("videos", {}).get("results", []):
        if v.get("iso_639_1") == "hi" or "hindi" in (v.get("name") or "").lower():
            return True
    return False


def format_short_date(val: str) -> str:
    if not val or len(val) < 10:
        return ""
    try:
        d = dt.date.fromisoformat(val[:10])
        return f"{d.day} {d.strftime('%b %Y')}"
    except ValueError:
        return val[:10]


def main() -> None:
    key, is_bearer = load_auth()
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    now_ist = dt.datetime.now(dt.timezone.utc).astimezone(ist)
    today = now_ist.date()
    d_past_60 = (today - dt.timedelta(days=60)).isoformat()
    d_future_180 = (today + dt.timedelta(days=180)).isoformat()

    print(f"Syncing Trailer Center (India - IN) for {today.isoformat()} ...")

    candidates: Dict[int, Dict[str, Any]] = {}

    def collect(data: Optional[Dict[str, Any]]) -> None:
        if not data:
            return
        for m in data.get("results", []):
            mid = m.get("id")
            if mid and m.get("title") and mid not in candidates:
                candidates[mid] = m

    # Bollywood (Hindi)
    collect(tmdb_get("/discover/movie", {
        "with_original_language": "hi",
        "region": "IN",
        "primary_release_date.gte": d_past_60,
        "primary_release_date.lte": d_future_180,
        "sort_by": "popularity.desc",
        "language": "en-US",
        "page": 1,
    }, key, is_bearer))

    # Hollywood (English)
    collect(tmdb_get("/discover/movie", {
        "with_original_language": "en",
        "region": "IN",
        "primary_release_date.gte": d_past_60,
        "primary_release_date.lte": d_future_180,
        "sort_by": "popularity.desc",
        "language": "en-US",
        "page": 1,
    }, key, is_bearer))

    # South Indian (Tamil, Telugu, Malayalam, Kannada)
    for lang in ("ta", "te", "ml", "kn"):
        collect(tmdb_get("/discover/movie", {
            "with_original_language": lang,
            "region": "IN",
            "primary_release_date.gte": d_past_60,
            "primary_release_date.lte": d_future_180,
            "sort_by": "popularity.desc",
            "language": "en-US",
            "page": 1,
        }, key, is_bearer))

    # Also upcoming & now_playing India
    collect(tmdb_get("/movie/upcoming", {"region": "IN", "language": "en-US", "page": 1}, key, is_bearer))
    collect(tmdb_get("/movie/now_playing", {"region": "IN", "language": "en-US", "page": 1}, key, is_bearer))

    ordered = sorted(candidates.values(), key=lambda m: float(m.get("popularity") or 0.0), reverse=True)[:90]
    print(f"Checking official YouTube trailers for {len(ordered)} movies ...")

    buckets: Dict[str, List[Dict[str, Any]]] = {k: [] for k in CAT_KEYS}

    for base in ordered:
        mid = int(base["id"])
        detail = tmdb_get(f"/movie/{mid}", {
            "append_to_response": "videos,translations",
            "include_video_language": "en,hi,ta,te,ml,kn,null",
            "language": "en-US",
        }, key, is_bearer)
        if not detail:
            continue
        vid = pick_best_video(detail)
        if not vid:
            continue
        title = detail.get("title") or base.get("title") or "Untitled"
        orig_lang = (detail.get("original_language") or base.get("original_language") or "").lower()
        pop = round(float(detail.get("popularity") or base.get("popularity") or 0.0), 1)

        rec = {
            "id": mid,
            "title": title,
            "video_key": vid["video_key"],
            "video_title": vid["video_title"],
            "trailer_type": vid["trailer_type"],
            "published_iso": vid["published_iso"],
            "published_date": format_short_date(vid["published_iso"]),
            "thumbnail_url": vid["thumbnail_url"],
            "lang": LANG_LABELS.get(orig_lang, orig_lang.upper() or "IN"),
            "popularity": pop,
        }

        if orig_lang == "hi":
            buckets["bollywood"].append(rec)
        elif orig_lang == "en":
            buckets["hollywood"].append(rec)
        elif orig_lang in SOUTH_LANGS:
            buckets["south_indian"].append(rec)

        if is_hindi_dubbed(detail, orig_lang, vid["video_title"]):
            dub_rec = dict(rec)
            dub_rec["hindi_dubbed"] = True
            buckets["hindi_dubbed"].append(dub_rec)

    for k in CAT_KEYS:
        buckets[k].sort(key=lambda r: (r["published_iso"] or "", r["popularity"]), reverse=True)
        buckets[k] = buckets[k][:MAX_PER_CAT]

    payload = {
        "schema_version": 1,
        "feature": "trailer_center",
        "region": "IN",
        "updated_at_iso": now_ist.isoformat(timespec="seconds"),
        "updated_label": now_ist.strftime("%d %b, %I:%M %p IST").lstrip("0"),
        "counts": {k: len(buckets[k]) for k in CAT_KEYS},
        "categories": buckets,
    }

    OUT_PATH.parent.mkdir(parents=True, exist_ok=True)
    OUT_PATH.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"Wrote {OUT_PATH} ({OUT_PATH.stat().st_size / 1024:.1f} KB) | counts={payload['counts']}")


if __name__ == "__main__":
    main()
