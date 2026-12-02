"""Transparent scoring model for new Solana pools (0-100 points).

Five components, each computed ONLY from CoinGecko API response fields.
The bands below are the whole model — no hidden weights, no ML. They are
also documented in README.md; keep the two in sync.

+------------------+--------+------------------------------------------------+
| Component        | Max    | Source fields                                  |
+==================+========+================================================+
| Liquidity depth  | 30     | reserve_in_usd (log scale, $500 .. $250k)      |
| Turnover         | 25     | volume_usd.h24 / reserve_in_usd (bands)        |
| Buy/sell balance | 20     | transactions.h24 buys vs sells (bands)         |
| Age window       | 15     | pool_created_at vs now (bands)                 |
| FDV sanity       | 10     | fdv_usd (bands; null scores low, not zero)     |
+------------------+--------+------------------------------------------------+

Design intent: reward pools that are new but already have real, two-sided
trading and enough liquidity to trade against; penalise dust pools, one-sided
dumps, extreme churn (possible wash trading), stale "new" pools, and pools
whose FDV is missing or absurd for their age.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime

from .models import Pool

MAX_LIQUIDITY = 30.0
MAX_TURNOVER = 25.0
MAX_BALANCE = 20.0
MAX_AGE = 15.0
MAX_FDV = 10.0
MAX_TOTAL = MAX_LIQUIDITY + MAX_TURNOVER + MAX_BALANCE + MAX_AGE + MAX_FDV


@dataclass
class Score:
    total: float
    liquidity: float
    turnover: float
    balance: float
    age: float
    fdv: float
    # Human-readable risk notes, each derived from an actual API field.
    risks: list[str] = field(default_factory=list)


def _liquidity_points(reserve_in_usd: float | None) -> float:
    if not reserve_in_usd or reserve_in_usd <= 500:
        return 0.0
    if reserve_in_usd >= 250_000:
        return MAX_LIQUIDITY
    fraction = math.log10(reserve_in_usd / 500) / math.log10(250_000 / 500)
    return round(MAX_LIQUIDITY * fraction, 1)


def _turnover_points(volume_h24: float | None, reserve_in_usd: float | None) -> float:
    if not volume_h24 or not reserve_in_usd:
        return 0.0
    ratio = volume_h24 / reserve_in_usd
    if ratio < 0.05:
        return 2.0  # effectively dead
    if ratio < 0.3:
        return 10.0
    if ratio < 1.0:
        return 18.0
    if ratio <= 5.0:
        return MAX_TURNOVER  # healthy two-way churn
    if ratio <= 15.0:
        return 18.0  # very hot; possible wash trading
    return 8.0  # extreme churn for the liquidity available


def _balance_points(buys: int, sells: int) -> float:
    total = buys + sells
    if total < 10:
        return 3.0  # too few transactions to judge balance
    share = buys / total
    if 0.50 <= share <= 0.70:
        return MAX_BALANCE
    if 0.40 <= share < 0.50 or 0.70 < share <= 0.80:
        return 14.0
    if 0.30 <= share < 0.40 or 0.80 < share <= 0.90:
        return 8.0
    return 3.0  # one-sided: dump or pure buy pressure


def _age_points(age_seconds: float | None) -> float:
    if age_seconds is None:
        return 0.0
    minutes = age_seconds / 60
    if minutes < 2:
        return 2.0  # no track record at all yet
    if minutes < 10:
        return 6.0
    if minutes < 60:
        return 12.0
    if minutes <= 6 * 60:
        return MAX_AGE  # sweet spot: new, but survived its first hour
    if minutes <= 24 * 60:
        return 12.0
    if minutes <= 48 * 60:
        return 6.0
    return 2.0  # no longer meaningfully "new"


def _fdv_points(fdv_usd: float | None) -> float:
    if fdv_usd is None:
        return 3.0  # API has not reported FDV yet: unknown, so low but not zero
    if fdv_usd < 10_000:
        return 2.0  # dust valuation
    if fdv_usd < 50_000:
        return 6.0
    if fdv_usd <= 1_000_000:
        return MAX_FDV
    if fdv_usd <= 10_000_000:
        return 8.0
    if fdv_usd <= 50_000_000:
        return 5.0
    return 2.0  # very large FDV for a brand-new pool


def _collect_risks(pool: Pool, now: datetime) -> list[str]:
    """Risk notes. Every claim is backed by a field on the Pool object."""
    risks: list[str] = []
    age = pool.age_seconds(now)
    if age is not None and age < 30 * 60:
        risks.append(
            f"Very young pool: created {int(age // 60)} min ago "
            "(pool_created_at) — almost no track record."
        )
    if pool.reserve_in_usd is not None and pool.reserve_in_usd < 10_000:
        risks.append(
            "Thin liquidity: reserve_in_usd is under $10,000, so even small "
            "trades move the price a lot."
        )
    if pool.sells_h24 > pool.buys_h24 and (pool.buys_h24 + pool.sells_h24) >= 10:
        risks.append(
            f"Sell pressure: {pool.sells_h24} sells vs {pool.buys_h24} buys "
            "in the API's h24 transaction window."
        )
    if pool.price_change_h24 is not None and pool.price_change_h24 <= -50:
        risks.append(
            f"Price is down {pool.price_change_h24:.1f}% in the API's h24 "
            "price-change window."
        )
    if pool.fdv_usd is None:
        risks.append(
            "FDV/market cap not yet reported by the API (fdv_usd is null), "
            "so valuation cannot be verified."
        )
    if pool.gt_score is not None and pool.gt_score < 30:
        risks.append(
            f"Low GeckoTerminal score: gt_score is {pool.gt_score:.1f}/100 "
            "on the token info endpoint."
        )
    return risks


def score_pool(pool: Pool, now: datetime) -> Score:
    liquidity = _liquidity_points(pool.reserve_in_usd)
    turnover = _turnover_points(pool.volume_h24, pool.reserve_in_usd)
    balance = _balance_points(pool.buys_h24, pool.sells_h24)
    age = _age_points(pool.age_seconds(now))
    fdv = _fdv_points(pool.fdv_usd)
    return Score(
        total=round(liquidity + turnover + balance + age + fdv, 1),
        liquidity=liquidity,
        turnover=turnover,
        balance=balance,
        age=age,
        fdv=fdv,
        risks=_collect_risks(pool, now),
    )
