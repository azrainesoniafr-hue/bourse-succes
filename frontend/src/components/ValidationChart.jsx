/**
 * ValidationChart — Recharts visualisation for one strategy × symbol validation.
 *
 * Displays three sections:
 *   1. Walk-Forward Sharpe timeline (LineChart per OOS window)
 *   2. Equity curve from in-sample simulation (AreaChart)
 *   3. Test metrics summary grid with p-value badges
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

function MetricBox({ label, value, good, unit = "" }) {
  return (
    <div className="flex flex-col items-center gap-1 p-3 rounded-lg bg-slate-800 border border-slate-700">
      <span className="text-xs text-slate-400 text-center">{label}</span>
      <span className={`text-xl font-bold ${good ? "text-emerald-400" : "text-red-400"}`}>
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
      sharpe: Number(s.toFixed(3)),
    }));
  }, [chartData]);

  const equityData = useMemo(() => {
    if (!chartData?.equity_curve) return [];
    const step = Math.max(1, Math.floor(chartData.equity_curve.length / 200));
    return chartData.equity_curve
      .filter((_, i) => i % step === 0)
      .map((v, i) => ({ bar: i, equity: Number(v.toFixed(2)) }));
  }, [chartData]);

  const t = chartData?.tests ?? {};
  const approved = t.approved;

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
          {approved ? "✅ APPROVED" : "❌ FAILED"}
        </Badge>
      </div>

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
        <MetricBox
          label="WF Pass Rate"
          value={t.walk_forward_pass_rate != null
            ? `${(t.walk_forward_pass_rate * 100).toFixed(0)}`
            : "—"}
          unit="%"
          good={Number(t.walk_forward_pass_rate) >= 0.5}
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
      </div>

      {/* P-value badges */}
      <div className="flex gap-6 justify-center flex-wrap">
        <PValueBadge label="In-Sample p-value" value={t.in_sample_p_value} />
        <PValueBadge label="Walk-Forward p-value" value={t.walk_forward_p_value} />
      </div>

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
                />
                <ReferenceLine y={0} stroke="#6b7280" strokeDasharray="4 2" />
                <ReferenceLine y={1} stroke="#10b981" strokeDasharray="4 2" label={{ value: "Threshold", fill: "#10b981", fontSize: 10 }} />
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
                <XAxis dataKey="bar" tick={{ fontSize: 10, fill: "#9ca3af" }} tickFormatter={(v) => `B${v}`} />
                <YAxis tick={{ fontSize: 11, fill: "#9ca3af" }} tickFormatter={(v) => `$${v.toLocaleString()}`} />
                <Tooltip
                  contentStyle={{ backgroundColor: "#1e293b", border: "1px solid #334155" }}
                  labelStyle={{ color: "#e2e8f0" }}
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
    </div>
  );
}
