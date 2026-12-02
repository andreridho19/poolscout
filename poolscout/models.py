"""Data model for one Solana pool, parsed from a CoinGecko Onchain response.

Every field maps to a named field in the API response — see
:func:`parse_pools`. Nothing here is computed from outside data; derived
values (age, ratios) are computed later, in scoring, from these fields only.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def _to_float(value: object) -> float | None:
    """API numeric fields arrive as strings (or null). Parse defensively."""
    if value is None:
        return None
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None


def _to_int(value: object) -> int:
    if value is None:
        return 0
    try:
        return int(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return 0


def _parse_ts(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None


@dataclass
class Pool:
    pool_address: str
    dex_id: str | None
    base_token_address: str
    base_token_name: str
    base_token_symbol: str
    quote_token_symbol: str
    created_at: datetime | None
    # attributes.reserve_in_usd
    reserve_in_usd: float | None
    # attributes.volume_usd windows
    volume_h24: float | None
    volume_h1: float | None
    # attributes.transactions.h24
    buys_h24: int
    sells_h24: int
    buyers_h24: int
    sellers_h24: int
    # attributes.fdv_usd / market_cap_usd (often null for brand-new pools)
    fdv_usd: float | None
    market_cap_usd: float | None
    # attributes.base_token_price_usd and attributes.price_change_percentage.h24
    base_token_price_usd: float | None
    price_change_h24: float | None
    # Filled later by enrichment from the token /info endpoint, if fetched.
    gt_score: float | None = None
    # attributes.decimals from the same /info endpoint, if fetched. Used to
    # convert Jupiter's raw outAmount into a human token amount on trade
    # tickets; when None, tickets show the raw amount instead.
    decimals: int | None = None

    def age_seconds(self, now: datetime) -> float | None:
        if self.created_at is None:
            return None
        return max(0.0, (now - self.created_at).total_seconds())

    @property
    def geckoterminal_url(self) -> str:
        return f"https://www.geckoterminal.com/solana/pools/{self.pool_address}"


def parse_pools(payload: dict) -> list[Pool]:
    """Parse a /networks/solana/new_pools JSON:API payload into Pool objects.

    Token names/symbols come from the ``included`` array, which the API only
    populates when the request asks for ``include=base_token,quote_token,dex``
    (the client always does). If a token is missing from ``included``, the
    pool's own ``name`` attribute ("TOKEN / SOL") is the fallback.
    """
    included: dict[str, dict] = {}
    for item in payload.get("included") or []:
        item_id = item.get("id")
        if item_id:
            included[item_id] = item.get("attributes") or {}

    pools: list[Pool] = []
    for entry in payload.get("data") or []:
        attrs = entry.get("attributes") or {}
        rels = entry.get("relationships") or {}

        def rel_id(kind: str) -> str | None:
            data = (rels.get(kind) or {}).get("data") or {}
            return data.get("id")

        base_id = rel_id("base_token")
        quote_id = rel_id("quote_token")
        base_attrs = included.get(base_id or "", {})
        quote_attrs = included.get(quote_id or "", {})

        # Relationship ids look like "solana_<address>"; included token
        # entries carry the bare address in their attributes.
        base_address = (
            base_attrs.get("address")
            or (base_id.split("_", 1)[1] if base_id and "_" in base_id else base_id)
            or ""
        )

        pool_name = attrs.get("name") or ""
        name_parts = [p.strip() for p in pool_name.split("/")]

        tx_h24 = (attrs.get("transactions") or {}).get("h24") or {}
        volume = attrs.get("volume_usd") or {}
        price_change = attrs.get("price_change_percentage") or {}

        pools.append(
            Pool(
                pool_address=attrs.get("address") or entry.get("id", ""),
                dex_id=(rel_id("dex") or "").replace("solana_", "") or None,
                base_token_address=base_address,
                base_token_name=base_attrs.get("name")
                or (name_parts[0] if name_parts else "Unknown"),
                base_token_symbol=base_attrs.get("symbol")
                or (name_parts[0] if name_parts else "?"),
                quote_token_symbol=quote_attrs.get("symbol")
                or (name_parts[1] if len(name_parts) > 1 else "?"),
                created_at=_parse_ts(attrs.get("pool_created_at")),
                reserve_in_usd=_to_float(attrs.get("reserve_in_usd")),
                volume_h24=_to_float(volume.get("h24")),
                volume_h1=_to_float(volume.get("h1")),
                buys_h24=_to_int(tx_h24.get("buys")),
                sells_h24=_to_int(tx_h24.get("sells")),
                buyers_h24=_to_int(tx_h24.get("buyers")),
                sellers_h24=_to_int(tx_h24.get("sellers")),
                fdv_usd=_to_float(attrs.get("fdv_usd")),
                market_cap_usd=_to_float(attrs.get("market_cap_usd")),
                base_token_price_usd=_to_float(attrs.get("base_token_price_usd")),
                price_change_h24=_to_float(price_change.get("h24")),
            )
        )
    return pools


def utcnow() -> datetime:
    return datetime.now(timezone.utc)
