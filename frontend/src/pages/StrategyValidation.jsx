/**
 * StrategyValidation page
 *
 * Layout:
 *   - Header: title + "Run All Validations" button
 *   - Progress bar (polls /status every 2s when running)
 *   - ValidationLeaderboard: top 10 strategy × symbol pairs
 *   - Filters: strategy, symbol, approved status
 *   - Results table: all validation results
 *   - Modal: ValidationChart for selected row
 */
import React, { useState, useEffect, useCallback, useRef } from "react";
import { toast } from "sonner";
import {
  PlayCircle,
  RefreshCw,
  Shield,
  BarChart2,
  Loader2,
  Clock,
  StopCircle,
  Play,
} from "lucide-react";

import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { Progress } from "@/components/ui/progress";
import {
  Dialog,
  DialogContent,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";

import ValidationLeaderboard from "@/components/ValidationLeaderboard";
import ValidationChart from "@/components/ValidationChart";
import {
  runValidations,
  stopValidations,
  getValidationOptions,
  getStatus,
  getResults,
  getLeaderboard,
  getChartData,
  getForwardTest,
  getPbo,
  getPortfolio,
} from "@/api/strategyValidationApi";

// ── Helpers ──────────────────────────────────────────────────────────────────

const GATE_LABELS = {
  taken: "Taken",
  news: "Refused: news",
  position_open: "Refused: position already open",
  position_rule: "Refused: position rule (max 3, JPY, GBP, correlation)",
  sentiment: "Refused: sentiment",
};

function fmt(val, digits = 2, fallback = "—") {
  const n = Number(val);
  if (!Number.isFinite(n)) return fallback;
  return n.toFixed(digits);
}

// MAE / MFE of a strategy's trades (forward_test.excursion_summary), two table cells.
function ExcursionCells({ e }) {
  const title = e?.trades
    ? `${e.trades} trades measured${e.missing ? `, ${e.missing} not (no first stop or M1 bars)` : ""}. Winners' MAE: ${fmt(e.winners_mae)} R`
    : undefined;
  return (
    <>
      <TableCell className="text-right text-slate-300 text-sm" title={title}>
        {e?.trades ? `${fmt(e.mae)} / +${fmt(e.mfe)}` : "—"}
      </TableCell>
      <TableCell className="text-right text-slate-300 text-sm" title={title}>
        {e?.trades ? fmt(e.losers_past_1r, 1, "—") + (e.losers_past_1r != null ? " %" : "") : "—"}
      </TableCell>
    </>
  );
}

function ApprovedBadge({ approved }) {
  if (approved === true)
    return <Badge className="bg-emerald-700 text-white">✅ Approved</Badge>;
  if (approved === false)
    return <Badge className="bg-red-800 text-white">❌ Failed</Badge>;
  return <Badge variant="secondary">—</Badge>;
}

// research/optimizer/PLAN.md: another entry, stop or target counts only as a candidate that survives Benjamini-Hochberg.
function OptimizerBadge({ o }) {
  if (!o || o.verdict === "no_trades") return <span className="text-xs text-slate-500">—</span>;
  const why = (o.reasons ?? []).join("\n");
  if (o.verdict === "candidate")
    return o.bh_survives
      ? <Badge className="bg-emerald-700 text-white" title={o.last_setting}>Candidate (BH)</Badge>
      : <Badge className="bg-amber-700 text-white" title={`${o.last_setting}\nDoes not survive Benjamini-Hochberg`}>Candidate, not BH</Badge>;
  if (o.verdict === "keep") return <span className="text-xs text-slate-400" title={why}>keep own</span>;
  return <span className="text-xs text-slate-500" title={why}>{o.verdict === "error" ? "error" : "not run"}</span>;
}

// ── Main Component ───────────────────────────────────────────────────────────

export default function StrategyValidation() {
  // State
  const [leaderboard, setLeaderboard] = useState([]);
  const [results, setResults]         = useState([]);
  const [optimizerSummary, setOptimizerSummary] = useState(null);
  const [progress, setProgress]       = useState(null);
  const [loadingRun, setLoadingRun]   = useState(false);
  const [loadingStop, setLoadingStop] = useState(false);
  const [loadingData, setLoadingData] = useState(false);
  const [strategyOptions, setStrategyOptions] = useState([]);
  const [symbolOptions, setSymbolOptions] = useState([]);
  const [filterStrategy, setFilterStrategy] = useState("all");
  const [filterSymbol, setFilterSymbol]     = useState("all");
  const [filterApproved, setFilterApproved] = useState("all");

  // Per-strategy run selection
  const [selectedStrategy, setSelectedStrategy] = useState("all");
  const [selectedSymbol, setSelectedSymbol]     = useState("all");

  const [forward, setForward] = useState(null);
  const [pbo, setPbo] = useState(null);
  const [portfolio, setPortfolio] = useState(null);

  // Chart modal
  const [chartOpen, setChartOpen]       = useState(false);
  const [chartData, setChartData]       = useState(null);
  const [chartLoading, setChartLoading] = useState(false);

  const pollRef   = useRef(null);
  const [elapsed, setElapsed]   = useState(0);       // seconds since run start
  const elapsedRef = useRef(null);                    // interval id for elapsed counter

  // ── Data fetching ─────────────────────────────────────────────────────────

  const fetchValidationOptions = useCallback(async () => {
    try {
      const res = await getValidationOptions();
      setStrategyOptions(res.data.strategies ?? []);
      setSymbolOptions(res.data.symbols ?? []);
    } catch {
      /* silently ignore */
    }
  }, []);

  const fetchLeaderboard = useCallback(async () => {
    try {
      const res = await getLeaderboard(10);
      setLeaderboard(res.data.leaderboard ?? []);
    } catch {
      /* silently ignore */
    }
  }, []);

  const fetchResults = useCallback(async () => {
    setLoadingData(true);
    try {
      const params = {};
      if (filterStrategy !== "all") params.strategy = filterStrategy;
      if (filterSymbol !== "all")   params.symbol    = filterSymbol;
      if (filterApproved === "approved") params.approved = true;
      if (filterApproved === "failed")   params.approved = false;

      const res = await getResults(params);
      setResults(res.data.results ?? []);
      setOptimizerSummary(res.data.optimizer_summary ?? null);
    } catch (err) {
      toast.error("Failed to load results");
    } finally {
      setLoadingData(false);
    }
  }, [filterStrategy, filterSymbol, filterApproved]);

  const fetchProgress = useCallback(async () => {
    try {
      const res = await getStatus();
      const p = res.data;
      setProgress(p);

      if (p.running) {
        // Start elapsed timer if not already running
        if (!elapsedRef.current) {
          const startTs = p.started_at ? new Date(p.started_at).getTime() : Date.now();
          setElapsed(Math.floor((Date.now() - startTs) / 1000));
          elapsedRef.current = setInterval(() => {
            setElapsed(Math.floor((Date.now() - startTs) / 1000));
          }, 1000);
        }
        pollRef.current = setTimeout(fetchProgress, 2000);
      } else {
        // Stop elapsed timer
        clearInterval(elapsedRef.current);
        elapsedRef.current = null;
        // Refresh data after run completes
        if (pollRef.current) {
          fetchLeaderboard();
          fetchResults();
        }
        clearTimeout(pollRef.current);
        pollRef.current = null;
      }
    } catch {
      clearTimeout(pollRef.current);
      clearInterval(elapsedRef.current);
      elapsedRef.current = null;
      pollRef.current = null;
    }
  }, [fetchLeaderboard, fetchResults]);

  // Initial load
  useEffect(() => {
    getForwardTest().then((res) => setForward(res.data)).catch(() => setForward(null));
    getPbo().then((res) => setPbo(res.data)).catch(() => setPbo(null));
    getPortfolio().then((res) => setPortfolio(res.data)).catch(() => setPortfolio(null));
    fetchValidationOptions();
    fetchLeaderboard();
    fetchResults();
    fetchProgress();
    return () => {
      clearTimeout(pollRef.current);
      clearInterval(elapsedRef.current);
    };
  }, [fetchValidationOptions, fetchLeaderboard, fetchResults, fetchProgress]);

  // Re-fetch results when filters change
  useEffect(() => {
    fetchResults();
  }, [fetchResults]);

  // Auto-refresh results table every 15s while validation is running
  useEffect(() => {
    if (!progress?.running) return;
    const id = setInterval(() => {
      fetchResults();
      fetchLeaderboard();
    }, 15000);
    return () => clearInterval(id);
  }, [progress?.running, fetchResults, fetchLeaderboard]);

  // ── Actions ───────────────────────────────────────────────────────────────

  const startPolling = () => {
    if (!pollRef.current) pollRef.current = setTimeout(fetchProgress, 1000);
  };

  const handleRunAll = async () => {
    setLoadingRun(true);
    try {
      const res = await runValidations(null, null);
      if (res.data.status === "already_running") {
        toast.info("Validation already running — polling for updates");
      } else {
        toast.success("Validation started — polling for progress.");
      }
      startPolling();
    } catch (err) {
      toast.error("Failed to start: " + (err.response?.data?.detail ?? err.message));
    } finally {
      setLoadingRun(false);
    }
  };

  const handleRunSelected = async () => {
    const strategies = selectedStrategy !== "all" ? [selectedStrategy] : null;
    const symbols    = selectedSymbol    !== "all" ? [selectedSymbol]    : null;
    if (!strategies && !symbols) {
      toast.info("Select a strategy or symbol first, or use 'Run All'.");
      return;
    }
    setLoadingRun(true);
    try {
      const res = await runValidations(strategies, symbols);
      if (res.data.status === "already_running") {
        toast.info("Already running — polling for updates");
      } else {
        const label = strategies ? strategies[0] : "all strategies";
        const symLabel = symbols ? ` × ${symbols[0]}` : "";
        toast.success(`Validation started: ${label}${symLabel}`);
      }
      startPolling();
    } catch (err) {
      toast.error("Failed to start: " + (err.response?.data?.detail ?? err.message));
    } finally {
      setLoadingRun(false);
    }
  };

  const handleStop = async () => {
    setLoadingStop(true);
    try {
      await stopValidations();
      toast.success("Stop signal sent — will halt after current test.");
    } catch (err) {
      toast.error("Failed to stop: " + (err.response?.data?.detail ?? err.message));
    } finally {
      setLoadingStop(false);
    }
  };

  const handleRowClick = async (row) => {
    setChartOpen(true);
    setChartData(null);
    setChartLoading(true);
    try {
      const res = await getChartData(row.strategy_name, row.symbol);
      setChartData(res.data);
    } catch {
      toast.error("Failed to load chart data");
      setChartData(null);
    } finally {
      setChartLoading(false);
    }
  };

  // ── Progress helpers ──────────────────────────────────────────────────────

  const strategyNames = strategyOptions.map((s) => s.name);
  const symbolNames = symbolOptions;
  const hasValidationOptions = strategyNames.length > 0 && symbolNames.length > 0;

  const progressPct =
    progress && progress.total > 0
      ? Math.round((progress.done / progress.total) * 100)
      : 0;

  const fmtDuration = (secs) => {
    if (secs < 60)  return `${secs}s`;
    if (secs < 3600) return `${Math.floor(secs / 60)}m ${secs % 60}s`;
    return `${Math.floor(secs / 3600)}h ${Math.floor((secs % 3600) / 60)}m`;
  };

  // ETA: based on average time per completed test
  const etaStr = (() => {
    if (!progress?.running || !progress.done || progress.done === 0) return null;
    const remaining = progress.total - progress.done;
    const secsPerTest = elapsed / progress.done;
    const etaSecs = Math.round(remaining * secsPerTest);
    return fmtDuration(etaSecs);
  })();

  // ── Render ────────────────────────────────────────────────────────────────

  return (
    <div className="p-6 space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold text-slate-100 flex items-center gap-2">
            <Shield className="w-7 h-7 text-cyan-400" />
            Strategy Validation
          </h1>
          <p className="text-slate-400 text-sm mt-1">
            Anti-overfit validation: In-Sample · Bootstrap · Walk-Forward · WF Bootstrap · Deflated Sharpe · Monte-Carlo · PBO
          </p>
        </div>
        <div className="flex gap-3 flex-wrap">
          <Button
            variant="outline"
            size="sm"
            onClick={() => { fetchLeaderboard(); fetchResults(); }}
            className="border-slate-600 text-slate-300"
          >
            <RefreshCw className="w-4 h-4 mr-2" />
            Refresh
          </Button>
          {progress?.running && (
            <Button
              variant="outline"
              size="sm"
              onClick={handleStop}
              disabled={loadingStop}
              className="border-red-700 text-red-400 hover:bg-red-900/30"
            >
              <StopCircle className="w-4 h-4 mr-2" />
              {loadingStop ? "Stopping…" : "Stop"}
            </Button>
          )}
          <Button
            onClick={handleRunAll}
            disabled={loadingRun || progress?.running || !hasValidationOptions}
            className="bg-cyan-600 hover:bg-cyan-700 text-white"
          >
            <PlayCircle className="w-4 h-4 mr-2" />
            {progress?.running ? "Running…" : "Run All"}
          </Button>
        </div>
      </div>

      {/* Run Selected Strategy */}
      <Card className="border-slate-700 bg-slate-900">
        <CardContent className="pt-4 pb-4">
          <p className="text-sm text-slate-400 mb-3 font-medium">
            Run validation for a specific strategy (or symbol):
          </p>
          <div className="flex flex-wrap gap-3 items-center">
            {!hasValidationOptions && (
              <span className="text-xs text-amber-400">
                Loading validation strategy options…
              </span>
            )}
            <Select value={selectedStrategy} onValueChange={setSelectedStrategy}>
              <SelectTrigger className="w-56 border-slate-600 bg-slate-800 text-slate-300">
                <SelectValue placeholder="Strategy" />
              </SelectTrigger>
              <SelectContent className="bg-slate-800 border-slate-700 text-white">
                <SelectItem value="all">All Strategies</SelectItem>
                {strategyNames.map((s) => (
                  <SelectItem key={s} value={s}>{s}</SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={selectedSymbol} onValueChange={setSelectedSymbol}>
              <SelectTrigger className="w-40 border-slate-600 bg-slate-800 text-slate-300">
                <SelectValue placeholder="Symbol" />
              </SelectTrigger>
              <SelectContent className="bg-slate-800 border-slate-700 text-white">
                <SelectItem value="all">All Symbols</SelectItem>
                {symbolNames.map((s) => (
                  <SelectItem key={s} value={s}>{s}</SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Button
              onClick={handleRunSelected}
              disabled={loadingRun || progress?.running || !hasValidationOptions || (selectedStrategy === "all" && selectedSymbol === "all")}
              className="bg-violet-600 hover:bg-violet-700 text-white"
            >
              <Play className="w-4 h-4 mr-2" />
              Run Selected
            </Button>
            <span className="text-xs text-slate-500">
              {selectedStrategy !== "all" && selectedSymbol !== "all"
                ? `→ 1 test: ${selectedStrategy} × ${selectedSymbol}`
                : selectedStrategy !== "all"
                ? `→ ${symbolNames.length} tests: ${selectedStrategy} × all symbols`
                : selectedSymbol !== "all"
                ? `→ ${strategyNames.length} tests: all strategies × ${selectedSymbol}`
                : "Select a strategy or symbol"}
            </span>
          </div>
        </CardContent>
      </Card>

      {/* Progress bar */}
      {progress && (progress.running || progress.done > 0) && (
        <Card className="border-slate-700 bg-slate-900">
          <CardContent className="pt-4 pb-4 space-y-3">
            {/* Top row: status label + counters */}
            <div className="flex items-center justify-between text-sm">
              <span className="flex items-center gap-2 text-slate-300 font-medium">
                {progress.running ? (
                  <>
                    <Loader2 className="w-4 h-4 animate-spin text-cyan-400" />
                    <span className="text-cyan-300">
                      {progress.current || "Initializing…"}
                    </span>
                  </>
                ) : (
                  <span className="text-emerald-400">✓ Run complete</span>
                )}
              </span>
              <span className="text-slate-400 tabular-nums">
                {progress.done} / {progress.total} tests &nbsp;
                <span className="text-slate-200 font-semibold">({progressPct}%)</span>
              </span>
            </div>

            {/* Overall progress bar */}
            <Progress value={progressPct} className="h-2" />

            {/* Sub-progress for current test (shown while running) */}
            {progress.running && (
              <div className="space-y-1">
                <div className="flex justify-between text-xs text-slate-500">
                  <span>Current test progress</span>
                  <span>{progress.current_pct ?? 0}%</span>
                </div>
                <div className="w-full bg-slate-700 rounded-full h-1">
                  <div
                    className="bg-cyan-500 h-1 rounded-full transition-all duration-500"
                    style={{ width: `${progress.current_pct ?? 0}%` }}
                  />
                </div>
              </div>
            )}

            {/* Bottom row: elapsed + ETA */}
            {progress.running && (
              <div className="flex items-center justify-between text-xs text-slate-500">
                <span className="flex items-center gap-1">
                  <Clock className="w-3 h-3" />
                  Elapsed: <span className="text-slate-400 ml-1">{fmtDuration(elapsed)}</span>
                </span>
                {etaStr && (
                  <span>
                    ETA: <span className="text-slate-400">{etaStr}</span>
                  </span>
                )}
                {!etaStr && progress.done === 0 && (
                  <span className="text-slate-500 italic">
                    1–5 min per test (simple strategies first, SMC last)
                  </span>
                )}
              </div>
            )}

            {progress.errors && progress.errors.length > 0 && (
              <p className="text-xs text-red-400">
                {progress.errors.length} error(s) — check server logs
              </p>
            )}
          </CardContent>
        </Card>
      )}

      {/* Leaderboard */}
      {/* Forward test */}
      {pbo && (
        <Card className="border-slate-700 bg-slate-900">
          <CardContent className="py-4 text-sm text-slate-300">
            {pbo.pbo == null ? (
              <span className="text-slate-400">
                Backtest overfitting (PBO): not computed yet, it needs a validation run on at least 2 pairs with 30 trades.
              </span>
            ) : (
              <span>
                Backtest overfitting (PBO):{" "}
                <span className={pbo.pbo >= 0.5 ? "text-red-400 font-semibold" : "text-slate-100 font-semibold"}>
                  {(pbo.pbo * 100).toFixed(0)}%
                </span>
                . The pair ranked best on half of the weeks finished in the lower half on the other weeks that often,
                and lost money there in{" "}
                <span className={pbo.best_loses_out_of_sample >= 0.5 ? "text-red-400 font-semibold" : "text-emerald-400 font-semibold"}>
                  {(pbo.best_loses_out_of_sample * 100).toFixed(0)}%
                </span>{" "}
                of the {pbo.splits} splits
                ({pbo.trials} pairs with at least 30 trades, {pbo.periods} weeks). Pure noise gives about 50%, and one
                measure varies widely, roughly 25% to 75% with 200 pairs and more with fewer: a value in that range proves nothing.
                A low PBO only says the ranking persists, which also happens when most pairs keep losing: read the money lost with it.
              </span>
            )}
          </CardContent>
        </Card>
      )}

      {portfolio && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-slate-200 text-base">Accounts: each strategy on all its symbols at once</CardTitle>
            <p className="text-xs text-slate-400">
              The pairs above are judged alone; a paper account trades them together. Each strategy&apos;s backtest trades
              replayed as one account with the paper rule: {portfolio.rule.max_positions} positions at most,{" "}
              {portfolio.rule.max_jpy} JPY, {portfolio.rule.max_gbp} GBP, no symbol correlated above{" "}
              {portfolio.rule.max_correlation} with a held one; a refused signal is dropped. Only over the dates all its
              symbols have bars. Passes with Sharpe ≥ {portfolio.rule.min_sharpe}, p &lt; {portfolio.rule.max_p_value},
              Deflated Sharpe ≥ {portfolio.rule.min_deflated_sharpe}, {portfolio.rule.min_years_positive * 100}% of years
              positive and a profit without the 5 best trades. Information only: approval stays per pair. Worst day: closed
              trades only, FTMO&apos;s day (floating losses come on top).
            </p>
          </CardHeader>
          <CardContent>
            {portfolio.accounts.length === 0 ? (
              <p className="text-sm text-slate-400">Not computed yet: the next nightly validation stores the trades it needs.</p>
            ) : (
              <div className="max-h-72 overflow-y-auto">
                <Table>
                  <TableHeader>
                    <TableRow className="border-slate-700">
                      <TableHead className="text-slate-400">Strategy</TableHead>
                      <TableHead className="text-slate-400 text-right">Symbols</TableHead>
                      <TableHead className="text-slate-400 text-right">Dates</TableHead>
                      <TableHead className="text-slate-400 text-right">Taken / signals</TableHead>
                      <TableHead className="text-slate-400 text-right">Return</TableHead>
                      <TableHead className="text-slate-400 text-right">Max DD</TableHead>
                      <TableHead className="text-slate-400 text-right">Worst day</TableHead>
                      <TableHead className="text-slate-400 text-right">Sharpe</TableHead>
                      <TableHead className="text-slate-400 text-right">p</TableHead>
                      <TableHead className="text-slate-400 text-right">Deflated</TableHead>
                      <TableHead className="text-slate-400 text-right">Years +</TableHead>
                      <TableHead className="text-slate-400 text-right">w/o best 5</TableHead>
                      <TableHead className="text-slate-400 text-center">Status</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {portfolio.accounts.map((a) => (
                      <TableRow key={a.strategy_name} className="border-slate-700">
                        <TableCell className="font-mono text-slate-200 text-sm">{a.strategy_name}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm" title={a.symbols.join(", ")}>{a.symbols.length}</TableCell>
                        <TableCell className="text-right text-slate-400 text-xs">
                          {a.window[0].slice(0, 7)} → {a.window[1].slice(0, 7)}
                        </TableCell>
                        <TableCell
                          className="text-right text-slate-300 text-sm"
                          title={Object.entries(a.refused).map(([k, v]) => `${k}: ${v}`).join("\n") || "none refused"}
                        >
                          {a.trades} / {a.signals}
                        </TableCell>
                        <TableCell className={`text-right text-sm ${a.return_pct >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                          {fmt(a.return_pct, 1)}%
                        </TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.max_drawdown_pct, 1)}%</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.worst_day_closed_pct, 1)}%</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.sharpe)}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.p_value, 3)}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.deflated_sharpe, 3)}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{fmt(a.years_positive_share * 100, 0)}%</TableCell>
                        <TableCell className={`text-right text-sm ${a.without_best5_pnl > 0 ? "text-emerald-400" : "text-red-400"}`}>
                          {a.without_best5_pnl > 0 ? "+" : "-"}${Math.abs(a.without_best5_pnl).toFixed(0)}
                        </TableCell>
                        <TableCell className="text-center text-xs">
                          {a.passes ? <span className="text-emerald-400">Passes</span> : <span className="text-red-400">Fails</span>}
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      {forward && (
        <Card className="border-slate-700 bg-slate-900">
          <CardHeader className="pb-2">
            <CardTitle className="text-slate-200 text-base">Forward test: data never seen</CardTitle>
            <p className="text-xs text-slate-400">
              Paper trades opened since {new Date(forward.forward_start).toLocaleDateString()}, strategies frozen.
              Passes with at least {forward.rule.min_trades} trades, a profit, p &lt; {forward.rule.max_p_value} and
              Deflated Sharpe ≥ {forward.rule.min_deflated_sharpe}. Changing a strategy or resetting its account restarts its count.
              {forward.drift_rule && (
                <> &quot;vs backtest&quot; holds each trade against its own pair&apos;s backtest (% of the capital a trade, same lot rule),
                  judged from {forward.drift_rule.min_trades} trades: beyond z = ±{forward.drift_rule.z}, paper does not trade like
                  the backtest (about 1 strategy in 20 by chance).</>
              )}
              {" "}MAE / MFE: the worst and the best each trade stood at, in R of its first stop, on M1 bars (mean of the
              trades). &quot;Losers at +1R&quot;: the losers that had been 1 R in profit first.
            </p>
          </CardHeader>
          <CardContent>
            <div className="max-h-72 overflow-y-auto">
              <Table>
                <TableHeader>
                  <TableRow className="border-slate-700">
                    <TableHead className="text-slate-400">Strategy</TableHead>
                    <TableHead className="text-slate-400 text-right">Trades</TableHead>
                    <TableHead className="text-slate-400 text-right">Win %</TableHead>
                    <TableHead className="text-slate-400 text-right">P&amp;L</TableHead>
                    <TableHead className="text-slate-400 text-right">Sharpe</TableHead>
                    <TableHead className="text-slate-400 text-right">p</TableHead>
                    <TableHead className="text-slate-400 text-right">Deflated</TableHead>
                    <TableHead className="text-slate-400 text-center">Status</TableHead>
                    <TableHead className="text-slate-400 text-center">vs backtest</TableHead>
                    <TableHead className="text-slate-400 text-right">MAE / MFE</TableHead>
                    <TableHead className="text-slate-400 text-right">Losers at +1R</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {forward.strategies.map((row) => (
                    <TableRow key={row.strategy} className="border-slate-700">
                      <TableCell className="font-mono text-slate-200 text-sm">{row.strategy}</TableCell>
                      <TableCell className="text-right text-slate-300 text-sm">{row.trades}</TableCell>
                      <TableCell className="text-right text-slate-300 text-sm">{fmt(row.win_rate, 1)}</TableCell>
                      <TableCell className={`text-right text-sm ${row.profit >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                        {row.profit >= 0 ? "+" : "-"}${Math.abs(row.profit).toFixed(2)}
                      </TableCell>
                      <TableCell className="text-right text-slate-300 text-sm">{fmt(row.sharpe)}</TableCell>
                      <TableCell className="text-right text-slate-300 text-sm">{fmt(row.p_value, 3)}</TableCell>
                      <TableCell className="text-right text-slate-300 text-sm">{fmt(row.deflated_sharpe, 3)}</TableCell>
                      <TableCell className="text-center text-xs">
                        {row.status === "waiting" && <span className="text-slate-400">{row.trades}/{forward.rule.min_trades} trades</span>}
                        {row.status === "passed" && <span className="text-emerald-400">Passed</span>}
                        {row.status === "not_proven" && <span className="text-amber-400">Not proven</span>}
                        {row.status === "modified" && <span className="text-red-400">Modified since freeze</span>}
                      </TableCell>
                      <TableCell
                        className="text-center text-xs"
                        title={row.drift?.mean != null
                          ? `${row.drift.trades} trades: ${fmt(row.drift.mean, 3)} % a trade, backtest expects ${fmt(row.drift.expected, 3)} %`
                          : undefined}
                      >
                        {!row.drift && <span className="text-slate-500">—</span>}
                        {row.drift?.status === "no_backtest" && <span className="text-slate-500">no backtest</span>}
                        {row.drift?.status === "waiting" && <span className="text-slate-400">{row.drift.trades}/{forward.drift_rule.min_trades}</span>}
                        {row.drift?.status === "in_line" && <span className="text-emerald-400">In line (z {fmt(row.drift.z)})</span>}
                        {row.drift?.status === "worse" && <span className="text-red-400">Worse (z {fmt(row.drift.z)})</span>}
                        {row.drift?.status === "better" && <span className="text-amber-400">Better (z {fmt(row.drift.z)})</span>}
                      </TableCell>
                      <ExcursionCells e={row.excursions} />
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
            {forward.signals?.length > 0 && (
              <div className="mt-4">
                <p className="text-xs text-slate-400 mb-2">
                  Paper signals followed to their exit on M1 bars: taken, or refused by a gate. R on the initial stop,
                  spread paid, commission not; stop, target, breakeven and time exits only, for both. A refused group
                  that does better than the taken one means that gate costs money.
                </p>
                <Table>
                  <TableHeader>
                    <TableRow className="border-slate-700">
                      <TableHead className="text-slate-400">Signals</TableHead>
                      <TableHead className="text-slate-400 text-right">Followed</TableHead>
                      <TableHead className="text-slate-400 text-right">Closed</TableHead>
                      <TableHead className="text-slate-400 text-right">Mean R</TableHead>
                      <TableHead className="text-slate-400 text-right">Win %</TableHead>
                      <TableHead className="text-slate-400 text-right">Total R</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {forward.signals.map((g) => (
                      <TableRow key={g.gate} className="border-slate-700">
                        <TableCell className="text-slate-200 text-sm">{GATE_LABELS[g.gate] || g.gate}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{g.signals}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{g.closed}</TableCell>
                        <TableCell className={`text-right text-sm ${(g.mean_r ?? 0) >= 0 ? "text-emerald-400" : "text-red-400"}`}>
                          {g.closed ? fmt(g.mean_r, 3) : "—"}
                        </TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{g.closed ? fmt(g.win_rate, 1) : "—"}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{g.closed ? fmt(g.total_r) : "—"}</TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
            {forward.live_excursions?.length > 0 && (
              <div className="mt-4">
                <p className="text-xs text-slate-400 mb-2">Live trades closed at the broker, MAE / MFE on M1 bars.</p>
                <Table>
                  <TableHeader>
                    <TableRow className="border-slate-700">
                      <TableHead className="text-slate-400">Live strategy</TableHead>
                      <TableHead className="text-slate-400 text-right">Measured</TableHead>
                      <TableHead className="text-slate-400 text-right">MAE / MFE</TableHead>
                      <TableHead className="text-slate-400 text-right">Losers at +1R</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {forward.live_excursions.map((e) => (
                      <TableRow key={e.strategy} className="border-slate-700">
                        <TableCell className="font-mono text-slate-200 text-sm">{e.strategy}</TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">{e.trades}</TableCell>
                        <ExcursionCells e={e} />
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
            )}
          </CardContent>
        </Card>
      )}

      <ValidationLeaderboard
        leaderboard={leaderboard}
        loading={leaderboard.length === 0 && loadingData}
      />

      {/* Filters */}
      <Card className="border-slate-700 bg-slate-900">
        <CardHeader className="pb-3">
          <CardTitle className="text-slate-100 text-base flex items-center gap-2">
            <BarChart2 className="w-4 h-4 text-cyan-400" />
            All Results
            <span className="text-slate-400 font-normal text-sm">
              ({results.length} records)
            </span>
            {optimizerSummary?.pairs > 0 && (
              <span className="text-slate-400 font-normal text-sm"
                    title="Entry, stop and target optimiser on every stored pair; Benjamini-Hochberg at q 0.10 over all of them, whatever the filters">
                · Optimiser: {optimizerSummary.candidates} candidates of {optimizerSummary.pairs} pairs,{" "}
                {optimizerSummary.candidates_surviving_bh} surviving Benjamini-Hochberg
              </span>
            )}
          </CardTitle>
        </CardHeader>
        <CardContent>
          {/* Filter bar */}
          <div className="flex flex-wrap gap-3 mb-4">
            <Select value={filterStrategy} onValueChange={setFilterStrategy}>
              <SelectTrigger className="w-48 border-slate-600 bg-slate-800 text-slate-300">
                <SelectValue placeholder="All Strategies" />
              </SelectTrigger>
              <SelectContent className="bg-slate-800 border-slate-700 text-white">
                <SelectItem value="all">All Strategies</SelectItem>
                {strategyNames.map((s) => (
                  <SelectItem key={s} value={s}>{s}</SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={filterSymbol} onValueChange={setFilterSymbol}>
              <SelectTrigger className="w-36 border-slate-600 bg-slate-800 text-slate-300">
                <SelectValue placeholder="All Symbols" />
              </SelectTrigger>
              <SelectContent className="bg-slate-800 border-slate-700 text-white">
                <SelectItem value="all">All Symbols</SelectItem>
                {symbolNames.map((s) => (
                  <SelectItem key={s} value={s}>{s}</SelectItem>
                ))}
              </SelectContent>
            </Select>

            <Select value={filterApproved} onValueChange={setFilterApproved}>
              <SelectTrigger className="w-36 border-slate-600 bg-slate-800 text-slate-300">
                <SelectValue placeholder="All Status" />
              </SelectTrigger>
              <SelectContent className="bg-slate-800 border-slate-700 text-white">
                <SelectItem value="all">All Status</SelectItem>
                <SelectItem value="approved">Approved only</SelectItem>
                <SelectItem value="failed">Failed only</SelectItem>
              </SelectContent>
            </Select>
          </div>

          {/* Results table */}
          {loadingData ? (
            <div className="text-center text-slate-400 py-8">Loading…</div>
          ) : results.length === 0 ? (
            <div className="text-center text-slate-400 py-8">
              No results found. Run validation to populate this table.
            </div>
          ) : (
            <div className="overflow-x-auto">
              <Table>
                <TableHeader>
                  <TableRow className="border-slate-700">
                    <TableHead className="text-slate-400">Strategy</TableHead>
                    <TableHead className="text-slate-400">Symbol</TableHead>
                    <TableHead className="text-slate-400 text-right">IS Sharpe</TableHead>
                    <TableHead className="text-slate-400 text-right">IS p-val</TableHead>
                    <TableHead className="text-slate-400 text-right">WF Sharpe</TableHead>
                    <TableHead className="text-slate-400 text-right">WF Pass%</TableHead>
                    <TableHead className="text-slate-400 text-right">Max DD</TableHead>
                    <TableHead className="text-slate-400 text-center">Optimiser</TableHead>
                    <TableHead className="text-slate-400 text-center">Status</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {results.map((row) => {
                    const t = row.tests ?? {};
                    return (
                      <TableRow
                        key={`${row.strategy_name}_${row.symbol}`}
                        className="border-slate-700 hover:bg-slate-800 cursor-pointer transition-colors"
                        onClick={() => handleRowClick(row)}
                      >
                        <TableCell className="font-mono text-slate-200 text-sm font-medium">
                          {row.strategy_name}
                        </TableCell>
                        <TableCell className="text-slate-300 text-sm">
                          {row.symbol}
                        </TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">
                          {fmt(t.in_sample_sharpe)}
                        </TableCell>
                        <TableCell className="text-right text-sm">
                          <span className={Number(t.in_sample_p_value) < 0.05 ? "text-emerald-400" : "text-red-400"}>
                            {fmt(t.in_sample_p_value, 3)}
                          </span>
                        </TableCell>
                        <TableCell className="text-right text-sm">
                          <span className={Number(t.walk_forward_sharpe) >= 0 ? "text-emerald-400" : "text-red-400"}>
                            {fmt(t.walk_forward_sharpe)}
                          </span>
                        </TableCell>
                        <TableCell className="text-right text-slate-300 text-sm">
                          {t.walk_forward_pass_rate != null
                            ? `${(Number(t.walk_forward_pass_rate) * 100).toFixed(0)}%`
                            : "—"}
                        </TableCell>
                        <TableCell className="text-right text-red-400 text-sm">
                          {fmt(t.max_drawdown, 1)}%
                        </TableCell>
                        <TableCell className="text-center">
                          <OptimizerBadge o={row.optimizer} />
                        </TableCell>
                        <TableCell className="text-center">
                          {row.error
                            ? <span className="text-xs text-slate-400" title={row.error}>No data</span>
                            : <ApprovedBadge approved={t.approved} />}
                        </TableCell>
                      </TableRow>
                    );
                  })}
                </TableBody>
              </Table>
            </div>
          )}
        </CardContent>
      </Card>

      {/* Chart Modal */}
      <Dialog open={chartOpen} onOpenChange={setChartOpen}>
        <DialogContent className="max-w-3xl bg-slate-900 border-slate-700 text-slate-100 max-h-[90vh] overflow-y-auto">
          <DialogHeader>
            <DialogTitle className="text-slate-100">Validation Detail</DialogTitle>
          </DialogHeader>
          <ValidationChart chartData={chartData} loading={chartLoading} />
        </DialogContent>
      </Dialog>
    </div>
  );
}
