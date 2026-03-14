/**
 * ValidationLeaderboard — Top 5 strategies ranked by walk-forward Sharpe.
 */
import React from "react";
import {
  Card,
  CardContent,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { Badge } from "@/components/ui/badge";
import { Trophy, TrendingUp } from "lucide-react";

const RANK_COLORS = [
  "text-yellow-400",
  "text-gray-300",
  "text-amber-600",
  "text-slate-400",
  "text-slate-400",
];

function ApprovedBadge({ symbolsOk, symbolsTotal }) {
  if (symbolsTotal === 0) return <Badge variant="secondary">—</Badge>;
  const pct = symbolsOk / symbolsTotal;
  if (pct >= 0.7)
    return (
      <Badge className="bg-emerald-600 text-white">
        ✅ {symbolsOk}/{symbolsTotal}
      </Badge>
    );
  if (pct >= 0.3)
    return (
      <Badge className="bg-yellow-600 text-white">
        ⚠️ {symbolsOk}/{symbolsTotal}
      </Badge>
    );
  return (
    <Badge className="bg-red-700 text-white">
      ❌ {symbolsOk}/{symbolsTotal}
    </Badge>
  );
}

function fmt(val, digits = 2) {
  if (val == null || !Number.isFinite(Number(val))) return "—";
  return Number(val).toFixed(digits);
}

export default function ValidationLeaderboard({ leaderboard = [], loading = false }) {
  return (
    <Card className="border-slate-700 bg-slate-900">
      <CardHeader className="pb-3">
        <CardTitle className="flex items-center gap-2 text-slate-100">
          <Trophy className="w-5 h-5 text-yellow-400" />
          Strategy Leaderboard
          <span className="text-sm font-normal text-slate-400 ml-1">
            (top 5 by Walk-Forward Sharpe)
          </span>
        </CardTitle>
      </CardHeader>

      <CardContent>
        {loading ? (
          <div className="text-slate-400 text-sm py-4 text-center">
            Loading leaderboard…
          </div>
        ) : leaderboard.length === 0 ? (
          <div className="text-slate-400 text-sm py-4 text-center">
            No validation data yet. Click &ldquo;Run All Validations&rdquo; to start.
          </div>
        ) : (
          <Table>
            <TableHeader>
              <TableRow className="border-slate-700">
                <TableHead className="text-slate-400 w-10">#</TableHead>
                <TableHead className="text-slate-400">Strategy</TableHead>
                <TableHead className="text-slate-400 text-right">WF Sharpe</TableHead>
                <TableHead className="text-slate-400 text-right">Pass Rate</TableHead>
                <TableHead className="text-slate-400 text-right">IS Sharpe</TableHead>
                <TableHead className="text-slate-400 text-right">Max DD</TableHead>
                <TableHead className="text-slate-400 text-center">Approved</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {leaderboard.map((entry, idx) => (
                <TableRow
                  key={entry.strategy_name}
                  className="border-slate-700 hover:bg-slate-800 transition-colors"
                >
                  <TableCell>
                    <span className={`font-bold text-lg ${RANK_COLORS[idx] || "text-slate-400"}`}>
                      {idx + 1}
                    </span>
                  </TableCell>
                  <TableCell className="font-mono text-slate-100 font-medium">
                    {entry.strategy_name}
                  </TableCell>
                  <TableCell className="text-right">
                    <span
                      className={
                        Number(entry.wf_sharpe) >= 1.0
                          ? "text-emerald-400 font-semibold"
                          : Number(entry.wf_sharpe) >= 0
                          ? "text-yellow-400"
                          : "text-red-400"
                      }
                    >
                      {fmt(entry.wf_sharpe)}
                    </span>
                  </TableCell>
                  <TableCell className="text-right text-slate-300">
                    {entry.pass_rate != null
                      ? `${(entry.pass_rate * 100).toFixed(0)}%`
                      : "—"}
                  </TableCell>
                  <TableCell className="text-right text-slate-300">
                    {fmt(entry.is_sharpe)}
                  </TableCell>
                  <TableCell className="text-right text-red-400">
                    {fmt(entry.max_drawdown)}%
                  </TableCell>
                  <TableCell className="text-center">
                    <ApprovedBadge
                      symbolsOk={entry.symbols_ok ?? 0}
                      symbolsTotal={entry.symbols_total ?? 0}
                    />
                  </TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        )}
      </CardContent>
    </Card>
  );
}
