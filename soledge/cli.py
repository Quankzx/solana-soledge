"""SolEdge Command-Line Interface for Solana Perps & pm-AMM Prediction Markets."""

from __future__ import annotations

import argparse
import json
from typing import Any

from . import __version__
from .perps_hedge import compute_perps_binary_hedge, fetch_live_perps_markets, probe_solana_network
from .pm_amm import quote_pm_amm_swap, simulate_commitment_vault, simulate_lvr_comparison


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="soledge", description="SolEdge: Solana Perps & pm-AMM Prediction Market Suite")
    p.add_argument("--version", action="version", version=f"soledge {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    p_pr = sub.add_parser("probe", help="Probe live Solana Devnet/Mainnet slot, TPS, and PREDICT pm-AMM accounts")
    p_pr.add_argument("--network", choices=["devnet", "mainnet"], default="devnet")
    p_pr.add_argument("--json", action="store_true", dest="as_json")

    p_q = sub.add_parser("quote-pmamm", help="Quote exact Paradigm Gaussian pm-AMM outcome swap")
    p_q.add_argument("--prob", type=float, default=0.55)
    p_q.add_argument("--L0", type=float, default=25000.0)
    p_q.add_argument("--usdc", type=float, default=500.0)
    p_q.add_argument("--side", choices=["YES", "NO"], default="YES")
    p_q.add_argument("--elapsed", type=float, default=0.25)
    p_q.add_argument("--static", action="store_true")

    p_lvr = sub.add_parser("compare-lvr", help="Compare CPMM vs LMSR vs Static/Dynamic pm-AMM LVR bleed")
    p_lvr.add_argument("--prob", type=float, default=0.50)
    p_lvr.add_argument("--liquidity", type=float, default=10000.0)
    p_lvr.add_argument("--vol", type=float, default=0.85)

    p_h = sub.add_parser("hedge", help="Calculate Black-Scholes binary mispricing & Solana Perps delta-hedge")
    p_h.add_argument("--spot", type=float, required=True)
    p_h.add_argument("--strike", type=float, required=True)
    p_h.add_argument("--hours", type=float, default=24.0)
    p_h.add_argument("--vol", type=float, default=85.0)
    p_h.add_argument("--pm-prob", type=float, default=0.45)
    p_h.add_argument("--notional", type=float, default=1000.0)
    p_h.add_argument("--leverage", type=float, default=5.0)

    p_cv = sub.add_parser("commit-vault", help="Simulate PREDICT Commitment Vault bootstrap into pm-AMM pool")
    p_cv.add_argument("--yes-usdc", type=float, default=6500.0)
    p_cv.add_argument("--no-usdc", type=float, default=3500.0)

    p_sv = sub.add_parser("serve", help="Launch SolEdge Host Terminal & Live Solana/Perps Proxy")
    p_sv.add_argument("--host", default="127.0.0.1")
    p_sv.add_argument("--port", type=int, default=8096)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.cmd == "probe":
        d = probe_solana_network(args.network)
        print(json.dumps(d, indent=2))
        return 0
    if args.cmd == "quote-pmamm":
        d = quote_pm_amm_swap(args.prob, args.L0, args.usdc, args.side, args.elapsed, dynamic=not args.static)
        print(json.dumps(d, indent=2))
        return 0
    if args.cmd == "compare-lvr":
        d = simulate_lvr_comparison(args.prob, args.liquidity, args.vol)
        print(json.dumps(d["summary"], indent=2))
        return 0
    if args.cmd == "hedge":
        d = compute_perps_binary_hedge(args.spot, args.strike, args.hours, args.vol, args.pm_prob, args.notional, leverage=args.leverage)
        print(json.dumps(d, indent=2))
        return 0
    if args.cmd == "commit-vault":
        d = simulate_commitment_vault(args.yes_usdc, args.no_usdc)
        print(json.dumps(d, indent=2))
        return 0
    if args.cmd == "serve":
        from .server import run_server

        run_server(host=args.host, port=args.port)
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
