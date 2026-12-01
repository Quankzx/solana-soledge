"""Automated unit test suite for SolEdge (Paradigm pm-AMM & Solana Perps Delta-Hedger)."""

from __future__ import annotations

import json
import threading
import unittest
import urllib.request

from soledge.cli import main as cli_main
from soledge.perps_hedge import compute_perps_binary_hedge
from soledge.pm_amm import (
    dynamic_liquidity,
    invariant_residual,
    quote_pm_amm_swap,
    reserves_from_prob,
    simulate_commitment_vault,
    simulate_lvr_comparison,
    spot_prob_yes,
)
from soledge.server import create_server


class TestParadigmPmAmm(unittest.TestCase):
    def test_gaussian_invariant_precision(self) -> None:
        for p in (0.12, 0.35, 0.50, 0.72, 0.91):
            x, y = reserves_from_prob(p, 20_000.0)
            self.assertLess(abs(invariant_residual(x, y, 20_000.0)), 1e-8)
            self.assertAlmostEqual(spot_prob_yes(x, y, 20_000.0), p, places=5)

    def test_swap_moves_probability_and_preserves_invariant(self) -> None:
        q_yes = quote_pm_amm_swap(0.50, 25_000.0, 1000.0, side="YES", elapsed_frac=0.2, dynamic=True)
        self.assertGreater(q_yes["prob_yes_after"], q_yes["prob_yes_before"])
        self.assertLess(q_yes["invariant_residual"], 1e-8)
        self.assertGreater(q_yes["tokens_out"], 1000.0)

        q_no = quote_pm_amm_swap(0.50, 25_000.0, 1000.0, side="NO", elapsed_frac=0.2, dynamic=True)
        self.assertLess(q_no["prob_yes_after"], q_no["prob_yes_before"])
        self.assertLess(q_no["invariant_residual"], 1e-8)

    def test_dynamic_liquidity_decays_to_expiry(self) -> None:
        l_early = dynamic_liquidity(10_000.0, 0.1)
        l_late = dynamic_liquidity(10_000.0, 0.8)
        self.assertGreater(l_early, l_late)

    def test_dynamic_pm_amm_beats_cpmm_lvr(self) -> None:
        res = simulate_lvr_comparison(initial_prob=0.50, liquidity_usdc=10_000.0, volatility=0.90)
        s = res["summary"]
        self.assertGreater(s["cpmm_total_lvr_pct"], s["dynamic_pm_total_lvr_pct"])
        self.assertGreater(s["lp_capital_saved_vs_cpmm_usdc"], 0.0)

    def test_commitment_vault_bootstrap(self) -> None:
        cv = simulate_commitment_vault(6500.0, 3500.0)
        self.assertAlmostEqual(cv["opening_prob_yes"], 0.65, places=4)
        self.assertLess(cv["invariant_residual"], 1e-8)


class TestPerpsHedgeCliAndServer(unittest.TestCase):
    def test_binary_delta_hedge_signal(self) -> None:
        h = compute_perps_binary_hedge(
            spot_price=72.5, strike_price=72.5, hours_to_expiry=24.0,
            annual_vol_pct=85.0, pm_market_prob=0.40, binary_contracts_usdc=1000.0, leverage=5.0,
        )
        self.assertGreater(h["fair_prob_yes"], 0.45)
        self.assertGreater(h["mispricing_edge_bps"], 500.0)
        self.assertEqual(h["signal"], "BUY YES + SHORT PERP")
        self.assertGreater(h["perp_hedge_notional_usdc"], 0.0)

    def test_cli_offline_commands(self) -> None:
        self.assertEqual(cli_main(["quote-pmamm", "--prob", "0.55", "--usdc", "500"]), 0)
        self.assertEqual(cli_main(["compare-lvr"]), 0)
        self.assertEqual(cli_main(["hedge", "--spot", "72.5", "--strike", "75.0"]), 0)
        self.assertEqual(cli_main(["commit-vault"]), 0)

    def test_http_api(self) -> None:
        srv = create_server("127.0.0.1", 0)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/api/health", timeout=5) as r:
                self.assertEqual(json.loads(r.read().decode("utf-8"))["status"], "ok")
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/quote-pmamm",
                data=json.dumps({"prob_yes": 0.60, "usdc_in": 250}).encode("utf-8"),
                headers={"Content-Type": "application/json"},
            )
            with urllib.request.urlopen(req, timeout=5) as r:
                q = json.loads(r.read().decode("utf-8"))
                self.assertIn("tokens_out", q)
        finally:
            srv.shutdown()
            srv.server_close()


if __name__ == "__main__":
    unittest.main()
