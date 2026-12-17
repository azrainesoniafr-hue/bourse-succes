/**
 * ValidationChart — Recharts visualisation for one strategy × symbol validation.
 *
 * Displays three sections:
 *   1. Walk-Forward Sharpe timeline (LineChart per OOS window)
 *   2. Equity curve from in-sample simulation (AreaChart)
 *   3. Test metrics summary grid with p-value badges
 *   4. Monte-Carlo summary (resampled in-sample trades)
 */
import React, { useMemo } from "react";
import {
  LineChart,
  Line,
  AreaChart,
  Area,
  XAxis,
  YAxis,
  CartesianGrid,
  Tooltip,
  ReferenceLine,
  ResponsiveContainer,
} from "recharts";
import { Badge } from "@/components/ui/badge";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";

function fmt(val, digits = 3) {
  if (val == null || !Number.isFinite(Number(val))) return "—";
  return Number(val).toFixed(digits);
}

function PValueBadge({ label, value }) {
  const v = Number(value);
  const ok = Number.isFinite(v) && v < 0.05;
  return (
    <div className="flex flex-col items-center gap-1">
      <span className="text-xs text-slate-400">{label}</span>
      <Badge
        className={ok ? "bg-emerald-700 text-white" : "bg-red-800 text-white"}
      >
        p={fmt(value, 3)}
      </Badge>
    </div>
  );
}

// A window of 2-3 near-identical trades gives a Sharpe of several thousand: it would flatten the chart.
const WF_CHART_LIMIT = 20;

function MetricBox({ label, value, good, unit = "" }) {
  return (
    <div className="flex flex-col items-center gap-1 p-3 rounded-lg bg-slate-800 border border-slate-700">
      <span className="text-xs text-slate-400 text-center">{label}</span>
      <span className={`text-xl font-bold ${good === undefined ? "text-slate-100" : good ? "text-emerald-400" : "text-red-400"}`}>
        {value}{unit}
      </span>
    </div>
  );
}

export default function ValidationChart({ chartData, loading = false }) {
  const wfData = useMemo(() => {
    if (!chartData?.wf_window_sharpes) return [];
    return chartData.wf_window_sharpes.map((s, i) => ({
      window: `W${i + 1}`,
      sharpe: Math.max(-WF_CHART_LIMIT, Math.min(WF_CHART_LIMIT, Number(s.toFixed(3)))),
      real: Number(s.toFixed(3)),
    }));
  }, [chartData]);

  const equityData = useMemo(() => {
    if (!chartData?.equity_curve) return [];
    const step = Math.max(1, Math.floor(chartData.equity_curve.length / 200));
    const storedStep = chartData.equity_curve_step ?? 1;
    return chartData.equity_curve
      .map((v, i) => ({ trade: i * storedStep, equity: Number(v.toFixed(2)) }))
      .filter((_, i) => i % step === 0);
  }, [chartData]);

  const t = chartData?.tests ?? {};
  const o = chartData?.optimizer;
  const approved = t.approved;
  const mc = chartData?.monte_carlo;
  const pct = (v) => fmt(Number(v) * 100, 1);

  if (loading) {
    return (
      <div className="text-slate-400 text-sm text-center py-8">
        Loading chart data…
      </div>
    );
  }

  if (!chartData) {
    return (
      <div className="text-slate-400 text-sm text-center py-8">
        No data available for this combination.
      </div>
    );
  }

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h3 className="text-lg font-semibold text-slate-100">
            {chartData.strategy_name} · {chartData.symbol}
          </h3>
          <p className="text-xs text-slate-400">
            Validated: {chartData.validated_at
              ? new Date(chartData.validated_at).toLocaleString()
              : "—"}
          </p>
        </div>
        <Badge
          className={
            approved
              ? "bg-emerald-600 text-white text-base px-4 py-1"
              : "bg-red-700 text-white text-base px-4 py-1"
          }
        >
          {chartData.error ? "NO DATA" : approved ? "✅ APPROVED" : "❌ FAILED"}
        </Badge>
      </div>

      {chartData.error && (
        <p className="text-sm text-slate-400">{chartData.error}: nothing was tested for this symbol.</p>
      )}

      {/* Metrics grid */}
      <div className="grid grid-cols-2 md:grid-cols-4 gap-3">
        <MetricBox
          label="IS Sharpe"
          value={fmt(t.in_sample_sharpe)}
          good={Number(t.in_sample_sharpe) >= 0.5}
        />
        <MetricBox
          label="WF Sharpe"
          value={fmt(t.walk_forward_sharpe)}
          good={Number(t.walk_forward_sharpe) >= 0}
        />
        {/* months with 2 trades or more only; approval needs 12 of them (2026-12-16) */}
        <MetricBox
          label={`WF Pass Rate${t.walk_forward_windows_traded != null ? ` (${t.walk_forward_windows_traded} months traded)` : ""}`}
          value={t.walk_forward_pass_rate != null
            ? `${(t.walk_forward_pass_rate * 100).toFixed(0)}`
            : "—"}
          unit="%"
          good={Number(t.walk_forward_pass_rate) >= 0.5 && Number(t.walk_forward_windows_traded) >= 12}
        />
        {/* criterion 13 since 2026-12-16: Wald's SPRT on the pair traded alone, in R (forward_test.solo_r, sprt) */}
        <MetricBox
          label={`Forward, pair alone (SPRT)${chartData.forward?.expected_trades ? ` · ~${chartData.forward.expected_trades} trades expected` : ""}`}
          value={!chartData.forward ? "—"
            : chartData.forward.modified ? "modified"
            : !chartData.forward.verdict ? `${chartData.forward.trades ?? 0} trades`   // stored before the SPRT
            : chartData.forward.verdict === "no_backtest" ? "no gain to confirm"
            : chartData.forward.verdict === "waiting" ? `waiting ${chartData.forward.trades}`
            : `${chartData.forward.verdict ?? "—"} at ${chartData.forward.decided_at_trade ?? chartData.forward.trades}`}
          good={!chartData.forward || chartData.forward.verdict === "waiting" ? undefined : chartData.forward.passed === true}
        />
        {/* since 2026-12-17 the Monte Carlo tries 1 %, 0.5 %, 0.25 % a trade: shown at the risk kept (live trades the
            pair at it), or at the last one tried when none passes; a record from before tried 1 % only */}
        <MetricBox
          label={`FTMO loss from start, p99 · ${chartData.ftmo_risk_pct != null ? `passes at ${chartData.ftmo_risk_pct} % risk`
            : "fails at every risk tried"}`}
          value={fmt(chartData.ftmo_risk_paths?.loss_from_start_pct?.p99, 1)}
          unit="%"
          good={chartData.ftmo_risk_pct != null}
        />
        <MetricBox
          label="Deflated Sharpe"
          value={fmt(t.deflated_sharpe)}
          good={Number(t.deflated_sharpe) >= 0.95}
        />
        <MetricBox
          label="Max Drawdown"
          value={fmt(t.max_drawdown, 1)}
          unit="%"
          good={Number(t.max_drawdown) < 20}
        />
        <MetricBox label="IS Trades" value={t.in_sample_trades ?? "—"} />
        <MetricBox label="IS Win Rate" value={fmt(t.in_sample_win_rate, 1)} unit="%" />
      </div>

      {/* P-value badges */}
      <div className="flex gap-6 justify-center flex-wrap">
        <PValueBadge label="In-Sample p-value" value={t.in_sample_p_value} />
        <PValueBadge label="Walk-Forward p-value" value={t.walk_forward_p_value} />
      </div>

      {/* Controls, part of the approval since 2026-11-26 */}
      {!chartData.error && t.random_entries_p_value != null && (
        <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
          <MetricBox label="Years positive" value={`${(t.years_positive_share * 100).toFixed(0)}`} unit="%" good={t.years_positive_share >= 0.6} />
          <MetricBox label="P&L without best 5" value={fmt(t.without_best5_pnl, 0)} unit="$" good={t.without_best5_pnl > 0} />
          <MetricBox label="Random entries p" value={fmt(t.random_entries_p_value, 3)} good={t.random_entries_p_value < 0.05} />
          <MetricBox label="Stop/target ±20 % positive" value={`${(t.exits_20pct_positive_share * 100).toFixed(0)}`} unit="%" good={t.exits_20pct_positive_share >= 0.75} />
          <MetricBox label="Shuffled prices p" value={t.shuffled_prices_p_value == null ? "not run" : fmt(t.shuffled_prices_p_value, 3)} good={t.shuffled_prices_p_value != null && t.shuffled_prices_p_value >= 0.05} />
        </div>
      )}

      {/* Entry, stop and target optimiser (research/optimizer/PLAN.md), information only: the approval does not read it */}
      {(o?.verdict === "keep" || o?.verdict === "candidate") && (
        <div className="space-y-2">
          <div className="grid grid-cols-2 md:grid-cols-5 gap-3">
            <MetricBox label="Optimiser" value={o.verdict === "keep" ? "keep own" : o.bh_survives ? "candidate BH" : "candidate"}
                       good={o.verdict === "candidate" ? Boolean(o.bh_survives) : undefined} />
            <MetricBox label="Own R / signal (test)" value={fmt(o.own_mean_r)} />
            <MetricBox label="Optimised R / signal (test)" value={fmt(o.optimised_mean_r)}
                       good={o.optimised_mean_r != null && o.optimised_mean_r > o.own_mean_r} />
            <MetricBox label="p (months resampled)" value={fmt(o.p_value)} good={o.p_value < 0.05} />
            <MetricBox label="Choice transfer rho" value={fmt(o.selection_transfer_rho, 2)} good={o.selection_transfer_rho > 0} />
          </div>
          <p className="text-xs text-slate-400">
            Last setting chosen: {o.last_setting} · {o.test_signals} signals traded on {o.segments?.length ?? 0} half-years never used to choose
            {o.reasons?.length ? ` · kept because: ${o.reasons.join("; ")}` : ""}
          </p>
        </div>
      )}
      {o && o.verdict !== "keep" && o.verdict !== "candidate" && (
        <p className="text-xs text-slate-500">Optimiser: {o.verdict.replace("_", " ")}{o.reasons?.length ? ` (${o.reasons.join("; ")})` : ""}</p>
      )}

      {/* Walk-Forward Sharpe chart */}
      {wfData.length > 0 && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-slate-300">
              Walk-Forward Sharpe per OOS Window
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={200}>
              <LineChart data={wfData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis dataKey="window" tick={{ fontSize: 11, fill: "#9ca3af" }} />
                <YAxis tick={{ fontSize: 11, fill: "#9ca3af" }} />
                <Tooltip
                  contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }}
                  labelStyle={{ color: "#e2e8f0" }}
                  formatter={(v, name, item) => [item.payload.real, "Sharpe"]}
                />
                <ReferenceLine y={0} stroke="#10b981" strokeDasharray="4 2" label={{ value: "A window passes above 0", fill: "#10b981", fontSize: 10, position: "insideTopRight" }} />
                <Line
                  type="monotone"
                  dataKey="sharpe"
                  stroke="#60a5fa"
                  strokeWidth={2}
                  dot={{ r: 3, fill: "#60a5fa" }}
                  activeDot={{ r: 5 }}
                />
              </LineChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      )}

      {/* Equity curve */}
      {equityData.length > 0 && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-slate-300">
              In-Sample Equity Curve
            </CardTitle>
          </CardHeader>
          <CardContent>
            <ResponsiveContainer width="100%" height={200}>
              <AreaChart data={equityData} margin={{ top: 5, right: 20, left: 0, bottom: 5 }}>
                <defs>
                  <linearGradient id="equityGrad" x1="0" y1="0" x2="0" y2="1">
                    <stop offset="5%" stopColor="#10b981" stopOpacity={0.3} />
                    <stop offset="95%" stopColor="#10b981" stopOpacity={0.02} />
                  </linearGradient>
                </defs>
                <CartesianGrid strokeDasharray="3 3" stroke="#374151" />
                <XAxis dataKey="trade" tick={{ fontSize: 10, fill: "#9ca3af" }} tickFormatter={(v) => `#${v}`} />
                <YAxis tick={{ fontSize: 11, fill: "#9ca3af" }} tickFormatter={(v) => `$${v.toLocaleString()}`} />
                <Tooltip
                  contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }}
                  labelStyle={{ color: "#e2e8f0" }}
                  labelFormatter={(v) => `Trade #${v}`}
                  formatter={(v) => [`$${Number(v).toLocaleString()}`, "Equity"]}
                />
                <Area
                  type="monotone"
                  dataKey="equity"
                  stroke="#10b981"
                  strokeWidth={2}
                  fill="url(#equityGrad)"
                />
              </AreaChart>
            </ResponsiveContainer>
          </CardContent>
        </Card>
      )}

      {/* Costs and FTMO */}
      {!chartData.error && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-slate-300">
              Stress and FTMO challenge (information, not part of the approval)
            </CardTitle>
          </CardHeader>
          <CardContent>
            {!chartData.stress_costs && (
              <p className="text-sm text-slate-400">Not computed for this record yet: run its validation again.</p>
            )}
            {chartData.stress_costs && (
              <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                <MetricBox label="Return, spread and slippage x2" value={fmt(chartData.stress_costs.total_return, 1)} unit="%" good={chartData.stress_costs.total_return > 0} />
                <MetricBox label="Profit factor, costs x2" value={fmt(chartData.stress_costs.profit_factor)} good={chartData.stress_costs.profit_factor > 1} />
                <MetricBox label="Sharpe, costs x2" value={fmt(chartData.stress_costs.sharpe)} good={chartData.stress_costs.sharpe >= 0.5} />
                <MetricBox label="FTMO starts passed" value={`${chartData.ftmo_challenge?.passed ?? 0}/${chartData.ftmo_challenge?.attempts ?? 0}`} good={(chartData.ftmo_challenge?.passed ?? 0) > (chartData.ftmo_challenge?.failed ?? 0)} />
                <MetricBox label="FTMO starts failed" value={chartData.ftmo_challenge?.failed ?? "—"} />
                <MetricBox label="Median days to pass" value={chartData.ftmo_challenge?.median_days_to_pass ?? "—"} />
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {/* Monte-Carlo */}
      {!chartData.error && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-sm text-slate-300">
              Monte-Carlo{mc?.n_simulations ? ` (${mc.n_simulations} resamples of the ${mc.n_trades} in-sample trades)` : ""}
            </CardTitle>
          </CardHeader>
          <CardContent>
            {!mc && (
              <p className="text-sm text-slate-400">Not computed for this record yet: run its validation again.</p>
            )}
            {mc && !mc.n_trades && (
              <p className="text-sm text-slate-400">Too few trades to simulate.</p>
            )}
            {mc?.n_trades > 0 && (
              <div className="grid grid-cols-2 md:grid-cols-3 gap-3">
                <MetricBox label="Chance of ending at a loss" value={pct(mc.loss_probability)} unit="%" good={mc.loss_probability < 0.05} />
                <MetricBox label="Chance of a drawdown over 30%" value={pct(mc.ruin_probability)} unit="%" good={mc.ruin_probability < 0.05} />
                <MetricBox label="Drawdown, worst 5% of runs" value={pct(-mc.max_drawdown_distribution.p5)} unit="%" good={-mc.max_drawdown_distribution.p5 < 0.2} />
                <MetricBox label="Final equity, worst 5%" value={`$${Math.round(mc.final_equity_distribution.p5).toLocaleString()}`} />
                <MetricBox label="Final equity, median" value={`$${Math.round(mc.final_equity_distribution.p50).toLocaleString()}`} />
                <MetricBox label="Final equity, best 5%" value={`$${Math.round(mc.final_equity_distribution.p95).toLocaleString()}`} />
              </div>
            )}
          </CardContent>
        </Card>
      )}
    </div>
  );
}
