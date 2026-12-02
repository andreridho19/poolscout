"""HTTP client for the CoinGecko Onchain API (GeckoTerminal).

Stdlib-only (urllib). Handles the free tier's ~30 calls/minute limit with:
* a minimum interval between calls (see Config.min_call_interval), and
* exponential backoff on HTTP 429, honouring the Retry-After header.

The base URL / API key come from :mod:`poolscout.config` — that module is
the only place that knows which API flavour is in use.
"""

from __future__ import annotations

import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass

from .config import NETWORK, Config


class ApiError(RuntimeError):
    """Raised when the API returns a non-recoverable error."""


@dataclass
class TokenInfo:
    """The two fields PoolScout reads from the token /info endpoint."""

    gt_score: float | None = None
    decimals: int | None = None


class CoinGeckoClient:
    def __init__(self, config: Config):
        self._config = config
        self._last_call_at = 0.0

    # -- low level ---------------------------------------------------------

    def _throttle(self) -> None:
        wait = self._config.min_call_interval - (time.monotonic() - self._last_call_at)
        if wait > 0:
            time.sleep(wait)

    def _get(self, path: str, params: dict[str, str] | None = None) -> dict:
        url = f"{self._config.api_base}{path}"
        if params:
            url = f"{url}?{urllib.parse.urlencode(params)}"

        max_retries = 4
        backoff = 5.0
        for attempt in range(max_retries + 1):
            self._throttle()
            request = urllib.request.Request(
                url, headers=self._config.api_headers, method="GET"
            )
            try:
                with urllib.request.urlopen(
                    request, timeout=self._config.request_timeout
                ) as response:
                    self._last_call_at = time.monotonic()
                    return json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                self._last_call_at = time.monotonic()
                if exc.code == 429 and attempt < max_retries:
                    retry_after = exc.headers.get("Retry-After") if exc.headers else None
                    try:
                        delay = float(retry_after) if retry_after else backoff
                    except ValueError:
                        delay = backoff
                    time.sleep(min(delay, 60.0))
                    backoff *= 2
                    continue
                raise ApiError(f"GET {path} failed: HTTP {exc.code} {exc.reason}") from exc
            except urllib.error.URLError as exc:
                if attempt < max_retries:
                    time.sleep(backoff)
                    backoff *= 2
                    continue
                raise ApiError(f"GET {path} failed: {exc.reason}") from exc
        raise ApiError(f"GET {path} failed after {max_retries} retries")

    # -- endpoints ---------------------------------------------------------

    def fetch_new_pools(self, pages: int = 1) -> dict:
        """GET /networks/solana/new_pools (merged across pages).

        ``include=base_token,quote_token,dex`` is required: without it the
        public API returns an empty ``included`` array and token names /
        symbols would be unavailable.
        """
        merged: dict = {"data": [], "included": []}
        seen_included: set[str] = set()
        for page in range(1, pages + 1):
            payload = self._get(
                f"/networks/{NETWORK}/new_pools",
                params={
                    "include": "base_token,quote_token,dex",
                    "page": str(page),
                },
            )
            merged["data"].extend(payload.get("data") or [])
            for item in payload.get("included") or []:
                key = item.get("id") or ""
                if key and key not in seen_included:
                    seen_included.add(key)
                    merged["included"].append(item)
        return merged

    def fetch_token_info(self, token_address: str) -> TokenInfo | None:
        """GET /networks/solana/tokens/{address}/info -> gt_score + decimals.

        Enrichment only: any failure returns None and the caller continues —
        a missing GT score or decimals value must never kill a scan. (For
        tokens whose pool is seconds old this endpoint returns 404 until
        GeckoTerminal indexes the token.)
        """
        try:
            payload = self._get(f"/networks/{NETWORK}/tokens/{token_address}/info")
        except ApiError:
            return None
        attrs = (payload.get("data") or {}).get("attributes") or {}
        score = attrs.get("gt_score")
        decimals = attrs.get("decimals")
        try:
            gt_score = float(score) if score is not None else None
        except (TypeError, ValueError):
            gt_score = None
        try:
            dec = int(decimals) if decimals is not None else None
        except (TypeError, ValueError):
            dec = None
        return TokenInfo(gt_score=gt_score, decimals=dec)

    def fetch_token_gt_score(self, token_address: str) -> float | None:
        """GT score only — thin wrapper over :meth:`fetch_token_info`."""
        info = self.fetch_token_info(token_address)
        return info.gt_score if info else None
