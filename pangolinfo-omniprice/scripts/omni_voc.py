#!/usr/bin/env python3
"""Pangolinfo OmniPrice Radar — concurrent product detail enrichment & review VOC sampler.

Zero third-party dependencies (Python 3.9+ stdlib only).
Connects exclusively to https://scrapeapi.pangolinfo.com using Bearer auth.
"""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import re
import socket
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple

API_ORIGIN = "https://scrapeapi.pangolinfo.com"
DEFAULT_MAX_BUDGET = 35.0
DEFAULT_TIMEOUT_STANDARD = 25.0
DEFAULT_TIMEOUT_FULL = 60.0
CLIENT_SOURCE = "skill"

AMAZON_DOMAINS: Dict[str, str] = {
    "US": "www.amazon.com",
    "CA": "www.amazon.ca",
    "GB": "www.amazon.co.uk",
    "UK": "www.amazon.co.uk",
    "DE": "www.amazon.de",
    "FR": "www.amazon.fr",
    "IT": "www.amazon.it",
    "ES": "www.amazon.es",
    "JP": "www.amazon.co.jp",
    "AU": "www.amazon.com.au",
    "MX": "www.amazon.com.mx",
    "BR": "www.amazon.com.br",
    "IN": "www.amazon.in",
    "AE": "www.amazon.ae",
    "BE": "www.amazon.com.be",
    "NL": "www.amazon.nl",
    "PL": "www.amazon.pl",
    "SE": "www.amazon.se",
}

ECOM_PLATFORMS = {"shopify", "walmart", "bestbuy", "costco", "samsclub", "target", "naver", "tiktok", "homedepot", "lowes"}
LOWES_REVIEW_SORTS = ("newest", "oldest", "highest", "lowest", "helpful", "relevance")


def load_api_key() -> str:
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


def parse_rating_float(raw: Any) -> Optional[float]:
    if raw is None or isinstance(raw, bool):
        return None
    if isinstance(raw, (int, float)):
        return round(float(raw), 2)
    m = re.search(r"\d+(?:\.\d+)?", str(raw))
    return round(float(m.group(0)), 2) if m else None


def clip_text(text: Any, limit: int = 420) -> str:
    cleaned = re.sub(r"\s+", " ", str(text or "")).strip()
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1] + "…"


def fetch_amazon_voc(
    target: Dict[str, Any],
    include_detail: bool,
    include_reviews: bool,
    max_reviews: int,
    api_key: str,
    timeout: float,
) -> Dict[str, Any]:
    country = str(target.get("country") or "US").upper()
    domain = AMAZON_DOMAINS.get(country, "www.amazon.com")
    asin = str(target.get("product_id") or target.get("asin") or "").strip().upper()
    product_url = str(target.get("product_url") or "").strip()
    if not asin and product_url:
        m = re.search(r"/(?:dp|gp/product)/([A-Z0-9]{10})", product_url, re.IGNORECASE)
        if m:
            asin = m.group(1).upper()

    out: Dict[str, Any] = {
        "platform": "amazon",
        "country": country,
        "product_id": asin or None,
        "product_url": product_url or (f"https://{domain}/dp/{asin}" if asin else None),
        "status": "ok",
        "point_cost": 0.0,
        "detail": None,
        "reviews": [],
        "warnings": [],
    }
    if not asin:
        out["status"] = "error"
        out["warnings"].append("Amazon target requires product_id (ASIN) or valid Amazon product_url")
        return out

    if include_detail:
        detail_payload: Dict[str, Any] = {
            "url": f"https://{domain}/dp/{asin}",
            "parserName": "amzProductDetail",
            "format": "json",
        }
        if country == "US":
            detail_payload["bizContext"] = {"zipcode": "10041"}
        status, resp = post_json("/api/v1/scrape", detail_payload, api_key, timeout)
        out["point_cost"] += float(resp.get("pointCost") or 0.0)
        if status < 400 and resp.get("code") == 0:
            json_arr = (resp.get("data") or {}).get("json") or []
            inner = (json_arr[0].get("data") if json_arr and isinstance(json_arr[0], dict) else {}) or {}
            if isinstance(inner, dict) and isinstance(inner.get("results"), list) and inner["results"]:
                first_res = inner["results"][0]
                if isinstance(first_res, dict):
                    inner = first_res
            bullets = inner.get("aboutThisItem")
            out["detail"] = {
                "title": inner.get("title"),
                "price": inner.get("price"),
                "star": inner.get("star"),
                "rating_count": inner.get("rating"),
                "brand": inner.get("brand"),
                "bullets": bullets[:5] if isinstance(bullets, list) else ([bullets] if isinstance(bullets, str) and bullets.strip() else []),
            }
        else:
            out["warnings"].append(f"detail_failed: code={resp.get('code')} msg={resp.get('message')}")
            if not include_reviews:
                out["status"] = "timeout" if status == 504 else "error"

    if include_reviews:
        status, resp = post_json(
            "/api/v1/scrape",
            {
                "url": f"https://{domain}/product-reviews/{asin}",
                "parserName": "amzReviewV2",
                "format": "json",
            },
            api_key,
            timeout,
        )
        out["point_cost"] += float(resp.get("pointCost") or 0.0)
        code = resp.get("code")
        # PRD guardrail: code 9206 (ASIN redirect) MUST NOT be retried automatically.
        if code == 9206:
            out["status"] = "redirected"
            out["warnings"].append(
                f"Amazon review API returned code=9206 (ASIN redirect) for {asin}; not retrying automatically."
            )
            return out
        if status >= 400 or code != 0:
            out["warnings"].append(f"reviews_failed: code={code} msg={resp.get('message')}")
            if not out["detail"]:
                out["status"] = "timeout" if status == 504 else "error"
            return out

        json_arr = (resp.get("data") or {}).get("json") or []
        raw_reviews: List[Dict[str, Any]] = []
        for page_obj in json_arr:
            if not isinstance(page_obj, dict):
                continue
            page_data = page_obj.get("data")
            if isinstance(page_data, dict) and isinstance(page_data.get("results"), list):
                raw_reviews.extend(r for r in page_data["results"] if isinstance(r, dict))
            elif isinstance(page_data, list):
                raw_reviews.extend(r for r in page_data if isinstance(r, dict))

        # Prioritize verified purchases and informative bodies
        raw_reviews.sort(
            key=lambda r: (
                1 if r.get("verifiedPurchase") or r.get("purchased") else 0,
                len(str(r.get("content") or r.get("text") or r.get("body") or "")),
            ),
            reverse=True,
        )
        for row in raw_reviews[:max_reviews]:
            out["reviews"].append(
                {
                    "rating": parse_rating_float(row.get("star") or row.get("rating")),
                    "title": clip_text(row.get("title"), 120),
                    "content": clip_text(row.get("content") or row.get("text") or row.get("body"), 420),
                    "verified": bool(row.get("verifiedPurchase") or row.get("purchased")),
                    "date": row.get("date") or row.get("createdAt"),
                    "helpful": row.get("helpful") or row.get("helpfulCount"),
                }
            )
    out["point_cost"] = round(out["point_cost"], 3)
    return out


def fetch_ecom_voc(
    target: Dict[str, Any],
    include_detail: bool,
    include_reviews: bool,
    max_reviews: int,
    api_key: str,
    timeout: float,
    review_sort: Optional[str] = None,
) -> Dict[str, Any]:
    platform = str(target.get("platform") or "").strip().lower()
    raw_country = str(target.get("country") or "").strip().upper()
    product_id = str(target.get("product_id") or "").strip() or None
    product_url = str(target.get("product_url") or "").strip() or None
    country = raw_country or ("KR" if platform == "naver" else "US")

    out: Dict[str, Any] = {
        "platform": platform,
        "country": country,
        "product_id": product_id,
        "product_url": product_url,
        "status": "ok",
        "point_cost": 0.0,
        "detail": None,
        "reviews": [],
        "warnings": [],
    }
    if platform not in ECOM_PLATFORMS:
        out["status"] = "error"
        out["warnings"].append(f"Unsupported platform: {platform}")
        return out

    base_body: Dict[str, Any] = {}
    if platform != "shopify":
        base_body["country"] = country
    if product_id and platform != "shopify":
        # Sam's Club gateway validates productId as numeric; omit alphanumeric P03.../prod... when productUrl is provided
        if not (platform == "samsclub" and product_url and not product_id.isdigit()):
            base_body["productId"] = product_id
    if product_url:
        base_body["productUrl"] = product_url
    if not base_body.get("productId") and not base_body.get("productUrl"):
        out["status"] = "error"
        out["warnings"].append("Target requires product_id or product_url")
        return out

    if include_detail:
        status, resp = post_json(f"/api/v1/ecommerce/{platform}/product-detail", base_body, api_key, timeout)
        out["point_cost"] += float(resp.get("pointCost") or 0.0)
        err_obj = (resp.get("data") or {}).get("error") if isinstance(resp.get("data"), dict) else None
        # PRD guardrail: HTTP 404 / PRODUCT_NOT_FOUND MUST NOT be retried.
        if status == 404 or (isinstance(err_obj, dict) and err_obj.get("code") == "PRODUCT_NOT_FOUND"):
            out["status"] = "not_found"
            out["warnings"].append("Product not found / delisted (HTTP 404 PRODUCT_NOT_FOUND); skipping reviews.")
            out["point_cost"] = round(out["point_cost"], 3)
            return out
        if status < 400 and resp.get("code") == 0:
            data = resp.get("data") or {}
            prod = data.get("product") or {}
            summary = data.get("productSummary") or {}
            prod_rating = prod.get("rating") if isinstance(prod.get("rating"), dict) else {}
            rating_val = summary.get("ratingAverage")
            if rating_val is None:
                rating_val = summary.get("averageRating")
            if rating_val is None:
                rating_val = prod_rating.get("average") if prod_rating else prod.get("rating")
            review_count_val = summary.get("totalCount")
            if review_count_val is None:
                review_count_val = summary.get("totalReviews")
            if review_count_val is None:
                review_count_val = prod_rating.get("count") if prod_rating else prod.get("reviewCount")
            out["detail"] = {
                "title": prod.get("title"),
                "price": prod.get("price"),
                "availability": prod.get("availability"),
                "brand": prod.get("brand"),
                "rating": rating_val,
                "review_count": review_count_val,
                "summary_status": summary.get("status"),
            }
            if data.get("ratingWarnings"):
                out["warnings"].extend(str(w) for w in data["ratingWarnings"])
        else:
            out["warnings"].append(f"detail_failed: http={status} code={resp.get('code')} msg={resp.get('message')}")
            if not include_reviews:
                out["status"] = "timeout" if status == 504 else "error"

    if include_reviews:
        review_body = dict(base_body)
        if platform != "tiktok":
            review_body["page"] = 1
        if platform in ("homedepot", "lowes"):
            # Home Depot and Lowe's support explicit pageSize (1-100, default 10); cap to max_reviews to control credit cost.
            review_body["pageSize"] = max(1, min(100, max_reviews))
        explicit_sort = str(target.get("sort") or review_sort or "").strip().lower() or None
        applied_sort: Optional[str] = None
        if explicit_sort:
            if platform == "lowes" and explicit_sort in LOWES_REVIEW_SORTS:
                review_body["sort"] = explicit_sort
                applied_sort = explicit_sort
            elif platform == "lowes":
                out["warnings"].append(
                    f"Ignoring unsupported Lowe's review sort '{explicit_sort}'; allowed: {', '.join(LOWES_REVIEW_SORTS)}"
                )
            elif target.get("sort"):
                out["warnings"].append(f"Review sort is only supported for Lowe's; ignoring sort='{explicit_sort}' for {platform}.")
        # For fixed-page platforms (Walmart US=10, Best Buy US=20, TikTok=5), omit pageSize and trim locally.
        status, resp = post_json(f"/api/v1/ecommerce/{platform}/reviews", review_body, api_key, timeout)
        out["point_cost"] += float(resp.get("pointCost") or 0.0)
        err_obj = (resp.get("data") or {}).get("error") if isinstance(resp.get("data"), dict) else None
        if status == 404 or (isinstance(err_obj, dict) and err_obj.get("code") == "PRODUCT_NOT_FOUND"):
            out["status"] = "not_found"
            out["warnings"].append("Reviews endpoint reported PRODUCT_NOT_FOUND (404); not retrying.")
        elif status < 400 and resp.get("code") == 0:
            results = [r for r in ((resp.get("data") or {}).get("results") or []) if isinstance(r, dict)]
            # Preserve server-side ordering when an explicit sort was requested; otherwise prioritize verified + informative reviews.
            ordered_results = (
                results
                if applied_sort
                else sorted(
                    results,
                    key=lambda r: (1 if r.get("purchased") else 0, len(str(r.get("content") or ""))),
                    reverse=True,
                )
            )
            for row in ordered_results[:max_reviews]:
                out["reviews"].append(
                    {
                        "rating": parse_rating_float(row.get("star")),
                        "title": clip_text(row.get("title"), 120),
                        "content": clip_text(row.get("content"), 420),
                        "verified": bool(row.get("purchased")),
                        "date": row.get("date"),
                        "helpful": row.get("helpfulCount"),
                    }
                )
        else:
            out["warnings"].append(f"reviews_failed: http={status} code={resp.get('code')} msg={resp.get('message')}")
            if not out["detail"]:
                out["status"] = "timeout" if status == 504 else "error"

    out["point_cost"] = round(out["point_cost"], 3)
    return out


def estimate_target_cost(target: Dict[str, Any], include_detail: bool, include_reviews: bool, max_reviews: int) -> float:
    platform = str(target.get("platform") or "").strip().lower()
    country = str(target.get("country") or ("KR" if platform == "naver" else "US")).upper()
    cost = 0.0
    if platform == "amazon":
        if include_detail:
            cost += 1.0
        if include_reviews:
            cost += 5.0
    else:
        if include_detail:
            cost += 0.8
        if include_reviews:
            # Match actual backend native page sizes when pageSize is omitted
            if platform == "tiktok":
                n = 5
            elif platform == "bestbuy" and country == "US":
                n = 20
            elif platform == "walmart" and country == "US":
                n = 10
            else:
                n = max(1, min(10, max_reviews))
            cost += 0.8 * max(1, n)
    return round(cost, 3)


def load_targets_arg(args: argparse.Namespace) -> List[Dict[str, Any]]:
    raw_text: Optional[str] = None
    if getattr(args, "targets_file", None):
        raw_text = Path(args.targets_file).read_text(encoding="utf-8")
    elif args.targets == "-":
        raw_text = sys.stdin.read()
    elif args.targets:
        raw_text = args.targets
    if not raw_text or not raw_text.strip():
        raise ValueError("Provide --targets '<JSON>', --targets - (stdin), or --targets-file <path>")
    parsed = json.loads(raw_text)
    if not isinstance(parsed, list) or not parsed:
        raise ValueError("targets must be a non-empty JSON array")
    return parsed


def run_voc(args: argparse.Namespace) -> Dict[str, Any]:
    api_key = load_api_key()
    if not api_key:
        return {
            "error": "MISSING_API_KEY",
            "message": "PANGOLINFO_API_KEY is not set. Set PANGOLINFO_API_KEY or create .env in the skill directory.",
        }

    try:
        targets = load_targets_arg(args)
    except (ValueError, OSError) as exc:
        return {"error": "INVALID_TARGETS", "message": str(exc)}

    include_detail = bool(args.include_detail or args.detail_only)
    include_reviews = not bool(args.detail_only)

    # Enforce hard Top-N & credit circuit-breaker (never silently exceed max_budget)
    max_budget = max(0.0, min(float(args.max_budget), DEFAULT_MAX_BUDGET))
    selected: List[Dict[str, Any]] = []
    skipped: List[Dict[str, Any]] = []
    est_total = 0.0
    for target in targets[: args.max_targets]:
        est = estimate_target_cost(target, include_detail, include_reviews, args.max_reviews)
        if est_total + est > max_budget:
            skipped.append(
                {
                    "target": target,
                    "estimated_cost": est,
                    "reason": f"Skipped by credit circuit-breaker (est_total={round(est_total + est, 2)} > cap={max_budget})",
                }
            )
            continue
        est_total += est
        selected.append(target)

    effective_timeout = (
        float(args.timeout)
        if args.timeout is not None
        else (DEFAULT_TIMEOUT_FULL if args.mode == "full" else DEFAULT_TIMEOUT_STANDARD)
    )

    t0 = time.monotonic()
    results: List[Dict[str, Any]] = []
    if selected:
        with concurrent.futures.ThreadPoolExecutor(max_workers=min(4, len(selected))) as pool:
            futures = []
            for tgt in selected:
                platform = str(tgt.get("platform") or "").strip().lower()
                if platform == "amazon":
                    futures.append(
                        pool.submit(
                            fetch_amazon_voc,
                            tgt,
                            include_detail,
                            include_reviews,
                            args.max_reviews,
                            api_key,
                            effective_timeout,
                        )
                    )
                else:
                    futures.append(
                        pool.submit(
                            fetch_ecom_voc,
                            tgt,
                            include_detail,
                            include_reviews,
                            args.max_reviews,
                            api_key,
                            effective_timeout,
                            args.review_sort,
                        )
                    )
            for fut in futures:
                try:
                    results.append(fut.result())
                except Exception as exc:
                    results.append({"status": "error", "point_cost": 0.0, "warnings": [str(exc)], "reviews": []})

    total_point_cost = round(sum(float(r.get("point_cost") or 0.0) for r in results), 3)
    return {
        "mode": args.mode,
        "timeout_sec": effective_timeout,
        "elapsed_ms": int((time.monotonic() - t0) * 1000),
        "total_point_cost": total_point_cost,
        "budget_cap": max_budget,
        "results": results,
        "skipped_by_budget": skipped,
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pangolinfo OmniPrice Radar concurrent detail enrichment & review VOC sampler."
    )
    parser.add_argument(
        "--targets",
        default=None,
        help='JSON array of candidate targets (or "-" to read JSON from stdin)',
    )
    parser.add_argument(
        "--targets-file",
        default=None,
        help="Path to a UTF-8 JSON file containing the candidate targets array (recommended on Windows PowerShell)",
    )
    parser.add_argument("--max-reviews", type=int, default=8, help="Max reviews returned per candidate (default: 8, capped at 10)")
    parser.add_argument(
        "--review-sort",
        choices=list(LOWES_REVIEW_SORTS),
        default=None,
        help="Optional review sort order (currently supported on Lowe's: newest, oldest, highest, lowest, helpful, relevance)",
    )
    parser.add_argument("--max-targets", type=int, default=3, help="Max candidates to process (default: 3)")
    parser.add_argument("--include-detail", action="store_true", help="Also fetch full product-detail before reviews")
    parser.add_argument("--detail-only", action="store_true", help="Only fetch product-detail (skip reviews to save credits)")
    parser.add_argument(
        "--mode",
        choices=["standard", "full"],
        default="standard",
        help="Timeout tier: standard (C-end, 25s default) or full (B-end, 60s default)",
    )
    parser.add_argument(
        "--timeout",
        type=float,
        default=None,
        help="Per-request HTTP timeout in seconds (default: 25 for standard, 60 for full)",
    )
    parser.add_argument("--max-budget", type=float, default=DEFAULT_MAX_BUDGET, help="Hard credit circuit-breaker cap (max 35)")
    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    args.max_reviews = max(1, min(10, args.max_reviews))
    args.max_targets = max(1, min(5, args.max_targets))
    output = run_voc(args)
    sys.stdout.write(json.dumps(output, ensure_ascii=False, indent=2) + "\n")
    return 1 if output.get("error") in ("MISSING_API_KEY", "INVALID_TARGETS") else 0


if __name__ == "__main__":
    raise SystemExit(main())
