"""Configuration for PoolScout.

This module is the ONE place that decides which CoinGecko API base URL and
credential to use:

* If the ``COINGECKO_API_KEY`` environment variable is set, the CoinGecko
  Pro API base (``https://pro-api.coingecko.com/api/v3/onchain``) is used
  and the key is sent as the ``x-cg-pro-api-key`` header.
* Otherwise the free public GeckoTerminal base
  (``https://api.geckoterminal.com/api/v2``) is used with no key.

Secrets are only ever read from the environment (or a local, git-ignored
``.env`` file). They are never written to code, logs, or output.

This module also holds the (keyless) Jupiter quote API bases used for
trade preparation — see :mod:`poolscout.jupiter`.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

PUBLIC_API_BASE = "https://api.geckoterminal.com/api/v2"
PRO_API_BASE = "https://pro-api.coingecko.com/api/v3/onchain"

NETWORK = "solana"

# Wrapped SOL mint — the input side of every prepared (paper) trade.
SOL_MINT = "So11111111111111111111111111111111111111112"

# Jupiter quote API bases, tried in order. The first is the public v6 host
# named in the hackathon brief; it currently returns empty replies (the v6
# public host has been retired), so the client falls back — on transport
# failure only — to Jupiter's current public Swap API host, which takes the
# same parameters and returns the same fields (outAmount, priceImpactPct,
# routePlan). No API key is required for either. Quotes only: PoolScout
# never calls Jupiter's /swap endpoint (see poolscout/jupiter.py).
JUPITER_API_BASES = (
    "https://quote-api.jup.ag/v6",
    "https://lite-api.jup.ag/swap/v1",
)


def _load_dotenv(path: Path) -> None:
    """Minimal .env loader (stdlib only).

    Existing environment variables always win; .env only fills gaps.
    Lines are ``KEY=VALUE``; blank lines and ``#`` comments are ignored.
    """
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, _, value = line.partition("=")
        key = key.strip()
        value = value.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = value


@dataclass(frozen=True)
class Config:
    """Runtime settings, built from the environment via :func:`load_config`."""

    coingecko_api_key: str | None = None
    telegram_bot_token: str | None = None
    telegram_chat_id: str | None = None
    # Minimum score (0-100) for a pool to be shortlisted / alerted.
    score_threshold: float = 55.0
    # How many /new_pools pages to fetch per scan (20 pools per page).
    pages: int = 1
    # Max shortlisted pools per scan to enrich with a token-info call
    # (for the GT score and token decimals). Keeps us well inside the free
    # rate limit.
    enrich_limit: int = 5
    # Paper trade preparation (v2): the SOL amount each shortlisted pool's
    # trade ticket is prepared for, and the slippage setting sent to the
    # Jupiter quote API. PREPARATION ONLY — PoolScout holds no private key,
    # connects no wallet, and never signs or sends a transaction.
    paper_trade_lamports: int = 100_000_000  # 0.1 SOL
    slippage_bps: int = 100  # 1%
    # Minimum seconds between API calls. The free tier allows ~30 calls/min;
    # 2.2s spacing caps us at ~27/min before any other delays.
    min_call_interval: float = 2.2
    request_timeout: float = 30.0

    @property
    def api_base(self) -> str:
        """The single base-URL swap point: Pro when a key exists, else public."""
        return PRO_API_BASE if self.coingecko_api_key else PUBLIC_API_BASE

    @property
    def api_headers(self) -> dict[str, str]:
        headers = {"Accept": "application/json"}
        if self.coingecko_api_key:
            headers["x-cg-pro-api-key"] = self.coingecko_api_key
        return headers

    @property
    def telegram_enabled(self) -> bool:
        return bool(self.telegram_bot_token and self.telegram_chat_id)

    @property
    def paper_trade_sol(self) -> float:
        return self.paper_trade_lamports / 1_000_000_000

    @property
    def api_label(self) -> str:
        return "CoinGecko Pro Onchain API" if self.coingecko_api_key else (
            "CoinGecko Onchain API (GeckoTerminal, public)"
        )


def load_config(dotenv_path: Path | None = None) -> Config:
    """Build a Config from environment variables (and a local .env if any)."""
    if dotenv_path is None:
        dotenv_path = Path.cwd() / ".env"
    _load_dotenv(dotenv_path)

    def _float(name: str, default: float) -> float:
        try:
            return float(os.environ.get(name, "") or default)
        except ValueError:
            return default

    def _int(name: str, default: int) -> int:
        try:
            return int(os.environ.get(name, "") or default)
        except ValueError:
            return default

    paper_sol = _float("POOLSCOUT_PAPER_TRADE_SOL", 0.1)

    return Config(
        coingecko_api_key=os.environ.get("COINGECKO_API_KEY") or None,
        telegram_bot_token=os.environ.get("TELEGRAM_BOT_TOKEN") or None,
        telegram_chat_id=os.environ.get("TELEGRAM_CHAT_ID") or None,
        score_threshold=_float("POOLSCOUT_SCORE_THRESHOLD", 55.0),
        pages=_int("POOLSCOUT_PAGES", 1),
        enrich_limit=_int("POOLSCOUT_ENRICH_LIMIT", 5),
        paper_trade_lamports=max(1, round(paper_sol * 1_000_000_000)),
        slippage_bps=_int("POOLSCOUT_SLIPPAGE_BPS", 100),
    )
