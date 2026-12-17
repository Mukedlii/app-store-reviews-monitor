"""App Store Reviews & Rank Monitor (Apify Actor).

Sweeps multiple App Store storefronts for an app's reviews through
Apple's public feeds (iTunes RSS + the apps.apple.com review API as
fallback), deduplicates by review ID, and — on scheduled runs —
delivers only reviews that are new since the previous run. Optional
keyword-rank rows show where the app ranks in each storefront's search
results. No Apple developer account, no API key.

Pricing (pay-per-event): "review" $0.001 per delivered review,
"app-check" $0.005 per app x storefront feed successfully read.
Already-seen reviews and unreadable feeds are never charged.
"""
import os
import sys

_HERE = os.path.dirname(os.path.abspath(__file__))
if _HERE not in sys.path:
    sys.path.insert(0, _HERE)

from apify import Actor  # noqa: E402

from appstore_core import process_apps, state_key, parse_app_id  # noqa: E402

STORE_NAME = "app-store-monitor-state"


async def main() -> None:
    async with Actor:
        actor_input = await Actor.get_input() or {}

        opts = {
            "apps": actor_input.get("apps") or [],
            "countries": actor_input.get("countries") or ["us"],
            "onlyNewReviews": actor_input.get("onlyNewReviews", True),
            "maxReviewsPerApp": actor_input.get("maxReviewsPerApp", 500),
            "rankKeywords": actor_input.get("rankKeywords") or [],
        }

        if not opts["apps"]:
            await Actor.fail(
                status_message="Nothing to fetch: provide at least one "
                               "app (numeric App Store ID or App Store URL) "
                               "in 'apps'.")
            return

        # A NAMED store is essential: Apify gives every run a fresh
        # default KV store, so delta state would never carry over.
        store = await Actor.open_key_value_store(name=STORE_NAME)
        state_cache = {}
        pending_sets = {}

        for raw in opts["apps"]:
            app_id = parse_app_id(raw)
            if not app_id:
                continue
            for country in opts["countries"]:
                key = state_key(app_id, country.lower())
                if key not in state_cache:
                    state_cache[key] = await store.get_value(key) or {}

        def state_get(key):
            return pending_sets.get(key, state_cache.get(key, {}))

        def state_set(key, value):
            pending_sets[key] = value

        run_id = os.environ.get("APIFY_ACTOR_RUN_ID", "local")
        rows, stats = process_apps(
            opts["apps"], opts, state_get, state_set, run_id,
            log=lambda m: Actor.log.info(m))

        for key, value in pending_sets.items():
            await store.set_value(key, value)

        for row in rows:
            await Actor.push_data(row)

        Actor.log.info(
            f"Done: app feeds checked={stats['appsChecked']}, "
            f"reviews delivered={stats['reviewsDelivered']}, "
            f"rank checks={stats['rankChecks']}.")

        # Pay-per-event charging (best-effort).
        if stats["reviewsDelivered"]:
            try:
                await Actor.charge(event_name="review",
                                   count=stats["reviewsDelivered"])
                Actor.log.info(
                    f"Charged {stats['reviewsDelivered']} x 'review' event.")
            except Exception as exc:  # noqa: BLE001
                Actor.log.warning(f"'review' charge skipped: {exc}")
        if stats["appsChecked"]:
            try:
                await Actor.charge(event_name="app-check",
                                   count=stats["appsChecked"])
                Actor.log.info(
                    f"Charged {stats['appsChecked']} x 'app-check' event.")
            except Exception as exc:  # noqa: BLE001
                Actor.log.warning(f"'app-check' charge skipped: {exc}")
