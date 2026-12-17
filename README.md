# App Store Reviews & Rank Monitor — Multi-Storefront, Only New

**▶ Run it on Apify: https://apify.com/mukedlii/app-store-reviews-monitor**


**Every App Store review tool hits the same wall: Apple's public feed caps at 500 reviews per country — total, not per request.** This Actor sweeps up to ~30 storefronts for the same app and deduplicates by review ID, so you see the worldwide picture instead of one country's slice. On scheduled runs it delivers **only the reviews that are new** since the last run, and it can record your keyword rank in every storefront at the same time. No Apple developer account, no API key, no proxies — only Apple's own public feeds.

## What it does

| Input | Output |
| --- | --- |
| App IDs or App Store URLs + storefront country codes | One row per review: rating, title, body, author, app version, date — and the developer's reply where Apple exposes it |
| `onlyNewReviews` on (default) + a schedule | Later runs contain only reviews you have not seen yet — built for ASO alerting and review-response workflows |
| Rank keywords (optional) | One `rank` row per keyword × storefront with the app's live search position |

## Pricing

Pay per event, platform usage included in the event prices:

- **Review delivered: $0.001** — $1.00 per 1,000 reviews
- **App feed checked: $0.005** — charged once per app × storefront feed successfully read, so a scheduled run with no new reviews still costs just half a cent per feed
- Already-seen reviews and feeds that cannot be read are **never charged**

**Worked example:** one app watched in 10 storefronts, hourly: 10 feeds × 24 runs × $0.005 = $1.20/day in feed checks, plus only the genuinely new reviews at $0.001 each.

## Input

```json
{
  "apps": ["324684580"],
  "countries": ["us", "gb", "de"],
  "onlyNewReviews": true,
  "maxReviewsPerApp": 500,
  "rankKeywords": ["music streaming"]
}
```

| Field | Description |
| --- | --- |
| `apps` | Numeric App Store IDs or full App Store URLs. |
| `countries` | Storefront country codes (`us`, `gb`, `de`, `fr`, `hu`, …). More storefronts = more unique reviews past the 500-per-country ceiling. |
| `onlyNewReviews` | Delta mode (default on): only reviews not delivered by a previous run of the same app × storefront. The first run emits the full baseline. |
| `maxReviewsPerApp` | Cap on reviews delivered per app × storefront per run (default 500). |
| `rankKeywords` | Optional keywords; each produces one rank row per storefront (position in the top 200, or null). Rank rows are not charged per row. |

## Output

Review rows: `appId`, `appName`, `country`, `reviewId`, `author`, `rating`, `title`, `content`, `appVersion`, `reviewUpdatedAt`, `developerResponse`, `source` (`rss` / `amp-api`), `isNew`, `fetchedAt`, `runId`. Rank rows carry `rowType: "rank"`, `rankKeyword` and `rank`.

## Notes

- Data comes from Apple's public iTunes Search/Lookup APIs, the public customer-review RSS feed, and the apps.apple.com review API as a fallback when RSS returns nothing for a storefront.
- Coverage varies by app and storefront: Apple's public feed intermittently returns empty for some app × storefront combinations. Sweeping more storefronts is the compensation — a feed that returns nothing is never charged.
- Apple does not expose a single-country review history past its own cap; the multi-storefront sweep is the way around it, and storefronts overlap — deduplication by review ID is handled for you.
- Delta state is kept per app × storefront in a named key-value store.
