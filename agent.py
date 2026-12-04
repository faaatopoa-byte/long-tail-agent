#!/usr/bin/env python3
"""Long Tail Agent: Solana token due-diligence + "why did it move?" memo.

Grounded in CoinGecko API data (Pro API, Analyst plan). Every figure in the
memo carries a citation to the endpoint call that produced it, with the fetch
timestamp. Missing data is reported as a gap, never invented.

Usage:
    python3 agent.py <token_address_or_ticker> [--mock] [--json] [--out PATH]

Live mode reads the API key from the COINGECKO_API_KEY environment variable
(or a local .env file). Mock mode runs end-to-end on bundled sample data and
labels the output as sample data.

Data by CoinGecko API.
"""

import argparse
import json
import os
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

BASE_URL = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"
ATTRIBUTION = "Data by CoinGecko API"
SOLANA_ADDRESS_RE = re.compile(r"^[1-9A-HJ-NP-Za-km-z]{32,44}$")
PROJECT_DIR = Path(__file__).resolve().parent
MOCK_FILE = PROJECT_DIR / "mock" / "sample_token.json"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------

def utc_now_iso():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def to_float(value):
    """Best-effort float conversion; returns None for missing/non-numeric."""
    if value is None:
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def fmt_usd(value):
    if value is None:
        return "not available"
    if abs(value) >= 1_000_000:
        return f"${value:,.2f}"
    if abs(value) >= 1:
        return f"${value:,.4f}".rstrip("0").rstrip(".")
    return f"${value:.8f}".rstrip("0").rstrip(".")


def fmt_pct(value):
    if value is None:
        return "not available"
    sign = "+" if value > 0 else ""
    return f"{sign}{value:.2f}%"


def fmt_share(value):
    """Percentage share of supply (no sign; shares are not changes)."""
    if value is None:
        return "not available"
    return f"{value:.2f}%"


def load_dotenv():
    """Load KEY=VALUE pairs from a local .env without overriding real env."""
    env_path = PROJECT_DIR / ".env"
    if not env_path.exists():
        return
    for line in env_path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


# ---------------------------------------------------------------------------
# API clients (live + mock share one interface)
# ---------------------------------------------------------------------------

class ApiError(Exception):
    def __init__(self, endpoint, message, status=None):
        super().__init__(message)
        self.endpoint = endpoint
        self.status = status


class CitationLog:
    """Records every endpoint call so memo figures can cite their source."""

    def __init__(self, mode):
        self.mode = mode
        self.entries = []

    def add(self, endpoint, note):
        entry = {
            "n": len(self.entries) + 1,
            "endpoint": endpoint,
            "fetched_at": utc_now_iso(),
            "mode": self.mode,
            "note": note,
        }
        self.entries.append(entry)
        return entry["n"]


class LiveClient:
    """Live CoinGecko client.

    Auth: a plain API key from the environment when given; otherwise the
    Muse Secure Vault surrogate for the custom.coingecko connector, which
    injects the stored key server-side so it never appears in code or logs.
    """

    def __init__(self, api_key, citations):
        self.api_key = api_key
        self.citations = citations
        self._surrogate = None
        if not api_key:
            sys.path.insert(0, "/opt/muse/skills/custom-connector-setup/bin")
            from dynamic_credentials import add_surrogate_to_request
            self._surrogate = add_surrogate_to_request

    def get(self, path, params=None, note=""):
        query = urllib.parse.urlencode(params or {})
        url = BASE_URL + path + (("?" + query) if query else "")
        cite = self.citations.add(f"GET {path}" + (("?" + query) if query else ""), note)
        headers = {
            "accept": "application/json",
            "user-agent": "long-tail-agent/1.0 (hackathon)",
        }
        if self.api_key:
            headers["x-cg-pro-api-key"] = self.api_key
        request = urllib.request.Request(url, headers=headers)
        if self._surrogate is not None:
            self._surrogate(request, "custom.coingecko",
                            allowed_hosts=["pro-api.coingecko.com"])
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return json.loads(response.read().decode("utf-8")), cite
        except urllib.error.HTTPError as exc:
            body = exc.read().decode("utf-8", "replace")[:300]
            raise ApiError(path, f"HTTP {exc.code}: {body}", exc.code)
        except urllib.error.URLError as exc:
            raise ApiError(path, f"network error: {exc.reason}")


class MockClient:
    """Serves bundled sample responses keyed by logical endpoint name."""

    def __init__(self, citations):
        self.citations = citations
        if not MOCK_FILE.exists():
            raise ApiError("mock", f"mock data file missing: {MOCK_FILE}")
        self.data = json.loads(MOCK_FILE.read_text(encoding="utf-8"))

    def get(self, path, params=None, note=""):
        key = mock_key_for(path)
        query = urllib.parse.urlencode(params or {})
        cite = self.citations.add(f"GET {path}" + (("?" + query) if query else ""),
                                  note + " [mock sample response]")
        if key not in self.data:
            raise ApiError(path, f"no mock response bundled for {key}")
        return self.data[key], cite


def mock_key_for(path):
    if "/onchain/search/pools" in path:
        return "search_pools"
    if path.endswith("/info"):
        return "token_info"
    if "/top_holders" in path:
        return "top_holders"
    if "/ohlcv/" in path:
        return "ohlcv_day"
    if "/liquidity_events" in path:
        return "liquidity_events"
    if "/onchain/simple/" in path:
        return "simple_price"
    if path.endswith("/pools"):
        return "token_pools"
    if "/onchain/networks/solana/tokens/" in path:
        return "token_data"
    if path == "/coins/categories/list":
        return "categories_list"
    if path == "/coins/categories":
        return "categories"
    if path == "/coins/markets":
        return "coins_markets"
    if path.startswith("/coins/"):
        return "coin_data"
    return path


# ---------------------------------------------------------------------------
# Token resolution
# ---------------------------------------------------------------------------

def resolve_token(client, user_input, gaps):
    """Return a Solana token address for an address or ticker input."""
    if SOLANA_ADDRESS_RE.match(user_input):
        return user_input, None
    payload, cite = client.get(
        "/onchain/search/pools",
        {"query": user_input},
        note="resolve ticker to a Solana token address",
    )
    included = {item.get("id"): item for item in payload.get("included", [])}
    candidates = []
    for pool in payload.get("data", []):
        rel = pool.get("relationships", {})
        pool_name = pool.get("attributes", {}).get("name", "")
        name_parts = [part.strip().lower() for part in pool_name.split("/")]
        for side in ("base_token", "quote_token"):
            token_id = rel.get(side, {}).get("data", {}).get("id", "")
            if not token_id.startswith(NETWORK + "_"):
                continue
            token = included.get(token_id, {}).get("attributes", {})
            symbol = token.get("symbol", "")
            side_part = name_parts[0] if side == "base_token" else (
                name_parts[1] if len(name_parts) > 1 else "")
            if symbol.lower() == user_input.lower() or side_part == user_input.lower():
                reserve = to_float(pool.get("attributes", {}).get("reserve_in_usd")) or 0.0
                address = token.get("address") or token_id[len(NETWORK) + 1:]
                candidates.append((reserve, address, token.get("name") or pool_name))
    if not candidates:
        raise ApiError("/onchain/search/pools",
                       f"no Solana token with symbol '{user_input}' found; "
                       "pass the token address instead")
    candidates.sort(reverse=True)
    _, address, name = candidates[0]
    if len(candidates) > 1:
        gaps.append(
            f"ticker '{user_input}' matched {len(candidates)} Solana tokens; "
            f"using the one in the deepest pool ({name}, {address}). "
            "Pass the address directly to disambiguate.")
    return address, cite


# ---------------------------------------------------------------------------
# Data gathering
# ---------------------------------------------------------------------------

def gather(client, address):
    """Fetch every endpoint the memo needs. Failures become data gaps."""
    raw = {}
    gaps = []

    def fetch(name, path, params=None, note=""):
        try:
            payload, cite = client.get(path, params, note=note)
            raw[name] = {"payload": payload, "cite": cite}
        except ApiError as exc:
            raw[name] = {"payload": None, "cite": None}
            gaps.append(f"{name}: {exc} (endpoint {exc.endpoint})")

    fetch("token_info", f"/onchain/networks/{NETWORK}/tokens/{address}/info",
          note="metadata, GT score, holder distribution, mint/freeze authority")
    fetch("token_data", f"/onchain/networks/{NETWORK}/tokens/{address}",
          note="price, FDV, market cap, total reserve, 24h volume")
    fetch("simple_price", f"/onchain/simple/networks/{NETWORK}/token_price/{address}",
          {"include_24hr_price_change": "true", "include_24hr_vol": "true",
           "include_market_cap": "true", "include_total_reserve_in_usd": "true"},
          note="cross-check price and 24h change")
    fetch("token_pools", f"/onchain/networks/{NETWORK}/tokens/{address}/pools",
          note="top pools: liquidity, volume, pool age, buy/sell counts")
    fetch("top_holders", f"/onchain/networks/{NETWORK}/tokens/{address}/top_holders",
          {"holders": "10"}, note="largest holder wallets and concentration")
    fetch("ohlcv_day", f"/onchain/networks/{NETWORK}/tokens/{address}/ohlcv/day",
          {"limit": "30"}, note="daily candles for 7d change and move detection")

    # Liquidity events: some DEXes are not tracked for events (HTTP 400), so
    # walk the deepest pools until one answers; only then record a gap.
    pools = pool_list(raw.get("token_pools", {}).get("payload"))
    tried = 0
    for pool in pools:
        pool_addr = pool.get("attributes", {}).get("address")
        if not pool_addr or tried >= 3:
            continue
        tried += 1
        path = f"/onchain/networks/{NETWORK}/pools/{pool_addr}/liquidity_events"
        try:
            payload, cite = client.get(
                path, note="recent add/remove liquidity on a deep pool")
            raw["liquidity_events"] = {"payload": payload, "cite": cite}
            break
        except ApiError as exc:
            if "not tracked" in str(exc):
                gaps.append("liquidity_events: CoinGecko does not track "
                            "liquidity events for Solana pools (the API "
                            "returns HTTP 400 for every DEX checked), so "
                            "add/remove liquidity context is unavailable")
                break
            if tried == min(3, len(pools)):
                gaps.append(f"liquidity_events: {exc} (endpoint {exc.endpoint})")

    # Coin-level context when CoinGecko lists the token.
    coin_id = None
    info = attrs(raw.get("token_info", {}).get("payload"))
    if info:
        coin_id = info.get("coingecko_coin_id")
    if coin_id:
        fetch("coin_data", f"/coins/{coin_id}",
              {"localization": "false", "tickers": "false", "market_data": "true",
               "community_data": "false", "developer_data": "false"},
              note="CoinGecko categories and 7d market data")
        fetch("categories_list", "/coins/categories/list",
              note="map category names to category IDs")
        fetch("categories", "/coins/categories",
              note="category market cap change over 24h")
    else:
        gaps.append("coin_data: token has no CoinGecko coin ID in Token Info, "
                    "so category context and comparables are unavailable")
    return raw, gaps


def attrs(payload):
    if not payload:
        return {}
    return payload.get("data", {}).get("attributes", {}) or {}


def pool_list(payload):
    if not payload:
        return []
    pools = payload.get("data", []) or []
    return sorted(pools, key=lambda p: to_float(p.get("attributes", {}).get("reserve_in_usd")) or 0.0,
                  reverse=True)


def dex_name(pool, included):
    dex_id = pool.get("relationships", {}).get("dex", {}).get("data", {}).get("id")
    item = included.get(dex_id, {})
    return item.get("attributes", {}).get("name") or dex_id or "unknown DEX"


# ---------------------------------------------------------------------------
# Memo building
# ---------------------------------------------------------------------------

def build_memo(client, address, raw, gaps, mode):
    info = attrs(raw.get("token_info", {}).get("payload"))
    data = attrs(raw.get("token_data", {}).get("payload"))
    info_cite = raw.get("token_info", {}).get("cite")
    data_cite = raw.get("token_data", {}).get("cite")

    memo = {
        "generated_at": utc_now_iso(),
        "mode": mode,
        "sample_data": mode == "mock",
        "attribution": ATTRIBUTION,
        "token": {
            "address": address,
            "network": NETWORK,
            "name": info.get("name") or data.get("name"),
            "symbol": info.get("symbol") or data.get("symbol"),
            "coingecko_coin_id": info.get("coingecko_coin_id"),
            "gt_verified": info.get("gt_verified"),
            "citation": info_cite,
        },
    }

    memo["price"] = build_price(raw, gaps)
    memo["liquidity"] = build_liquidity(raw)
    memo["holders"] = build_holders(raw)
    memo["security"] = build_security(raw)
    memo["category"] = build_category(client, raw, gaps, memo["token"])
    memo["why_it_moved"] = build_why_it_moved(raw, memo)
    memo["risk"] = build_risk(memo, raw)
    memo["data_gaps"] = gaps
    memo["citations"] = client.citations.entries
    return memo


def build_price(raw, gaps):
    data = attrs(raw.get("token_data", {}).get("payload"))
    simple = attrs(raw.get("simple_price", {}).get("payload"))
    pools = pool_list(raw.get("token_pools", {}).get("payload"))
    top_pool_attrs = pools[0].get("attributes", {}) if pools else {}

    price = to_float(data.get("price_usd"))
    address_key = data.get("address")
    simple_price = None
    change_24h = None
    if simple and address_key:
        simple_price = to_float((simple.get("token_prices") or {}).get(address_key))
        change_24h = to_float((simple.get("h24_price_change_percentage") or {}).get(address_key))
    if change_24h is None:
        change_24h = to_float((top_pool_attrs.get("price_change_percentage") or {}).get("h24"))

    change_7d, move = ohlcv_stats(raw.get("ohlcv_day", {}).get("payload"))
    if change_7d is None:
        gaps.append("price.change_7d: fewer than 8 daily candles returned by the "
                    "OHLCV endpoint, so a 7d change cannot be computed")

    return {
        "price_usd": price,
        "price_cross_check_usd": simple_price,
        "change_24h_pct": change_24h,
        "change_7d_pct": change_7d,
        "change_7d_method": "computed from daily OHLCV closes (latest close vs "
                            "close 7 days earlier) on the most liquid pool",
        "volume_24h_usd": to_float((data.get("volume_usd") or {}).get("h24")),
        "market_cap_usd": to_float(data.get("market_cap_usd")),
        "fdv_usd": to_float(data.get("fdv_usd")),
        "last_trade_timestamp": data.get("last_trade_timestamp"),
        "largest_1d_move_7d": move,
        "citations": {
            "price": raw.get("token_data", {}).get("cite"),
            "cross_check": raw.get("simple_price", {}).get("cite"),
            "change_24h": raw.get("simple_price", {}).get("cite") or raw.get("token_pools", {}).get("cite"),
            "ohlcv": raw.get("ohlcv_day", {}).get("cite"),
        },
    }


def ohlcv_stats(payload):
    """Return (7d change %, largest 1d move dict) from daily candles."""
    if not payload:
        return None, None
    candles = payload.get("data", {}).get("attributes", {}).get("ohlcv_list", []) or []
    rows = []
    for row in candles:
        if len(row) >= 6 and to_float(row[4]):
            rows.append({"ts": int(row[0]), "open": to_float(row[1]), "high": to_float(row[2]),
                         "low": to_float(row[3]), "close": to_float(row[4]),
                         "volume": to_float(row[5]) or 0.0})
    rows.sort(key=lambda r: r["ts"])
    if len(rows) < 2:
        return None, None
    latest = rows[-1]
    target_ts = latest["ts"] - 7 * 86400
    past = min(rows, key=lambda r: abs(r["ts"] - target_ts))
    change_7d = None
    if past is not latest and past["close"]:
        change_7d = (latest["close"] / past["close"] - 1) * 100
    move = None
    recent = rows[-8:]
    for prev, cur in zip(recent, recent[1:]):
        if not prev["close"]:
            continue
        pct = (cur["close"] / prev["close"] - 1) * 100
        if move is None or abs(pct) > abs(move["pct"]):
            move = {"date": datetime.fromtimestamp(cur["ts"], timezone.utc).strftime("%Y-%m-%d"),
                    "pct": pct, "volume_usd": cur["volume"],
                    "close_usd": cur["close"]}
    if move:
        vols = sorted(r["volume"] for r in rows[-7:])
        median_vol = vols[len(vols) // 2] if vols else None
        move["volume_vs_7d_median"] = (move["volume_usd"] / median_vol) if median_vol else None
    return change_7d, move


def build_liquidity(raw):
    data = attrs(raw.get("token_data", {}).get("payload"))
    payload = raw.get("token_pools", {}).get("payload")
    included = {i.get("id"): i for i in (payload or {}).get("included", [])}
    pools = []
    for pool in pool_list(payload)[:5]:
        a = pool.get("attributes", {})
        tx = (a.get("transactions") or {}).get("h24", {})
        reserve = to_float(a.get("reserve_in_usd"))
        volume = to_float((a.get("volume_usd") or {}).get("h24"))
        flag = None
        if reserve and volume is not None and reserve > 1_000_000 \
                and volume / reserve < 0.002:
            flag = ("reserve is over 500x the 24h volume; treat this "
                    "pool's reserve figure with caution")
        pools.append({
            "name": a.get("name"),
            "dex": dex_name(pool, included),
            "address": a.get("address"),
            "reserve_usd": reserve,
            "reserve_flag": flag,
            "volume_24h_usd": volume,
            "change_24h_pct": to_float((a.get("price_change_percentage") or {}).get("h24")),
            "buys_24h": tx.get("buys"),
            "sells_24h": tx.get("sells"),
            "pool_created_at": a.get("pool_created_at"),
        })
    total_reserve = to_float(data.get("total_reserve_in_usd"))
    volume_24h = to_float((data.get("volume_usd") or {}).get("h24"))
    all_created = [p.get("attributes", {}).get("pool_created_at")
                   for p in pool_list(payload)]
    oldest_days = max((_days_ago(c) for c in all_created if c), default=None)
    return {
        "total_reserve_usd": total_reserve,
        "volume_to_liquidity_24h": (volume_24h / total_reserve) if (volume_24h and total_reserve) else None,
        "top_pools": pools,
        "pools_returned": len(all_created),
        "oldest_pool_days": oldest_days,
        "citations": {
            "total_reserve": raw.get("token_data", {}).get("cite"),
            "pools": raw.get("token_pools", {}).get("cite"),
        },
    }


def build_holders(raw):
    info = attrs(raw.get("token_info", {}).get("payload"))
    holders_info = info.get("holders") or {}
    distribution = holders_info.get("distribution_percentage") or {}
    top_payload = raw.get("top_holders", {}).get("payload")
    top = []
    if top_payload:
        for h in top_payload.get("data", {}).get("attributes", {}).get("holders", [])[:10]:
            top.append({
                "rank": h.get("rank"),
                "address": h.get("address"),
                "label": h.get("label"),
                "percentage": to_float(h.get("percentage")),
                "value_usd": to_float(h.get("value")),
                "explorer_url": h.get("explorer_url"),
            })
    top10_pct = to_float(distribution.get("top_10"))
    if top10_pct is None and top:
        top10_pct = sum(h["percentage"] or 0 for h in top[:10])
    return {
        "holder_count": holders_info.get("count"),
        "distribution_percentage": distribution,
        "top_10_pct": top10_pct,
        "top_holders": top,
        "last_updated": holders_info.get("last_updated")
        or (top_payload or {}).get("data", {}).get("attributes", {}).get("last_updated_at"),
        "note": "Holder data is beta per CoinGecko docs; distribution includes "
                "all wallet types (CEX, treasury, pools).",
        "citations": {
            "distribution": raw.get("token_info", {}).get("cite"),
            "top_holders": raw.get("top_holders", {}).get("cite"),
        },
    }


def build_security(raw):
    info = attrs(raw.get("token_info", {}).get("payload"))
    return {
        "gt_score": to_float(info.get("gt_score")),
        "gt_score_details": info.get("gt_score_details"),
        "gt_verified": info.get("gt_verified"),
        "mint_authority": info.get("mint_authority"),
        "freeze_authority": info.get("freeze_authority"),
        "is_honeypot": info.get("is_honeypot"),
        "developer_holding_percentage": to_float(info.get("developer_holding_percentage")),
        "launchpad_details": info.get("launchpad_details"),
        "citations": {"security": raw.get("token_info", {}).get("cite")},
    }


def build_category(client, raw, gaps, token):
    coin = raw.get("coin_data", {}).get("payload")
    if not coin:
        return {"available": False,
                "reason": "token has no CoinGecko coin listing, so CoinGecko "
                          "category context is unavailable"}
    names = coin.get("categories") or []
    cat_list = raw.get("categories_list", {}).get("payload") or []
    name_to_id = {c.get("name"): (c.get("id") or c.get("category_id")) for c in cat_list}
    categories_payload = raw.get("categories", {}).get("payload") or []
    by_id = {c.get("id"): c for c in categories_payload}

    # Pick the most informative primary category: a theme category (e.g.
    # Meme) beats a chain-ecosystem tag, and a foreign chain's ecosystem
    # tag (BONK carries "BNB Chain Ecosystem") is skipped for a Solana
    # token. Categories with a 24h market-cap change rank higher.
    def category_score(name, cat):
        low = name.lower()
        score = 0
        if "meme" in low:
            score += 40
        if low == "solana ecosystem":
            score += 30
        if "ecosystem" in low and "solana" not in low:
            score -= 50
        if to_float(cat.get("market_cap_change_24h")) is not None:
            score += 10
        return score

    candidates = []
    for name in names:
        cid = name_to_id.get(name)
        if cid and cid in by_id:
            candidates.append((category_score(name, by_id[cid]), by_id[cid]))
    chosen = max(candidates, key=lambda pair: pair[0])[1] if candidates else None
    result = {
        "available": True,
        "coin_categories": names,
        "citation": raw.get("coin_data", {}).get("cite"),
    }
    if not chosen:
        result["note"] = "coin categories could not be matched to a category ID"
        gaps.append("category: coin category names did not match /coins/categories/list")
        return result

    result["primary_category"] = {
        "id": chosen.get("id"),
        "name": chosen.get("name"),
        "market_cap_usd": to_float(chosen.get("market_cap")),
        "market_cap_change_24h_pct": to_float(chosen.get("market_cap_change_24h")),
        "volume_24h_usd": to_float(chosen.get("volume_24h")),
        "citation": raw.get("categories", {}).get("cite"),
    }
    try:
        markets, cite = client.get(
            "/coins/markets",
            {"vs_currency": "usd", "category": chosen.get("id"),
             "price_change_percentage": "24h,7d", "per_page": "10",
             "order": "market_cap_desc"},
            note="comparable tokens in the same category")
        comparables = []
        changes = []
        for row in markets:
            if row.get("id") == token.get("coingecko_coin_id"):
                continue
            change = to_float(row.get("price_change_percentage_24h_in_currency"))
            if change is not None:
                changes.append(change)
            comparables.append({
                "id": row.get("id"), "symbol": row.get("symbol"), "name": row.get("name"),
                "price_usd": to_float(row.get("current_price")),
                "market_cap_usd": to_float(row.get("market_cap")),
                "change_24h_pct": change,
                "change_7d_pct": to_float(row.get("price_change_percentage_7d_in_currency")),
            })
        changes.sort()
        median = changes[len(changes) // 2] if changes else None
        result["comparables"] = comparables[:5]
        result["comparables_median_change_24h_pct"] = median
        result["comparables_citation"] = cite
    except ApiError as exc:
        gaps.append(f"comparables: {exc} (endpoint {exc.endpoint})")
    return result


def build_why_it_moved(raw, memo):
    price = memo["price"]
    liquidity = memo["liquidity"]
    category = memo["category"]
    change_24h = price.get("change_24h_pct")
    move = price.get("largest_1d_move_7d")
    lines = []
    sharp = change_24h is not None and abs(change_24h) >= 5

    if change_24h is None:
        lines.append("24h price change is not available from CoinGecko for this "
                     "token, so no move explanation can be grounded.")
    elif not sharp and (not move or abs(move["pct"]) < 10):
        lines.append(f"No sharp move detected: the token is {fmt_pct(change_24h)} "
                     "over 24h and its largest daily move in the last 7 days is "
                     f"{fmt_pct(move['pct']) if move else 'not available'}.")
    else:
        direction = "up" if (change_24h or 0) >= 0 else "down"
        lines.append(f"The token moved {direction} {fmt_pct(change_24h)} in 24h"
                     + (f", with its largest daily move of the last 7 days on "
                        f"{move['date']} at {fmt_pct(move['pct'])}." if move else "."))

    if move and move.get("volume_vs_7d_median") is not None:
        ratio = move["volume_vs_7d_median"]
        if ratio >= 2:
            lines.append(f"Volume on the move day was {ratio:.1f}x the 7-day median "
                         "daily volume, so the move came with unusually heavy trading.")
        elif ratio <= 0.5:
            lines.append(f"Volume on the move day was only {ratio:.1f}x the 7-day "
                         "median, so the move happened on thin trading and may "
                         "reflect low liquidity rather than broad demand.")
        else:
            lines.append(f"Volume on the move day was {ratio:.1f}x the 7-day "
                         "median, close to normal for this token.")

    top_pool = liquidity["top_pools"][0] if liquidity["top_pools"] else None
    if top_pool and top_pool.get("buys_24h") is not None and top_pool.get("sells_24h") is not None:
        buys, sells = top_pool["buys_24h"], top_pool["sells_24h"]
        if buys + sells > 0:
            lines.append(f"On the deepest pool ({top_pool['name']}, {top_pool['dex']}), "
                         f"24h flow was {buys} buys vs {sells} sells.")

    new_pools = [p for p in liquidity["top_pools"]
                 if p.get("pool_created_at") and _days_ago(p["pool_created_at"]) <= 7]
    if new_pools:
        for p in new_pools:
            lines.append(f"A pool for this token was created recently: {p['name']} "
                         f"on {p['dex']} at {p['pool_created_at']}, which can "
                         "change where liquidity and price discovery happen.")

    events = raw.get("liquidity_events", {}).get("payload")
    if events:
        items = events.get("data", []) or []
        adds = sum(1 for e in items if "add" in str(e.get("attributes", {}).get("kind", "")).lower())
        removes = sum(1 for e in items if "remove" in str(e.get("attributes", {}).get("kind", "")).lower())
        if items:
            lines.append(f"Recent liquidity events on the deepest pool: {adds} add(s) "
                         f"and {removes} remove(s) among the {len(items)} most "
                         "recent events returned.")

    if category.get("available") and change_24h is not None:
        cat_change = (category.get("primary_category") or {}).get("market_cap_change_24h_pct")
        median = category.get("comparables_median_change_24h_pct")
        ref = median if median is not None else cat_change
        ref_name = "comparable tokens in its category (median)" if median is not None \
            else "its category market cap"
        if ref is not None:
            if (change_24h >= 0) == (ref >= 0) and abs(change_24h - ref) <= 5:
                lines.append(f"The move is in line with {ref_name} at {fmt_pct(ref)} "
                             "over 24h, so it looks category-wide rather than "
                             "token-specific.")
            elif abs(change_24h - ref) > 10:
                lines.append(f"The token moved far more than {ref_name} at "
                             f"{fmt_pct(ref)} over 24h, so the move looks "
                             "token-specific, not a category wave.")
            else:
                lines.append(f"For context, {ref_name} moved {fmt_pct(ref)} over 24h.")

    lines.append("This explanation only uses CoinGecko price, volume, pool and "
                 "category data. It does not use news or social signals, so "
                 "causes outside market data are not covered.")
    return {
        "sharp_move": bool(sharp),
        "explanation": lines,
        "citations": {
            "ohlcv": raw.get("ohlcv_day", {}).get("cite"),
            "pools": raw.get("token_pools", {}).get("cite"),
            "liquidity_events": raw.get("liquidity_events", {}).get("cite"),
            "category": (category.get("primary_category") or {}).get("citation"),
            "comparables": category.get("comparables_citation"),
        },
    }


def _days_ago(iso_ts):
    try:
        dt = datetime.strptime(iso_ts, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return 9999
    return (datetime.now(timezone.utc) - dt).days


def build_risk(memo, raw):
    """Transparent rule-based risk score, 0-100 (higher = riskier)."""
    rules = []
    score = 0

    def add(rule, points, evidence, cite):
        nonlocal score
        score += points
        rules.append({"rule": rule, "points": points, "evidence": evidence,
                      "citation": cite})

    liq = memo["liquidity"]
    reserve = liq.get("total_reserve_usd")
    cite_liq = liq["citations"]["total_reserve"]
    if reserve is None:
        add("Liquidity unknown", 15, "total reserve not returned by CoinGecko", cite_liq)
    elif reserve < 10_000:
        add("Liquidity under $10k", 30, f"total reserve {fmt_usd(reserve)}", cite_liq)
    elif reserve < 50_000:
        add("Liquidity $10k-$50k", 20, f"total reserve {fmt_usd(reserve)}", cite_liq)
    elif reserve < 250_000:
        add("Liquidity $50k-$250k", 10, f"total reserve {fmt_usd(reserve)}", cite_liq)
    else:
        add("Liquidity at least $250k", 0, f"total reserve {fmt_usd(reserve)}", cite_liq)

    ratio = liq.get("volume_to_liquidity_24h")
    if ratio is not None and ratio > 3:
        add("24h volume over 3x liquidity", 5, f"ratio {ratio:.2f}x", cite_liq)
    elif ratio is not None and ratio < 0.01:
        add("24h volume under 1% of liquidity", 5, f"ratio {ratio:.4f}x", cite_liq)

    holders = memo["holders"]
    top10 = holders.get("top_10_pct")
    cite_h = holders["citations"]["distribution"]
    if top10 is None:
        add("Holder concentration unknown", 10, "no distribution data returned", cite_h)
    elif top10 > 50:
        add("Top 10 holders over 50%", 25, f"top 10 hold {top10:.2f}%", cite_h)
    elif top10 > 30:
        add("Top 10 holders 30-50%", 15, f"top 10 hold {top10:.2f}%", cite_h)
    elif top10 > 15:
        add("Top 10 holders 15-30%", 8, f"top 10 hold {top10:.2f}%", cite_h)
    else:
        add("Top 10 holders under 15%", 0, f"top 10 hold {top10:.2f}%", cite_h)

    sec = memo["security"]
    cite_s = sec["citations"]["security"]
    if str(sec.get("mint_authority")).lower() == "yes":
        add("Mint authority active", 15, "mint_authority = yes", cite_s)
    elif str(sec.get("mint_authority")).lower() == "no":
        add("Mint authority renounced", 0, "mint_authority = no", cite_s)
    if str(sec.get("freeze_authority")).lower() == "yes":
        add("Freeze authority active", 10, "freeze_authority = yes", cite_s)
    elif str(sec.get("freeze_authority")).lower() == "no":
        add("Freeze authority renounced", 0, "freeze_authority = no", cite_s)
    honeypot = sec.get("is_honeypot")
    if honeypot is True or str(honeypot).lower() == "true":
        add("Flagged as honeypot", 30, "is_honeypot = true", cite_s)
    elif str(honeypot).lower() == "unknown":
        add("Honeypot status unknown", 5, "is_honeypot = unknown", cite_s)
    dev = sec.get("developer_holding_percentage")
    if dev is not None and dev > 20:
        add("Developer holds over 20%", 10, f"developer holding {dev:.2f}%", cite_s)
    elif dev is not None and dev > 10:
        add("Developer holds 10-20%", 5, f"developer holding {dev:.2f}%", cite_s)
    gt = sec.get("gt_score")
    if gt is None:
        add("GT score unavailable", 5, "gt_score not returned", cite_s)
    elif gt < 40:
        add("GT score under 40", 10, f"gt_score {gt:.1f}", cite_s)
    elif gt < 60:
        add("GT score 40-60", 5, f"gt_score {gt:.1f}", cite_s)

    oldest_days = liq.get("oldest_pool_days")
    if oldest_days is not None:
        evidence = (f"oldest of {liq.get('pools_returned')} returned pools "
                    f"is {oldest_days}d old")
        if oldest_days < 7:
            add("All returned pools under 7 days old", 10, evidence,
                liq["citations"]["pools"])
        elif oldest_days < 30:
            add("Oldest returned pool under 30 days", 5, evidence,
                liq["citations"]["pools"])
        else:
            add("Oldest returned pool at least 30 days", 0, evidence,
                liq["citations"]["pools"])

    score = min(score, 100)
    band = ("Low" if score < 25 else "Moderate" if score < 50
            else "High" if score < 75 else "Very high")
    return {"score": score, "band": band, "scale": "0-100, higher = riskier",
            "rules": rules,
            "note": "Rule-based score over CoinGecko data only. It is a screening "
                    "aid, not financial advice."}


# ---------------------------------------------------------------------------
# Text rendering
# ---------------------------------------------------------------------------

def ref(n):
    return f"[{n}]" if n else ""


def render_text(memo):
    t = memo["token"]
    p = memo["price"]
    liq = memo["liquidity"]
    h = memo["holders"]
    s = memo["security"]
    c = memo["category"]
    w = memo["why_it_moved"]
    r = memo["risk"]
    out = []
    out.append("=" * 72)
    out.append(f"TOKEN DUE-DILIGENCE MEMO: {t.get('name') or 'Unknown'} ({t.get('symbol') or '?'})")
    out.append(f"Solana address: {t['address']}")
    out.append(f"Generated: {memo['generated_at']} | Mode: {memo['mode']}")
    if memo["sample_data"]:
        out.append("*** SAMPLE DATA (mock mode): figures below are bundled "
                   "illustrative data, NOT live market data. ***")
    out.append("=" * 72)

    out.append("\nPRICE")
    out.append(f"  Price: {fmt_usd(p['price_usd'])} {ref(p['citations']['price'])}")
    if p.get("price_cross_check_usd") is not None:
        out.append(f"  Cross-check (simple price): {fmt_usd(p['price_cross_check_usd'])} "
                   f"{ref(p['citations']['cross_check'])}")
    out.append(f"  24h change: {fmt_pct(p['change_24h_pct'])} {ref(p['citations']['change_24h'])}")
    out.append(f"  7d change: {fmt_pct(p['change_7d_pct'])} ({p['change_7d_method']}) "
               f"{ref(p['citations']['ohlcv'])}")
    out.append(f"  24h volume: {fmt_usd(p['volume_24h_usd'])} {ref(p['citations']['price'])}")
    out.append(f"  Market cap: {fmt_usd(p['market_cap_usd'])} | FDV: {fmt_usd(p['fdv_usd'])} "
               f"{ref(p['citations']['price'])}")

    out.append("\nLIQUIDITY")
    out.append(f"  Total reserve (all pools): {fmt_usd(liq['total_reserve_usd'])} "
               f"{ref(liq['citations']['total_reserve'])}")
    for pool in liq["top_pools"]:
        out.append(f"  - {pool['name']} on {pool['dex']}: reserve {fmt_usd(pool['reserve_usd'])}, "
                   f"24h vol {fmt_usd(pool['volume_24h_usd'])}, 24h {fmt_pct(pool['change_24h_pct'])}, "
                   f"buys/sells {pool['buys_24h']}/{pool['sells_24h']}, created {pool['pool_created_at']} "
                   f"{ref(liq['citations']['pools'])}")

    out.append("\nHOLDERS")
    out.append(f"  Holder count: {h['holder_count'] if h['holder_count'] is not None else 'not available'} "
               f"{ref(h['citations']['distribution'])}")
    out.append(f"  Top 10 share: {fmt_share(h['top_10_pct'])} {ref(h['citations']['distribution'])}")
    for holder in h["top_holders"][:5]:
        label = f" ({holder['label']})" if holder.get("label") else ""
        out.append(f"  - #{holder['rank']} {holder['address']}{label}: "
                   f"{fmt_share(holder['percentage'])} ({fmt_usd(holder['value_usd'])}) "
                   f"{ref(h['citations']['top_holders'])}")
    out.append(f"  Note: {h['note']}")

    out.append("\nSECURITY")
    out.append(f"  GT score: {s['gt_score'] if s['gt_score'] is not None else 'not available'} "
               f"| GT verified: {s['gt_verified']} {ref(s['citations']['security'])}")
    out.append(f"  Mint authority: {s['mint_authority']} | Freeze authority: {s['freeze_authority']} "
               f"| Honeypot: {s['is_honeypot']} {ref(s['citations']['security'])}")
    out.append(f"  Developer holding: {fmt_share(s['developer_holding_percentage'])} "
               f"{ref(s['citations']['security'])}")

    out.append("\nCATEGORY CONTEXT")
    if c.get("available"):
        pc = c.get("primary_category") or {}
        out.append(f"  Categories: {', '.join(c.get('coin_categories') or [])} {ref(c.get('citation'))}")
        if pc:
            out.append(f"  Primary category {pc.get('name')}: market cap {fmt_usd(pc.get('market_cap_usd'))}, "
                       f"24h {fmt_pct(pc.get('market_cap_change_24h_pct'))} {ref(pc.get('citation'))}")
        for comp in c.get("comparables", []):
            out.append(f"  - {comp['name']} ({comp['symbol']}): {fmt_usd(comp['price_usd'])}, "
                       f"24h {fmt_pct(comp['change_24h_pct'])}, 7d {fmt_pct(comp['change_7d_pct'])} "
                       f"{ref(c.get('comparables_citation'))}")
    else:
        out.append(f"  Not available: {c.get('reason')}")

    out.append("\nWHY DID IT MOVE?")
    for line in w["explanation"]:
        out.append(f"  {line}")

    out.append("\nRISK SCORE")
    out.append(f"  {r['score']}/100 ({r['band']}) — {r['scale']}")
    for rule in r["rules"]:
        out.append(f"  +{rule['points']:>2}  {rule['rule']}: {rule['evidence']} {ref(rule['citation'])}")
    out.append(f"  {r['note']}")

    if memo["data_gaps"]:
        out.append("\nDATA GAPS (reported, not filled in)")
        for gap in memo["data_gaps"]:
            out.append(f"  - {gap}")

    out.append("\nSOURCES")
    for entry in memo["citations"]:
        out.append(f"  [{entry['n']}] {entry['endpoint']} — fetched {entry['fetched_at']} "
                   f"({entry['mode']}): {entry['note']}")
    out.append(f"\n{ATTRIBUTION}. Not financial advice.")
    return "\n".join(out)


# ---------------------------------------------------------------------------
# Watchlist monitoring and trending scan (the agent acting on its own)
# ---------------------------------------------------------------------------

def run_memo(client, token_input, mode):
    gaps = []
    address, _ = resolve_token(client, token_input, gaps)
    raw, gather_gaps = gather(client, address)
    gaps.extend(gather_gaps)
    return build_memo(client, address, raw, gaps, mode)


def summarize(memo):
    pools = memo["liquidity"]["top_pools"]
    return {
        "address": memo["token"]["address"],
        "symbol": memo["token"]["symbol"],
        "name": memo["token"]["name"],
        "price_usd": memo["price"]["price_usd"],
        "change_24h_pct": memo["price"]["change_24h_pct"],
        "risk_score": memo["risk"]["score"],
        "risk_band": memo["risk"]["band"],
        "sharp_move": memo["why_it_moved"]["sharp_move"],
        "pool_addresses": sorted(p["address"] for p in pools if p.get("address")),
        "generated_at": memo["generated_at"],
    }


def compare_summaries(prev, cur):
    alerts = []
    if prev is None:
        alerts.append(f"first check: risk {cur['risk_score']}/100 ({cur['risk_band']})")
        return alerts
    if cur["risk_band"] != prev["risk_band"]:
        alerts.append(f"risk band changed {prev['risk_band']} -> {cur['risk_band']} "
                      f"({prev['risk_score']} -> {cur['risk_score']})")
    elif abs(cur["risk_score"] - prev["risk_score"]) >= 10:
        alerts.append(f"risk score moved {prev['risk_score']} -> {cur['risk_score']}")
    if prev["price_usd"] and cur["price_usd"]:
        move = (cur["price_usd"] / prev["price_usd"] - 1) * 100
        if abs(move) >= 15:
            alerts.append(f"price moved {move:+.1f}% since last check")
    new_pools = set(cur["pool_addresses"]) - set(prev["pool_addresses"])
    if new_pools:
        alerts.append(f"{len(new_pools)} new pool(s) among the top pools")
    if cur["sharp_move"] and not prev["sharp_move"]:
        alerts.append("sharp move detected in the last 24h")
    return alerts


def run_watchlist(client, watchlist_path, state_path, mode):
    tokens = [line.strip() for line in Path(watchlist_path).read_text(
        encoding="utf-8").splitlines() if line.strip() and not line.startswith("#")]
    state = {}
    if Path(state_path).exists():
        state = json.loads(Path(state_path).read_text(encoding="utf-8"))
    report = {"generated_at": utc_now_iso(), "mode": mode, "tokens": []}
    lines = [f"WATCHLIST REPORT — {report['generated_at']} ({mode})"]
    for token_input in tokens:
        try:
            memo = run_memo(client, token_input, mode)
        except ApiError as exc:
            lines.append(f"\n{token_input}: FAILED — {exc}")
            report["tokens"].append({"input": token_input, "error": str(exc)})
            continue
        cur = summarize(memo)
        alerts = compare_summaries(state.get(cur["address"]), cur)
        state[cur["address"]] = cur
        report["tokens"].append({"input": token_input, "summary": cur,
                                 "alerts": alerts, "memo": memo})
        lines.append(f"\n{cur['name']} ({cur['symbol']}): {fmt_usd(cur['price_usd'])}, "
                     f"24h {fmt_pct(cur['change_24h_pct'])}, "
                     f"risk {cur['risk_score']}/100 ({cur['risk_band']})")
        for alert in alerts:
            lines.append(f"  ALERT: {alert}")
        if not alerts:
            lines.append("  no material change since last check")
    Path(state_path).write_text(json.dumps(state, indent=2), encoding="utf-8")
    lines.append(f"\n{ATTRIBUTION}. Not financial advice.")
    return report, "\n".join(lines)


def run_trending(client, limit, mode):
    payload, cite = client.get(
        f"/onchain/networks/{NETWORK}/trending_pools",
        note="trending Solana pools for autonomous screening")
    seen = []
    for pool in payload.get("data", []):
        base_id = (pool.get("relationships", {}).get("base_token", {})
                   .get("data", {}).get("id", ""))
        if base_id.startswith(NETWORK + "_"):
            address = base_id[len(NETWORK) + 1:]
            if address not in seen:
                seen.append(address)
        if len(seen) >= limit:
            break
    report = {"generated_at": utc_now_iso(), "mode": mode,
              "trending_citation": cite, "screened": []}
    lines = [f"TRENDING SCREEN — {report['generated_at']} ({mode})",
             "Screening the base tokens of Solana's trending pools, "
             "ranked by risk score (lower is safer)."]
    memos = []
    for address in seen:
        try:
            memo = run_memo(client, address, mode)
            memos.append(memo)
        except ApiError as exc:
            lines.append(f"\n{address}: FAILED — {exc}")
    memos.sort(key=lambda m: m["risk"]["score"])
    for memo in memos:
        cur = summarize(memo)
        report["screened"].append({"summary": cur, "memo": memo})
        lines.append(f"\n{cur['name']} ({cur['symbol']}): {fmt_usd(cur['price_usd'])}, "
                     f"24h {fmt_pct(cur['change_24h_pct'])}, "
                     f"risk {cur['risk_score']}/100 ({cur['risk_band']})")
        top_rules = [r for r in memo["risk"]["rules"] if r["points"] > 0][:3]
        for rule in top_rules:
            lines.append(f"  +{rule['points']} {rule['rule']}: {rule['evidence']}")
    lines.append(f"\n{ATTRIBUTION}. Not financial advice.")
    return report, "\n".join(lines)


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main(argv=None):
    parser = argparse.ArgumentParser(description="Solana token due-diligence memo from CoinGecko data")
    parser.add_argument("token", nargs="?",
                        help="Solana token address or ticker symbol")
    parser.add_argument("--mock", action="store_true",
                        help="run on bundled sample data (no API key needed)")
    parser.add_argument("--json", action="store_true", help="print memo as JSON")
    parser.add_argument("--out", help="also write the memo JSON to this path")
    parser.add_argument("--watchlist",
                        help="monitor every token in this file (one per line) "
                             "and alert on material changes since the last run")
    parser.add_argument("--state", default="watch-state.json",
                        help="watchlist state file (default watch-state.json)")
    parser.add_argument("--trending", nargs="?", const=3, type=int, metavar="N",
                        help="screen the base tokens of Solana's trending "
                             "pools (default top 3) and rank them by risk")
    args = parser.parse_args(argv)

    load_dotenv()
    mode = "mock" if args.mock else "live"
    citations = CitationLog(mode)
    if args.mock:
        client = MockClient(citations)
    else:
        api_key = os.environ.get("COINGECKO_API_KEY", "").strip()
        if not api_key and not Path(
                "/opt/muse/skills/custom-connector-setup/bin/dynamic_credentials.py"
        ).exists():
            print("COINGECKO_API_KEY is not set. Set it in the environment or a "
                  "local .env file, or run with --mock.", file=sys.stderr)
            return 2
        client = LiveClient(api_key, citations)

    if args.watchlist:
        report, text = run_watchlist(client, args.watchlist, args.state, mode)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2) if args.json else text)
        return 0

    if args.trending:
        report, text = run_trending(client, args.trending, mode)
        if args.out:
            Path(args.out).write_text(json.dumps(report, indent=2), encoding="utf-8")
        print(json.dumps(report, indent=2) if args.json else text)
        return 0

    if not args.token:
        parser.error("give a token address/ticker, or use --watchlist / --trending")

    try:
        memo = run_memo(client, args.token, mode)
    except ApiError as exc:
        print(f"Could not resolve token: {exc}", file=sys.stderr)
        return 1

    if args.out:
        Path(args.out).write_text(json.dumps(memo, indent=2), encoding="utf-8")
    if args.json:
        print(json.dumps(memo, indent=2))
    else:
        print(render_text(memo))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
