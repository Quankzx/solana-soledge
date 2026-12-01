# SolEdge — Unified Solana Perpetuals & Paradigm `pm-AMM` Prediction Market Terminal

[![License: MIT](https://img.shields.io/badge/License-MIT-14f195.svg)](LICENSE)
[![Solana Foundation Hackathon](https://img.shields.io/badge/Solana%20Hackathon-Perps%20%26%20Prediction%20Markets-9945ff.svg)](https://hackathons.solana.com/hackathons/perps-and-prediction-markets)
[![Python 3.10+ Zero Deps](https://img.shields.io/badge/Python-3.10%2B%20(Zero%20Deps)-00d4ff.svg)](pyproject.toml)

**SolEdge** bridges both halves of the **Solana Foundation Perps & Prediction Markets Hackathon** (Dec 1–8, 2026) in a single, zero-dependency developer CLI and live interactive risk/execution terminal.

- **Live Interactive Terminal (GitHub Pages):** https://quankzx.github.io/solana-soledge/
- **Verified Solana Devnet `pm-AMM` Program:** `EvWE8LGzzyZRDASKLnLBy9qZRuL8iaJYiPf2mRZh75yV` (PREDICT open-source Paradigm `pm-AMM`)

---

## Core Modules

1. **Exact Paradigm Gaussian `pm-AMM` Pricer (`soledge/pm_amm.py`):**
   - Solves $(y - x)\Phi\left(\frac{y - x}{L}\right) + L\phi\left(\frac{y - x}{L}\right) - y = 0$ via Newton-Raphson to $< 10^{-10}$ residual accuracy.
   - Supports **Static** ($L_0$) and **Dynamic** ($L_t = L_0\sqrt{1 - t/T}$) liquidity decay plus complete-set mint/swap outcome quoting with exact slippage in bps.
2. **4-Curve LP LVR Bleed Simulator (`compare-lvr`):**
   - Quantifies cumulative Loss-Versus-Rebalancing (LVR) from $t = 0$ to expiry $T$ across **CPMM (`x·y=k`)**, **Hanson LMSR**, **Static `pm-AMM`**, and **Dynamic `pm-AMM`**, demonstrating how dynamic Gaussian liquidity protects Solana prediction-market LPs.
3. **Cross-Venue Perps ↔ Prediction Market Delta-Hedge Engine (`soledge/perps_hedge.py`):**
   - Pulls live Perps mark/index/funding rates (`SOL-PERP`, `BTC-PERP`, `ETH-PERP`, `JUP-PERP`, `WIF-PERP`) alongside live Solana Devnet & Mainnet RPC slots/TPS.
   - Computes Black-Scholes digital fair probability $\Phi(d_2)$ vs `pm-AMM` quote to flag **Mispricing Edge (bps)** and sizes the exact **Solana Perps Delta-Hedge**, margin requirement, liquidation buffer, and funding carry.
4. **PREDICT Commitment Vault Bootstrapper (`commit-vault`):**
   - Models crowd YES/NO USDC commits into exact opening probability $p_0$ and initial Gaussian pool reserves $(x_0, y_0, L_0)$.

## Quickstart

```bash
git clone https://github.com/Quankzx/solana-soledge.git
cd solana-soledge

# Run automated test suite (8/8 tests)
python -m unittest discover -s tests -v

# Probe live Solana Devnet + PREDICT pm-AMM executable & account count
python -m soledge.cli probe --network devnet

# Quote a Gaussian pm-AMM outcome swap & compare LP LVR bleed
python -m soledge.cli quote-pmamm --prob 0.55 --usdc 500 --side YES
python -m soledge.cli compare-lvr

# Compute Black-Scholes binary mispricing & Solana Perps delta-hedge
python -m soledge.cli hedge --spot 72.35 --strike 74.50 --hours 24 --pm-prob 0.34

# Launch the interactive Host Terminal
python -m soledge.cli serve --port 8096
```

## License

MIT License — see [LICENSE](LICENSE).
