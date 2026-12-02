"""Offline tests: parse the recorded API fixtures, score, render alerts.

Run with:  python -m unittest discover -s tests
The fixtures are trimmed copies of real API responses (recorded 2026-12-02):
the CoinGecko /networks/solana/new_pools payload, a Jupiter quote response
(SOL -> USDC), and a real Jupiter error body — so the parser, ticket
builder and formatters are tested against the exact shapes the live APIs
return, including null fdv_usd values and Jupiter's no-route errors.
"""

import json
import sys
import unittest
from datetime import datetime, timezone
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from poolscout.jupiter import ticket_from_error, ticket_from_quote
from poolscout.models import parse_pools
from poolscout.reasoning import build_alert
from poolscout.scoring import score_pool

FIXTURE = Path(__file__).parent / "fixtures" / "new_pools_sample.json"
JUP_QUOTE = Path(__file__).parent / "fixtures" / "jupiter_quote_sample.json"
JUP_NO_ROUTE = Path(__file__).parent / "fixtures" / "jupiter_no_route_sample.json"
NOW = datetime(2026, 12, 2, 2, 30, tzinfo=timezone.utc)


class FixtureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.pools = parse_pools(payload)

    def test_parses_pools_and_tokens(self):
        self.assertEqual(len(self.pools), 2)
        for pool in self.pools:
            self.assertTrue(pool.pool_address)
            self.assertTrue(pool.base_token_address)
            self.assertNotEqual(pool.base_token_symbol, "?")
            self.assertIsNotNone(pool.created_at)

    def test_scores_are_in_range(self):
        for pool in self.pools:
            score = score_pool(pool, NOW)
            self.assertGreaterEqual(score.total, 0)
            self.assertLessEqual(score.total, 100)

    def test_alert_contains_only_fixture_figures(self):
        pool = self.pools[0]
        score = score_pool(pool, NOW)
        text = build_alert(pool, score, NOW, "test")
        # The alert must carry the identifiers and the API's own figures.
        self.assertIn(pool.base_token_address, text)
        self.assertIn(pool.geckoterminal_url, text)
        self.assertIn(f"{pool.buys_h24} buys", text)
        self.assertIn(f"{pool.sells_h24} sells", text)
        if pool.fdv_usd is None:
            self.assertIn("not reported by the API", text)


class TradeTicketTests(unittest.TestCase):
    """The v2 trade-preparation layer, tested against recorded Jupiter
    responses: a real SOL -> USDC quote and a real Jupiter error body."""

    @classmethod
    def setUpClass(cls):
        cls.quote = json.loads(JUP_QUOTE.read_text(encoding="utf-8"))
        cls.no_route = json.loads(JUP_NO_ROUTE.read_text(encoding="utf-8"))
        payload = json.loads(FIXTURE.read_text(encoding="utf-8"))
        cls.pool = parse_pools(payload)[0]

    def test_ticket_from_real_quote(self):
        ticket = ticket_from_quote(
            self.quote,
            output_mint=self.quote["outputMint"],
            input_amount_lamports=100_000_000,
            slippage_bps=100,
            decimals=6,  # USDC decimals, as the GT token /info endpoint reports
        )
        self.assertTrue(ticket.available)
        self.assertIsNone(ticket.error)
        # Raw figure verbatim; converted figure is outAmount / 10**decimals.
        self.assertEqual(ticket.out_amount_raw, self.quote["outAmount"])
        self.assertAlmostEqual(
            ticket.out_amount, int(self.quote["outAmount"]) / 10**6
        )
        # Price impact is reproduced exactly as the API returned it.
        self.assertEqual(ticket.price_impact_pct, self.quote["priceImpactPct"])
        self.assertEqual(ticket.route_steps, len(self.quote["routePlan"]))
        self.assertEqual(ticket.input_amount_lamports, 100_000_000)

    def test_ticket_without_decimals_keeps_raw_amount(self):
        ticket = ticket_from_quote(
            self.quote,
            output_mint=self.quote["outputMint"],
            input_amount_lamports=100_000_000,
            slippage_bps=100,
            decimals=None,
        )
        self.assertTrue(ticket.available)
        self.assertIsNone(ticket.out_amount)
        self.assertEqual(ticket.out_amount_raw, self.quote["outAmount"])

    def test_ticket_from_error_body(self):
        error_text = self.no_route["error"]
        if self.no_route.get("errorCode"):
            error_text = f"{error_text} [{self.no_route['errorCode']}]"
        ticket = ticket_from_error(
            error_text,
            output_mint="11111111111111111111111111111111",
            input_amount_lamports=100_000_000,
            slippage_bps=100,
        )
        self.assertFalse(ticket.available)
        self.assertIn(self.no_route["error"], ticket.error)
        self.assertIsNone(ticket.out_amount_raw)

    def test_alert_renders_prepared_trade(self):
        ticket = ticket_from_quote(
            self.quote,
            output_mint=self.quote["outputMint"],
            input_amount_lamports=100_000_000,
            slippage_bps=100,
            decimals=6,
        )
        score = score_pool(self.pool, NOW)
        text = build_alert(self.pool, score, NOW, "test", ticket=ticket)
        self.assertIn("Prepared trade (paper, NOT executed)", text)
        self.assertIn("0.1 SOL", text)
        self.assertIn(self.quote["outAmount"], text)  # raw figure shown
        self.assertIn(self.quote["priceImpactPct"], text)  # verbatim
        self.assertIn("nothing was signed or executed", text)

    def test_alert_renders_no_route_plainly(self):
        ticket = ticket_from_error(
            self.no_route["error"],
            output_mint=self.pool.base_token_address,
            input_amount_lamports=100_000_000,
            slippage_bps=100,
        )
        score = score_pool(self.pool, NOW)
        text = build_alert(self.pool, score, NOW, "test", ticket=ticket)
        self.assertIn("No route available yet — trade cannot be prepared", text)
        self.assertIn(self.no_route["error"], text)
        self.assertIn("nothing was signed or executed", text)


if __name__ == "__main__":
    unittest.main()
