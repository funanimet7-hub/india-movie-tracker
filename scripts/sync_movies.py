#!/usr/bin/env python3
"""
Automated daily India movie tracker for CleanYourTV (Option B).

Uses ONLY Python 3 standard library (no pip dependencies needed).
Reads TMDB API key strictly from environment variable TMDB_API_KEY
(configured in GitHub Actions -> Settings -> Secrets -> Actions).
Supports both TMDB v3 API keys and v4 Bearer Read Access Tokens.

Outputs:
  data/india_movies_live.json  - Lightweight single JSON feed for Android TV
  data/movie_history.json      - Persistent snapshot for delay/date-change diffing
  data/change_log.json         - Historical log of release date changes & postponements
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
DATA_DIR = ROOT / "data"
LIVE_PATH = DATA_DIR / "india_movies_live.json"
HISTORY_PATH = DATA_DIR / "movie_history.json"
CHANGELOG_PATH = DATA_DIR / "change_log.json"

# Bollywood, South Indian, Hollywood, and major Indian regional languages
TARGET_LANGS = "hi|ta|te|ml|kn|mr|bn|pa|gu|en"
LANG_LABELS = {
    "hi": "HI", "en": "EN", "ta": "TA", "te": "TE", "ml": "ML",
    "kn": "KN", "mr": "MR", "bn": "BN", "pa": "PA", "gu": "GU",
    "ko": "KO", "ja": "JA",
}

MAX_PER_SECTION = 15
HISTORY_RETENTION_DAYS = 90
CHANGELOG_MAX_ENTRIES = 200
TRAILER_WINDOW_DAYS = 14


def load_api_auth() -> Tuple[str, bool]:
    key = os.environ.get("TMDB_API_KEY", "").strip()
    if not key:
        print("ERROR: TMDB_API_KEY environment variable is not set.", file=sys.stderr)
        sys.exit(1)
    is_bearer = len(key) > 45  # v4 JWT tokens are long; v3 keys are 32 hex chars
    return key, is_bearer


def tmdb_get(path: str, params: Dict[str, Any], key: str, is_bearer: bool) -> Optional[Dict[str, Any]]:
    query = dict(params)
    if not is_bearer:
        query["api_key"] = key
    url = f"{TMDB_BASE}{path}?{urllib.parse.urlencode(query)}"
    headers = {"Accept": "application/json", "User-Agent": "IndiaMovieTracker/1.0"}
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
            print(f"WARN: HTTP {e.code} on {path}", file=sys.stderr)
            return None
        except Exception as e:
            if attempt < 2:
                time.sleep(1.5)
                continue
            print(f"WARN: Request failed on {path}: {type(e).__name__}", file=sys.stderr)
            return None
    return None


def read_json(path: Path, default: Any) -> Any:
    if not path.exists():
        return default
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return default


def write_json(path: Path, data: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


def parse_iso_date(val: str) -> Optional[dt.date]:
    if not val or len(val) < 10:
        return None
    try:
        return dt.date.fromisoformat(val[:10])
    except ValueError:
        return None


def format_short_date(val: str) -> str:
    d = parse_iso_date(val)
    if not d:
        return ""
    return f"{d.day} {d.strftime('%b')}"


def extract_in_dates(detail: Dict[str, Any]) -> Tuple[str, str]:
    """Return (theatrical_iso, digital_iso) strictly for India (IN)."""
    theatrical_dates: List[str] = []
    digital_dates: List[str] = []
    rd = detail.get("release_dates", {}).get("results", [])
    for country in rd:
        if country.get("iso_3166_1") != "IN":
            continue
        for item in country.get("release_dates", []):
            r_type = item.get("type")
            r_date = (item.get("release_date") or "")[:10]
            if not parse_iso_date(r_date):
                continue
            if r_type in (2, 3):  # Limited or Theatrical
                theatrical_dates.append(r_date)
            elif r_type == 4:     # Digital / OTT
                digital_dates.append(r_date)
    theatrical = min(theatrical_dates) if theatrical_dates else ""
    digital = min(digital_dates) if digital_dates else ""
    return theatrical, digital


def extract_in_ott_platforms(detail: Dict[str, Any]) -> List[str]:
    in_wp = detail.get("watch/providers", {}).get("results", {}).get("IN", {})
    names: List[str] = []
    seen = set()
    for p in in_wp.get("flatrate", []):
        name = (p.get("provider_name") or "").strip()
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    return names[:3]


def extract_recent_trailer(detail: Dict[str, Any], today: dt.date) -> Tuple[str, str]:
    """Return (youtube_key, published_iso) if an official trailer dropped recently."""
    videos = detail.get("videos", {}).get("results", [])
    best_key, best_pub = "", ""
    for v in videos:
        if v.get("site") != "YouTube" or v.get("type") != "Trailer":
            continue
        pub = (v.get("published_at") or "")[:10]
        d = parse_iso_date(pub)
        if not d:
            continue
        if 0 <= (today - d).days <= TRAILER_WINDOW_DAYS:
            if pub > best_pub:
                best_pub = pub
                best_key = v.get("key") or ""
    return best_key, best_pub


def discover_candidates(key: str, is_bearer: bool, today: dt.date) -> Tuple[Dict[int, Dict[str, Any]], set]:
    candidates: Dict[int, Dict[str, Any]] = {}
    now_playing_ids: set = set()

    def collect(data: Optional[Dict[str, Any]], mark_now_playing: bool = False) -> None:
        if not data:
            return
        for m in data.get("results", []):
            mid = m.get("id")
            if not mid or not m.get("title"):
                continue
            if mid not in candidates:
                candidates[mid] = m
            if mark_now_playing:
                now_playing_ids.add(mid)

    # 1. Actively in Indian theatres
    collect(tmdb_get("/movie/now_playing", {"region": "IN", "language": "en-US", "page": 1}, key, is_bearer), True)
    collect(tmdb_get("/movie/now_playing", {"region": "IN", "language": "en-US", "page": 2}, key, is_bearer), True)

    # 2. Upcoming Indian releases
    collect(tmdb_get("/movie/upcoming", {"region": "IN", "language": "en-US", "page": 1}, key, is_bearer))
    collect(tmdb_get("/movie/upcoming", {"region": "IN", "language": "en-US", "page": 2}, key, is_bearer))

    # 3. Discover across Bollywood, South Indian, Hollywood, and regional (theatrical recent + upcoming)
    d_past_30 = (today - dt.timedelta(days=30)).isoformat()
    d_future_90 = (today + dt.timedelta(days=90)).isoformat()
    collect(tmdb_get("/discover/movie", {
        "region": "IN",
        "language": "en-US",
        "with_original_language": TARGET_LANGS,
        "with_release_type": "2|3",
        "release_date.gte": d_past_30,
        "release_date.lte": d_future_90,
        "sort_by": "popularity.desc",
        "page": 1,
    }, key, is_bearer))

    # 4. Discover recent OTT / Digital releases in India (last 45 days)
    d_past_45 = (today - dt.timedelta(days=45)).isoformat()
    collect(tmdb_get("/discover/movie", {
        "region": "IN",
        "language": "en-US",
        "with_original_language": TARGET_LANGS,
        "with_release_type": "4",
        "release_date.gte": d_past_45,
        "release_date.lte": today.isoformat(),
        "sort_by": "release_date.desc",
        "page": 1,
    }, key, is_bearer))

    # 5. Also catch Hindi/Tamil/Telugu/Malayalam/Kannada regional hits specifically
    for lang in ("hi", "ta", "te", "ml", "kn"):
        collect(tmdb_get("/discover/movie", {
            "region": "IN",
            "language": "en-US",
            "with_original_language": lang,
            "with_release_type": "2|3|4",
            "release_date.gte": d_past_30,
            "release_date.lte": d_future_90,
            "sort_by": "popularity.desc",
            "page": 1,
        }, key, is_bearer))

    return candidates, now_playing_ids


def build_record(
    mid: int,
    base: Dict[str, Any],
    detail: Dict[str, Any],
    now_playing_ids: set,
    prev_hist: Dict[str, Any],
    changelog: List[Dict[str, Any]],
    today: dt.date,
    today_iso: str,
) -> Tuple[Dict[str, Any], Dict[str, Any], List[str]]:
    title = detail.get("title") or base.get("title") or "Untitled"
    poster_path = detail.get("poster_path") or base.get("poster_path") or ""
    lang_code = (detail.get("original_language") or base.get("original_language") or "").lower()
    lang = LANG_LABELS.get(lang_code, lang_code.upper() or "IN")
    overview = (detail.get("overview") or base.get("overview") or "").strip()
    if len(overview) > 360:
        overview = overview[:357].rstrip() + "..."
    rating = round(float(detail.get("vote_average") or base.get("vote_average") or 0.0), 1)
    popularity = float(detail.get("popularity") or base.get("popularity") or 0.0)

    theatrical_in, digital_in = extract_in_dates(detail)
    # Fallback to base release_date only if no explicit IN entry exists
    theatrical_date = theatrical_in or ((base.get("release_date") or "")[:10])
    ott_platforms = extract_in_ott_platforms(detail)
    trailer_key, trailer_pub = extract_recent_trailer(detail, today)

    # Compare against history snapshot to detect date changes / postponements
    old = prev_hist.get(str(mid), {})
    old_th = old.get("theatrical_date", "")
    old_dig = old.get("digital_date", "")
    date_history: List[str] = list(old.get("date_history", []))
    date_change_badge = ""

    if old_th and theatrical_date and old_th != theatrical_date:
        old_d = parse_iso_date(old_th)
        new_d = parse_iso_date(theatrical_date)
        if old_d and new_d:
            kind = "DELAYED" if new_d > old_d else "PREPONED"
            note = f"{format_short_date(old_th)} -> {format_short_date(theatrical_date)}"
            date_history.append(f"{kind}: {note} ({today_iso})")
            date_history = date_history[-5:]
            date_change_badge = kind
            changelog.append({
                "id": mid,
                "title": title,
                "change": kind,
                "old_date": old_th,
                "new_date": theatrical_date,
                "recorded_on": today_iso,
            })

    if old_dig and digital_in and old_dig != digital_in:
        old_d = parse_iso_date(old_dig)
        new_d = parse_iso_date(digital_in)
        if old_d and new_d:
            kind = "OTT DELAYED" if new_d > old_d else "OTT PREPONED"
            note = f"{format_short_date(old_dig)} -> {format_short_date(digital_in)}"
            date_history.append(f"{kind}: {note} ({today_iso})")
            date_history = date_history[-5:]
            changelog.append({
                "id": mid,
                "title": title,
                "change": kind,
                "old_date": old_dig,
                "new_date": digital_in,
                "recorded_on": today_iso,
            })

    # Determine sections & primary status badge
    th_d = parse_iso_date(theatrical_date)
    dig_d = parse_iso_date(digital_in)
    sections: List[str] = []
    status = "RELEASED"
    category = "THEATRICAL"
    display_date = theatrical_date

    is_ott_live = (bool(ott_platforms) and (dig_d is None or dig_d <= today)) or (dig_d is not None and dig_d <= today)
    if is_ott_live:
        sections.append("ott_releases")

    if th_d and th_d > today:
        sections.append("upcoming")
        if date_change_badge:
            status = date_change_badge
        elif trailer_key and trailer_key != old.get("last_trailer_key", ""):
            status = "NEW TRAILER"
        elif not old_th:
            status = "RELEASE DATE ANNOUNCED"
        else:
            status = "UPCOMING"
    elif th_d and th_d == today:
        sections.append("released")
        sections.append("in_theatres")
        status = "RELEASED TODAY"
    elif mid in now_playing_ids or (th_d and (today - th_d).days <= 30):
        if mid in now_playing_ids:
            sections.append("in_theatres")
        if th_d and (today - th_d).days <= 30:
            sections.append("released")
        status = "NOW IN THEATRES" if mid in now_playing_ids else "RELEASED"
    elif is_ott_live:
        category = "OTT"
        display_date = digital_in or theatrical_date
        status = "OTT RELEASE"

    if not sections and is_ott_live:
        sections.append("ott_releases")

    # Prioritize OTT label when movie is primarily listed in OTT
    platform_str = ", ".join(ott_platforms)

    rec = {
        "id": mid,
        "title": title,
        "status": status,
        "category": "OTT" if ("ott_releases" in sections and "in_theatres" not in sections and "upcoming" not in sections) else category,
        "date": format_short_date(display_date),
        "release_date_iso": display_date,
        "theatrical_date": theatrical_date,
        "digital_date": digital_in,
        "date_verified_in": bool(theatrical_in or digital_in),
        "lang": lang,
        "poster_path": poster_path,
        "overview": overview,
        "rating": rating,
        "ott_platforms": ott_platforms,
        "platform": platform_str,
        "trailer_key": trailer_key,
        "trailer_date": trailer_pub,
        "date_history": date_history,
        "popularity": round(popularity, 1),
    }

    hist_entry = {
        "title": title,
        "theatrical_date": theatrical_date,
        "digital_date": digital_in,
        "last_trailer_key": trailer_key or old.get("last_trailer_key", ""),
        "date_history": date_history,
        "last_seen": today_iso,
    }
    return rec, hist_entry, sections


def main() -> None:
    key, is_bearer = load_api_auth()
    now_utc = dt.datetime.now(dt.timezone.utc)
    ist = dt.timezone(dt.timedelta(hours=5, minutes=30))
    now_ist = now_utc.astimezone(ist)
    today = now_ist.date()
    today_iso = today.isoformat()

    print(f"Syncing India (IN) movie releases for {today_iso} ...")
    prev_hist: Dict[str, Any] = read_json(HISTORY_PATH, {})
    changelog: List[Dict[str, Any]] = read_json(CHANGELOG_PATH, [])

    candidates, now_playing_ids = discover_candidates(key, is_bearer, today)
    print(f"Discovered {len(candidates)} unique candidate titles.")

    # Prioritize by popularity and fetch rich details (capped to stay fast & polite on API limits)
    ordered = sorted(candidates.values(), key=lambda m: float(m.get("popularity") or 0.0), reverse=True)[:70]

    new_hist: Dict[str, Any] = dict(prev_hist)
    buckets: Dict[str, List[Dict[str, Any]]] = {
        "in_theatres": [],
        "released": [],
        "upcoming": [],
        "ott_releases": [],
    }

    for base in ordered:
        mid = int(base["id"])
        detail = tmdb_get(
            f"/movie/{mid}",
            {"append_to_response": "release_dates,watch/providers,videos", "language": "en-US"},
            key,
            is_bearer,
        ) or {}
        rec, hist_entry, sections = build_record(
            mid, base, detail, now_playing_ids, prev_hist, changelog, today, today_iso
        )
        # Skip movies without poster or title clutter in tight TV feed
        if not rec["poster_path"]:
            continue
        new_hist[str(mid)] = hist_entry
        for sec in sections:
            if sec in buckets:
                buckets[sec].append(rec)

    # Sort & cap each section cleanly for minimal TV RAM/network usage
    buckets["in_theatres"].sort(key=lambda r: r["popularity"], reverse=True)
    buckets["released"].sort(key=lambda r: r["release_date_iso"], reverse=True)
    buckets["upcoming"].sort(key=lambda r: r["release_date_iso"] or "9999-99-99")
    buckets["ott_releases"].sort(key=lambda r: (r["digital_date"] or r["release_date_iso"]), reverse=True)

    for sec in buckets:
        buckets[sec] = buckets[sec][:MAX_PER_SECTION]

    # Build featured highlight list for the compact rotating top-right TV panel:
    # mix of recent changes (DELAYED/PREPONED/NEW TRAILER), released today, theatrical, upcoming, OTT
    highlights: List[Dict[str, Any]] = []
    seen_ids = set()

    def add_hl(item: Dict[str, Any]) -> None:
        if item["id"] not in seen_ids and len(highlights) < 12:
            seen_ids.add(item["id"])
            highlights.append(item)

    # Priority 1: Delayed / Preponed / New Trailer / Released Today
    all_items = buckets["upcoming"] + buckets["released"] + buckets["in_theatres"] + buckets["ott_releases"]
    for it in all_items:
        if it["status"] in ("DELAYED", "PREPONED", "RELEASED TODAY", "NEW TRAILER"):
            add_hl(it)
    # Priority 2: Balanced round-robin across sections
    for i in range(4):
        for sec in ("in_theatres", "ott_releases", "upcoming", "released"):
            if i < len(buckets[sec]):
                add_hl(buckets[sec][i])

    # Prune old history entries (> 90 days)
    cutoff = (today - dt.timedelta(days=HISTORY_RETENTION_DAYS)).isoformat()
    pruned_hist = {k: v for k, v in new_hist.items() if v.get("last_seen", today_iso) >= cutoff}
    changelog = changelog[-CHANGELOG_MAX_ENTRIES:]

    live_payload = {
        "schema_version": 1,
        "region": "IN",
        "updated_at_iso": now_ist.isoformat(timespec="seconds"),
        "updated_label": now_ist.strftime("%d %b, %I:%M %p IST").lstrip("0"),
        "counts": {k: len(v) for k, v in buckets.items()},
        "highlights": highlights,
        "sections": buckets,
        "recent_changes": list(reversed(changelog[-15:])),
    }

    write_json(LIVE_PATH, live_payload)
    write_json(HISTORY_PATH, pruned_hist)
    write_json(CHANGELOG_PATH, changelog)

    size_kb = LIVE_PATH.stat().st_size / 1024.0
    print(f"Wrote {LIVE_PATH} ({size_kb:.1f} KB) | counts={live_payload['counts']} | highlights={len(highlights)}")


if __name__ == "__main__":
    main()
