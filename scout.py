#!/usr/bin/env python3
"""
Long Tail Scout — a Solana new-pool filter engine.

Fetches brand-new Solana liquidity pools from the CoinGecko (Pro) Onchain API,
enriches each base token with token-info data, applies a written set of risk
rules, and publishes a ranked shortlist (JSON) plus a human-readable brief
(Markdown) in which every figure is traceable to its source.

The API key is read from the COINGECKO_API_KEY environment variable. For local
development only, if the variable is unset the engine falls back to a key file:
the path in COINGECKO_KEY_FILE, or ../coingecko.key relative to this file.
The key is never printed, logged, or written to any output file.

Usage:
    python3 scout.py [--pages 2] [--top 10] [--outdir output]

Data: CoinGecko API (https://www.coingecko.com/en/api)
"""

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

BASE_URL = "https://pro-api.coingecko.com/api/v3"
NETWORK = "solana"

# ---------------------------------------------------------------------------
# Risk rules (written, fixed, and applied uniformly to every pool).
# A pool starts at 100 points; each rule deducts points and records a reason.
# Hard rejects remove a pool from the shortlist regardless of score.
# ---------------------------------------------------------------------------
MIN_RESERVE_USD = 5_000          # hard reject: too thin to exit a position
SCORE_FLOOR = 40                 # hard reject: below this, risk dominates

RULES = {
    # 1. Mint authority still live -> the issuer can print new supply at will.
    "mint_authority_live": -35,
    # 2. Thin liquidity (reserve_in_usd bands).
    "liquidity_under_25k": -25,
    "liquidity_under_100k": -10,
    # 3. Holder concentration (top-10 wallets' share of supply).
    "top10_over_60pct": -30,
    "top10_over_40pct": -15,
    "very_few_holders": -10,     # fallback proxy when distribution is unindexed
    # 4. Pool age: brand-new pools are unproven by definition.
    "age_under_10min": -15,
    "age_under_60min": -5,
    # 5. Transaction activity in the last hour.
    "h1_txns_under_20": -20,
    "h1_one_sided_flow": -10,    # >=20 txns but <10% sells: exit unproven
}


def load_api_key() -> str:
    key = os.environ.get("COINGECKO_API_KEY", "").strip()
    if key:
        return key
    key_file = os.environ.get("COINGECKO_KEY_FILE")
    candidates = [Path(key_file)] if key_file else []
    candidates.append(Path(__file__).resolve().parent.parent / "coingecko.key")
    for path in candidates:
        if path and path.is_file():
            return path.read_text().strip()
    sys.exit("error: COINGECKO_API_KEY is not set and no key file was found.")


class CoinGecko:
    def __init__(self, api_key: str):
        self.session = requests.Session()
        self.session.headers.update({
            "x-cg-pro-api-key": api_key,
            "accept": "application/json",
        })

    def get(self, path: str, params: dict | None = None) -> dict:
        resp = self.session.get(f"{BASE_URL}{path}", params=params, timeout=30)
        resp.raise_for_status()
        return resp.json()

    def new_pools(self, page: int) -> tuple[list[dict], dict[str, dict]]:
        data = self.get(
            f"/onchain/networks/{NETWORK}/new_pools",
            params={"include": "base_token,quote_token,dex", "page": page},
        )
        included = {item["id"]: item for item in data.get("included", [])}
        return data.get("data", []), included

    def token_info(self, address: str) -> dict:
        data = self.get(f"/onchain/networks/{NETWORK}/tokens/{address}/info")
        return data.get("data", {}).get("attributes", {})


def parse_ts(value: str | None) -> datetime | None:
    if not value:
        return None
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def evaluate(pool: dict, info: dict | None, now: datetime) -> dict:
    """Apply the written risk rules to one pool. Returns a candidate record."""
    attrs = pool["attributes"]
    reserve = float(attrs.get("reserve_in_usd") or 0)
    created = parse_ts(attrs.get("pool_created_at"))
    age_min = (now - created).total_seconds() / 60 if created else None
    tx = attrs.get("transactions", {}) or {}
    h1 = tx.get("h1", {}) or {}
    h1_txns = (h1.get("buys") or 0) + (h1.get("sells") or 0)
    h1_sells = h1.get("sells") or 0

    score = 100
    flags: list[str] = []
    reasons: list[str] = []
    rejected = None

    def deduct(rule: str, reason: str):
        nonlocal score
        score += RULES[rule]
        flags.append(rule)
        reasons.append(f"{reason} ({RULES[rule]:+d})")

    # Rule 2 (hard part first): absolute liquidity floor.
    if reserve < MIN_RESERVE_USD:
        rejected = (f"reserve ${reserve:,.0f} is below the ${MIN_RESERVE_USD:,} "
                    f"minimum — too thin to exit")

    # Rule 1: mint authority.
    mint_authority = (info or {}).get("mint_authority")
    if mint_authority and mint_authority != "no":
        deduct("mint_authority_live",
               "mint authority is still live — issuer can mint new supply")

    # Rule 2 (bands).
    if reserve < 25_000:
        deduct("liquidity_under_25k", f"thin liquidity: reserve ${reserve:,.0f}")
    elif reserve < 100_000:
        deduct("liquidity_under_100k", f"modest liquidity: reserve ${reserve:,.0f}")

    # Rule 3: holder concentration.
    holders = (info or {}).get("holders") or {}
    dist = holders.get("distribution_percentage") or {}
    # The API reports distribution values as percentage strings ("41.5797").
    try:
        top10 = float(dist.get("top_10"))
    except (TypeError, ValueError):
        top10 = None
    if top10 is not None:
        if top10 > 60:
            deduct("top10_over_60pct", f"top-10 holders control {top10:.1f}% of supply")
        elif top10 > 40:
            deduct("top10_over_40pct", f"top-10 holders control {top10:.1f}% of supply")
    elif isinstance(holders.get("count"), int) and holders["count"] < 50:
        deduct("very_few_holders",
               f"only {holders['count']} holders indexed so far")

    # Rule 4: pool age.
    if age_min is not None:
        if age_min < 10:
            deduct("age_under_10min", f"pool is only {age_min:.0f} minutes old")
        elif age_min < 60:
            deduct("age_under_60min", f"pool is only {age_min:.0f} minutes old")

    # Rule 5: transaction activity.
    if h1_txns < 20:
        deduct("h1_txns_under_20", f"only {h1_txns} transactions in the last hour")
    elif h1_sells / h1_txns < 0.10:
        deduct("h1_one_sided_flow",
               f"one-sided flow: {h1_sells} sells vs {h1_txns - h1_sells} buys in the last hour")

    if rejected is None and score < SCORE_FLOOR:
        rejected = f"score {score} is below the {SCORE_FLOOR}-point floor"

    base_rel = pool.get("relationships", {}).get("base_token", {}).get("data", {})
    base_id = base_rel.get("id", "")
    base_address = base_id.split("_", 1)[1] if "_" in base_id else base_id

    return {
        "pool_address": attrs.get("address"),
        "pool_name": attrs.get("name"),
        "base_token_address": base_address,
        "base_token_symbol": (info or {}).get("symbol"),
        "score": score,
        "status": "rejected" if rejected else "shortlisted",
        "rejection_reason": rejected,
        "flags": flags,
        "reasons": reasons,
        "metrics": {
            "reserve_in_usd": reserve,
            "fdv_usd": attrs.get("fdv_usd"),
            "pool_created_at": attrs.get("pool_created_at"),
            "pool_age_minutes": round(age_min, 1) if age_min is not None else None,
            "volume_usd_h24": (attrs.get("volume_usd") or {}).get("h24"),
            "txns_h1": h1_txns,
            "buys_h1": h1.get("buys"),
            "sells_h1": h1_sells,
            "unique_traders_h1": h1.get("unique_traders"),
            "mint_authority": mint_authority,
            "freeze_authority": (info or {}).get("freeze_authority"),
            "holders_count": holders.get("count"),
            "top10_holder_pct": round(top10, 2) if isinstance(top10, (int, float)) else None,
            "gt_score": (info or {}).get("gt_score"),
        },
        "sources": {
            "pool": f"https://www.geckoterminal.com/solana/pools/{attrs.get('address')}",
            "token_info": f"{BASE_URL}/onchain/networks/solana/tokens/{base_address}/info",
        },
    }


def render_brief(run: dict) -> str:
    lines = [
        "# Long Tail Scout — Daily Brief",
        "",
        f"_Run: {run['run_at']} · Network: Solana · "
        f"Pools scanned: {run['pools_scanned']} · "
        f"Shortlisted: {len(run['shortlist'])} · Rejected: {len(run['rejected'])}_",
        "",
        "Every figure below comes from the CoinGecko Onchain API at run time; "
        "each entry links to its source pool page.",
        "",
    ]
    if not run["shortlist"]:
        lines += ["**No pool passed the risk rules in this run.** "
                  "That is a valid result: the rules are deliberately strict.", ""]
    for i, c in enumerate(run["shortlist"], 1):
        m = c["metrics"]
        lines += [
            f"## {i}. {c['pool_name']} — score {c['score']}/100",
            "",
            f"- Reserve: ${m['reserve_in_usd']:,.0f} · FDV: ${float(m['fdv_usd'] or 0):,.0f} · "
            f"Pool age: {m['pool_age_minutes']:.0f} min · 24h volume: ${float(m['volume_usd_h24'] or 0):,.0f}",
            f"- Activity (1h): {m['txns_h1']} txns ({m['buys_h1']} buys / {m['sells_h1']} sells, "
            f"{m['unique_traders_h1']} unique traders)",
            f"- Mint authority: {m['mint_authority']} · Freeze authority: {m['freeze_authority']} · "
            f"Holders: {m['holders_count'] if m['holders_count'] is not None else 'not yet indexed'} · "
            f"Top-10 share: {str(m['top10_holder_pct']) + '%' if m['top10_holder_pct'] is not None else 'not yet indexed'}",
            f"- Source: {c['sources']['pool']}",
        ]
        if c["reasons"]:
            lines.append("- Risk notes: " + "; ".join(c["reasons"]))
        else:
            lines.append("- Risk notes: none — clean pass on all five rules")
        lines.append("")
    lines += [
        "---",
        "Data: CoinGecko API — https://www.coingecko.com/en/api · "
        "Risk rules are fixed and documented in `scout.py` (RULES) and the README. "
        "This brief is research tooling, not financial advice.",
        "",
    ]
    return "\n".join(lines)


def main() -> int:
    parser = argparse.ArgumentParser(description="Long Tail Scout filter engine")
    parser.add_argument("--pages", type=int, default=2,
                        help="pages of new_pools to scan (20 pools per page)")
    parser.add_argument("--top", type=int, default=10,
                        help="max entries in the shortlist")
    parser.add_argument("--outdir", default=str(Path(__file__).parent / "output"))
    args = parser.parse_args()

    cg = CoinGecko(load_api_key())
    now = datetime.now(timezone.utc)

    pools: dict[str, dict] = {}
    included: dict[str, dict] = {}
    for page in range(1, args.pages + 1):
        batch, inc = cg.new_pools(page)
        included.update(inc)
        for pool in batch:
            pools[pool["attributes"]["address"]] = pool
        time.sleep(0.2)

    info_cache: dict[str, dict | None] = {}
    candidates = []
    for pool in pools.values():
        rel = pool.get("relationships", {}).get("base_token", {}).get("data", {})
        base_id = rel.get("id", "")
        base_address = base_id.split("_", 1)[1] if "_" in base_id else base_id
        if base_address not in info_cache:
            try:
                info_cache[base_address] = cg.token_info(base_address)
            except requests.HTTPError:
                info_cache[base_address] = None
            time.sleep(0.15)
        candidates.append(evaluate(pool, info_cache[base_address], now))

    shortlist = sorted(
        (c for c in candidates if c["status"] == "shortlisted"),
        key=lambda c: c["score"], reverse=True,
    )[: args.top]
    rejected = [c for c in candidates if c["status"] == "rejected"]

    run = {
        "run_at": now.isoformat(),
        "network": NETWORK,
        "pools_scanned": len(candidates),
        "shortlist": shortlist,
        "rejected": rejected,
        "rules": RULES,
        "hard_floors": {"min_reserve_usd": MIN_RESERVE_USD, "score_floor": SCORE_FLOOR},
        "attribution": "Data: CoinGecko API (https://www.coingecko.com/en/api)",
    }

    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    stamp = now.strftime("%Y%m%d-%H%M%S")
    (outdir / f"shortlist-{stamp}.json").write_text(json.dumps(run, indent=2))
    (outdir / f"brief-{stamp}.md").write_text(render_brief(run))
    (outdir / "latest.json").write_text(json.dumps(run, indent=2))
    (outdir / "latest-brief.md").write_text(render_brief(run))

    print(f"scanned {len(candidates)} pools · shortlisted {len(shortlist)} · "
          f"rejected {len(rejected)}")
    for c in shortlist:
        print(f"  {c['score']:>3}/100  {c['pool_name']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
