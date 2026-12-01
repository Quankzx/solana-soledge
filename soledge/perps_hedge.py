"""Live Solana RPC Telemetry, Perps Market Feeds & Binary Delta-Hedge Engine."""

from __future__ import annotations

import json
import math
import subprocess
import time
import urllib.request
from typing import Any

from .pm_amm import PM_AMM_DEVNET_PROGRAM_ID, norm_cdf, norm_pdf

SOLANA_RPCS = {
    "devnet": "https://api.devnet.solana.com",
    "mainnet": "https://api.mainnet-beta.solana.com",
}


def _http_json(url: str, post_payload: dict[str, Any] | None = None, timeout: float = 12.0) -> tuple[Any, float]:
    t0 = time.perf_counter()
    body = json.dumps(post_payload).encode("utf-8") if post_payload is not None else None
    headers = {"User-Agent": "SolEdge/0.1.0"}
    if body is not None:
        headers["Content-Type"] = "application/json"
    try:
        req = urllib.request.Request(url, data=body, headers=headers)
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="replace"))
        return data, round((time.perf_counter() - t0) * 1000.0, 2)
    except Exception:
        cmd = ["curl.exe", "-sSL", "--ssl-no-revoke", "--max-time", str(int(timeout)), "-H", "User-Agent: SolEdge/0.1.0", url]
        if post_payload is not None:
            cmd.extend(["-H", "Content-Type: application/json", "-d", json.dumps(post_payload)])
        r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
        ms = round((time.perf_counter() - t0) * 1000.0, 2)
        if r.returncode != 0 or not r.stdout.strip():
            raise RuntimeError(f"HTTP failure for {url}: rc={r.returncode}")
        return json.loads(r.stdout), ms


def probe_solana_network(network: str = "devnet") -> dict[str, Any]:
    """Query live Solana slot, epoch, TPS, and PREDICT pm-AMM program status."""
    rpc = SOLANA_RPCS.get(network.lower(), SOLANA_RPCS["devnet"])
    slot_res, lat_ms = _http_json(rpc, {"jsonrpc": "2.0", "id": 1, "method": "getSlot"})
    epoch_res, _ = _http_json(rpc, {"jsonrpc": "2.0", "id": 2, "method": "getEpochInfo"})
    perf_res, _ = _http_json(rpc, {"jsonrpc": "2.0", "id": 3, "method": "getRecentPerformanceSamples", "params": [1]})

    tps = 0.0
    samples = perf_res.get("result") or []
    if samples and samples[0].get("samplePeriodSecs"):
        tps = round(samples[0]["numTransactions"] / samples[0]["samplePeriodSecs"], 1)

    pm_amm_executable = False
    pm_amm_accounts = None
    if network.lower() == "devnet":
        try:
            acc_res, _ = _http_json(
                rpc,
                {
                    "jsonrpc": "2.0",
                    "id": 4,
                    "method": "getAccountInfo",
                    "params": [PM_AMM_DEVNET_PROGRAM_ID, {"encoding": "base64"}],
                },
            )
            val = (acc_res.get("result") or {}).get("value") or {}
            pm_amm_executable = bool(val.get("executable"))
            gpa_res, _ = _http_json(
                rpc,
                {
                    "jsonrpc": "2.0",
                    "id": 5,
                    "method": "getProgramAccounts",
                    "params": [PM_AMM_DEVNET_PROGRAM_ID, {"encoding": "base64", "dataSlice": {"offset": 0, "length": 8}}],
                },
            )
            pm_amm_accounts = len(gpa_res.get("result") or [])
        except Exception:
            pass

    ep = epoch_res.get("result") or {}
    return {
        "network": network.lower(),
        "rpc": rpc,
        "slot": slot_res.get("result", 0),
        "epoch": ep.get("epoch", 0),
        "tps": tps,
        "rpc_latency_ms": lat_ms,
        "pm_amm_program_id": PM_AMM_DEVNET_PROGRAM_ID if network.lower() == "devnet" else "GV1FM...N16y",
        "pm_amm_executable": pm_amm_executable,
        "pm_amm_live_accounts": pm_amm_accounts,
    }


def fetch_live_perps_markets(symbols: list[str] | None = None) -> list[dict[str, Any]]:
    """Fetch live perpetual futures mark price, index price, basis bps, and annualized funding."""
    wanted = symbols or ["SOLUSDT", "BTCUSDT", "ETHUSDT", "JUPUSDT", "WIFUSDT"]
    out: list[dict[str, Any]] = []
    for sym in wanted:
        try:
            data, lat_ms = _http_json(f"https://fapi.binance.com/fapi/v1/premiumIndex?symbol={sym}")
            mark = float(data["markPrice"])
            idx = float(data["indexPrice"])
            fund_8h = float(data["lastFundingRate"])
            basis_bps = ((mark - idx) / idx) * 10_000.0 if idx > 0 else 0.0
            funding_apr = fund_8h * 3.0 * 365.0 * 100.0
            out.append({
                "symbol": sym.replace("USDT", "-PERP"),
                "raw_symbol": sym,
                "mark_price": round(mark, 4),
                "index_price": round(idx, 4),
                "basis_bps": round(basis_bps, 2),
                "funding_8h_pct": round(fund_8h * 100.0, 4),
                "funding_apr_pct": round(funding_apr, 2),
                "latency_ms": lat_ms,
            })
        except Exception:
            continue
    return out


def compute_perps_binary_hedge(
    spot_price: float,
    strike_price: float,
    hours_to_expiry: float,
    annual_vol_pct: float = 85.0,
    pm_market_prob: float = 0.50,
    binary_contracts_usdc: float = 1000.0,
    perps_funding_apr_pct: float = 10.95,
    leverage: float = 5.0,
) -> dict[str, Any]:
    """Compute Black-Scholes fair binary probability, mispricing edge & Solana Perps delta-hedge.

    For a binary prediction market paying $1 USDC if S_T > K at expiry T:
      Fair Probability = Phi(d2) where d2 = [ln(S/K) - 0.5 * sigma^2 * tau] / (sigma * sqrt(tau))
      Digital Delta (per $1 payout) = phi(d2) / (S * sigma * sqrt(tau))
    """
    S = max(1e-6, spot_price)
    K = max(1e-6, strike_price)
    tau = max(1e-5, hours_to_expiry / (24.0 * 365.0))
    sigma = max(0.05, annual_vol_pct / 100.0)
    vol_sqrt_t = sigma * math.sqrt(tau)

    d2 = (math.log(S / K) - 0.5 * sigma * sigma * tau) / vol_sqrt_t
    fair_prob = norm_cdf(d2)
    edge_bps = (fair_prob - pm_market_prob) * 10_000.0

    # Digital option delta: how many underlying units (e.g. SOL) to short/long on Perps to hedge
    delta_per_contract = norm_pdf(d2) / (S * vol_sqrt_t)
    hedge_units = delta_per_contract * binary_contracts_usdc
    # Cap extreme pin-risk gamma hedge at 10x binary notional for practical risk limits
    hedge_notional_usdc = min(binary_contracts_usdc * 10.0, hedge_units * S)
    hedge_units_capped = hedge_notional_usdc / S
    lev = max(1.0, min(50.0, leverage))
    margin_required_usdc = hedge_notional_usdc / lev
    liq_move_pct = (1.0 / lev) * 90.0  # ~90% maintenance margin buffer

    funding_carry_usdc = hedge_notional_usdc * (perps_funding_apr_pct / 100.0) * tau
    direction = "BUY YES + SHORT PERP" if edge_bps >= 0 else "BUY NO + LONG PERP"

    return {
        "spot_price": round(S, 4),
        "strike_price": round(K, 4),
        "hours_to_expiry": hours_to_expiry,
        "annual_vol_pct": annual_vol_pct,
        "fair_prob_yes": round(fair_prob, 4),
        "pm_market_prob_yes": round(pm_market_prob, 4),
        "mispricing_edge_bps": round(edge_bps, 1),
        "signal": direction,
        "binary_notional_usdc": round(binary_contracts_usdc, 2),
        "perp_hedge_units": round(hedge_units_capped, 4),
        "perp_hedge_notional_usdc": round(hedge_notional_usdc, 2),
        "leverage": lev,
        "margin_required_usdc": round(margin_required_usdc, 2),
        "liquidation_buffer_pct": round(liq_move_pct, 2),
        "est_funding_carry_usdc": round(funding_carry_usdc, 4),
    }
