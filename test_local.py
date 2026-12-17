"""Local smoke test for appstore_core (no Apify runtime needed).

Pass 1 on a real app in 2 storefronts must deliver baseline reviews;
pass 2 with the same state must deliver 0 new reviews.
"""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "src"))

from appstore_core import process_apps  # noqa: E402


def main():
    state = {}

    def state_get(key):
        return state.get(key, {})

    def state_set(key, value):
        state[key] = value

    opts = {
        "apps": ["686449807"],  # Telegram
        "countries": ["de", "gb", "es", "hu", "fr"],
        "onlyNewReviews": True,
        "maxReviewsPerApp": 100,
        "rankKeywords": ["messenger"],
    }

    rows1, stats1 = process_apps(opts["apps"], opts, state_get, state_set,
                                 "local-1", print)
    print("pass1 stats:", stats1)
    reviews1 = [r for r in rows1 if r["rowType"] == "review"]
    ranks1 = [r for r in rows1 if r["rowType"] == "rank"]
    print(f"pass1: {len(reviews1)} reviews, {len(ranks1)} rank rows")
    assert stats1["appsChecked"] >= 1, stats1
    assert len(reviews1) > 0, "no reviews delivered"
    print("sample review:", {k: reviews1[0][k] for k in
                             ("appName", "country", "rating", "title", "source")})
    if ranks1:
        print("sample rank:", {k: ranks1[0][k] for k in
                               ("country", "rankKeyword", "rank")})

    rows2, stats2 = process_apps(opts["apps"], opts, state_get, state_set,
                                 "local-2", print)
    print("pass2 stats:", stats2)
    assert stats2["reviewsDelivered"] == 0, \
        f"delta pass must deliver 0, got {stats2['reviewsDelivered']}"
    print("OK: baseline + delta(0) verified.")


if __name__ == "__main__":
    main()
