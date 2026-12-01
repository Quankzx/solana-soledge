// SolEdge Interactive Terminal — Dual-Mode (Live Local Solana/Perps Proxy + Pure-JS Gaussian Math Fallback)

let useLocalApi = false;
let snapshot = null;
let livePerps = [];

const SQRT2 = Math.SQRT2;
const INV_SQRT2PI = 1 / Math.sqrt(2 * Math.PI);

function normPdf(z) { return INV_SQRT2PI * Math.exp(-0.5 * z * z); }
function erf(x) {
  const sign = x < 0 ? -1 : 1;
  const a = Math.abs(x);
  const t = 1 / (1 + 0.3275911 * a);
  const y = 1 - (((((1.061405429 * t - 1.453152027) * t + 1.421413741) * t - 0.284496736) * t + 0.254829592) * t) * Math.exp(-a * a);
  return sign * y;
}
function normCdf(z) { return 0.5 * (1 + erf(z / SQRT2)); }
function normPpf(p) {
  const pc = Math.max(1e-7, Math.min(1 - 1e-7, p));
  let z = Math.log(pc / (1 - pc)) / 1.702;
  for (let i = 0; i < 12; i++) {
    const err = normCdf(z) - pc;
    if (Math.abs(err) < 1e-12) break;
    z -= err / Math.max(normPdf(z), 1e-15);
  }
  return z;
}
function reservesFromProb(p, L) {
  const pc = Math.max(0.005, Math.min(0.995, p));
  const z = normPpf(pc);
  const y = L * z * pc + L * normPdf(z);
  return [Math.max(0, y - L * z), Math.max(0, y)];
}
function solveX(yNew, L, guess) {
  let x = guess;
  for (let i = 0; i < 40; i++) {
    const z = (yNew - x) / L;
    const f = (yNew - x) * normCdf(z) + L * normPdf(z) - yNew;
    if (Math.abs(f) < 1e-11) return Math.max(0, x);
    x = Math.max(0, x - f / Math.min(-1e-12, -normCdf(z)));
  }
  return Math.max(0, x);
}
function solveY(xNew, L, guess) {
  let y = guess;
  for (let i = 0; i < 40; i++) {
    const z = (y - xNew) / L;
    const f = (y - xNew) * normCdf(z) + L * normPdf(z) - y;
    if (Math.abs(f) < 1e-11) return Math.max(0, y);
    y = Math.max(0, y - f / Math.min(-1e-12, normCdf(z) - 1));
  }
  return Math.max(0, y);
}

function localQuote(prob, L0, usdc, side, elapsed, dyn) {
  const L = dyn ? L0 * Math.sqrt(Math.max(0.02, 1 - Math.max(0, Math.min(0.98, elapsed)))) : L0;
  const [x0, y0] = reservesFromProb(prob, L);
  const p0 = normCdf((y0 - x0) / L);
  const net = usdc * 0.997;
  let x1, y1, out, spotSide;
  if (side === "YES") {
    y1 = y0 + net; x1 = solveX(y1, L, x0); out = net + Math.max(0, x0 - x1); spotSide = p0;
  } else {
    x1 = x0 + net; y1 = solveY(x1, L, y0); out = net + Math.max(0, y0 - y1); spotSide = 1 - p0;
  }
  const p1 = normCdf((y1 - x1) / L);
  const eff = out > 0 ? usdc / out : 1;
  const z1 = (y1 - x1) / L;
  const res = Math.abs((y1 - x1) * normCdf(z1) + L * normPdf(z1) - y1);
  return {
    effective_L: +L.toFixed(1), prob_yes_before: +p0.toFixed(4), prob_yes_after: +p1.toFixed(4),
    tokens_out: +out.toFixed(2), max_payout_usdc: +out.toFixed(2),
    effective_price_usdc: +eff.toFixed(4), slippage_bps: +(((eff - spotSide) / spotSide) * 10000).toFixed(1),
    invariant_residual: res
  };
}

function localHedge(S, K, hrs, volPct, pmProb, notional, fundApr, lev) {
  const tau = Math.max(1e-5, hrs / (24 * 365));
  const sig = Math.max(0.05, volPct / 100);
  const vst = sig * Math.sqrt(tau);
  const d2 = (Math.log(S / K) - 0.5 * sig * sig * tau) / vst;
  const fair = normCdf(d2);
  const edgeBps = (fair - pmProb) * 10000;
  const delta = normPdf(d2) / (S * vst);
  const hedgeNotional = Math.min(notional * 10, delta * notional * S);
  return {
    fair_prob_yes: +fair.toFixed(4), pm_market_prob_yes: +pmProb.toFixed(4),
    mispricing_edge_bps: +edgeBps.toFixed(1),
    signal: edgeBps >= 0 ? "BUY YES + SHORT PERP" : "BUY NO + LONG PERP",
    perp_hedge_units: +(hedgeNotional / S).toFixed(4),
    perp_hedge_notional_usdc: +hedgeNotional.toFixed(2),
    margin_required_usdc: +(hedgeNotional / lev).toFixed(2),
    liquidation_buffer_pct: +((1 / lev) * 90).toFixed(1),
    est_funding_carry_usdc: +(hedgeNotional * (fundApr / 100) * tau).toFixed(4)
  };
}

function localVault(yesU, noU) {
  const tot = yesU + noU;
  const p0 = yesU / tot;
  const L0 = tot / Math.max(1e-4, normPdf(normPpf(p0)));
  const [x0, y0] = reservesFromProb(p0, L0);
  return { total_tvl_usdc: tot, opening_prob_yes: +p0.toFixed(4), initial_L0: +L0.toFixed(1), initial_yes_reserves: +x0.toFixed(1), initial_no_reserves: +y0.toFixed(1) };
}

function renderNetKpis(dev, main) {
  document.getElementById("net-kpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">Solana Devnet Slot</div><div class="kpi-val green">#${(dev.slot || 0).toLocaleString()}</div><div class="kpi-sub">${dev.tps} TPS · Epoch ${dev.epoch}</div></div>
    <div class="kpi"><div class="kpi-label">PREDICT pm-AMM (Devnet)</div><div class="kpi-val purple">${(dev.pm_amm_live_accounts || 0).toLocaleString()} accts</div><div class="kpi-sub">EvWE8L...75yV · Executable ✓</div></div>
    <div class="kpi"><div class="kpi-label">Solana Mainnet Slot</div><div class="kpi-val cyan">#${(main.slot || 0).toLocaleString()}</div><div class="kpi-sub">${main.tps} TPS · Epoch ${main.epoch}</div></div>
    <div class="kpi"><div class="kpi-label">Invariant Math</div><div class="kpi-val green">Gaussian</div><div class="kpi-sub">Paradigm pm-AMM · 0 Deps</div></div>
  `;
}

function renderQuote(q) {
  document.getElementById("quote-kpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">Tokens Out ($1/win)</div><div class="kpi-val green">${q.tokens_out}</div></div>
    <div class="kpi"><div class="kpi-label">Eff. Price</div><div class="kpi-val cyan">$${q.effective_price_usdc}</div></div>
    <div class="kpi"><div class="kpi-label">YES Prob Shift</div><div class="kpi-val purple">${(q.prob_yes_before*100).toFixed(1)}% → ${(q.prob_yes_after*100).toFixed(1)}%</div></div>
    <div class="kpi"><div class="kpi-label">Slippage</div><div class="kpi-val ${q.slippage_bps > 150 ? "warn" : "green"}">${q.slippage_bps} bps</div></div>
  `;
  document.getElementById("q-res").textContent = Number(q.invariant_residual || 0).toExponential(2);
}

function renderLvr(lvr) {
  const s = lvr.summary;
  document.getElementById("lvr-kpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">CPMM Bleed</div><div class="kpi-val bad">${s.cpmm_total_lvr_pct}%</div></div>
    <div class="kpi"><div class="kpi-label">LMSR Bleed</div><div class="kpi-val warn">${s.lmsr_total_lvr_pct}%</div></div>
    <div class="kpi"><div class="kpi-label">Dynamic pm-AMM</div><div class="kpi-val green">${s.dynamic_pm_total_lvr_pct}%</div></div>
    <div class="kpi"><div class="kpi-label">LP Saved ($10k)</div><div class="kpi-val cyan">$${s.lp_capital_saved_vs_cpmm_usdc}</div></div>
  `;
  const tr = lvr.trace || [];
  const maxY = Math.max(10, ...tr.map(p => p.cpmm_lvr_pct)) * 1.1;
  const W = 600, H = 235, padL = 46, padB = 34, padT = 26, padR = 16;
  const xOf = f => padL + f * (W - padL - padR);
  const yOf = v => padT + (1 - v / maxY) * (H - padT - padB);
  const pathOf = key => tr.map((p, i) => `${i === 0 ? "M" : "L"}${xOf(p.time_frac).toFixed(1)},${yOf(p[key]).toFixed(1)}`).join(" ");
  document.getElementById("lvr-svg").innerHTML = `
    <rect width="${W}" height="${H}" fill="#070915"/>
    <text x="12" y="17" fill="#93a0c7" font-size="10.5" font-family="monospace">CUMULATIVE LP LVR BLEED (% OF CAPITAL) FROM t=0 TO EXPIRY T</text>
    <line x1="${padL}" y1="${H-padB}" x2="${W-padR}" y2="${H-padB}" stroke="#20284c"/>
    <path d="${pathOf("cpmm_lvr_pct")}" fill="none" stroke="#ef4444" stroke-width="2.4"/>
    <path d="${pathOf("lmsr_lvr_pct")}" fill="none" stroke="#f59e0b" stroke-width="2.2"/>
    <path d="${pathOf("static_pm_lvr_pct")}" fill="none" stroke="#9945ff" stroke-width="2.2"/>
    <path d="${pathOf("dynamic_pm_lvr_pct")}" fill="none" stroke="#14f195" stroke-width="2.8"/>
    <text x="12" y="${H-10}" fill="#ef4444" font-size="10.5" font-family="monospace">━ CPMM (${s.cpmm_total_lvr_pct}%)</text>
    <text x="148" y="${H-10}" fill="#f59e0b" font-size="10.5" font-family="monospace">━ LMSR (${s.lmsr_total_lvr_pct}%)</text>
    <text x="280" y="${H-10}" fill="#d8b4fe" font-size="10.5" font-family="monospace">━ Static pm (${s.static_pm_total_lvr_pct}%)</text>
    <text x="430" y="${H-10}" fill="#14f195" font-size="10.5" font-family="monospace">━ Dynamic pm (${s.dynamic_pm_total_lvr_pct}%)</text>
  `;
}

function renderHedge(h) {
  document.getElementById("hedge-signal").textContent =
    `SIGNAL: ${h.signal}  |  Fair Prob: ${(h.fair_prob_yes*100).toFixed(1)}% vs Market: ${(h.pm_market_prob_yes*100).toFixed(1)}%  |  Edge: ${h.mispricing_edge_bps > 0 ? "+" : ""}${h.mispricing_edge_bps} bps`;
  document.getElementById("hedge-kpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">Black-Scholes Fair</div><div class="kpi-val green">${(h.fair_prob_yes*100).toFixed(2)}%</div></div>
    <div class="kpi"><div class="kpi-label">Mispricing Edge</div><div class="kpi-val cyan">${h.mispricing_edge_bps} bps</div></div>
    <div class="kpi"><div class="kpi-label">Perp Delta Hedge</div><div class="kpi-val purple">${h.perp_hedge_units} units</div><div class="kpi-sub">$${h.perp_hedge_notional_usdc.toLocaleString()} notional</div></div>
    <div class="kpi"><div class="kpi-label">Perp Margin Needed</div><div class="kpi-val">${h.margin_required_usdc} USDC</div><div class="kpi-sub">Liq buffer: ±${h.liquidation_buffer_pct}%</div></div>
    <div class="kpi"><div class="kpi-label">Est. Funding Carry</div><div class="kpi-val green">$${h.est_funding_carry_usdc}</div></div>
  `;
}

function renderPerps(list) {
  livePerps = list || [];
  document.getElementById("perps-tbody").innerHTML = livePerps.map(m => `
    <tr>
      <td><strong>${m.symbol}</strong></td>
      <td style="color:var(--sol-green);">$${Number(m.mark_price).toLocaleString()}</td>
      <td>$${Number(m.index_price).toLocaleString()}</td>
      <td>${m.basis_bps} bps</td>
      <td style="color:${m.funding_apr_pct >= 0 ? "#14f195" : "#fca5a5"}">${m.funding_apr_pct}%</td>
    </tr>
  `).join("");
  const sel = document.getElementById("h-asset");
  sel.innerHTML = livePerps.map((m, i) => `<option value="${i}">${m.symbol} ($${m.mark_price})</option>`).join("");
}

function renderVault(v) {
  document.getElementById("vault-kpis").innerHTML = `
    <div class="kpi"><div class="kpi-label">Opening YES Prob</div><div class="kpi-val green">${(v.opening_prob_yes*100).toFixed(1)}%</div></div>
    <div class="kpi"><div class="kpi-label">Initial L₀</div><div class="kpi-val purple">${Number(v.initial_L0).toLocaleString()}</div></div>
    <div class="kpi"><div class="kpi-label">YES Reserves (x₀)</div><div class="kpi-val cyan">${Number(v.initial_yes_reserves).toLocaleString()}</div></div>
    <div class="kpi"><div class="kpi-label">NO Reserves (y₀)</div><div class="kpi-val">${Number(v.initial_no_reserves).toLocaleString()}</div></div>
  `;
}

async function doQuote() {
  const p = +document.getElementById("q-prob").value, L0 = +document.getElementById("q-L0").value,
        u = +document.getElementById("q-usdc").value, s = document.getElementById("q-side").value,
        el = +document.getElementById("q-elapsed").value, dyn = document.getElementById("q-dyn").value === "true";
  if (useLocalApi) {
    const r = await fetch("/api/quote-pmamm", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({ prob_yes: p, L0, usdc_in: u, side: s, elapsed_frac: el, dynamic: dyn }) });
    renderQuote(await r.json());
  } else {
    renderQuote(localQuote(p, L0, u, s, el, dyn));
  }
}

async function doHedge() {
  const S = +document.getElementById("h-spot").value, K = +document.getElementById("h-strike").value,
        hrs = +document.getElementById("h-hours").value, vol = +document.getElementById("h-vol").value,
        pm = +document.getElementById("h-pmprob").value, not = +document.getElementById("h-notional").value,
        lev = +document.getElementById("h-lev").value;
  const sel = livePerps[+document.getElementById("h-asset").value || 0];
  const fund = sel ? sel.funding_apr_pct : 10.95;
  if (useLocalApi) {
    const r = await fetch("/api/hedge", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({ spot_price: S, strike_price: K, hours_to_expiry: hrs, annual_vol_pct: vol, pm_market_prob: pm, binary_contracts_usdc: not, perps_funding_apr_pct: fund, leverage: lev }) });
    renderHedge(await r.json());
  } else {
    renderHedge(localHedge(S, K, hrs, vol, pm, not, fund, lev));
  }
}

async function doVault() {
  const y = +document.getElementById("v-yes").value, n = +document.getElementById("v-no").value;
  if (useLocalApi) {
    const r = await fetch("/api/commit-vault", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({ yes_commit_usdc: y, no_commit_usdc: n }) });
    renderVault(await r.json());
  } else {
    renderVault(localVault(y, n));
  }
}

document.querySelectorAll(".tab-btn").forEach(btn => {
  btn.addEventListener("click", () => {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b === btn));
    document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === `tab-${btn.dataset.tab}`));
  });
});

document.getElementById("btn-quote").addEventListener("click", doQuote);
document.getElementById("btn-hedge").addEventListener("click", doHedge);
document.getElementById("btn-vault").addEventListener("click", doVault);
document.getElementById("btn-lvr").addEventListener("click", async () => {
  if (useLocalApi) {
    const r = await fetch("/api/compare-lvr", { method: "POST", headers: {"Content-Type":"application/json"}, body: JSON.stringify({}) });
    renderLvr(await r.json());
  } else if (snapshot) renderLvr(snapshot.default_lvr);
});
document.getElementById("h-asset").addEventListener("change", () => {
  const m = livePerps[+document.getElementById("h-asset").value || 0];
  if (m) {
    document.getElementById("h-spot").value = m.mark_price;
    document.getElementById("h-strike").value = +(m.mark_price * 1.03).toFixed(2);
    doHedge();
  }
});

(async function boot() {
  const params = new URLSearchParams(window.location.search);
  const t = params.get("tab");
  if (t) {
    document.querySelectorAll(".tab-btn").forEach(b => b.classList.toggle("active", b.dataset.tab === t));
    document.querySelectorAll(".panel").forEach(p => p.classList.toggle("active", p.id === `tab-${t}`));
  }

  try {
    const r = await fetch("live-snapshot.json", { cache: "no-store" });
    if (r.ok) snapshot = await r.json();
  } catch (_) {}

  const badge = document.getElementById("mode-badge");
  try {
    const h = await fetch("/api/health", { cache: "no-store" });
    if (h.ok && (await h.json()).status === "ok") {
      useLocalApi = true;
      badge.className = "pill live";
      badge.textContent = "● Live Solana & Perps Local Engine v0.1.0";
    }
  } catch (_) {}
  if (!useLocalApi) {
    badge.className = "pill purple";
    badge.textContent = "● Solana Devnet/Mainnet Snapshot (Static Mode)";
  }

  if (snapshot) {
    renderNetKpis(snapshot.devnet, snapshot.mainnet);
    renderPerps(snapshot.perps);
    renderLvr(snapshot.default_lvr);
    if (snapshot.perps && snapshot.perps[0]) {
      document.getElementById("h-spot").value = snapshot.perps[0].mark_price;
      document.getElementById("h-strike").value = +(snapshot.perps[0].mark_price * 1.03).toFixed(2);
    }
  }
  await Promise.all([doQuote(), doHedge(), doVault()]);
})();
