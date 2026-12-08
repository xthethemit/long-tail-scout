#!/usr/bin/env python3
"""
Build the static brief page (docs/index.html) from output/latest.json.

The page is fully pre-rendered HTML — no build step and no JavaScript is
needed at serve time, so it can be hosted as-is on GitHub Pages. It also
copies the raw run record to docs/latest.json so every figure on the page
can be traced to the machine-readable source.

Usage:
    python3 build_page.py [--data output/latest.json] [--outdir docs]
"""

import argparse
import html
import json
import re
import shutil
from datetime import datetime, timezone, timedelta
from pathlib import Path

REPO_URL = "https://github.com/xthethemit/long-tail-scout"
CG_URL = "https://www.coingecko.com/en/api"

# Strip bidi/control characters from display names (some pool names carry
# them); the underlying addresses and links are unaffected.
_CTRL = re.compile(r"[\u200b-\u200f\u202a-\u202e\u2060-\u2064\ufeff]")


def clean(text) -> str:
    if text is None:
        return "—"
    return html.escape(_CTRL.sub("", str(text)))


def money(value) -> str:
    try:
        return f"${float(value):,.0f}"
    except (TypeError, ValueError):
        return "—"


def pct(value) -> str:
    return f"{value}%" if isinstance(value, (int, float)) else "not yet indexed"


def num(value) -> str:
    return str(value) if value is not None else "not yet indexed"


def build(run: dict) -> str:
    run_utc = datetime.fromisoformat(run["run_at"])
    run_wib = run_utc.astimezone(timezone(timedelta(hours=7)))
    shortlist = run["shortlist"]
    rejected = run["rejected"]

    cards = []
    for i, c in enumerate(shortlist, 1):
        m = c["metrics"]
        age = m["pool_age_minutes"]
        age_txt = f"{age:.0f} min" if isinstance(age, (int, float)) else "—"
        if c["reasons"]:
            notes = "".join(f"<li>{clean(r)}</li>" for r in c["reasons"])
            notes_block = f'<ul class="notes">{notes}</ul>'
        else:
            notes_block = '<p class="clean">Risk notes: none — clean pass on all five rules.</p>'
        cards.append(f"""
    <article class="card">
      <header>
        <span class="rank">#{i}</span>
        <h3>{clean(c['pool_name'])}</h3>
        <span class="score">{c['score']}/100</span>
      </header>
      <div class="grid">
        <div><span>Reserve</span><strong>{money(m['reserve_in_usd'])}</strong></div>
        <div><span>FDV</span><strong>{money(m['fdv_usd'])}</strong></div>
        <div><span>Pool age</span><strong>{age_txt}</strong></div>
        <div><span>24h volume</span><strong>{money(m['volume_usd_h24'])}</strong></div>
        <div><span>Txns (1h)</span><strong>{num(m['txns_h1'])} ({num(m['buys_h1'])} buys / {num(m['sells_h1'])} sells)</strong></div>
        <div><span>Unique traders (1h)</span><strong>{num(m['unique_traders_h1'])}</strong></div>
        <div><span>Mint authority</span><strong>{clean(m['mint_authority'])}</strong></div>
        <div><span>Freeze authority</span><strong>{clean(m['freeze_authority'])}</strong></div>
        <div><span>Holders</span><strong>{num(m['holders_count'])}</strong></div>
        <div><span>Top-10 share</span><strong>{pct(m['top10_holder_pct'])}</strong></div>
      </div>
      {notes_block}
      <p class="src">Source: <a href="{html.escape(c['sources']['pool'])}">GeckoTerminal pool page</a>
      · Token: <code>{clean(c['base_token_address'])}</code></p>
    </article>""")

    if not cards:
        cards.append('<p class="clean"><strong>No pool passed the risk rules in this run.</strong> '
                     'That is a valid result: the rules are deliberately strict.</p>')

    rows = []
    for c in rejected:
        rows.append(
            f"<tr><td>{clean(c['pool_name'])}</td><td>{c['score']}</td>"
            f"<td>{clean(c['rejection_reason'])}</td></tr>"
        )

    rules_rows = "".join(
        f"<tr><td><code>{html.escape(k)}</code></td><td>{v:+d}</td></tr>"
        for k, v in run["rules"].items()
    )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Long Tail Scout — Solana New-Pool Brief</title>
<style>
  :root {{ color-scheme: light dark; }}
  body {{ font-family: system-ui, -apple-system, "Segoe UI", sans-serif; margin: 0;
         line-height: 1.5; background: #0b0e13; color: #e8ecf1; }}
  main {{ max-width: 880px; margin: 0 auto; padding: 24px 16px 48px; }}
  a {{ color: #7cc4ff; }}
  h1 {{ font-size: 1.7rem; margin: 0 0 4px; }}
  h2 {{ margin-top: 36px; font-size: 1.25rem; }}
  .sub {{ color: #9aa7b5; margin: 0 0 8px; }}
  .meta {{ background: #141a22; border: 1px solid #26313f; border-radius: 10px;
          padding: 12px 16px; margin: 16px 0; }}
  .card {{ background: #12161d; border: 1px solid #26313f; border-radius: 12px;
          padding: 16px 18px; margin: 14px 0; }}
  .card header {{ display: flex; align-items: baseline; gap: 10px; flex-wrap: wrap; }}
  .card h3 {{ margin: 0; font-size: 1.15rem; }}
  .rank {{ color: #9aa7b5; font-weight: 600; }}
  .score {{ margin-left: auto; background: #14532d; color: #b7f4c7;
           padding: 2px 10px; border-radius: 999px; font-weight: 700; }}
  .grid {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(180px, 1fr));
          gap: 8px 18px; margin: 12px 0; }}
  .grid span {{ display: block; color: #9aa7b5; font-size: .8rem; text-transform: uppercase;
               letter-spacing: .04em; }}
  .notes li {{ margin: 2px 0; }}
  .clean {{ color: #b7f4c7; }}
  .src {{ color: #9aa7b5; font-size: .9rem; overflow-wrap: anywhere; }}
  table {{ border-collapse: collapse; width: 100%; font-size: .92rem; }}
  th, td {{ border-bottom: 1px solid #26313f; text-align: left; padding: 6px 8px;
           vertical-align: top; }}
  footer {{ margin-top: 40px; color: #9aa7b5; font-size: .9rem;
           border-top: 1px solid #26313f; padding-top: 14px; }}
  code {{ overflow-wrap: anywhere; }}
</style>
</head>
<body>
<main>
  <h1>Long Tail Scout — Daily Brief</h1>
  <p class="sub">An autonomous agent that scans brand-new <strong>Solana</strong> liquidity
  pools, applies five written risk rules, and publishes the survivors — every figure
  traceable to its source.</p>
  <p class="sub">Data: <a href="{CG_URL}">CoinGecko API</a> ·
  Code: <a href="{REPO_URL}">github.com/xthethemit/long-tail-scout</a></p>

  <div class="meta">
    <strong>Latest run:</strong> {run_utc.strftime('%Y-%m-%d %H:%M UTC')}
    ({run_wib.strftime('%Y-%m-%d %H:%M WIB')}) · Network: Solana ·
    Pools scanned: {run['pools_scanned']} · Shortlisted: {len(shortlist)} ·
    Rejected: {len(rejected)}<br>
    Raw run record: <a href="latest.json">latest.json</a> — every number below appears in it.
  </div>

  <h2>Shortlist</h2>
  {''.join(cards)}

  <h2>Rejected pools ({len(rejected)})</h2>
  <p class="sub">Rejected mechanically by the hard floors (reserve &lt; $5,000, or final
  score &lt; 40). Data: CoinGecko API.</p>
  <table>
    <tr><th>Pool</th><th>Score</th><th>Rejection reason</th></tr>
    {''.join(rows)}
  </table>

  <h2>The risk rules</h2>
  <p class="sub">Every pool starts at 100 points; rules deduct points and record a reason.
  Hard floors: reserve below ${run['hard_floors']['min_reserve_usd']:,} or a final score
  below {run['hard_floors']['score_floor']} reject a pool outright. Full definitions are in
  <a href="{REPO_URL}#the-risk-rules">the README</a>.</p>
  <table>
    <tr><th>Rule</th><th>Points</th></tr>
    {rules_rows}
  </table>

  <footer>
    Data: <a href="{CG_URL}">CoinGecko API</a> (Onchain API — Solana new pools + token info).
    Risk rules are fixed and documented in the repository. This page is generated from the
    engine's latest run record by <code>build_page.py</code>. Research tooling, not
    financial advice.
  </footer>
</main>
</body>
</html>
"""


def main() -> int:
    parser = argparse.ArgumentParser(description="Build the static brief page")
    parser.add_argument("--data", default=str(Path(__file__).parent / "output" / "latest.json"))
    parser.add_argument("--outdir", default=str(Path(__file__).parent / "docs"))
    args = parser.parse_args()

    run = json.loads(Path(args.data).read_text())
    outdir = Path(args.outdir)
    outdir.mkdir(parents=True, exist_ok=True)
    (outdir / "index.html").write_text(build(run))
    shutil.copyfile(args.data, outdir / "latest.json")
    print(f"wrote {outdir / 'index.html'} and {outdir / 'latest.json'} "
          f"({len(run['shortlist'])} shortlisted, {len(run['rejected'])} rejected)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
