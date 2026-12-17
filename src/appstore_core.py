"""Core logic for the App Store Reviews & Rank Monitor Actor.

Reads Apple's public endpoints only — the iTunes Search/Lookup API, the
customer-review RSS feed and the apps.apple.com review API (amp-api) as
fallback. No Apple developer account, no API key, no proxies.

The RSS feed caps at 500 reviews per storefront; sweeping many
storefronts and deduplicating by review ID is how this Actor gets past
that ceiling. State (seen review IDs per app+storefront) lives in a
named key-value store so scheduled runs deliver only new reviews.
"""
import hashlib
import json
import re
import time
from datetime import datetime, timezone

import requests

UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
                    "AppleWebKit/537.36 (KHTML, like Gecko) "
                    "Chrome/131.0 Safari/537.36"}

MAX_RSS_PAGES = 10
SEEN_CAP = 3000


def now_iso():
    return datetime.now(timezone.utc).isoformat()


def parse_app_id(raw):
    """Accept a numeric ID, an App Store URL or an 'id123456' fragment."""
    s = str(raw or "").strip()
    m = re.search(r"id(\d+)", s)
    if m:
        return m.group(1)
    if s.isdigit():
        return s
    return None


def state_key(app_id, country):
    raw = f"{app_id}|{country}"
    return "app_" + hashlib.sha256(raw.encode()).hexdigest()[:24]


def lookup_app(app_id, country, session):
    try:
        r = session.get("https://itunes.apple.com/lookup",
                        params={"id": app_id, "country": country},
                        headers=UA, timeout=30)
        if r.status_code == 200:
            results = (r.json() or {}).get("results") or []
            if results:
                return results[0].get("trackName")
    except requests.RequestException:
        pass
    return None


def fetch_reviews_rss(app_id, country, session, log):
    """Return list of review dicts from the public RSS feed (may be [])."""
    reviews = []
    for page in range(1, MAX_RSS_PAGES + 1):
        url = (f"https://itunes.apple.com/{country}/rss/customerreviews/"
               f"page={page}/id={app_id}/sortBy=mostRecent/json")
        try:
            r = session.get(url, headers=UA, timeout=30)
        except requests.RequestException as exc:
            log(f"RSS {country} page {page}: {exc}")
            break
        if r.status_code != 200:
            break
        try:
            feed = (r.json() or {}).get("feed") or {}
        except ValueError:
            break
        entries = feed.get("entry") or []
        if not entries:
            break
        page_reviews = []
        for e in entries:
            if "im:rating" not in e:  # first entry is the app itself
                continue
            page_reviews.append({
                "reviewId": (e.get("id") or {}).get("label"),
                "author": ((e.get("author") or {}).get("name") or {}).get("label"),
                "rating": int(((e.get("im:rating") or {}).get("label")) or 0) or None,
                "title": (e.get("title") or {}).get("label"),
                "content": (e.get("content") or {}).get("label"),
                "version": ((e.get("im:version") or {}).get("label")),
                "updatedAt": (e.get("updated") or {}).get("label"),
                "developerResponse": None,
            })
        if not page_reviews:
            break
        reviews.extend(page_reviews)
        if len(entries) < 50:
            break
        time.sleep(0.2)
    return reviews


_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}")


def _amp_token(app_id, country, session):
    """The apps.apple.com page embeds a public bearer token for amp-api."""
    try:
        r = session.get(f"https://apps.apple.com/{country}/app/id{app_id}",
                        headers=UA, timeout=30)
        if r.status_code == 200:
            m = _JWT_RE.search(r.text)
            if m:
                return m.group(0)
    except requests.RequestException:
        pass
    return None


def fetch_reviews_amp(app_id, country, session, log, limit=200):
    """Fallback via amp-api (carries developer responses). May return []."""
    token = _amp_token(app_id, country, session)
    if not token:
        return []
    headers = dict(UA)
    headers["Authorization"] = f"Bearer {token}"
    headers["Origin"] = "https://apps.apple.com"
    reviews = []
    url = (f"https://amp-api.apps.apple.com/v1/catalog/{country}/apps/"
           f"{app_id}/reviews")
    params = {"limit": 100, "sort": "mostRecent"}
    while url and len(reviews) < limit:
        try:
            r = session.get(url, headers=headers, params=params, timeout=30)
        except requests.RequestException as exc:
            log(f"amp-api {country}: {exc}")
            break
        if r.status_code != 200:
            log(f"amp-api {country}: HTTP {r.status_code}")
            break
        try:
            data = r.json() or {}
        except ValueError:
            break
        for item in data.get("data") or []:
            a = item.get("attributes") or {}
            resp = a.get("developerResponse") or {}
            reviews.append({
                "reviewId": item.get("id"),
                "author": a.get("reviewerNickname"),
                "rating": a.get("rating"),
                "title": a.get("title"),
                "content": a.get("review"),
                "version": None,
                "updatedAt": a.get("date"),
                "developerResponse": resp.get("body"),
            })
        nxt = ((data.get("links") or {}).get("next"))
        url = ("https://amp-api.apps.apple.com" + nxt) if nxt else None
        params = None
    return reviews


def fetch_rank(app_id, keyword, country, session):
    """Position (1-based) of the app in iTunes Search for a keyword."""
    try:
        r = session.get("https://itunes.apple.com/search",
                        params={"term": keyword, "country": country,
                                "entity": "software", "limit": 200},
                        headers=UA, timeout=30)
        if r.status_code != 200:
            return None, False
        results = (r.json() or {}).get("results") or []
        for i, item in enumerate(results, start=1):
            if str(item.get("trackId")) == str(app_id):
                return i, True
        return None, True
    except requests.RequestException:
        return None, False


def process_apps(apps, opts, state_get, state_set, run_id, log,
                 session=None):
    """Returns (rows, stats). stats: appsChecked (app x storefront feeds
    successfully read), reviewsDelivered, rankChecks."""
    session = session or requests.Session()
    countries = [c.lower() for c in (opts.get("countries") or ["us"])]
    only_new = opts.get("onlyNewReviews", True)
    max_reviews = int(opts.get("maxReviewsPerApp", 500))
    keywords = opts.get("rankKeywords") or []
    fetched_at = now_iso()
    rows = []
    stats = {"appsChecked": 0, "reviewsDelivered": 0, "rankChecks": 0}
    app_names = {}

    for raw_app in apps:
        app_id = parse_app_id(raw_app)
        if not app_id:
            log(f"Skipping unparseable app reference: {raw_app}")
            continue

        for country in countries:
            if app_id not in app_names:
                app_names[app_id] = lookup_app(app_id, country, session)
            app_name = app_names[app_id]

            reviews = fetch_reviews_rss(app_id, country, session, log)
            source = "rss"
            if not reviews:
                reviews = fetch_reviews_amp(app_id, country, session, log)
                source = "amp-api" if reviews else "none"
            if source == "none":
                log(f"{app_id} {country}: no reviews readable from RSS or amp-api")
                continue
            stats["appsChecked"] += 1

            key = state_key(app_id, country)
            state = state_get(key) or {}
            seen = state.get("seen") or []
            seen_set = set(seen)
            delivered_ids = []

            for rev in reviews[:max_reviews]:
                rid = rev.get("reviewId")
                if not rid:
                    continue
                is_new = rid not in seen_set
                if only_new and not is_new:
                    continue
                delivered_ids.append(rid)
                rows.append({
                    "rowType": "review",
                    "appId": app_id,
                    "appName": app_name,
                    "country": country,
                    "reviewId": rid,
                    "author": rev.get("author"),
                    "rating": rev.get("rating"),
                    "title": rev.get("title"),
                    "content": rev.get("content"),
                    "appVersion": rev.get("version"),
                    "reviewUpdatedAt": rev.get("updatedAt"),
                    "developerResponse": rev.get("developerResponse"),
                    "source": source,
                    "isNew": True if only_new else (rid not in seen_set),
                    "rankKeyword": None,
                    "rank": None,
                    "fetchedAt": fetched_at,
                    "runId": run_id,
                })
                stats["reviewsDelivered"] += 1

            merged = list(dict.fromkeys(delivered_ids + seen))[:SEEN_CAP]
            state_set(key, {"seen": merged, "updatedAt": fetched_at})
            log(f"{app_id} {country}: {len(reviews)} reviews read via "
                f"{source}, {len(delivered_ids)} delivered.")

        # keyword ranks (per app, across the requested storefronts)
        for keyword in keywords:
            for country in countries:
                rank, ok = fetch_rank(app_id, keyword, country, session)
                if not ok:
                    continue
                stats["rankChecks"] += 1
                rows.append({
                    "rowType": "rank",
                    "appId": app_id,
                    "appName": app_names.get(app_id),
                    "country": country,
                    "reviewId": None, "author": None, "rating": None,
                    "title": None, "content": None, "appVersion": None,
                    "reviewUpdatedAt": None, "developerResponse": None,
                    "source": "itunes-search", "isNew": False,
                    "rankKeyword": keyword, "rank": rank,
                    "fetchedAt": fetched_at, "runId": run_id,
                })

    return rows, stats
