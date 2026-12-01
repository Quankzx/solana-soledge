"""Zero-Dependency HTTP Host Server & Live Solana/Perps Proxy for SolEdge."""

from __future__ import annotations

import json
import os
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, urlparse

from . import __version__
from .perps_hedge import compute_perps_binary_hedge, fetch_live_perps_markets, probe_solana_network
from .pm_amm import quote_pm_amm_swap, simulate_commitment_vault, simulate_lvr_comparison


def _docs_dir() -> str:
    return os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "docs"))


class SolEdgeHandler(SimpleHTTPRequestHandler):
    def __init__(self, *args: Any, **kwargs: Any) -> None:
        super().__init__(*args, directory=_docs_dir(), **kwargs)

    def _send_json(self, status: int, payload: dict[str, Any]) -> None:
        raw = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(raw)))
        self.send_header("Access-Control-Allow-Origin", "*")
        self.end_headers()
        self.wfile.write(raw)

    def _read_json(self) -> dict[str, Any]:
        n = int(self.headers.get("Content-Length", "0"))
        body = self.rfile.read(n) if n > 0 else b"{}"
        return json.loads(body.decode("utf-8", errors="replace"))

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/health":
            self._send_json(200, {"status": "ok", "service": "soledge", "version": __version__})
            return
        if parsed.path == "/api/probe":
            net = qs.get("network", ["devnet"])[0]
            try:
                self._send_json(200, probe_solana_network(net))
            except Exception as exc:
                self._send_json(502, {"error": str(exc)})
            return
        if parsed.path == "/api/perps":
            try:
                self._send_json(200, {"markets": fetch_live_perps_markets()})
            except Exception as exc:
                self._send_json(502, {"error": str(exc)})
            return
        super().do_GET()

    def do_POST(self) -> None:
        try:
            d = self._read_json()
        except Exception as exc:
            self._send_json(400, {"error": str(exc)})
            return

        if self.path == "/api/quote-pmamm":
            res = quote_pm_amm_swap(
                prob_yes=float(d.get("prob_yes", 0.55)),
                L0=float(d.get("L0", 25000.0)),
                usdc_in=float(d.get("usdc_in", 500.0)),
                side=str(d.get("side", "YES")),
                elapsed_frac=float(d.get("elapsed_frac", 0.25)),
                dynamic=bool(d.get("dynamic", True)),
                fee_bps=float(d.get("fee_bps", 30.0)),
            )
            self._send_json(200, res)
            return

        if self.path == "/api/compare-lvr":
            res = simulate_lvr_comparison(
                initial_prob=float(d.get("initial_prob", 0.50)),
                liquidity_usdc=float(d.get("liquidity_usdc", 10000.0)),
                volatility=float(d.get("volatility", 0.85)),
            )
            self._send_json(200, res)
            return

        if self.path == "/api/hedge":
            res = compute_perps_binary_hedge(
                spot_price=float(d.get("spot_price", 72.35)),
                strike_price=float(d.get("strike_price", 75.0)),
                hours_to_expiry=float(d.get("hours_to_expiry", 24.0)),
                annual_vol_pct=float(d.get("annual_vol_pct", 85.0)),
                pm_market_prob=float(d.get("pm_market_prob", 0.36)),
                binary_contracts_usdc=float(d.get("binary_contracts_usdc", 1000.0)),
                perps_funding_apr_pct=float(d.get("perps_funding_apr_pct", 10.95)),
                leverage=float(d.get("leverage", 5.0)),
            )
            self._send_json(200, res)
            return

        if self.path == "/api/commit-vault":
            res = simulate_commitment_vault(
                yes_commit_usdc=float(d.get("yes_commit_usdc", 6500.0)),
                no_commit_usdc=float(d.get("no_commit_usdc", 3500.0)),
            )
            self._send_json(200, res)
            return

        self._send_json(404, {"error": "Unknown endpoint"})

    def log_message(self, format: str, *args: Any) -> None:
        return


def create_server(host: str = "127.0.0.1", port: int = 8096) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), SolEdgeHandler)


def run_server(host: str = "127.0.0.1", port: int = 8096) -> None:
    srv = create_server(host=host, port=port)
    print(f"SolEdge Solana Perps & pm-AMM Terminal listening on http://{host}:{port}")
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        srv.server_close()
