#!/usr/bin/env python3
"""Pangolinfo OmniPrice Radar — concurrent multi-platform product search & sanitizer.

Zero third-party dependencies (Python 3.9+ stdlib only).
Connects exclusively to https://scrapeapi.pangolinfo.com using Bearer auth.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import math
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

API_ORIGIN = "https://scrapeapi.pangolinfo.com"
DEFAULT_MAX_BUDGET = 35.0
DEFAULT_TIMEOUT_QUICK = 15.0
DEFAULT_TIMEOUT_FULL = 45.0
CLIENT_SOURCE = "skill"

AMAZON_MARKETS: Dict[str, Tuple[str, str, str]] = {
    "US": ("www.amazon.com", "10041", "USD"),
    "CA": ("www.amazon.ca", "M5V 2T6", "CAD"),
    "GB": ("www.amazon.co.uk", "SW1A 1AA", "GBP"),
    "UK": ("www.amazon.co.uk", "SW1A 1AA", "GBP"),
    "DE": ("www.amazon.de", "10115", "EUR"),
    "FR": ("www.amazon.fr", "75001", "EUR"),
    "IT": ("www.amazon.it", "00100", "EUR"),
    "ES": ("www.amazon.es", "28001", "EUR"),
    "JP": ("www.amazon.co.jp", "100-0001", "JPY"),
    "AU": ("www.amazon.com.au", "2000", "AUD"),
    "MX": ("www.amazon.com.mx", "06600", "MXN"),
    "BR": ("www.amazon.com.br", "01310-100", "BRL"),
    "IN": ("www.amazon.in", "110001", "INR"),
    "AE": ("www.amazon.ae", "", "AED"),
    "BE": ("www.amazon.com.be", "1000", "EUR"),
    "NL": ("www.amazon.nl", "1011", "EUR"),
    "PL": ("www.amazon.pl", "00-001", "PLN"),
    "SE": ("www.amazon.se", "111 20", "SEK"),
}

COUNTRY_CURRENCY: Dict[str, str] = {
    "US": "USD",
    "CA": "CAD",
    "EU": "EUR",
    "GB": "GBP",
    "UK": "GBP",
    "DE": "EUR",
    "FR": "EUR",
    "IT": "EUR",
    "ES": "EUR",
    "BE": "EUR",
    "NL": "EUR",
    "JP": "JPY",
    "KR": "KRW",
    "AU": "AUD",
    "MX": "MXN",
    "BR": "BRL",
    "IN": "INR",
}

PLATFORM_SUPPORTED_COUNTRIES: Dict[str, set] = {
    "amazon": set(AMAZON_MARKETS.keys()),
    "walmart": {"US", "CA"},
    "bestbuy": {"US", "CA"},
    "costco": {"US", "CA"},
    "samsclub": {"US"},
    "target": {"US"},
    "tiktok": {"US"},
    "naver": {"KR"},
    "homedepot": {"US"},
    "loewe": {"US", "EU", "DE", "FR", "IT", "ES", "GB"},
    "shopify": set(),  # domain-scoped, any country
}

BUILTIN_NON_SHOPIFY_HOSTS = {
    "amazon.com",
    "walmart.com",
    "walmart.ca",
    "bestbuy.com",
    "bestbuy.ca",
    "costco.com",
    "costco.ca",
    "samsclub.com",
    "target.com",
    "tiktok.com",
    "naver.com",
    "homedepot.com",
    "loewe.com",
}

HOMEDEPOT_QUERY_RE = re.compile(
    r"\b(?:home\s*depot|homedepot|dewalt|milwaukee|makita|ryobi|ridgid|husky|craftsman|"
    r"kobalt|ego\s+power|greenworks|worx|bosch|kohler|moen|delta\s+faucet|weber|traeger|"
    r"whirlpool|maytag|frigidaire|schlage|kwikset|ring|nest|ecobee|drill|impact\s+driver|"
    r"circular\s+saw|miter\s+saw|table\s+saw|chainsaw|lawn\s*mower|leaf\s+blower|"
    r"pressure\s+washer|generator|tool\s*box|workbench|faucet|toilet|vanity|ceiling\s+fan|"
    r"thermostat|water\s+heater|smart\s+lock|garage\s+door|paint|lumber|plywood|tile|flooring|"
    r"refrigerator|washer|dryer|dishwasher|air\s+conditioner|dehumidifier|patio|grill)\b|"
    r"(?:电钻|冲击钻|工具箱|割草机|高压清洗机|发电机|水龙头|马桶|浴室柜|吊扇|智能门锁|恒温器|热水器|油漆|地板|瓷砖|烤炉|冰箱|洗衣机|烘干机|洗碗机|除湿机)",
    re.IGNORECASE,
)

LOEWE_QUERY_RE = re.compile(
    r"\b(?:loewe|loewe\.com|puzzle\s+bag|flamenco\s+(?:bag|clutch|purse)|hammock\s+bag|"
    r"squeeze\s+bag|pebble\s+bucket|paula'?s\s+ibiza|anagram\s+(?:basket|tote|wallet|belt|brooch|scarf))\b|"
    r"(?:罗意威)",
    re.IGNORECASE,
)

REFURBISHED_RE = re.compile(
    r"\b(?:refurbished|renewed|open[\s-]?box|pre[\s-]?owned|preowned|used|restored|"
    r"recertified|reconditioned|scratch\s*&\s*dent|like\s+new\s+used)\b",
    re.IGNORECASE,
)

ACCESSORY_RE = re.compile(
    r"\b(?:case\s+for|cover\s+for|protector\s+for|screen\s+protector|strap\s+for|"
    r"band\s+for|replacement\s+(?:part|pad|pads|earpad|earpads|filter|brush|battery|cable|cord|tip|tips)|"
    r"mount\s+for|stand\s+for|holder\s+for|charger\s+for|cable\s+for|adapter\s+for|"
    r"sleeve\s+for|pouch\s+for|bag\s+for|skin\s+for|decal\s+for|ear\s*pads?\s+for|"
    r"dust\s+bags?\s+for|mop\s+pads?\s+for)\b",
    re.IGNORECASE,
)

BUNDLE_RE = re.compile(
    r"\b(?:bundle(?:\s+with)?|combo|kit\s+with|pack\s+of\s+(?:[2-9]|\d{2,})|(?:[2-9]|\d{2,})[\s-]?pack|set\s+of\s+(?:[2-9]|\d{2,}))\b",
    re.IGNORECASE,
)

MODEL_TOKEN_RE = re.compile(r"\b(?:[A-Za-z]{1,6}[-_]?\d{2,6}[A-Za-z0-9-]*|\d{2,4}[A-Za-z]{1,4})\b")


def load_api_key() -> str:
    """Read PANGOLINFO_API_KEY from env or skill-local .env file."""
    key = os.environ.get("PANGOLINFO_API_KEY", "").strip()
    if key:
        return key
    skill_env = Path(__file__).resolve().parent.parent / ".env"
    if skill_env.is_file():
        try:
            for raw_line in skill_env.read_text(encoding="utf-8").splitlines():
                line = raw_line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, v = line.split("=", 1)
                if k.strip() == "PANGOLINFO_API_KEY":
                    return v.strip().strip('"').strip("'")
        except OSError:
            pass
    return ""


def load_brand_domains() -> Dict[str, str]:
    ref_path = Path(__file__).resolve().parent.parent / "references" / "brand_domains.json"
    if not ref_path.is_file():
        return {}
    try:
        payload = json.loads(ref_path.read_text(encoding="utf-8"))
        brands = payload.get("brands", {})
        return {str(k).lower(): str(v).lower() for k, v in brands.items() if k and v}
    except (OSError, ValueError):
        return {}


def normalize_domain(raw: Optional[str]) -> Optional[str]:
    if not raw:
        return None
    text = raw.strip().lower()
    if not text:
        return None
    if not text.startswith(("http://", "https://")):
        text = "https://" + text
    parsed = urllib.parse.urlparse(text)
    host = (parsed.hostname or "").lower()
    if not host or "." not in host:
        return None
    return host


def resolve_shopify_domain(query: str, explicit_domain: Optional[str], brand_map: Dict[str, str]) -> Optional[str]:
    if explicit_domain:
        return normalize_domain(explicit_domain)
    # Check if user typed a domain directly inside query (e.g. "anker.com power bank")
    domain_match = re.search(r"\b([a-z0-9-]+(?:\.[a-z0-9-]+)+)\b", query.lower())
    if domain_match:
        cand = domain_match.group(1)
        root_host = cand[4:] if cand.startswith("www.") else cand
        if cand.endswith((".com", ".co", ".io", ".shop", ".store", ".net", ".org")) and root_host not in BUILTIN_NON_SHOPIFY_HOSTS:
            return cand
    tokens = re.findall(r"[a-z0-9]+", query.lower())
    token_set = set(tokens)
    # Adjacent 2-token compounds (e.g. "bambu lab" -> "bambulab", "peak design" -> "peakdesign")
    bigrams = {tokens[i] + tokens[i + 1] for i in range(len(tokens) - 1)}
    for brand, domain in brand_map.items():
        if brand in token_set or brand in bigrams:
            return domain
    return None


def parse_price(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if math.isfinite(val) and val > 0 else None
    if isinstance(raw, dict):
        for key in ("amount", "current", "value", "price"):
            if key in raw:
                parsed = parse_price(raw[key])
                if parsed is not None:
                    return parsed
        return None
    text = str(raw).strip()
    if not text:
        return None
    match = re.search(r"\d[\d.,\s\u00a0]*", text)
    if not match:
        return None
    num = re.sub(r"[\s\u00a0]+", "", match.group(0)).rstrip(".,")
    if not num:
        return None
    last_comma = num.rfind(",")
    last_dot = num.rfind(".")
    if last_comma > -1 and last_dot > -1:
        if last_comma > last_dot:
            # EU format: 1.299,99
            num = num.replace(".", "").replace(",", ".")
        else:
            # US format: 1,299.99
            num = num.replace(",", "")
    elif last_comma > -1:
        # 298,00 -> decimal comma; 1,299 -> thousands separator
        num = num.replace(",", ".") if re.search(r",\d{1,2}$", num) else num.replace(",", "")
    elif last_dot > -1 and re.search(r"\.\d{3}$", num) and not re.fullmatch(r"\d{1,3}\.\d{2}", num):
        # 1.299 (EU thousands dot without decimals)
        num = num.replace(".", "")
    try:
        val = float(num)
        return round(val, 2) if math.isfinite(val) and val > 0 else None
    except ValueError:
        return None


def parse_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        val = float(raw)
        return round(val, 2) if math.isfinite(val) else None
    match = re.search(r"\d+(?:\.\d+)?", str(raw))
    if not match:
        return None
    try:
        val = float(match.group(0))
        return round(val, 2) if math.isfinite(val) else None
    except ValueError:
        return None


def parse_int(raw: Any) -> Optional[int]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, int):
        return max(0, raw)
    if isinstance(raw, float) and math.isfinite(raw):
        return max(0, int(round(raw)))
    text = str(raw).strip()
    if not text:
        return None
    shorthand = re.search(r"(\d+(?:[.,]\d+)?)\s*([kKmM])\b", text)
    if shorthand:
        try:
            base = float(shorthand.group(1).replace(",", "."))
            mult = 1_000 if shorthand.group(2).lower() == "k" else 1_000_000
            return max(0, int(round(base * mult)))
        except ValueError:
            pass
    if re.fullmatch(r"\d+\.\d+", text):
        try:
            return max(0, int(round(float(text))))
        except ValueError:
            pass
    digits = re.sub(r"[^\d]", "", text)
    if not digits:
        return None
    try:
        return int(digits)
    except ValueError:
        return None


def detect_condition(title: str) -> str:
    return "refurbished" if REFURBISHED_RE.search(title or "") else "new"


def detect_item_type(title: str, price: Optional[float], platform_median: Optional[float], query: str) -> str:
    title_text = title or ""
    query_lower = (query or "").lower()
    # If the user is explicitly searching for an accessory (e.g. "airpods case"), don't filter it out.
    query_is_accessory = bool(
        re.search(r"\b(?:case|cover|protector|strap|band|cable|charger|stand|mount|filter|bag|pad|pads)\b", query_lower)
    )
    if not query_is_accessory and ACCESSORY_RE.search(title_text):
        if price is None or platform_median is None or platform_median <= 0 or price < platform_median * 0.35:
            return "accessory"
    if BUNDLE_RE.search(title_text):
        return "bundle"
    return "main_product"


def extract_model_tokens(text: str) -> List[str]:
    if not text:
        return []
    seen = set()
    tokens: List[str] = []
    for m in MODEL_TOKEN_RE.findall(text):
        tok = m.upper()
        # Exclude pure sizes/units like 100W, 2024, 12OZ, 64GB when too generic
        if re.fullmatch(r"\d+(?:OZ|LB|LBS|ML|KG|MM|CM|FT|IN|W|V|HZ|MAH|CT|PK|PC|PCS)", tok):
            continue
        if tok not in seen:
            seen.add(tok)
            tokens.append(tok)
    return tokens[:6]


def guess_brand(title: str, explicit_brand: Optional[str]) -> Optional[str]:
    if explicit_brand and str(explicit_brand).strip():
        return str(explicit_brand).strip()
    if not title:
        return None
    first = re.split(r"[\s,|/-]+", title.strip())[0]
    if first and len(first) >= 2 and re.match(r"^[A-Za-z0-9'&]+$", first):
        return first
    return None


def infer_mode_hint(query: str, brand_map: Dict[str, str]) -> str:
    if extract_model_tokens(query):
        return "exact_model"
    tokens = re.findall(r"[a-z0-9]+", query.lower())
    if any(t in brand_map for t in tokens) and len(tokens) >= 2:
        return "exact_model"
    if LOEWE_QUERY_RE.search(query or "") and len(tokens) >= 2:
        return "exact_model"
    return "broad_category"


def percentile(sorted_vals: List[float], pct: float) -> Optional[float]:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 2)
    idx = (len(sorted_vals) - 1) * pct
    lo = math.floor(idx)
    hi = math.ceil(idx)
    if lo == hi:
        return round(sorted_vals[lo], 2)
    val = sorted_vals[lo] + (sorted_vals[hi] - sorted_vals[lo]) * (idx - lo)
    return round(val, 2)


def post_json(path: str, payload: Dict[str, Any], api_key: str, timeout: float) -> Tuple[int, Dict[str, Any]]:
    url = API_ORIGIN + path
    body = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        method="POST",
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "X-Pangolinfo-Client-Source": CLIENT_SOURCE,
            "User-Agent": "pangolinfo-omniprice-skill/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
            try:
                return resp.status, json.loads(raw) if raw else {}
            except ValueError:
                return 502, {"code": 502, "message": f"Upstream returned non-JSON response: {raw[:160]}"}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace")
        try:
            parsed = json.loads(raw) if raw else {}
        except ValueError:
            parsed = {"message": raw[:200]}
        return exc.code, parsed
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        reason = getattr(exc, "reason", exc)
        if isinstance(reason, (socket.timeout, TimeoutError)) or "timed out" in str(reason).lower():
            return 504, {"code": 504, "message": f"Request timed out after {timeout}s"}
        return 502, {"code": 502, "message": f"Network error: {reason}"}


def fetch_amazon(
    query: str,
    country: str,
    zipcode: Optional[str],
    limit: int,
    api_key: str,
    timeout: float,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    domain, default_zip, default_currency = AMAZON_MARKETS.get(country, AMAZON_MARKETS["US"])
    use_zip = zipcode if zipcode is not None else default_zip
    search_url = f"https://{domain}/s?k={urllib.parse.quote_plus(query)}"
    payload: Dict[str, Any] = {
        "url": search_url,
        "parserName": "amzKeyword",
        "format": "json",
    }
    if use_zip:
        payload["bizContext"] = {"zipcode": use_zip}

    status, resp = post_json("/api/v1/scrape", payload, api_key, timeout)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    point_cost = float(resp.get("pointCost") or 0.0)

    if status == 504:
        return {"platform": "amazon", "status": "timeout", "provider": "native", "elapsed_ms": elapsed_ms, "point_cost": point_cost, "error": resp.get("message"), "items": []}
    if status >= 400 or resp.get("code") != 0:
        return {"platform": "amazon", "status": "error", "provider": "native", "elapsed_ms": elapsed_ms, "point_cost": point_cost, "error": resp.get("message") or f"HTTP {status}", "items": []}

    raw_items: List[Dict[str, Any]] = []
    data = resp.get("data") or {}
    json_list = data.get("json")
    if isinstance(json_list, list) and json_list:
        first_page = json_list[0] or {}
        inner = first_page.get("data") if isinstance(first_page, dict) else {}
        if isinstance(inner, dict):
            for row in inner.get("results") or []:
                if isinstance(row, dict):
                    raw_items.append(row)

    normalized: List[Dict[str, Any]] = []
    organic_idx = 0
    for row in raw_items[:limit]:
        asin = str(row.get("asin") or "").strip()
        title = str(row.get("title") or "").strip()
        if not title:
            continue
        is_sponsored = str(row.get("sponsored") or "0").strip() in ("1", "true", "True")
        if not is_sponsored:
            organic_idx += 1
        delivery = row.get("delivery") if isinstance(row.get("delivery"), dict) else {}
        delivery_hint = str(delivery.get("fastestDelivery") or delivery.get("deliveryTime") or "").strip() or None
        normalized.append(
            {
                "platform": "amazon",
                "product_id": asin or None,
                "title": title,
                "brand_guess": guess_brand(title, row.get("brand") or ("Loewe" if platform == "loewe" else None)),
                "model_tokens": extract_model_tokens(title),
                "price": parse_price(row.get("price")),
                "currency": default_currency,
                "condition": detect_condition(title),
                "item_type": "main_product",
                "rating": parse_float(row.get("star")),
                "review_count": parse_int(row.get("rating")),
                "organic_rank": None if is_sponsored else (parse_int(row.get("rank")) or organic_idx),
                "is_sponsored": is_sponsored,
                "badge": str(row.get("badge") or "").strip() or None,
                "delivery_hint": delivery_hint,
                "product_url": f"https://{domain}/dp/{asin}" if asin else None,
            }
        )

    return {
        "platform": "amazon",
        "status": "ok",
        "provider": "native",
        "elapsed_ms": elapsed_ms,
        "point_cost": point_cost,
        "items": normalized,
    }


def fetch_ecom_platform(
    platform: str,
    query: str,
    country: str,
    shopify_domain: Optional[str],
    limit: int,
    api_key: str,
    timeout: float,
) -> Dict[str, Any]:
    t0 = time.monotonic()
    payload: Dict[str, Any] = {"keyword": query, "limit": limit}
    if platform == "shopify":
        if not shopify_domain:
            return {"platform": "shopify", "status": "skipped", "provider": None, "elapsed_ms": 0, "point_cost": 0.0, "error": "No shopify domain specified or matched", "items": []}
        payload["domain"] = shopify_domain
    else:
        payload["country"] = country
        if platform in ("walmart", "bestbuy", "homedepot", "loewe"):
            payload["page"] = 1

    status, resp = post_json(f"/api/v1/ecommerce/{platform}/search", payload, api_key, timeout)
    elapsed_ms = int((time.monotonic() - t0) * 1000)
    point_cost = float(resp.get("pointCost") or 0.0)

    if status == 504:
        return {"platform": platform, "status": "timeout", "provider": None, "elapsed_ms": elapsed_ms, "point_cost": point_cost, "error": resp.get("message"), "items": []}
    if status >= 400 or resp.get("code") != 0:
        return {"platform": platform, "status": "error", "provider": None, "elapsed_ms": elapsed_ms, "point_cost": point_cost, "error": resp.get("message") or f"HTTP {status}", "items": []}

    data = resp.get("data") or {}
    provider = data.get("provider")
    default_currency = COUNTRY_CURRENCY.get(country, "USD")
    results = data.get("results") or []

    normalized: List[Dict[str, Any]] = []
    for idx, row in enumerate(results[:limit], start=1):
        if not isinstance(row, dict):
            continue
        title = str(row.get("title") or "").strip()
        url = str(row.get("url") or row.get("productUrl") or "").strip() or None
        if not title and not url:
            continue
        normalized.append(
            {
                "platform": platform,
                "product_id": str(row.get("product_id") or row.get("productId") or "").strip() or None,
                "title": title or (url or ""),
                "brand_guess": guess_brand(title, row.get("brand") or ("Loewe" if platform == "loewe" else None)),
                "model_tokens": extract_model_tokens(title),
                "price": parse_price(row.get("price")),
                "currency": str(row.get("currency") or default_currency).upper(),
                "condition": detect_condition(title),
                "item_type": "main_product",
                "rating": parse_float(row.get("rating")),
                "review_count": parse_int(row.get("review_count") if row.get("review_count") is not None else row.get("reviewCount")),
                "organic_rank": idx,
                "is_sponsored": bool(row.get("is_sponsored", row.get("isSponsored", False))),
                "badge": str(row.get("badge") or "").strip() or None,
                "delivery_hint": None,
                "product_url": url,
            }
        )

    return {
        "platform": platform,
        "status": "ok",
        "provider": provider,
        "elapsed_ms": elapsed_ms,
        "point_cost": point_cost,
        "items": normalized,
    }


def sanitize_and_compute_stats(
    platform_result: Dict[str, Any],
    query: str,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Classify item_type using per-platform median price and compute quartile statistics."""
    items = platform_result.get("items") or []
    # Compute preliminary median excluding obvious accessories so cheap cases cannot pull down the median.
    new_non_acc_prices = sorted(
        it["price"]
        for it in items
        if it.get("condition") == "new"
        and it.get("price") is not None
        and not ACCESSORY_RE.search(it.get("title", ""))
    )
    if not new_non_acc_prices:
        new_non_acc_prices = sorted(
            it["price"] for it in items if it.get("condition") == "new" and it.get("price") is not None
        )
    prelim_median = percentile(new_non_acc_prices, 0.5)

    cleaned_items: List[Dict[str, Any]] = []
    for it in items:
        it = dict(it)
        it["item_type"] = detect_item_type(it.get("title", ""), it.get("price"), prelim_median, query)
        cleaned_items.append(it)

    main_new_prices = sorted(
        it["price"]
        for it in cleaned_items
        if it.get("condition") == "new" and it.get("item_type") == "main_product" and it.get("price") is not None
    )
    sponsored_count = sum(1 for it in cleaned_items if it.get("is_sponsored"))
    total_count = len(cleaned_items)

    stat: Dict[str, Any] = {
        "status": platform_result.get("status"),
        "provider": platform_result.get("provider"),
        "count": total_count,
        "new_main_count": sum(
            1 for it in cleaned_items if it.get("condition") == "new" and it.get("item_type") == "main_product"
        ),
        "min": round(main_new_prices[0], 2) if main_new_prices else None,
        "p25": percentile(main_new_prices, 0.25),
        "p50": percentile(main_new_prices, 0.50),
        "p75": percentile(main_new_prices, 0.75),
        "max": round(main_new_prices[-1], 2) if main_new_prices else None,
        "sponsored_ratio": round(sponsored_count / total_count, 3) if total_count else 0.0,
        "elapsed_ms": platform_result.get("elapsed_ms", 0),
        "point_cost": round(float(platform_result.get("point_cost") or 0.0), 3),
    }
    if platform_result.get("error"):
        stat["error"] = platform_result["error"]
    return stat, cleaned_items


def select_platforms(
    country: str,
    mode: str,
    explicit_platforms: Optional[str],
    shopify_domain: Optional[str],
    explicit_shopify_domain: bool = False,
    query: str = "",
) -> List[str]:
    is_loewe_query = bool(LOEWE_QUERY_RE.search(query or ""))
    is_homedepot_query = bool(HOMEDEPOT_QUERY_RE.search(query or ""))

    if explicit_platforms:
        chosen = [p.strip().lower() for p in explicit_platforms.split(",") if p.strip()]
    elif country == "US":
        chosen = ["amazon", "walmart", "bestbuy", "target", "costco"]
        if is_homedepot_query:
            chosen.append("homedepot")
        if is_loewe_query:
            chosen.append("loewe")
        if mode == "full":
            chosen.extend(["samsclub", "tiktok", "homedepot"])
    elif country == "CA":
        chosen = ["amazon", "walmart", "bestbuy", "costco"]
    elif country == "KR":
        chosen = ["naver"]
    elif country == "EU":
        chosen = ["loewe"]
    else:
        chosen = ["amazon"]
        if is_loewe_query and country in PLATFORM_SUPPORTED_COUNTRIES["loewe"]:
            chosen.append("loewe")

    if shopify_domain and "shopify" not in chosen and (not explicit_platforms or explicit_shopify_domain):
        chosen.append("shopify")

    valid: List[str] = []
    seen = set()
    for p in chosen:
        if p in seen:
            continue
        if p == "shopify":
            if shopify_domain:
                seen.add(p)
                valid.append(p)
        elif p in PLATFORM_SUPPORTED_COUNTRIES and country in PLATFORM_SUPPORTED_COUNTRIES[p]:
            seen.add(p)
            valid.append(p)
    return valid


def run_search(args: argparse.Namespace) -> Dict[str, Any]:
    api_key = load_api_key()
    if not api_key:
        return {
            "error": "MISSING_API_KEY",
            "message": "PANGOLINFO_API_KEY is not set. Set environment variable PANGOLINFO_API_KEY or create .env in the skill directory. Get a key at https://www.pangolinfo.com",
        }

    country = (args.country or "US").strip().upper()
    if country == "UK":
        country = "GB"
    brand_map = load_brand_domains()
    shopify_domain = resolve_shopify_domain(args.query, args.shopify_domain, brand_map)
    platforms = select_platforms(country, args.mode, args.platforms, shopify_domain, bool(args.shopify_domain), args.query)

    # Credit circuit-breaker before firing requests (1 credit/platform search)
    max_budget = max(0.0, min(float(args.max_budget), DEFAULT_MAX_BUDGET))
    if len(platforms) > max_budget:
        platforms = platforms[: int(max_budget)]

    effective_timeout = (
        float(args.timeout)
        if args.timeout is not None
        else (DEFAULT_TIMEOUT_FULL if args.mode == "full" else DEFAULT_TIMEOUT_QUICK)
    )

    t0 = time.monotonic()
    results_by_platform: Dict[str, Dict[str, Any]] = {}
    with concurrent.futures.ThreadPoolExecutor(max_workers=min(8, max(1, len(platforms)))) as pool:
        future_map = {}
        for p in platforms:
            if p == "amazon":
                fut = pool.submit(fetch_amazon, args.query, country, args.zipcode, args.limit, api_key, effective_timeout)
            else:
                fut = pool.submit(
                    fetch_ecom_platform, p, args.query, country, shopify_domain, args.limit, api_key, effective_timeout
                )
            future_map[fut] = p
        for fut in concurrent.futures.as_completed(future_map):
            p = future_map[fut]
            try:
                results_by_platform[p] = fut.result()
            except Exception as exc:  # defensive fallback so one thread never aborts others
                results_by_platform[p] = {
                    "platform": p,
                    "status": "error",
                    "provider": None,
                    "elapsed_ms": 0,
                    "point_cost": 0.0,
                    "error": str(exc),
                    "items": [],
                }

    platform_stats: Dict[str, Any] = {}
    normalized_items: List[Dict[str, Any]] = []
    total_point_cost = 0.0
    for p in platforms:
        raw_res = results_by_platform[p]
        stat, cleaned = sanitize_and_compute_stats(raw_res, args.query)
        platform_stats[p] = stat
        normalized_items.extend(cleaned)
        total_point_cost += stat["point_cost"]

    elapsed_ms = int((time.monotonic() - t0) * 1000)
    return {
        "query": args.query,
        "country": country,
        "shopify_domain": shopify_domain,
        "mode": args.mode,
        "timeout_sec": effective_timeout,
        "mode_hint": infer_mode_hint(args.query, brand_map),
        "elapsed_ms": elapsed_ms,
        "total_point_cost": round(total_point_cost, 3),
        "budget_cap": max_budget,
        "platform_stats": platform_stats,
        "normalized_items": normalized_items,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pangolinfo OmniPrice Radar concurrent cross-platform product search."
    )
    parser.add_argument("--query", required=True, help="Product keyword or exact model name")
    parser.add_argument("--country", default="US", help="2-letter country code (default: US)")
    parser.add_argument("--shopify-domain", default=None, help="Optional Shopify storefront domain (e.g. us.roborock.com)")
    parser.add_argument("--platforms", default=None, help="Comma-separated platform override (e.g. amazon,walmart,bestbuy,target,costco,homedepot,loewe)")
    parser.add_argument("--mode", choices=["quick", "full"], default="quick", help="quick (default, ~4-6 credits) or full (B2B all-channel)")
    parser.add_argument("--limit", type=int, default=10, help="Max items per platform (1-50, default: 10)")
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Per-platform HTTP timeout in seconds (default: 15 for quick / C-end, 45 for full / B-end)",
    )
    parser.add_argument("--zipcode", default=None, help="Optional Amazon delivery zipcode override")
    parser.add_argument("--max-budget", type=float, default=DEFAULT_MAX_BUDGET, help="Hard credit circuit-breaker cap (max 35)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    args.limit = max(1, min(50, args.limit))
    output = run_search(args)
    sys.stdout.write(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    return 1 if output.get("error") == "MISSING_API_KEY" else 0


if __name__ == "__main__":
    raise SystemExit(main())
