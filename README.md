# Long Tail Scout

An autonomous scout agent for **brand-new Solana liquidity pools**. It pulls the
newest pools from the CoinGecko Onchain API, enriches each base token, applies a
fixed written set of risk rules, and publishes a ranked shortlist plus a daily
brief in which **every figure is traceable to its source**.

New Solana pools are where the long tail lives — and where most of the traps
are: mintable supply, one-wallet holder concentration, dust liquidity, and
one-sided flow. This agent throws out the obvious risks mechanically, so a
human only reviews pools that survived all five rules.

Built for the **Long Tail Hackathon** (Superteam × CoinGecko), **AI Agents**
track. The project was designed and built during the hackathon (December 2026).

## Quickstart

```bash
git clone https://github.com/xthethemit/long-tail-scout.git
cd long-tail-scout
pip install -r requirements.txt

cp .env.example .env        # then put your CoinGecko API key in .env
# or: export COINGECKO_API_KEY=<your key>

python3 scout.py            # scans 2 pages (40 pools), writes output/
```

Outputs land in `output/`:

- `shortlist-<timestamp>.json` — full run record: every pool scanned, its
  metrics, flags, reasons, and scores (rejected pools included, with the
  reason they were rejected).
- `brief-<timestamp>.md` — the human-readable daily brief.
- `latest.json` / `latest-brief.md` — the most recent run, stable filenames.

Options: `--pages N` (20 pools per page), `--top N` (shortlist size),
`--outdir PATH`.

## The risk rules

Every pool starts at 100 points. Rules are fixed in `scout.py` (`RULES`) and
applied uniformly — the agent has no discretion and no per-token exceptions.

| # | Rule | Effect |
|---|------|--------|
| — | Reserve below $5,000 | **hard reject** (too thin to exit) |
| 1 | Mint authority still live | −35 |
| 2 | Reserve < $25k / < $100k | −25 / −10 |
| 3 | Top-10 holders > 60% / > 40% of supply | −30 / −15 (fallback: < 50 holders indexed, −10) |
| 4 | Pool age < 10 min / < 60 min | −15 / −5 |
| 5 | < 20 transactions in the last hour | −20 |
| 5 | One-sided flow (≥20 txns, < 10% sells) | −10 |
| — | Final score below 40 | **hard reject** |

Each shortlisted entry in the brief carries its risk notes with the actual
numbers, so a reader can re-derive the score by hand.

## How CoinGecko API is used

The CoinGecko API is the data engine of the product — every number the agent
publishes comes from it:

- `GET /onchain/networks/solana/new_pools` — the discovery feed: the newest
  Solana pools, with reserve, FDV, pool creation time, transaction counts and
  volumes per window (m5–h24).
- `GET /onchain/networks/solana/tokens/{address}/info` — per-token enrichment:
  mint and freeze authority, holder count and top-10 distribution percentage,
  and GeckoTerminal score. These fields drive rules 1 and 3, which cannot be
  computed from pool data alone.

Attribution: Data: [CoinGecko API](https://www.coingecko.com/en/api). Every
brief repeats this attribution and links each pool to its GeckoTerminal page.

## How Solana is used

Solana is the chain under observation, end to end:

- The discovery feed is scoped to the **Solana network** on the Onchain API;
  every pool, token mint, and liquidity figure is Solana onchain data
  (DEX pools such as Raydium/Pump.fun-style launches, SOL-quoted pairs).
- The risk rules are Solana-specific in substance: SPL **mint authority**
  status decides whether new supply can be printed, and holder distribution
  is measured over Solana token accounts.
- Each brief entry links to the live Solana pool so any figure can be checked
  against the chain-facing source.

## Status & roadmap

- **Phase 1 (done):** filter engine — live fetch, enrichment, five written
  risk rules, ranked shortlist + brief output.
- **Phase 2:** public brief page (GitHub Pages) rendering the latest run.
- **Phase 3:** demo video (≤ 3 min) and submission packaging.

## Notes

- The API key is read from the `COINGECKO_API_KEY` environment variable (or a
  local key file outside the repo for development). It is never printed or
  written to any output. **Never commit a real key.**
- This is research tooling, not financial advice. A clean pass means a pool
  survived five mechanical risk checks — nothing more.
