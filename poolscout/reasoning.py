"""Alert message generation.

HARD RULE: every number in an alert is copied or arithmetically derived
from fields of an API response for that pool — the CoinGecko API response
(volume/liquidity ratio and buy share are simple divisions of two API
fields, and are labelled as such) and, in the prepared-trade section, the
Jupiter quote response (whose only derivation is the labelled decimals
conversion of ``outAmount``). If a field is null in the API, the alert
says "not reported by the API" instead of guessing.
"""

from __future__ import annotations

from datetime import datetime

from .jupiter import TradeTicket
from .models import Pool
from .scoring import Score


def fmt_usd(value: float | None) -> str:
    if value is None:
        return "not reported by the API"
    if value >= 1000:
        return f"${value:,.0f}"
    if value >= 1:
        return f"${value:,.2f}"
    return f"${value:,.6f}"


def fmt_price(value: float | None) -> str:
    if value is None:
        return "not reported by the API"
    if value >= 1:
        return f"${value:,.4f}"
    if value >= 0.0001:
        return f"${value:.6f}"
    return f"${value:.10f}".rstrip("0")


def fmt_age(age_seconds: float | None) -> str:
    if age_seconds is None:
        return "unknown (API gave no pool_created_at)"
    minutes = int(age_seconds // 60)
    if minutes < 60:
        return f"{minutes} min"
    hours, rem = divmod(minutes, 60)
    if hours < 48:
        return f"{hours}h {rem:02d}m"
    return f"{hours // 24}d {hours % 24}h"


def fmt_sol(lamports: int) -> str:
    sol = lamports / 1_000_000_000
    return f"{sol:.9f}".rstrip("0").rstrip(".") + " SOL"


def fmt_token_amount(value: float) -> str:
    """Format a decimals-converted token amount without inventing precision."""
    if value >= 1000:
        return f"{value:,.2f}"
    if value >= 1:
        return f"{value:,.4f}".rstrip("0").rstrip(".")
    return f"{value:.8f}".rstrip("0").rstrip(".")


def _trade_section(pool: Pool, ticket: TradeTicket) -> list[str]:
    """The v2 action layer: a prepared paper trade for this pool.

    Every figure comes from the Jupiter quote response (labelled as such);
    the only arithmetic is the labelled decimals conversion of outAmount.
    """
    lines = [
        "",
        "Prepared trade (paper, NOT executed):",
        f"- Input (paper amount): {fmt_sol(ticket.input_amount_lamports)} "
        f"= {ticket.input_amount_lamports:,} lamports, "
        f"slippageBps setting: {ticket.slippage_bps}",
    ]
    if ticket.available:
        if ticket.out_amount is not None:
            lines.append(
                f"- Estimated output (Jupiter outAmount): "
                f"{fmt_token_amount(ticket.out_amount)} {pool.base_token_symbol} "
                f"(raw outAmount {ticket.out_amount_raw} converted with "
                f"decimals = {ticket.out_decimals} from the GeckoTerminal "
                f"token info endpoint)"
            )
        else:
            lines.append(
                f"- Estimated output (Jupiter outAmount): {ticket.out_amount_raw} "
                f"(raw outAmount — the token's decimals were not reported by "
                f"the GeckoTerminal token info endpoint, so no converted "
                f"amount is shown)"
            )
        lines.append(
            f"- Price impact (Jupiter priceImpactPct, as returned): "
            f"{ticket.price_impact_pct}"
        )
        route = f"{ticket.route_steps} step(s)"
        if ticket.route_labels:
            route += f" via {', '.join(ticket.route_labels)}"
        lines.append(f"- Route (Jupiter routePlan): {route}")
    else:
        lines.append(
            f"- No route available yet — trade cannot be prepared. "
            f"Jupiter quote API: {ticket.error}"
        )
    lines.append(
        "- Status: PREPARED ONLY — nothing was signed or executed. "
        "PoolScout holds no private key and no wallet is connected."
    )
    return lines


def _why_passed(pool: Pool, score: Score) -> list[str]:
    """Positive reasons, each citing the API fields behind it."""
    reasons: list[str] = []
    if score.liquidity >= 15 and pool.reserve_in_usd:
        reasons.append(
            f"Liquidity is real for a new pool: reserve_in_usd = "
            f"{fmt_usd(pool.reserve_in_usd)}."
        )
    if score.turnover >= 18 and pool.volume_h24 and pool.reserve_in_usd:
        ratio = pool.volume_h24 / pool.reserve_in_usd
        reasons.append(
            f"Active trading: volume_usd.h24 = {fmt_usd(pool.volume_h24)}, "
            f"which is {ratio:.1f}x the pool's liquidity."
        )
    total_tx = pool.buys_h24 + pool.sells_h24
    if score.balance >= 14 and total_tx >= 10:
        share = pool.buys_h24 / total_tx * 100
        reasons.append(
            f"Two-sided flow: {pool.buys_h24} buys vs {pool.sells_h24} sells "
            f"in the h24 window ({share:.0f}% buys) — not a one-way dump."
        )
    if score.age >= 12:
        reasons.append(
            "Age is in the scoring sweet spot: new, but past the first "
            "minutes where most pools die instantly."
        )
    if score.fdv >= 8 and pool.fdv_usd:
        reasons.append(
            f"FDV is in a sane range for a new pool: fdv_usd = "
            f"{fmt_usd(pool.fdv_usd)}."
        )
    if not reasons:
        reasons.append(
            "Passed the score threshold on the combined strength of its "
            "liquidity, turnover, balance, age and FDV components."
        )
    return reasons


def build_alert(
    pool: Pool,
    score: Score,
    now: datetime,
    api_label: str,
    ticket: TradeTicket | None = None,
) -> str:
    """Render one shortlist alert as plain text (Telegram-safe).

    When a trade ticket is supplied (v2: always, for shortlisted pools), a
    "Prepared trade (paper, NOT executed)" section is included.
    """
    age = pool.age_seconds(now)
    total_tx = pool.buys_h24 + pool.sells_h24
    buy_share = (
        f"{pool.buys_h24 / total_tx * 100:.0f}% buys" if total_tx else "no trades yet"
    )
    created = (
        pool.created_at.strftime("%Y-%m-%d %H:%M UTC") if pool.created_at else "unknown"
    )

    lines = [
        f"PoolScout alert — {pool.base_token_name} "
        f"({pool.base_token_symbol}) / {pool.quote_token_symbol}",
        "",
        f"Score: {score.total:.0f}/100 "
        f"(liquidity {score.liquidity:.0f}, turnover {score.turnover:.0f}, "
        f"buy/sell {score.balance:.0f}, age {score.age:.0f}, FDV {score.fdv:.0f})",
        f"Pool age: {fmt_age(age)} (created {created})",
        f"Liquidity (reserve_in_usd): {fmt_usd(pool.reserve_in_usd)}",
        f"Volume, API h24 window (volume_usd.h24): {fmt_usd(pool.volume_h24)}",
        f"Transactions, API h24 window: {pool.buys_h24} buys / "
        f"{pool.sells_h24} sells ({pool.buyers_h24} buyers, "
        f"{pool.sellers_h24} sellers; {buy_share})",
        f"FDV (fdv_usd): {fmt_usd(pool.fdv_usd)}",
        f"Token price (base_token_price_usd): {fmt_price(pool.base_token_price_usd)}",
    ]
    if pool.price_change_h24 is not None:
        lines.append(
            f"Price change, API h24 window: {pool.price_change_h24:+.1f}%"
        )
    if pool.gt_score is not None:
        lines.append(f"GT score (token info endpoint): {pool.gt_score:.1f}/100")

    lines.append("")
    lines.append("Why it passed:")
    lines.extend(f"- {reason}" for reason in _why_passed(pool, score))

    if score.risks:
        lines.append("")
        lines.append("Risks:")
        lines.extend(f"- {risk}" for risk in score.risks)

    if ticket is not None:
        lines.extend(_trade_section(pool, ticket))

    lines.extend(
        [
            "",
            f"Token: {pool.base_token_address}",
            f"Pool: {pool.geckoterminal_url}",
            f"Data: {api_label}, fetched {now.strftime('%Y-%m-%d %H:%M UTC')}. "
            "Every figure above is copied from that API response"
            + (" or the Jupiter quote response" if ticket is not None else "")
            + ".",
        ]
    )
    return "\n".join(lines)
