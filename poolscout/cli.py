"""Command-line interface.

Usage:
    python -m poolscout run --once
    python -m poolscout run --loop --interval 300

One scan = fetch new Solana pools -> parse -> score -> shortlist above the
threshold -> enrich the top few with token info (GT score + decimals) ->
prepare a paper trade ticket for each shortlisted pool via the Jupiter
quote API (preparation only — nothing is ever signed or executed) ->
build reasoning alerts -> deliver them (Telegram if configured, else
stdout dry-run).
"""

from __future__ import annotations

import argparse
import sys
import time
from dataclasses import replace
from datetime import datetime, timezone

from .client import ApiError, CoinGeckoClient
from .config import Config, load_config
from .jupiter import JupiterClient
from .models import parse_pools, utcnow
from .notify import deliver_alerts
from .reasoning import build_alert
from .scoring import score_pool


def run_scan(
    client: CoinGeckoClient,
    config: Config,
    *,
    threshold: float,
    dry_run: bool,
    already_alerted: set[str] | None = None,
) -> list[str]:
    """Run one scan. Returns the pool addresses that were alerted."""
    now = utcnow()
    payload = client.fetch_new_pools(pages=config.pages)
    pools = parse_pools(payload)

    # De-duplicate (a pool can repeat across pages) and score everything.
    by_address: dict[str, object] = {}
    for pool in pools:
        by_address.setdefault(pool.pool_address, pool)
    scored = [(pool, score_pool(pool, now)) for pool in by_address.values()]
    scored.sort(key=lambda pair: pair[1].total, reverse=True)

    shortlist = [
        (pool, score)
        for pool, score in scored
        if score.total >= threshold
        and (already_alerted is None or pool.pool_address not in already_alerted)
    ]

    # Enrich only the top of the shortlist with token info (GT score +
    # decimals; an extra API call per pool, so it is capped) and re-derive
    # risks afterwards.
    for pool, score in shortlist[: config.enrich_limit]:
        info = client.fetch_token_info(pool.base_token_address)
        if info is not None:
            if info.gt_score is not None:
                pool.gt_score = info.gt_score
            if info.decimals is not None:
                pool.decimals = info.decimals
            refreshed = score_pool(pool, now)
            score.risks = refreshed.risks

    print(
        f"[{now.strftime('%Y-%m-%d %H:%M:%S UTC')}] Scanned {len(scored)} new "
        f"Solana pools via {config.api_label}; {len(shortlist)} at or above "
        f"the {threshold:.0f}-point threshold."
    )
    for pool, score in scored[:10]:
        marker = "*" if score.total >= threshold else " "
        print(
            f"  {marker} {score.total:5.1f}  {pool.base_token_symbol:<12} "
            f"liq={pool.reserve_in_usd or 0:>10,.0f}  "
            f"vol24={pool.volume_h24 or 0:>10,.0f}  {pool.pool_address}"
        )

    # Action layer (v2): prepare a paper trade ticket for every shortlisted
    # pool. Jupiter quotes only — nothing is signed or executed, ever.
    jupiter = JupiterClient(config)
    tickets = {
        pool.pool_address: jupiter.get_quote(
            pool.base_token_address, decimals=pool.decimals
        )
        for pool, _ in shortlist
    }

    messages = [
        build_alert(pool, score, now, config.api_label, ticket=tickets[pool.pool_address])
        for pool, score in shortlist
    ]
    delivered = deliver_alerts(messages, config, force_dry_run=dry_run)
    if messages:
        mode = "sent to Telegram" if (config.telegram_enabled and not dry_run) else "printed (dry-run)"
        print(f"Delivered {delivered} alert(s): {mode}.")
    return [pool.pool_address for pool, _ in shortlist]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        prog="poolscout",
        description="PoolScout — Solana new-pool screening agent (CoinGecko data).",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="Run scans of new Solana pools.")
    mode = run.add_mutually_exclusive_group(required=True)
    mode.add_argument("--once", action="store_true", help="Run a single scan and exit.")
    mode.add_argument("--loop", action="store_true", help="Scan repeatedly.")
    run.add_argument(
        "--interval",
        type=int,
        default=300,
        help="Seconds between scans in --loop mode (default: 300).",
    )
    run.add_argument(
        "--threshold",
        type=float,
        default=None,
        help="Score threshold for alerts (default: POOLSCOUT_SCORE_THRESHOLD or 55).",
    )
    run.add_argument(
        "--pages",
        type=int,
        default=None,
        help="Pages of /new_pools to fetch per scan, 20 pools each (default: 1).",
    )
    run.add_argument(
        "--paper-sol",
        type=float,
        default=None,
        help="Paper SOL amount each trade ticket is prepared for "
        "(default: POOLSCOUT_PAPER_TRADE_SOL or 0.1). Preparation only.",
    )
    run.add_argument(
        "--slippage-bps",
        type=int,
        default=None,
        help="Slippage setting for quote requests, in bps (default: "
        "POOLSCOUT_SLIPPAGE_BPS or 100).",
    )
    run.add_argument(
        "--dry-run",
        action="store_true",
        help="Print alerts to stdout even if Telegram is configured.",
    )
    args = parser.parse_args(argv)

    config = load_config()
    overrides: dict[str, object] = {}
    if args.threshold is not None:
        overrides["score_threshold"] = args.threshold
    if args.pages is not None:
        overrides["pages"] = args.pages
    if args.paper_sol is not None:
        overrides["paper_trade_lamports"] = max(1, round(args.paper_sol * 1_000_000_000))
    if args.slippage_bps is not None:
        overrides["slippage_bps"] = args.slippage_bps
    if overrides:
        config = replace(config, **overrides)

    client = CoinGeckoClient(config)
    threshold = config.score_threshold

    if args.once:
        try:
            run_scan(client, config, threshold=threshold, dry_run=args.dry_run)
        except ApiError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 1
        return 0

    # --loop: keep a memory of alerted pools so a pool is only alerted once.
    alerted: set[str] = set()
    print(f"PoolScout loop started (interval {args.interval}s, threshold {threshold:.0f}). Ctrl+C to stop.")
    try:
        while True:
            try:
                alerted.update(
                    run_scan(
                        client,
                        config,
                        threshold=threshold,
                        dry_run=args.dry_run,
                        already_alerted=alerted,
                    )
                )
            except ApiError as exc:
                print(f"warning: scan failed, will retry next cycle: {exc}", file=sys.stderr)
            time.sleep(max(10, args.interval))
    except KeyboardInterrupt:
        print("\nPoolScout loop stopped.")
        return 0
