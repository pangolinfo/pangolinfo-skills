#!/usr/bin/env python3
"""Pangolinfo OmniPrice Radar — optional B-end deep-research add-on APIs.

Covers 3 Pangolinfo B2B decision APIs:
  1. trends : POST /api/v2/google/trends           (~1.5 credits, ~5-30s)
  2. profit : POST /api/v1/revenue-calculator      (fixed 5.0 credits, up to 105-180s, NO auto-retry on timeout)
  3. alexa  : POST /api/v2/amazon/alexa-questions  (5 credits questions-only, +20/region with answers)

Zero third-party dependencies (Python 3.9+ stdlib only).
Connects exclusively to https://scrapeapi.pangolinfo.com using Bearer auth.
"""

from __future__ import annotations

import argparse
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
CLIENT_SOURCE = "skill"

TIME_RANGES = [
    "now 1-H",
    "now 4-H",
    "now 1-d",
    "now 7-d",
    "today 1-m",
    "today 3-m",
    "today 12-m",
    "today 5-y",
    "all",
]

ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")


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
    url = f"{API_ORIGIN}{path}"
    data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=data,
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
            return resp.status, json.loads(raw) if raw.strip() else {}
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
        try:
            body = json.loads(raw) if raw.strip() else {"message": str(exc)}
        except json.JSONDecodeError:
            body = {"message": raw[:400] or str(exc)}
        return exc.code, body
    except (urllib.error.URLError, socket.timeout, TimeoutError) as exc:
        return 504, {"code": 504, "message": f"timeout_or_network_error: {exc}"}


def summarize_trends(keywords: List[str], payload_data: Dict[str, Any]) -> Dict[str, Any]:
    """Compress raw Google Trends payload into compact LLM-ready insights."""
    root = payload_data.get("json") if isinstance(payload_data.get("json"), dict) else payload_data
    timeline = root.get("timelineData") or []
    rank_data = root.get("keywordsRankData") or []
    geo_data = root.get("geoMapData") or []

    keyword_summaries: List[Dict[str, Any]] = []
    for idx, kw in enumerate(keywords):
        points: List[Tuple[str, float]] = []
        for row in timeline:
            if not isinstance(row, dict):
                continue
            vals = row.get("value") or []
            if idx < len(vals) and isinstance(vals[idx], (int, float)):
                points.append((str(row.get("formattedTime") or row.get("time") or ""), float(vals[idx])))

        summary: Dict[str, Any] = {"keyword": kw, "data_points": len(points)}
        if points:
            values = [v for _, v in points]
            peak_date, peak_val = max(points, key=lambda x: x[1])
            latest_date, latest_val = points[-1]
            q_len = max(1, len(values) // 4)
            first_q = round(sum(values[:q_len]) / q_len, 1)
            last_q = round(sum(values[-q_len:]) / q_len, 1)
            delta = round(last_q - first_q, 1)
            if delta >= 8:
                direction = "rising"
            elif delta <= -8:
                direction = "declining"
            else:
                direction = "stable"
            summary.update(
                {
                    "latest_value": latest_val,
                    "latest_date": latest_date,
                    "avg_value": round(sum(values) / len(values), 1),
                    "peak_value": peak_val,
                    "peak_date": peak_date,
                    "first_quarter_avg": first_q,
                    "last_quarter_avg": last_q,
                    "trend_delta": delta,
                    "trend_direction": direction,
                }
            )
        keyword_summaries.append(summary)

    related_by_keyword: List[Dict[str, Any]] = []
    for entry in rank_data:
        if not isinstance(entry, dict):
            continue
        kw_name = entry.get("keyword")
        rank_list = entry.get("rankList") or []
        top_q: List[Dict[str, Any]] = []
        rising_q: List[Dict[str, Any]] = []
        # Google Trends rankList[0] = Top queries, rankList[1] = Rising/Breakout queries
        if len(rank_list) >= 1 and isinstance(rank_list[0], dict):
            for item in (rank_list[0].get("rankedKeyword") or [])[:6]:
                if isinstance(item, dict) and item.get("query"):
                    top_q.append({"query": item["query"], "value": item.get("formattedValue") or item.get("value")})
        if len(rank_list) >= 2 and isinstance(rank_list[1], dict):
            for item in (rank_list[1].get("rankedKeyword") or [])[:8]:
                if isinstance(item, dict) and item.get("query"):
                    rising_q.append(
                        {"query": item["query"], "value": item.get("formattedValue") or item.get("value")}
                    )
        related_by_keyword.append({"keyword": kw_name, "top_queries": top_q, "rising_queries": rising_q})

    top_regions: List[Dict[str, Any]] = []
    for row in geo_data:
        if not isinstance(row, dict):
            continue
        vals = row.get("value") or []
        numeric_vals = [float(v) for v in vals if isinstance(v, (int, float))]
        if not numeric_vals or max(numeric_vals) <= 0:
            continue
        top_regions.append(
            {
                "geo_code": row.get("geoCode"),
                "geo_name": row.get("geoName"),
                "values": numeric_vals,
                "max_value": max(numeric_vals),
            }
        )
    top_regions.sort(key=lambda r: r["max_value"], reverse=True)

    return {
        "keyword_summaries": keyword_summaries,
        "related_queries": related_by_keyword,
        "top_regions": top_regions[:8],
    }


def run_trends(args: argparse.Namespace, api_key: str) -> Dict[str, Any]:
    keywords = [k.strip() for k in (args.keywords or "").split(",") if k.strip()]
    if not keywords or len(keywords) > 5:
        return {"error": "INVALID_KEYWORDS", "message": "Provide 1 to 5 comma-separated keywords via --keywords."}

    est_cost = 1.5
    max_budget = max(0.0, float(args.max_budget))
    if est_cost > max_budget:
        return {
            "error": "BUDGET_EXCEEDED",
            "estimated_cost": est_cost,
            "budget_cap": max_budget,
            "message": f"Keyword Trends requires ~{est_cost} credits, exceeding budget cap {max_budget}.",
        }

    payload = {
        "timeRange": args.time_range,
        "region": (args.region or "US").strip().upper(),
        "keywords": keywords,
        "language": args.language or "en-US",
    }
    t0 = time.monotonic()
    status, resp = post_json("/api/v2/google/trends", payload, api_key, args.timeout)
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    if status >= 400 or resp.get("code") != 0:
        return {
            "task": "trends",
            "status": "timeout" if status == 504 else "error",
            "http_status": status,
            "code": resp.get("code"),
            "error": resp.get("message") or f"HTTP {status}",
            "elapsed_ms": elapsed_ms,
            "point_cost": round(float(resp.get("pointCost") or 0.0), 3),
        }

    point_cost = float(resp.get("pointCost") or est_cost)
    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    return {
        "task": "trends",
        "status": "ok",
        "region": payload["region"],
        "time_range": payload["timeRange"],
        "keywords": keywords,
        "timeout_sec": args.timeout,
        "elapsed_ms": elapsed_ms,
        "point_cost": round(point_cost, 3),
        "summary": summarize_trends(keywords, data),
    }


def run_profit(args: argparse.Namespace, api_key: str) -> Dict[str, Any]:
    asin = (args.asin or "").strip().upper()
    if not ASIN_RE.match(asin):
        return {"error": "INVALID_ASIN", "message": "Provide a valid 10-character Amazon ASIN via --asin."}

    country = (args.country or "US").strip().upper()
    if country not in ("US", "JP"):
        return {"error": "UNSUPPORTED_COUNTRY", "message": "Amazon Revenue Calculator only supports US or JP."}

    fixed_cost = 5.0
    max_budget = max(0.0, float(args.max_budget))
    if fixed_cost > max_budget:
        return {
            "error": "BUDGET_EXCEEDED",
            "estimated_cost": fixed_cost,
            "budget_cap": max_budget,
            "message": f"Amazon Revenue Calculator costs fixed {fixed_cost} credits, exceeding budget cap {max_budget}.",
        }

    payload: Dict[str, Any] = {"asin": asin, "country": country}
    if args.fba_price is not None:
        payload["fbaPrice"] = float(args.fba_price)
    if args.mfn_price is not None:
        payload["mfnPrice"] = float(args.mfn_price)
    if args.mfn_shipping is not None:
        payload["mfnShippingPrice"] = float(args.mfn_shipping)
    if args.length is not None:
        payload["packageLength"] = float(args.length)
    if args.width is not None:
        payload["packageWidth"] = float(args.width)
    if args.height is not None:
        payload["packageHeight"] = float(args.height)
    if args.dimension_unit:
        payload["dimensionUnit"] = args.dimension_unit
    if args.weight is not None:
        payload["packageWeight"] = float(args.weight)
    if args.weight_unit:
        payload["weightUnit"] = args.weight_unit
    if args.programs:
        progs = [p.strip().upper() for p in args.programs.split(",") if p.strip().upper() in ("FBA", "MFN")]
        if progs:
            payload["programs"] = progs

    t0 = time.monotonic()
    status, resp = post_json("/api/v1/revenue-calculator", payload, api_key, args.timeout)
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    if status == 504 or status >= 500:
        return {
            "task": "profit",
            "asin": asin,
            "country": country,
            "status": "outcome_unknown",
            "retryable": False,
            "http_status": status,
            "elapsed_ms": elapsed_ms,
            "point_cost": None,
            "warning": "Revenue calculator timed out or returned 5xx; backend completion and 5-credit billing status are unknown. DO NOT auto-retry.",
            "error": resp.get("message") or f"HTTP {status}",
        }

    if resp.get("code") == 8000:
        return {
            "task": "profit",
            "asin": asin,
            "country": country,
            "status": "not_found",
            "retryable": False,
            "code": 8000,
            "elapsed_ms": elapsed_ms,
            "point_cost": 0.0,
            "error": resp.get("message") or "Product not found (code 8000, unbilled).",
        }

    if status >= 400 or resp.get("code") != 0:
        return {
            "task": "profit",
            "asin": asin,
            "country": country,
            "status": "error",
            "retryable": False,
            "http_status": status,
            "code": resp.get("code"),
            "elapsed_ms": elapsed_ms,
            "point_cost": 0.0,
            "error": resp.get("message") or f"HTTP {status}",
        }

    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    # Backend intentionally omits pointCost on /api/v1/revenue-calculator; fixed 5.0 credits on success.
    return {
        "task": "profit",
        "asin": asin,
        "country": country,
        "status": "ok",
        "timeout_sec": args.timeout,
        "elapsed_ms": elapsed_ms,
        "point_cost": fixed_cost,
        "product": data.get("product"),
        "summary": data.get("summary"),
    }


def extract_alexa_regions(data: Dict[str, Any]) -> Dict[str, Any]:
    regions_raw = data.get("regions") if isinstance(data.get("regions"), dict) else {}
    cleaned: Dict[str, Any] = {}
    for region_name in ("region1", "region2", "panel"):
        reg = regions_raw.get(region_name)
        if not reg:
            continue
        items_out: List[Dict[str, Any]] = []
        raw_items = reg if isinstance(reg, list) else (reg.get("questions") or reg.get("items") or [])
        if isinstance(raw_items, list):
            for q in raw_items:
                if isinstance(q, str):
                    items_out.append({"question": q, "answer": None})
                elif isinstance(q, dict):
                    items_out.append(
                        {
                            "question": q.get("question") or q.get("text") or q.get("prompt"),
                            "answer": q.get("answer"),
                            "source": q.get("source"),
                        }
                    )
        cleaned[region_name] = items_out
    if not cleaned and isinstance(data.get("questions"), list):
        cleaned["questions"] = data["questions"]
    return cleaned


def run_alexa(args: argparse.Namespace, api_key: str) -> Dict[str, Any]:
    asin = (args.asin or "").strip().upper() if args.asin else None
    url = (args.url or "").strip() if args.url else None
    if not asin and not url:
        return {"error": "INVALID_INPUT", "message": "Provide --asin or --url for Amazon Alexa Listing API."}
    if asin and not ASIN_RE.match(asin):
        return {"error": "INVALID_ASIN", "message": "ASIN must be 10 alphanumeric characters."}

    include_answers = bool(args.include_answers)
    region = args.region or "all"
    worst_case_cost = 5.0
    if include_answers:
        worst_case_cost = 45.0 if region == "all" else 25.0

    max_budget = max(0.0, float(args.max_budget))
    if worst_case_cost > max_budget:
        return {
            "error": "BUDGET_EXCEEDED",
            "estimated_worst_case_cost": worst_case_cost,
            "budget_cap": max_budget,
            "message": (
                f"Alexa Listing with include_answers={include_answers} and region={region} can cost up to "
                f"{worst_case_cost} credits, exceeding budget cap {max_budget}. "
                "Omit --include-answers (5 credits) or pass --max-budget 45 after user confirmation."
            ),
        }

    effective_timeout = float(args.timeout) if args.timeout is not None else (240.0 if include_answers else 120.0)
    payload: Dict[str, Any] = {
        "includeAnswers": include_answers,
        "region": region,
        "concurrency": max(1, min(10, int(args.concurrency))),
        "timeout": int(effective_timeout * 1000),
    }
    if asin:
        payload["asin"] = asin
    if url:
        payload["url"] = url

    t0 = time.monotonic()
    # Allow slightly longer socket read than backend timeout so server JSON returns cleanly
    status, resp = post_json("/api/v2/amazon/alexa-questions", payload, api_key, effective_timeout + 15.0)
    elapsed_ms = int((time.monotonic() - t0) * 1000)

    if status >= 400 or resp.get("code") != 0:
        return {
            "task": "alexa",
            "asin": asin,
            "url": url,
            "status": "timeout" if status == 504 else "error",
            "http_status": status,
            "code": resp.get("code"),
            "error": resp.get("message") or f"HTTP {status}",
            "elapsed_ms": elapsed_ms,
            "point_cost": round(float(resp.get("pointCost") or 0.0), 3),
        }

    data = resp.get("data") if isinstance(resp.get("data"), dict) else {}
    point_cost = float(resp.get("pointCost") if resp.get("pointCost") is not None else (5.0 if not include_answers else 0.0))
    return {
        "task": "alexa",
        "asin": asin or data.get("asin"),
        "url": url or data.get("url"),
        "status": "ok",
        "include_answers": include_answers,
        "region": region,
        "timeout_sec": effective_timeout,
        "elapsed_ms": elapsed_ms,
        "point_cost": round(point_cost, 3),
        "regions": extract_alexa_regions(data),
    }


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Pangolinfo OmniPrice Radar B-end deep-research add-on APIs (trends / profit / alexa)."
    )
    sub = parser.add_subparsers(dest="command", required=True)

    # 1. trends
    p_trends = sub.add_parser("trends", help="Google Trends 12m keyword popularity & rising queries (~1.5 credits)")
    p_trends.add_argument("--keywords", required=True, help="1-5 comma-separated keywords (e.g. 'roborock qrevo,dreame l20')")
    p_trends.add_argument("--region", default="US", help="ISO country code or WORLD (default: US)")
    p_trends.add_argument("--time-range", choices=TIME_RANGES, default="today 12-m", help="Time window (default: today 12-m)")
    p_trends.add_argument("--language", default="en-US", help="BCP-47 language code (default: en-US)")
    p_trends.add_argument("--timeout", type=float, default=30.0, help="HTTP timeout in seconds (default: 30)")
    p_trends.add_argument("--max-budget", type=float, default=DEFAULT_MAX_BUDGET, help="Credit cap (default: 35)")

    # 2. profit
    p_profit = sub.add_parser("profit", help="Amazon US/JP FBA & MFN fee/margin calculator (fixed 5 credits)")
    p_profit.add_argument("--asin", required=True, help="10-character Amazon ASIN")
    p_profit.add_argument("--country", choices=["US", "JP"], default="US", help="Amazon marketplace: US or JP (default: US)")
    p_profit.add_argument("--fba-price", type=float, default=None, help="Optional FBA selling price override")
    p_profit.add_argument("--mfn-price", type=float, default=None, help="Optional MFN selling price override")
    p_profit.add_argument("--mfn-shipping", type=float, default=None, help="Optional buyer-paid MFN shipping")
    p_profit.add_argument("--length", type=float, default=None, help="Optional package length")
    p_profit.add_argument("--width", type=float, default=None, help="Optional package width")
    p_profit.add_argument("--height", type=float, default=None, help="Optional package height")
    p_profit.add_argument("--dimension-unit", choices=["inches", "centimeters"], default=None)
    p_profit.add_argument("--weight", type=float, default=None, help="Optional package weight")
    p_profit.add_argument("--weight-unit", choices=["pounds", "kilograms"], default=None)
    p_profit.add_argument("--programs", default=None, help="Optional comma-separated programs: FBA,MFN")
    p_profit.add_argument("--timeout", type=float, default=105.0, help="HTTP timeout in seconds (default: 105, max: 180)")
    p_profit.add_argument("--max-budget", type=float, default=DEFAULT_MAX_BUDGET, help="Credit cap (default: 35)")

    # 3. alexa
    p_alexa = sub.add_parser("alexa", help="Amazon Alexa/Rufus buyer preset Q&A (5 credits questions-only, +20/region with answers)")
    p_alexa.add_argument("--asin", default=None, help="10-character Amazon ASIN")
    p_alexa.add_argument("--url", default=None, help="Amazon.com PDP URL")
    p_alexa.add_argument("--include-answers", action="store_true", help="Also generate Rufus answers (+20 credits/region, up to 45 total)")
    p_alexa.add_argument("--region", choices=["all", "region1", "region2"], default="all", help="Answer region scope (default: all)")
    p_alexa.add_argument("--concurrency", type=int, default=5, help="Answer concurrency 1-10 (default: 5)")
    p_alexa.add_argument("--timeout", type=float, default=None, help="HTTP timeout in seconds (default: 120, or 240 with --include-answers)")
    p_alexa.add_argument("--max-budget", type=float, default=DEFAULT_MAX_BUDGET, help="Credit cap (default: 35; pass 45 after user confirmation for full answers)")

    return parser


def main(argv: Optional[List[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)

    api_key = load_api_key()
    if not api_key:
        out = {
            "error": "MISSING_API_KEY",
            "message": "PANGOLINFO_API_KEY is not set. Set PANGOLINFO_API_KEY or create .env in the skill directory.",
        }
        sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
        return 1

    if args.command == "trends":
        out = run_trends(args, api_key)
    elif args.command == "profit":
        args.timeout = max(15.0, min(180.0, float(args.timeout)))
        out = run_profit(args, api_key)
    elif args.command == "alexa":
        out = run_alexa(args, api_key)
    else:
        out = {"error": "UNKNOWN_COMMAND", "message": f"Unsupported command: {args.command}"}

    sys.stdout.write(json.dumps(out, ensure_ascii=False, indent=2) + "\n")
    return 1 if out.get("error") in ("MISSING_API_KEY", "INVALID_KEYWORDS", "INVALID_ASIN", "INVALID_INPUT", "UNSUPPORTED_COUNTRY", "BUDGET_EXCEEDED") else 0


if __name__ == "__main__":
    raise SystemExit(main())
