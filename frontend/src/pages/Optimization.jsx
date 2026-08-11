import React, { useState, useEffect, useCallback } from "react";
import axios from "axios";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { Progress } from "@/components/ui/progress";
import { toast } from "sonner";

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

const toFiniteNumber = (value) => {
  if (typeof value === "number") {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === "string" && value.trim() !== "") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

const numOr = (value, fallback = 0) => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n;
};

const formatFixed = (value, digits = 2, fallback = "0") => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};

const SYMBOLS = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "EURJPY", "US30.cash", "USOIL.cash", "UKOIL.cash"];

// ──────────────────────────────────────────────
// GRID SEARCH TAB
// ──────────────────────────────────────────────
const GridSearchTab = () => {
  const [symbol, setSymbol] = useState("EURUSD");
  const [timeframe, setTimeframe] = useState("M15");
  const [bars, setBars] = useState(5000);
  const [metric, setMetric] = useState("sharpe_ratio");
  const [running, setRunning] = useState(false);
  const [taskId, setTaskId] = useState(null);
  const [progress, setProgress] = useState(null);
  const [results, setResults] = useState(null);

  const [paramGrid, setParamGrid] = useState({
    risk_reward_ratio: "[2.0, 2.5, 3.0, 4.0]",
    atr_multiplier: "[1.0, 1.5, 2.0]",
    premium_discount_filter: "[true, false]",
  });

  const parseGrid = () => {
    const parsed = {};
    for (const [key, val] of Object.entries(paramGrid)) {
      try {
        parsed[key] = JSON.parse(val);
      } catch {
        toast.error(`Invalid JSON for ${key}`);
        return null;
      }
    }
    return parsed;
  };

  const totalCombinations = () => {
    try {
      return Object.values(paramGrid).reduce((acc, val) => {
        const arr = JSON.parse(val);
        return acc * arr.length;
      }, 1);
    } catch { return "?"; }
  };

  const startGridSearch = async () => {
    const grid = parseGrid();
    if (!grid) return;

    setRunning(true);
    setResults(null);
    try {
      const response = await axios.post(`${API}/optimization/grid-search`, {
        symbol, timeframe, bars, param_grid: grid, metric,
      });
      if (response.data.success) {
        setTaskId(response.data.task_id);
        toast.success(`Grid Search started: ${response.data.total_combinations} combinations`);
      } else {
        toast.error(response.data.error || "Failed to start");
        setRunning(false);
      }
    } catch (err) {
      toast.error("Error starting grid search");
      setRunning(false);
    }
  };

  // Poll for progress
  useEffect(() => {
    if (!taskId || !running) return;

    const interval = setInterval(async () => {
      try {
        const res = await axios.get(`${API}/optimization/grid-search/${taskId}/status`);
        if (res.data.success) {
          setProgress(res.data);
          if (res.data.status === "completed") {
            setResults(res.data.results || []);
            setRunning(false);
            toast.success(`Optimization complete! Best ${metric}: ${res.data.best_score}`);
            clearInterval(interval);
          }
        }
      } catch { /* retry */ }
    }, 2000);

    return () => clearInterval(interval);
  }, [taskId, running, metric]);

  return (
    <div className="space-y-6">
      {/* Configuration Form */}
      <Card className="bg-white/5 border-white/10">
        <CardHeader className="pb-4">
          <CardTitle className="text-white text-lg">Grid Search Configuration</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-4 gap-4">
            <div>
              <Label className="text-gray-400 text-xs">Symbol</Label>
              <Select value={symbol} onValueChange={setSymbol}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {SYMBOLS.map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Timeframe</Label>
              <Select value={timeframe} onValueChange={setTimeframe}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {["M5", "M15", "M30", "H1", "H4"].map(t => <SelectItem key={t} value={t}>{t}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Bars</Label>
              <Select value={String(bars)} onValueChange={v => setBars(Number(v))}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  {[1000, 2000, 5000, 10000].map(b => <SelectItem key={b} value={String(b)}>{b}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Optimize For</Label>
              <Select value={metric} onValueChange={setMetric}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="sharpe_ratio">Sharpe Ratio</SelectItem>
                  <SelectItem value="win_rate">Win Rate</SelectItem>
                  <SelectItem value="profit_factor">Profit Factor</SelectItem>
                </SelectContent>
              </Select>
            </div>
          </div>

          {/* Parameter Grid */}
          <div className="space-y-3">
            <Label className="text-gray-300 text-sm font-semibold">Parameter Grid</Label>
            {Object.entries(paramGrid).map(([key, val]) => (
              <div key={key} className="flex items-center gap-3">
                <Label className="text-gray-400 text-xs w-48">{key.replace(/_/g, " ")}</Label>
                <input
                  type="text"
                  value={val}
                  onChange={e => setParamGrid(prev => ({ ...prev, [key]: e.target.value }))}
                  className="flex-1 bg-white/5 border border-white/10 rounded px-3 py-1.5 text-white text-sm font-mono"
                />
              </div>
            ))}
            <Button
              size="sm" variant="outline"
              className="text-gray-400 border-white/10"
              onClick={() => setParamGrid(prev => ({
                ...prev,
                [`param_${Object.keys(prev).length + 1}`]: "[1, 2, 3]",
              }))}
            >
              + Add Parameter
            </Button>
          </div>

          <div className="flex items-center gap-4 pt-2">
            <Button
              onClick={startGridSearch}
              disabled={running}
              className="bg-emerald-500 hover:bg-emerald-600 text-white px-6"
            >
              {running ? "Running..." : `Start Grid Search (${totalCombinations()} combos)`}
            </Button>

            {progress && running && (
              <div className="flex-1">
                <div className="flex items-center gap-3">
                  <Progress value={(progress.progress / progress.total) * 100} className="flex-1" />
                  <span className="text-xs text-gray-400">
                    {progress.progress}/{progress.total}
                  </span>
                </div>
              </div>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Results Table */}
      {results && results.length > 0 && (
        <Card className="bg-white/5 border-white/10">
          <CardHeader className="pb-3">
            <CardTitle className="text-white text-lg">
              Results
              <Badge className="ml-2 bg-emerald-500/20 text-emerald-400">{results.length} configs</Badge>
            </CardTitle>
          </CardHeader>
          <CardContent>
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-white/10">
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">#</th>
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">Sharpe</th>
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">Win Rate</th>
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">PF</th>
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">Max DD</th>
                    <th className="text-left text-gray-400 text-xs pb-2 pr-3">Trades</th>
                    <th className="text-left text-gray-400 text-xs pb-2">Parameters</th>
                  </tr>
                </thead>
                <tbody>
                  {results.map((r, i) => (
                    <tr key={i} className={`border-b border-white/5 ${i === 0 ? 'bg-emerald-500/10' : ''}`}>
                      <td className="py-2 pr-3 text-white font-bold">{r.rank}</td>
                      <td className="py-2 pr-3 text-blue-400">{formatFixed(r.metrics?.sharpe_ratio, 2, "0.00")}</td>
                      <td className="py-2 pr-3 text-emerald-400">{formatFixed(numOr(r.metrics?.win_rate, 0) * 100, 1, "0.0")}%</td>
                      <td className="py-2 pr-3 text-amber-400">{formatFixed(r.metrics?.profit_factor, 2, "0.00")}</td>
                      <td className="py-2 pr-3 text-red-400">{formatFixed(numOr(r.metrics?.max_drawdown, 0) * 100, 1, "0.0")}%</td>
                      <td className="py-2 pr-3 text-gray-300">{r.metrics.total_trades}</td>
                      <td className="py-2">
                        <code className="text-[10px] text-gray-400 bg-white/5 px-2 py-0.5 rounded">
                          {JSON.stringify(r.params)}
                        </code>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
};


// ──────────────────────────────────────────────
// WALK-FORWARD TAB
// ──────────────────────────────────────────────
const WalkForwardTab = () => {
  const [symbol, setSymbol] = useState("EURUSD");
  const [timeframe, setTimeframe] = useState("M15");
  const [bars, setBars] = useState(5000);
  const [metric, setMetric] = useState("sharpe_ratio");
  const [inSample, setInSample] = useState(2000);
  const [outSample, setOutSample] = useState(700);
  const [running, setRunning] = useState(false);
  const [taskId, setTaskId] = useState(null);
  const [results, setResults] = useState(null);

  const [paramGrid] = useState({
    risk_reward_ratio: [2.0, 2.5, 3.0],
    atr_multiplier: [1.0, 1.5, 2.0],
  });

  const startWalkForward = async () => {
    setRunning(true);
    setResults(null);
    try {
      const response = await axios.post(`${API}/optimization/walk-forward`, {
        symbol, timeframe, bars, param_grid: paramGrid,
        in_sample_bars: inSample, out_sample_bars: outSample, metric,
      });
      if (response.data.success) {
        setTaskId(response.data.task_id);
        toast.success("Walk-Forward analysis started");
      } else {
        toast.error(response.data.error || "Failed");
        setRunning(false);
      }
    } catch {
      toast.error("Error starting walk-forward");
      setRunning(false);
    }
  };

  // Poll for results
  useEffect(() => {
    if (!taskId || !running) return;

    const interval = setInterval(async () => {
      try {
        const res = await axios.get(`${API}/optimization/walk-forward/${taskId}/results`);
        if (res.data.success && res.data.status === "completed") {
          setResults(res.data);
          setRunning(false);
          toast.success("Walk-Forward analysis complete!");
          clearInterval(interval);
        }
      } catch { /* retry */ }
    }, 3000);

    return () => clearInterval(interval);
  }, [taskId, running]);

  return (
    <div className="space-y-6">
      <Card className="bg-white/5 border-white/10">
        <CardHeader className="pb-4">
          <CardTitle className="text-white text-lg">Walk-Forward Configuration</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-3 gap-4">
            <div>
              <Label className="text-gray-400 text-xs">Symbol</Label>
              <Select value={symbol} onValueChange={setSymbol}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {SYMBOLS.map(s => <SelectItem key={s} value={s}>{s}</SelectItem>)}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-gray-400 text-xs">In-Sample Bars</Label>
              <input type="number" value={inSample} onChange={e => setInSample(Number(e.target.value))}
                className="w-full bg-white/5 border border-white/10 rounded px-3 py-2 text-white text-sm" />
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Out-Sample Bars</Label>
              <input type="number" value={outSample} onChange={e => setOutSample(Number(e.target.value))}
                className="w-full bg-white/5 border border-white/10 rounded px-3 py-2 text-white text-sm" />
            </div>
          </div>

          <Button onClick={startWalkForward} disabled={running}
            className="bg-blue-500 hover:bg-blue-600 text-white px-6">
            {running ? "Running..." : "Start Walk-Forward Analysis"}
          </Button>
        </CardContent>
      </Card>

      {results && results.periods && (
        <Card className="bg-white/5 border-white/10">
          <CardHeader className="pb-3">
            <div className="flex items-center gap-3">
              <CardTitle className="text-white text-lg">Walk-Forward Results</CardTitle>
              <Badge className={results.stable ? 'bg-emerald-500/20 text-emerald-400' : 'bg-red-500/20 text-red-400'}>
                {results.stable ? 'STABLE' : 'OVERFIT RISK'}
              </Badge>
              <span className="text-xs text-gray-400">
                Avg Overfitting Score: {formatFixed(results.avg_overfitting_score, 2, "0.00")}
              </span>
            </div>
          </CardHeader>
          <CardContent>
            <div className="space-y-3">
              {results.periods.map((p, i) => {
                const inScore = numOr(p[`${metric}_in`], 0);
                const outScore = numOr(p[`${metric}_out`], 0);
                const overfitScore = numOr(p.overfitting_score, 0);
                const ofColor = overfitScore >= 0.7 ? 'text-emerald-400' :
                  overfitScore >= 0.5 ? 'text-amber-400' : 'text-red-400';

                return (
                  <div key={i} className="flex items-center gap-4 p-3 bg-white/5 rounded-lg">
                    <span className="text-white font-bold w-16">P{p.period}</span>
                    <div className="flex-1">
                      <div className="flex items-center gap-6">
                        <span className="text-xs text-gray-400">
                          In: <span className="text-blue-400 font-bold">{formatFixed(inScore, 2, "0.00")}</span>
                        </span>
                        <span className="text-xs text-gray-400">
                          Out: <span className="text-amber-400 font-bold">{formatFixed(outScore, 2, "0.00")}</span>
                        </span>
                        <span className={`text-xs font-bold ${ofColor}`}>
                          Score: {formatFixed(overfitScore, 2, "0.00")}
                        </span>
                      </div>
                      {/* Visual bar */}
                      <div className="mt-1 h-2 bg-white/10 rounded-full overflow-hidden">
                        <div
                          className={`h-full rounded-full ${overfitScore >= 0.7 ? 'bg-emerald-500' : overfitScore >= 0.5 ? 'bg-amber-500' : 'bg-red-500'}`}
                          style={{ width: `${Math.min(100, overfitScore * 100)}%` }}
                        />
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          </CardContent>
        </Card>
      )}
    </div>
  );
};


// ──────────────────────────────────────────────
// MONTE CARLO TAB
// ──────────────────────────────────────────────
const MonteCarloTab = () => {
  const [periodDays, setPeriodDays] = useState(180);
  const [nSims, setNSims] = useState(5000);
  const [methods, setMethods] = useState(["shuffle", "bootstrap"]);
  const [running, setRunning] = useState(false);
  const [results, setResults] = useState(null);

  const runMonteCarlo = async () => {
    setRunning(true);
    setResults(null);
    try {
      const response = await axios.post(`${API}/optimization/monte-carlo`, {
        period_days: periodDays, n_simulations: nSims, methods,
      });
      if (response.data.success) {
        setResults(response.data);
        toast.success("Monte Carlo simulation complete!");
      } else {
        toast.error(response.data.error || "Failed");
      }
    } catch {
      toast.error("Error running Monte Carlo");
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <Card className="bg-white/5 border-white/10">
        <CardHeader className="pb-4">
          <CardTitle className="text-white text-lg">Monte Carlo Configuration</CardTitle>
        </CardHeader>
        <CardContent className="space-y-4">
          <div className="grid grid-cols-3 gap-4">
            <div>
              <Label className="text-gray-400 text-xs">Period (days)</Label>
              <input type="number" value={periodDays} onChange={e => setPeriodDays(Number(e.target.value))}
                className="w-full bg-white/5 border border-white/10 rounded px-3 py-2 text-white text-sm" />
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Simulations</Label>
              <Select value={String(nSims)} onValueChange={v => setNSims(Number(v))}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white"><SelectValue /></SelectTrigger>
                <SelectContent>
                  {[1000, 2000, 5000, 10000].map(n =>
                    <SelectItem key={n} value={String(n)}>{n.toLocaleString()}</SelectItem>
                  )}
                </SelectContent>
              </Select>
            </div>
            <div>
              <Label className="text-gray-400 text-xs">Methods</Label>
              <div className="flex items-center gap-2 mt-1">
                {["shuffle", "bootstrap", "slippage"].map(m => (
                  <Button key={m} size="sm" variant="outline"
                    className={methods.includes(m)
                      ? 'bg-blue-500/20 text-blue-400 border-blue-400/30'
                      : 'bg-white/5 text-gray-400 border-white/10'}
                    onClick={() => setMethods(prev =>
                      prev.includes(m) ? prev.filter(x => x !== m) : [...prev, m]
                    )}>
                    {m}
                  </Button>
                ))}
              </div>
            </div>
          </div>

          <Button onClick={runMonteCarlo} disabled={running}
            className="bg-purple-500 hover:bg-purple-600 text-white px-6">
            {running ? "Simulating..." : `Run ${nSims.toLocaleString()} Simulations`}
          </Button>
        </CardContent>
      </Card>

      {/* Monte Carlo Results */}
      {results && (
        <>
          {/* Summary Cards */}
          <div className="grid grid-cols-4 gap-4">
            <Card className="bg-white/5 border-white/10">
              <CardContent className="p-4 text-center">
                <p className="text-[10px] text-gray-400 uppercase">Original Sharpe</p>
                <p className="text-2xl font-bold text-blue-400">{formatFixed(results.original_sharpe, 2, "0.00")}</p>
              </CardContent>
            </Card>
            <Card className="bg-white/5 border-white/10">
              <CardContent className="p-4 text-center">
                <p className="text-[10px] text-gray-400 uppercase">P50 Sharpe</p>
                <p className="text-2xl font-bold text-amber-400">{formatFixed(results.sharpe_distribution?.p50, 2, "0.00")}</p>
              </CardContent>
            </Card>
            <Card className="bg-white/5 border-white/10">
              <CardContent className="p-4 text-center">
                <p className="text-[10px] text-gray-400 uppercase">P95 Drawdown</p>
                <p className="text-2xl font-bold text-red-400">{formatFixed(numOr(results.max_drawdown_distribution?.p95, 0) * 100, 1, "0.0")}%</p>
              </CardContent>
            </Card>
            <Card className="bg-white/5 border-white/10">
              <CardContent className="p-4 text-center">
                <p className="text-[10px] text-gray-400 uppercase">Ruin Probability</p>
                <p className={`text-2xl font-bold ${numOr(results.ruin_probability, 0) < 0.01 ? 'text-emerald-400' : 'text-red-400'}`}>
                  {formatFixed(numOr(results.ruin_probability, 0) * 100, 2, "0.00")}%
                </p>
              </CardContent>
            </Card>
          </div>

          {/* Distribution Details */}
          <Card className="bg-white/5 border-white/10">
            <CardHeader className="pb-3">
              <CardTitle className="text-white text-lg">Distribution Details</CardTitle>
            </CardHeader>
            <CardContent>
              <div className="grid grid-cols-2 gap-8">
                {/* Sharpe Distribution */}
                <div>
                  <h4 className="text-sm font-semibold text-gray-300 mb-3">Sharpe Ratio Distribution</h4>
                  <div className="space-y-2">
                    {results.sharpe_distribution && Object.entries(results.sharpe_distribution).map(([key, val]) => (
                      <div key={key} className="flex items-center justify-between text-xs">
                        <span className="text-gray-400 capitalize">{key}</span>
                        <span className="text-white font-mono">{formatFixed(val, 4, "0.0000")}</span>
                      </div>
                    ))}
                  </div>

                  {/* ASCII Histogram */}
                  {results.histogram_data?.sharpe_counts && (
                    <div className="mt-4">
                      <p className="text-[10px] text-gray-500 mb-1">Histogram</p>
                      <div className="flex items-end gap-px h-24">
                        {results.histogram_data.sharpe_counts.map((count, i) => {
                          const max = Math.max(...results.histogram_data.sharpe_counts);
                          const height = max > 0 ? (count / max) * 100 : 0;
                          return (
                            <div key={i} className="flex-1 bg-blue-500/60 rounded-t-sm"
                              style={{ height: `${height}%` }}
                              title={`${count} simulations`}
                            />
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>

                {/* Drawdown Distribution */}
                <div>
                  <h4 className="text-sm font-semibold text-gray-300 mb-3">Max Drawdown Distribution</h4>
                  <div className="space-y-2">
                    {results.max_drawdown_distribution && Object.entries(results.max_drawdown_distribution).map(([key, val]) => (
                      <div key={key} className="flex items-center justify-between text-xs">
                        <span className="text-gray-400 capitalize">{key.replace('_', ' ')}</span>
                        <span className="text-white font-mono">{formatFixed(numOr(val, 0) * 100, 2, "0.00")}%</span>
                      </div>
                    ))}
                  </div>

                  {results.histogram_data?.drawdown_counts && (
                    <div className="mt-4">
                      <p className="text-[10px] text-gray-500 mb-1">Histogram</p>
                      <div className="flex items-end gap-px h-24">
                        {results.histogram_data.drawdown_counts.map((count, i) => {
                          const max = Math.max(...results.histogram_data.drawdown_counts);
                          const height = max > 0 ? (count / max) * 100 : 0;
                          return (
                            <div key={i} className="flex-1 bg-red-500/60 rounded-t-sm"
                              style={{ height: `${height}%` }}
                              title={`${count} simulations`}
                            />
                          );
                        })}
                      </div>
                    </div>
                  )}
                </div>
              </div>
            </CardContent>
          </Card>
        </>
      )}
    </div>
  );
};


// ──────────────────────────────────────────────
// MAIN OPTIMIZATION PAGE
// ──────────────────────────────────────────────
const Optimization = () => {
  return (
    <div className="min-h-screen bg-[#0a0e27] p-6">
      <div className="max-w-7xl mx-auto">
        <div className="mb-6">
          <h1 className="text-3xl font-bold text-white" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
            Strategy Optimization
          </h1>
          <p className="text-gray-400 text-sm mt-1" style={{ fontFamily: 'Inter, sans-serif' }}>
            Grid Search, Walk-Forward Analysis, and Monte Carlo simulations
          </p>
        </div>

        <Tabs defaultValue="grid-search" className="w-full">
          <TabsList className="bg-white/5 border border-white/10 mb-6">
            <TabsTrigger value="grid-search" className="data-[state=active]:bg-emerald-500 data-[state=active]:text-white text-gray-400">
              Grid Search
            </TabsTrigger>
            <TabsTrigger value="walk-forward" className="data-[state=active]:bg-blue-500 data-[state=active]:text-white text-gray-400">
              Walk-Forward
            </TabsTrigger>
            <TabsTrigger value="monte-carlo" className="data-[state=active]:bg-purple-500 data-[state=active]:text-white text-gray-400">
              Monte Carlo
            </TabsTrigger>
          </TabsList>

          <TabsContent value="grid-search">
            <GridSearchTab />
          </TabsContent>

          <TabsContent value="walk-forward">
            <WalkForwardTab />
          </TabsContent>

          <TabsContent value="monte-carlo">
            <MonteCarloTab />
          </TabsContent>
        </Tabs>
      </div>
    </div>
  );
};

export default Optimization;
