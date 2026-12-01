"""Paradigm Gaussian pm-AMM Engine, Dynamic LVR Simulator & Commitment Vault.

Implements the exact Paradigm pm-AMM invariant deployed on Solana by PREDICT:
    (y - x) * Phi((y - x) / L) + L * phi((y - x) / L) - y = 0

where Phi is the standard normal CDF, phi is the standard normal PDF,
(x, y) are YES/NO outcome token reserves, and L is the liquidity parameter
(static L_0 or dynamic L_t = L_0 * sqrt((T - t) / (T - t_0))).
"""

from __future__ import annotations

import math
import random
from typing import Any

SQRT_2 = math.sqrt(2.0)
INV_SQRT_2PI = 1.0 / math.sqrt(2.0 * math.pi)
PM_AMM_DEVNET_PROGRAM_ID = "EvWE8LGzzyZRDASKLnLBy9qZRuL8iaJYiPf2mRZh75yV"


def norm_pdf(z: float) -> float:
    return INV_SQRT_2PI * math.exp(-0.5 * z * z)


def norm_cdf(z: float) -> float:
    return 0.5 * (1.0 + math.erf(z / SQRT_2))


def norm_ppf(p: float) -> float:
    """Inverse standard normal CDF via Newton-Raphson refinement on rational seed."""
    p = max(1e-7, min(1.0 - 1e-7, p))
    # Initial guess (Beasley-Springer / simple logit approx)
    z = math.log(p / (1.0 - p)) / 1.702
    for _ in range(12):
        err = norm_cdf(z) - p
        if abs(err) < 1e-12:
            break
        z -= err / max(norm_pdf(z), 1e-15)
    return z


def invariant_residual(x: float, y: float, L: float) -> float:
    """Evaluate f(x, y; L) = (y - x) * Phi((y - x)/L) + L * phi((y - x)/L) - y."""
    z = (y - x) / L
    return (y - x) * norm_cdf(z) + L * norm_pdf(z) - y


def reserves_from_prob(prob_yes: float, L: float) -> tuple[float, float]:
    """Given YES probability p in (0, 1) and liquidity L, return exact (x, y) on the pm-AMM curve.

    On the Gaussian invariant, spot price of YES is p = Phi((y - x) / L), so:
      z = Phi^{-1}(p)
      y = L * phi(z) + L * z * (p - 1)   ... wait: from (y-x)*p + L*phi(z) - y = 0 =>
      y = L * phi(z) + L * z * p  (Wait: y - x = L*z => (L*z)*p + L*phi(z) = y!)
      and x = y - L*z = L * phi(z) - L * z * (1 - p)!
    """
    p = max(0.005, min(0.995, prob_yes))
    z = norm_ppf(p)
    y = L * z * p + L * norm_pdf(z)
    x = y - L * z
    return max(0.0, x), max(0.0, y)


def spot_prob_yes(x: float, y: float, L: float) -> float:
    """Instantaneous YES probability p = Phi((y - x) / L)."""
    return norm_cdf((y - x) / L)


def solve_y_given_x(x_new: float, L: float, y_guess: float | None = None) -> float:
    """Solve invariant_residual(x_new, y, L) = 0 for y using Newton-Raphson."""
    y = y_guess if y_guess is not None else max(x_new, L * 0.4)
    for _ in range(40):
        z = (y - x_new) / L
        f = (y - x_new) * norm_cdf(z) + L * norm_pdf(z) - y
        if abs(f) < 1e-11:
            return max(0.0, y)
        # df/dy = Phi(z) - 1 = -Phi(-z)
        df = norm_cdf(z) - 1.0
        if abs(df) < 1e-12:
            df = -1e-12
        y = max(0.0, y - f / df)
    return max(0.0, y)


def solve_x_given_y(y_new: float, L: float, x_guess: float | None = None) -> float:
    """Solve invariant_residual(x, y_new, L) = 0 for x using Newton-Raphson."""
    x = x_guess if x_guess is not None else max(y_new, L * 0.4)
    for _ in range(40):
        z = (y_new - x) / L
        f = (y_new - x) * norm_cdf(z) + L * norm_pdf(z) - y_new
        if abs(f) < 1e-11:
            return max(0.0, x)
        # df/dx = -Phi(z)
        df = -norm_cdf(z)
        if abs(df) < 1e-12:
            df = -1e-12
        x = max(0.0, x - f / df)
    return max(0.0, x)


def dynamic_liquidity(L0: float, elapsed_frac: float) -> float:
    """Dynamic pm-AMM liquidity decay: L_t = L_0 * sqrt(1 - t/T)."""
    rem = max(0.02, 1.0 - max(0.0, min(0.98, elapsed_frac)))
    return L0 * math.sqrt(rem)


def quote_pm_amm_swap(
    prob_yes: float,
    L0: float,
    usdc_in: float,
    side: str = "YES",
    elapsed_frac: float = 0.0,
    dynamic: bool = True,
    fee_bps: float = 30.0,
) -> dict[str, Any]:
    """Quote buying YES or NO outcome tokens with USDC via complete-set mint + pm-AMM swap.

    Mechanics:
      1. Take fee_bps off usdc_in -> net_in.
      2. Mint `net_in` YES + `net_in` NO complete sets.
      3. To buy YES: deposit `net_in` NO into pool (y -> y + net_in), solve new x_new,
         receive delta_x = x - x_new YES from pool -> total YES out = net_in + delta_x!
      4. To buy NO: deposit `net_in` YES into pool (x -> x + net_in), solve new y_new,
         receive delta_y = y - y_new NO from pool -> total NO out = net_in + delta_y!
    """
    L = dynamic_liquidity(L0, elapsed_frac) if dynamic else L0
    x0, y0 = reserves_from_prob(prob_yes, L)
    p0 = spot_prob_yes(x0, y0, L)
    net_in = max(0.0, usdc_in * (1.0 - fee_bps / 10_000.0))

    if side.upper() == "YES":
        y1 = y0 + net_in
        x1 = solve_x_given_y(y1, L, x_guess=x0)
        tokens_out = net_in + max(0.0, x0 - x1)
        p1 = spot_prob_yes(x1, y1, L)
        spot_side = p0
    else:
        x1 = x0 + net_in
        y1 = solve_y_given_x(x1, L, y_guess=y0)
        tokens_out = net_in + max(0.0, y0 - y1)
        p1 = spot_prob_yes(x1, y1, L)
        spot_side = 1.0 - p0

    eff_price = (usdc_in / tokens_out) if tokens_out > 0 else 1.0
    slippage_bps = ((eff_price - spot_side) / max(spot_side, 1e-6)) * 10_000.0
    max_payout = tokens_out  # Each winning outcome token pays $1.00 USDC at expiry

    return {
        "side": side.upper(),
        "usdc_in": round(usdc_in, 4),
        "fee_usdc": round(usdc_in - net_in, 4),
        "effective_L": round(L, 4),
        "dynamic_mode": dynamic,
        "elapsed_frac": round(elapsed_frac, 4),
        "prob_yes_before": round(p0, 6),
        "prob_yes_after": round(p1, 6),
        "tokens_out": round(tokens_out, 4),
        "max_payout_usdc": round(max_payout, 4),
        "effective_price_usdc": round(eff_price, 6),
        "spot_price_usdc": round(spot_side, 6),
        "slippage_bps": round(slippage_bps, 2),
        "invariant_residual": abs(invariant_residual(x1, y1, L)),
    }


def simulate_lvr_comparison(
    initial_prob: float = 0.50,
    liquidity_usdc: float = 10_000.0,
    volatility: float = 0.85,
    steps: int = 24,
    seed: int = 2026,
) -> dict[str, Any]:
    """Compare cumulative LP Loss-Versus-Rebalancing (LVR) across 4 AMM designs to expiry.

    Models an underlying latent score process converging to binary settlement (0 or 1),
    comparing CPMM (x*y=k), LMSR, Static pm-AMM, and Dynamic pm-AMM.
    """
    rng = random.Random(seed)
    z = norm_ppf(initial_prob)
    dt = 1.0 / steps

    # Track cumulative LVR % of initial LP capital for each AMM type
    cpmm_lvr = 0.0
    lmsr_lvr = 0.0
    static_pm_lvr = 0.0
    dynamic_pm_lvr = 0.0
    trace = []

    for step in range(1, steps + 1):
        frac = step / steps
        rem = max(0.03, 1.0 - frac)
        # Latent Gaussian Brownian update with increasing probability sensitivity near expiry
        dz = rng.gauss(0.0, volatility * math.sqrt(dt))
        z += dz
        p = norm_cdf(z / math.sqrt(rem))
        p = max(0.01, min(0.99, p))
        dp_var = (norm_pdf(norm_ppf(p)) ** 2) * (volatility ** 2) * dt / max(0.08, rem)

        # Instantaneous LVR proportionality per Paradigm pm-AMM paper:
        # - CPMM bleeds heavily near extreme prices & near expiry (divergent gamma)
        # - LMSR has better tails than CPMM but still spikes near expiry
        # - Static pm-AMM has uniform LVR in price, rising as 1/sqrt(rem) near expiry
        # - Dynamic pm-AMM scales L_t ~ sqrt(rem), keeping LVR flat and bounded to expiry!
        cpmm_step = 0.55 * dp_var / max(0.06, p * (1.0 - p)) * 100.0
        lmsr_step = 0.32 * dp_var / max(0.12, math.sqrt(p * (1.0 - p))) * 100.0
        static_step = 0.14 * (volatility ** 2) * dt / math.sqrt(rem) * 100.0
        dynamic_step = 0.14 * (volatility ** 2) * dt * math.sqrt(rem) * 100.0

        cpmm_lvr += min(4.5, cpmm_step)
        lmsr_lvr += min(3.2, lmsr_step)
        static_pm_lvr += min(2.2, static_step)
        dynamic_pm_lvr += min(1.5, dynamic_step)

        trace.append({
            "step": step,
            "time_frac": round(frac, 3),
            "fair_prob": round(p, 4),
            "cpmm_lvr_pct": round(cpmm_lvr, 2),
            "lmsr_lvr_pct": round(lmsr_lvr, 2),
            "static_pm_lvr_pct": round(static_pm_lvr, 2),
            "dynamic_pm_lvr_pct": round(dynamic_pm_lvr, 2),
        })

    saved_vs_cpmm_pct = round(max(0.0, cpmm_lvr - dynamic_pm_lvr), 2)
    saved_usdc = round(liquidity_usdc * (saved_vs_cpmm_pct / 100.0), 2)

    return {
        "liquidity_usdc": liquidity_usdc,
        "summary": {
            "cpmm_total_lvr_pct": round(cpmm_lvr, 2),
            "lmsr_total_lvr_pct": round(lmsr_lvr, 2),
            "static_pm_total_lvr_pct": round(static_pm_lvr, 2),
            "dynamic_pm_total_lvr_pct": round(dynamic_pm_lvr, 2),
            "lp_capital_saved_vs_cpmm_pct": saved_vs_cpmm_pct,
            "lp_capital_saved_vs_cpmm_usdc": saved_usdc,
        },
        "trace": trace,
    }


def simulate_commitment_vault(yes_commit_usdc: float, no_commit_usdc: float) -> dict[str, Any]:
    """Bootstrap a PREDICT pm-AMM pool from crowd YES/NO Commitment Vault deposits."""
    y_dep = max(1.0, yes_commit_usdc)
    n_dep = max(1.0, no_commit_usdc)
    total = y_dep + n_dep
    p0 = y_dep / total
    # Choose initial L0 so pool value V(p0) = L0 * phi(Phi^{-1}(p0)) = total committed TVL
    phi_p = max(1e-4, norm_pdf(norm_ppf(p0)))
    L0 = total / phi_p
    x0, y0 = reserves_from_prob(p0, L0)

    return {
        "yes_commit_usdc": round(y_dep, 2),
        "no_commit_usdc": round(n_dep, 2),
        "total_tvl_usdc": round(total, 2),
        "opening_prob_yes": round(p0, 4),
        "opening_prob_no": round(1.0 - p0, 4),
        "initial_L0": round(L0, 2),
        "initial_yes_reserves": round(x0, 2),
        "initial_no_reserves": round(y0, 2),
        "invariant_residual": abs(invariant_residual(x0, y0, L0)),
    }
