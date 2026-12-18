# Pangolinfo OmniPrice Platform Schemas & API Reference

All requests target `https://scrapeapi.pangolinfo.com` using:
- `Authorization: Bearer <PANGOLINFO_API_KEY>`
- `Content-Type: application/json`
- `X-Pangolinfo-Client-Source: skill`

## 1. Supported Platforms & Country Codes

| Platform | Search Endpoint | Detail / Reviews Endpoints | Supported Countries | Default Search Cost |
| --- | --- | --- | --- | --- |
| `amazon` | `POST /api/v1/scrape` (`parserName: "amzKeyword"`) | `POST /api/v1/scrape` (`amzProductDetail` / `amzReviewV2`) | `US, CA, GB/UK, DE, FR, IT, ES, JP, AU, MX, BR, IN, AE, BE, NL, PL, SE` | 1 credit / call |
| `walmart` | `POST /api/v1/ecommerce/walmart/search` | `/api/v1/ecommerce/walmart/{product-detail,reviews,product-summary}` | `US, CA` | 1 credit / call |
| `bestbuy` | `POST /api/v1/ecommerce/bestbuy/search` | `/api/v1/ecommerce/bestbuy/{product-detail,reviews,product-summary}` | `US, CA` | 1 credit / call |
| `shopify` | `POST /api/v1/ecommerce/shopify/search` (requires `domain`) | `/api/v1/ecommerce/shopify/{product-detail,reviews,product-summary}` | Any public Shopify HTTPS domain | 1 credit / call |
| `costco` | `POST /api/v1/ecommerce/costco/search` | `/api/v1/ecommerce/costco/{product-detail,reviews,product-summary}` | `US, CA` | 1 credit / call |
| `samsclub` | `POST /api/v1/ecommerce/samsclub/search` | `/api/v1/ecommerce/samsclub/{product-detail,reviews,product-summary}` | `US` | 1 credit / call |
| `target` | `POST /api/v1/ecommerce/target/search` | `/api/v1/ecommerce/target/{product-detail,reviews,product-summary}` | `US` | 1 credit / call |
| `tiktok` | `POST /api/v1/ecommerce/tiktok/search` | `/api/v1/ecommerce/tiktok/{product-detail,reviews,product-summary}` | `US` | 1 credit / call |
| `naver` | `POST /api/v1/ecommerce/naver/search` | `/api/v1/ecommerce/naver/{product-detail,reviews,product-summary}` | `KR` | 1 credit / call |
| `homedepot` | `POST /api/v1/ecommerce/homedepot/search` | `/api/v1/ecommerce/homedepot/{product-detail,reviews,product-summary}` | `US` | 1 credit / call |
| `lowes` | `POST /api/v1/ecommerce/lowes/search` | `/api/v1/ecommerce/lowes/{product-detail,reviews,product-summary}` | `US` | 1 credit / call |

## 2. Amazon Marketplace Mapping

| Country | Domain | Default Zipcode | Currency |
| --- | --- | --- | --- |
| `US` | `www.amazon.com` | `10041` | `USD` |
| `CA` | `www.amazon.ca` | `M5V 2T6` | `CAD` |
| `GB` / `UK` | `www.amazon.co.uk` | `SW1A 1AA` | `GBP` |
| `DE` | `www.amazon.de` | `10115` | `EUR` |
| `FR` | `www.amazon.fr` | `75001` | `EUR` |
| `IT` | `www.amazon.it` | `00100` | `EUR` |
| `ES` | `www.amazon.es` | `28001` | `EUR` |
| `JP` | `www.amazon.co.jp` | `100-0001` | `JPY` |
| `AU` | `www.amazon.com.au` | `2000` | `AUD` |
| `MX` | `www.amazon.com.mx` | `06600` | `MXN` |
| `BR` | `www.amazon.com.br` | `01310-100` | `BRL` |
| `IN` | `www.amazon.in` | `110001` | `INR` |
| `AE` | `www.amazon.ae` | (none) | `AED` |
| `BE` | `www.amazon.com.be` | `1000` | `EUR` |
| `NL` | `www.amazon.nl` | `1011` | `EUR` |
| `PL` | `www.amazon.pl` | `00-001` | `PLN` |
| `SE` | `www.amazon.se` | `111 20` | `SEK` |

## 3. Credit Pricing & Error Handling Guardrails

- **Search**: `1.0` credit per platform call.
- **Non-Amazon Product Detail**: `0.8` credits per call.
- **Non-Amazon Reviews**: `0.8` credits per review returned (`max(1, unique_reviews) × 0.8`, minimum `0.8` credits per successful call even when empty). Native page sizes are fixed on several US sites (Walmart US = `10` → `8.0` credits/call, Best Buy US = `20` → `16.0` credits/call, TikTok = `5` → `4.0` credits/call); `omni_voc.py` omits `pageSize` for those sites and accounts for the exact native page cost in its credit circuit-breaker before trimming output to `--max-reviews`. For **Home Depot** and **Lowe's**, `omni_voc.py` passes `pageSize = max_reviews` (supports `1–100`, default `10`) to avoid paying for unused reviews. **Lowe's** additionally supports `sort` (`newest`, `oldest`, `highest`, `lowest`, `helpful`, `relevance`; default `newest`) via `--review-sort` or per-target `"sort"`.
- **Amazon Reviews (`amzReviewV2`)**: `5.0` credits per page.
- **Amazon `code: 9206` (ASIN Redirect)**: Do NOT retry the same ASIN in a loop; record the redirect notice and skip or switch candidate.
- **Non-Amazon HTTP 404 / `PRODUCT_NOT_FOUND` (`retryable: false`)**: Product is delisted/unavailable; do NOT retry.
- **Credit Circuit-Breaker**: Default hard budget cap `MAX_POINT_BUDGET = 35.0` credits per task. Quick Price Check targets `4–6` credits (`15s` per-platform timeout); C-end standard targets `10–16` credits (`15s` search / `25s` VOC); B-end deep research targets `18–30` credits (`45s` search / `60s` VOC / `30–105s` B2B add-ons).

## 4. Optional B-end Deep-Research Add-on APIs (`scripts/omni_b2b.py`)

| Subcommand | Endpoint | Default Timeout | Credit Cost | Retry & Guardrail Rules |
| --- | --- | --- | --- | --- |
| `trends` | `POST /api/v2/google/trends` | `30s` | `~1.5` credits / call | 1–5 keywords per call; returns 12m relative interest (0–100), rising/Breakout queries, and regional heatmap. |
| `profit` | `POST /api/v1/revenue-calculator` | `105s` (max `180s`) | Fixed `5.0` credits on success | Supports Amazon `US` / `JP` only. Response omits `pointCost` (script records `5.0`). `code: 8000` = not found (unbilled). On timeout/5xx (`outcome_unknown`), **DO NOT auto-retry**. |
| `alexa` | `POST /api/v2/amazon/alexa-questions` | `120s` (`240s` with answers) | `5.0` credits questions-only; `+20` per answered region (`0 / 5 / 25 / 45`) | Default `includeAnswers=false` (5 credits). Passing `--include-answers` with `region=all` requires explicit user confirmation and `--max-budget 45`. |
