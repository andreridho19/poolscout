"""Trade preparation via the Jupiter quote API — quotes only, NEVER swaps.

This module is PoolScout's action layer (v2): for every shortlisted pool it
asks Jupiter what a paper trade of a configurable SOL amount would receive,
and turns the answer into a *trade ticket* attached to the alert.

SAFETY BOUNDARY (hard rule, by design):
* PoolScout holds **no private key** and connects **no wallet**.
* This client only ever calls Jupiter's read-only ``/quote`` endpoint.
  It never calls ``/swap``, never builds or signs a transaction, and never
  sends anything to the Solana network.
* A ticket is a *preparation* — an estimate copied from Jupiter's response —
  for a human to review. Nothing is executed.

Traceability rule (same as the rest of PoolScout): every figure on a ticket
is copied from a named field of the Jupiter response (``outAmount``,
``priceImpactPct``, ``routePlan``). ``priceImpactPct`` is reproduced
verbatim, exactly as returned. If Jupiter answers with an error (the normal
case for pools that are seconds old — the token is not yet tradable or no
route exists), the ticket says so plainly, with the API's own error text.
A quote is never invented.

Endpoint note: the brief specified Jupiter's public v6 quote API at
``quote-api.jup.ag/v6``. That host currently returns empty replies
(connection accepted, no response — the v6 public host has been retired in
favour of the Swap API on ``lite-api.jup.ag/swap/v1``, which takes the same
parameters and returns the same fields). The client therefore tries the
configured bases in order (see ``config.JUPITER_API_BASES``) and falls back
only on transport-level failure or HTTP 404/410; an authoritative API error
body (e.g. HTTP 400 ``{"error": ..., "errorCode": ...}``) is taken as the
answer and is never masked by a retry.
"""

from __future__ import annotations

import json
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import JUPITER_API_BASES, SOL_MINT, Config


@dataclass
class TradeTicket:
    """A prepared (paper) trade for one shortlisted pool.

    ``available`` is True only when Jupiter returned a real quote. All
    quote figures are verbatim from the Jupiter response; ``out_amount``
    is the single derived value (``outAmount`` divided by 10**decimals,
    where decimals comes from the GeckoTerminal token /info endpoint) and
    is None when decimals were not reported.
    """

    available: bool
    input_mint: str
    output_mint: str
    input_amount_lamports: int
    slippage_bps: int
    out_amount_raw: str | None = None
    out_amount: float | None = None
    out_decimals: int | None = None
    price_impact_pct: str | None = None  # verbatim string from the API
    route_steps: int | None = None
    route_labels: list[str] | None = None
    error: str | None = None
    api_base_used: str | None = None


def ticket_from_quote(
    payload: dict,
    *,
    output_mint: str,
    input_amount_lamports: int,
    slippage_bps: int,
    decimals: int | None,
    api_base: str | None = None,
) -> TradeTicket:
    """Build an available ticket from a Jupiter quote response body.

    Pure function (no I/O) so it can be unit-tested against fixtures.
    Raises ValueError if the payload carries no ``outAmount`` — that is
    not a quote, and a ticket must never be fabricated from it.
    """
    out_raw = payload.get("outAmount")
    if out_raw is None:
        raise ValueError("quote payload has no outAmount field")
    out_amount: float | None = None
    if decimals is not None:
        try:
            out_amount = int(out_raw) / (10**decimals)
        except (TypeError, ValueError):
            out_amount = None
    route_plan = payload.get("routePlan") or []
    labels: list[str] = []
    for step in route_plan:
        label = ((step or {}).get("swapInfo") or {}).get("label")
        if label:
            labels.append(str(label))
    impact = payload.get("priceImpactPct")
    return TradeTicket(
        available=True,
        input_mint=str(payload.get("inputMint") or SOL_MINT),
        output_mint=output_mint,
        input_amount_lamports=input_amount_lamports,
        slippage_bps=slippage_bps,
        out_amount_raw=str(out_raw),
        out_amount=out_amount,
        out_decimals=decimals,
        price_impact_pct=None if impact is None else str(impact),
        route_steps=len(route_plan),
        route_labels=labels or None,
        api_base_used=api_base,
    )


def ticket_from_error(
    error: str,
    *,
    output_mint: str,
    input_amount_lamports: int,
    slippage_bps: int,
    api_base: str | None = None,
) -> TradeTicket:
    """Build an unavailable ticket carrying the API's own error text."""
    return TradeTicket(
        available=False,
        input_mint=SOL_MINT,
        output_mint=output_mint,
        input_amount_lamports=input_amount_lamports,
        slippage_bps=slippage_bps,
        error=error,
        api_base_used=api_base,
    )


class JupiterClient:
    """Read-only Jupiter quote client (stdlib urllib). Quotes only."""

    def __init__(self, config: Config):
        self._config = config

    def get_quote(
        self,
        output_mint: str,
        *,
        decimals: int | None = None,
    ) -> TradeTicket:
        """Fetch a quote for the configured paper amount of SOL.

        Never raises for API-level problems: every failure mode becomes a
        ticket that states plainly why no trade could be prepared.
        """
        amount = self._config.paper_trade_lamports
        slippage = self._config.slippage_bps
        params = urllib.parse.urlencode(
            {
                "inputMint": SOL_MINT,
                "outputMint": output_mint,
                "amount": str(amount),
                "slippageBps": str(slippage),
            }
        )
        transport_errors: list[str] = []
        for base in JUPITER_API_BASES:
            url = f"{base}/quote?{params}"
            request = urllib.request.Request(
                url, headers={"Accept": "application/json"}, method="GET"
            )
            try:
                with urllib.request.urlopen(
                    request, timeout=self._config.request_timeout
                ) as response:
                    body = response.read().decode("utf-8")
            except urllib.error.HTTPError as exc:
                body = exc.read().decode("utf-8", errors="replace") if exc.fp else ""
                error_text = _extract_error(body) or f"HTTP {exc.code} {exc.reason}"
                if exc.code in (404, 410):
                    # Endpoint retired/moved — try the next base.
                    transport_errors.append(f"{base}: {error_text}")
                    continue
                # An authoritative API answer (e.g. 400 no route / token
                # not tradable). Report it exactly as Jupiter stated it.
                return ticket_from_error(
                    error_text,
                    output_mint=output_mint,
                    input_amount_lamports=amount,
                    slippage_bps=slippage,
                    api_base=base,
                )
            except (urllib.error.URLError, TimeoutError, OSError) as exc:
                transport_errors.append(f"{base}: {exc}")
                continue
            if not body.strip():
                transport_errors.append(f"{base}: empty response")
                continue
            try:
                payload = json.loads(body)
            except json.JSONDecodeError:
                transport_errors.append(f"{base}: non-JSON response")
                continue
            if isinstance(payload, dict) and payload.get("error"):
                return ticket_from_error(
                    _extract_error(body) or str(payload["error"]),
                    output_mint=output_mint,
                    input_amount_lamports=amount,
                    slippage_bps=slippage,
                    api_base=base,
                )
            try:
                return ticket_from_quote(
                    payload,
                    output_mint=output_mint,
                    input_amount_lamports=amount,
                    slippage_bps=slippage,
                    decimals=decimals,
                    api_base=base,
                )
            except ValueError as exc:
                return ticket_from_error(
                    f"Jupiter returned an unusable quote response ({exc})",
                    output_mint=output_mint,
                    input_amount_lamports=amount,
                    slippage_bps=slippage,
                    api_base=base,
                )
        return ticket_from_error(
            "Jupiter quote API unreachable — " + "; ".join(transport_errors),
            output_mint=output_mint,
            input_amount_lamports=amount,
            slippage_bps=slippage,
        )


def _extract_error(body: str) -> str | None:
    """Pull Jupiter's own error text out of an error response body."""
    try:
        payload = json.loads(body)
    except (json.JSONDecodeError, TypeError):
        return None
    if not isinstance(payload, dict):
        return None
    message = payload.get("error")
    if not message:
        return None
    code = payload.get("errorCode")
    return f"{message} [{code}]" if code else str(message)
