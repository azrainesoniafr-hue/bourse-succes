import React, { useState, useEffect } from "react";
import axios from "axios";
import { Play, Download, BarChart3, Calendar, DollarSign, Activity } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Label } from "@/components/ui/label";
import { Input } from "@/components/ui/input";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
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

const Backtesting = () => {
  const [strategies, setStrategies] = useState([]);
  const [results, setResults] = useState([]);
  const [config, setConfig] = useState({
    strategy_name: "",
    symbol: "EURUSD",
    timeframe: "M15",
    start_date: "2025-12-01",
    end_date: "2025-12-31",
    initial_capital: 100000,
    risk_per_trade: 1.0
  });
  const [loading, setLoading] = useState(false);
  const [availableTimeframes, setAvailableTimeframes] = useState(["M5", "M15", "M30", "H1", "H4", "D1"]);

  useEffect(() => {
    loadConfig();
    fetchStrategies();
    fetchResults();
  }, []);

  const loadConfig = async () => {
    try {
      const response = await axios.get(`${API}/backtest/config`);
      const savedConfig = response.data;
      if (savedConfig.strategy_name) {
        setConfig(savedConfig);
      }
    } catch (error) {
      console.error("Error loading backtest config:", error);
    }
  };

  const fetchStrategies = async () => {
    try {
      const response = await axios.get(`${API}/strategies`);
      setStrategies(response.data);
      // Only update config if strategy_name is not already set from saved config
      if (response.data.length > 0 && !config.strategy_name) {
        const firstStrategy = response.data[0];
        setConfig(prev => ({ 
          ...prev, 
          strategy_name: firstStrategy.name,
          timeframe: firstStrategy.default_timeframe || "H1"
        }));
        // Update available timeframes for the selected strategy
        setAvailableTimeframes(firstStrategy.allowed_timeframes || ["M5", "M15", "M30", "H1", "H4", "D1"]);
      } else if (config.strategy_name) {
        // Update available timeframes based on saved strategy
        const savedStrategy = response.data.find(s => s.name === config.strategy_name);
        if (savedStrategy) {
          setAvailableTimeframes(savedStrategy.allowed_timeframes || ["M5", "M15", "M30", "H1", "H4", "D1"]);
        }
      }
    } catch (error) {
      console.error("Error fetching strategies:", error);
    }
  };

  const fetchResults = async () => {
    try {
      const response = await axios.get(`${API}/backtest/results`);
      setResults(response.data);
    } catch (error) {
      console.error("Error fetching results:", error);
    }
  };

  const saveConfig = async (newConfig = null) => {
    try {
      const configToSave = newConfig || config;
      await axios.post(`${API}/backtest/config`, configToSave);
    } catch (error) {
      console.error("Error saving backtest config:", error);
    }
  };

  const updateConfig = async (updates) => {
    const newConfig = {...config, ...updates};
    setConfig(newConfig);
    // Auto-save after a short delay to avoid too many requests
    setTimeout(() => saveConfig(newConfig), 500);
  };

  const runBacktest = async () => {
    if (!config.strategy_name) {
      toast.error("Please select a strategy");
      return;
    }

    // Save config before running backtest
    await saveConfig();

    setLoading(true);
    try {
      const response = await axios.post(`${API}/backtest/run`, config);
      const initialCount = results.length;
      toast.success("Backtest started successfully! Waiting for results...");
      
      // Poll for results every 2 seconds for up to 30 seconds
      let attempts = 0;
      const maxAttempts = 15;
      const pollInterval = setInterval(async () => {
        attempts++;
        try {
          const newResponse = await axios.get(`${API}/backtest/results`);
          setResults(newResponse.data);
          
          // Check if we have new results
          if (newResponse.data && newResponse.data.length > initialCount) {
            clearInterval(pollInterval);
            toast.success("Backtest completed!");
            setLoading(false);
          } else if (attempts >= maxAttempts) {
            clearInterval(pollInterval);
            toast.info("Backtest is still running. Results will appear when ready.");
            setLoading(false);
          }
        } catch (err) {
          console.error("Error polling results:", err);
        }
      }, 2000);
    } catch (error) {
      console.error("Error running backtest:", error);
      toast.error("Failed to start backtest: " + (error.response?.data?.detail || error.message));
      setLoading(false);
    }
  };

  const runWalkForwardBacktest = async () => {
    // Forcer SMC_ICT_BEST pour Walk-Forward
    if (config.strategy_name !== "SMC_ICT_BEST") {
      toast.error("Walk-Forward only works with SMC_ICT_BEST strategy");
      return;
    }

    await saveConfig();

    setLoading(true);
    try {
      toast.info("Starting Walk-Forward Backtest (MTF: H4→M15→M5)...");
      
      // Préparer la configuration avec valeurs par défaut pour Walk-Forward
      const walkForwardConfig = {
        strategy_name: config.strategy_name,
        symbol: config.symbol,
        timeframe: config.timeframe || "M15",
        start_date: config.start_date,
        end_date: config.end_date,
        initial_capital: parseFloat(config.initial_capital) || 100000,
        risk_per_trade: parseFloat(config.risk_per_trade) || 1.0
      };
      
      console.log("📤 Sending Walk-Forward config:", walkForwardConfig);
      
      const response = await axios.post(`${API}/backtest/walk-forward`, walkForwardConfig);
      
      if (response.data.success) {
        toast.success("Walk-Forward Backtest completed!");
        
        // Refresh results
        const newResponse = await axios.get(`${API}/backtest/results`);
        setResults(newResponse.data);
        
        setLoading(false);
      } else {
        throw new Error(response.data.error || "Unknown error");
      }
    } catch (error) {
      console.error("Error running Walk-Forward backtest:", error);
      toast.error("Failed to run Walk-Forward: " + (error.response?.data?.detail || error.message));
      setLoading(false);
    }
  };

  const allSymbols = ["EURUSD", "GBPUSD", "USDJPY", "GBPJPY", "XAUUSD", "XAGUSD", "EURJPY", "US30.cash"];
  
  // Filter symbols based on selected strategy's supported_symbols
  const getAvailableSymbols = () => {
    const selectedStrategy = strategies.find(s => s.name === config.strategy_name);
    if (selectedStrategy?.supported_symbols && selectedStrategy.supported_symbols.length > 0) {
      return selectedStrategy.supported_symbols;
    }
    return allSymbols;
  };
  const symbols = getAvailableSymbols();

  return (
    <div className="p-8 space-y-8" data-testid="backtesting-page">
      {/* Header */}
      <div>
        <h1 className="text-4xl font-bold text-white mb-2" style={{ fontFamily: 'Space Grotesk, sans-serif' }}>
          Strategy Backtesting
        </h1>
        <p className="text-gray-400" style={{ fontFamily: 'Inter, sans-serif' }}>
          Test your strategies on historical data with optimized performance
        </p>
      </div>

      {/* Configuration Card */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="backtest-config-card">
        <CardHeader>
          <CardTitle className="text-white flex items-center gap-2">
            <BarChart3 className="w-5 h-5" />
            Backtest Configuration
          </CardTitle>
          <CardDescription className="text-gray-400">Configure your backtest parameters</CardDescription>
        </CardHeader>
        <CardContent>
          <div className="grid grid-cols-1 md:grid-cols-2 lg:grid-cols-3 gap-6">
            {/* Strategy Selection */}
            <div className="space-y-2">
              <Label className="text-gray-300">Strategy</Label>
              <Select value={config.strategy_name} onValueChange={async (value) => {
                const selectedStrategy = strategies.find(s => s.name === value);
                if (selectedStrategy) {
                  const allowedTf = selectedStrategy.allowed_timeframes || ["M15", "H1", "H4"];
                  const defaultTf = selectedStrategy.default_timeframe || allowedTf[0] || "H1";
                  
                  // For fixed timeframe strategies, always use the main_tf
                  let newTimeframe;
                  if (selectedStrategy.fixed_timeframe && selectedStrategy.mtf_info) {
                    newTimeframe = selectedStrategy.mtf_info.main_tf;
                  } else {
                    newTimeframe = allowedTf.includes(config.timeframe) ? config.timeframe : defaultTf;
                  }
                  
                  setAvailableTimeframes(allowedTf);
                  
                  // Reset symbol if not supported by new strategy
                  const supportedSymbols = selectedStrategy.supported_symbols;
                  let newSymbol = config.symbol;
                  if (supportedSymbols && supportedSymbols.length > 0 && !supportedSymbols.includes(config.symbol)) {
                    newSymbol = supportedSymbols[0];
                  }
                  
                  const newConfig = {
                    ...config, 
                    strategy_name: value,
                    timeframe: newTimeframe,
                    symbol: newSymbol
                  };
                  setConfig(newConfig);
                  await saveConfig(newConfig);
                } else {
                  await updateConfig({strategy_name: value});
                }
              }}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white" data-testid="strategy-select">
                  <SelectValue placeholder="Select strategy" />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  {strategies.map((strat) => (
                    <SelectItem key={strat.name} value={strat.name} className="text-white hover:bg-white/10">
                      {strat.name}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Symbol */}
            <div className="space-y-2">
              <Label className="text-gray-300">Symbol</Label>
              <Select value={config.symbol} onValueChange={(value) => updateConfig({symbol: value})}>
                <SelectTrigger className="bg-white/5 border-white/10 text-white" data-testid="symbol-select">
                  <SelectValue />
                </SelectTrigger>
                <SelectContent className="bg-[#1a2236] border-white/10">
                  {symbols.map((sym) => (
                    <SelectItem key={sym} value={sym} className="text-white hover:bg-white/10">
                      {sym}
                    </SelectItem>
                  ))}
                </SelectContent>
              </Select>
            </div>

            {/* Timeframe */}
            <div className="space-y-2">
              <Label className="text-gray-300">
                Timeframe
                {config.strategy_name && (() => {
                  const selectedStrategy = strategies.find(s => s.name === config.strategy_name);
                  if (selectedStrategy?.fixed_timeframe && selectedStrategy?.mtf_info && Array.isArray(selectedStrategy.mtf_info.mtf_used)) {
                    return (
                      <span className="text-xs text-emerald-400 ml-2">
                        (Auto: {selectedStrategy.mtf_info.mtf_used.join(" → ")})
                      </span>
                    );
                  }
                  return (
                    <span className="text-xs text-gray-500 ml-2">
                      (Allowed: {Array.isArray(availableTimeframes) ? availableTimeframes.join(", ") : "N/A"})
                    </span>
                  );
                })()}
              </Label>
              {(() => {
                const selectedStrategy = strategies.find(s => s.name === config.strategy_name);
                const isFixed = selectedStrategy?.fixed_timeframe;
                
                if (isFixed && selectedStrategy?.mtf_info) {
                  return (
                    <div className="bg-emerald-500/10 border border-emerald-500/30 rounded-md px-3 py-2 text-emerald-400 text-sm">
                      <div className="font-medium">Multi-Timeframe Automatique</div>
                      <div className="text-xs text-emerald-300/70 mt-1">
                        {selectedStrategy.mtf_info.description}
                      </div>
                    </div>
                  );
                }
                
                return (
                  <Select 
                    value={config.timeframe} 
                    onValueChange={(value) => updateConfig({timeframe: value})}
                    disabled={!config.strategy_name}
                  >
                    <SelectTrigger className="bg-white/5 border-white/10 text-white" data-testid="timeframe-select">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent className="bg-[#1a2236] border-white/10">
                      {availableTimeframes.map((tf) => (
                        <SelectItem key={tf} value={tf} className="text-white hover:bg-white/10">
                          {tf}
                        </SelectItem>
                      ))}
                    </SelectContent>
                  </Select>
                );
              })()}
              {config.strategy_name && !availableTimeframes.includes(config.timeframe) && (
                <p className="text-xs text-yellow-400">
                  ⚠ This timeframe is not optimal for {config.strategy_name}. Using default timeframe.
                </p>
              )}
            </div>

            {/* Start Date */}
            <div className="space-y-2">
              <Label className="text-gray-300 flex items-center gap-2">
                <Calendar className="w-4 h-4" />
                Start Date
              </Label>
              <Input
                type="date"
                value={config.start_date}
                onChange={(e) => updateConfig({start_date: e.target.value})}
                className="bg-white/5 border-white/10 text-white"
                data-testid="start-date-input"
              />
            </div>

            {/* End Date */}
            <div className="space-y-2">
              <Label className="text-gray-300 flex items-center gap-2">
                <Calendar className="w-4 h-4" />
                End Date
              </Label>
              <Input
                type="date"
                value={config.end_date}
                onChange={(e) => updateConfig({end_date: e.target.value})}
                className="bg-white/5 border-white/10 text-white"
                data-testid="end-date-input"
              />
            </div>

            {/* Initial Capital */}
            <div className="space-y-2">
              <Label className="text-gray-300 flex items-center gap-2">
                <DollarSign className="w-4 h-4" />
                Initial Capital
              </Label>
              <Input
                type="number"
                value={config.initial_capital}
                onChange={(e) => updateConfig({initial_capital: parseFloat(e.target.value)})}
                className="bg-white/5 border-white/10 text-white"
                data-testid="capital-input"
              />
            </div>
          </div>

          <div className="mt-6 flex justify-end gap-4">
            <Button
              onClick={runBacktest}
              disabled={loading}
              className="bg-gradient-to-r from-emerald-500 to-cyan-500 hover:from-emerald-600 hover:to-cyan-600 text-white px-8 py-2 rounded-lg font-semibold"
              data-testid="run-backtest-btn"
            >
              <Play className="w-4 h-4 mr-2" />
              {loading ? "Running..." : "Run Backtest"}
            </Button>
            
            {config.strategy_name === "SMC_ICT_BEST" && (
              <Button
                onClick={runWalkForwardBacktest}
                disabled={loading}
                className="bg-gradient-to-r from-amber-500 to-orange-500 hover:from-amber-600 hover:to-orange-600 text-white px-8 py-2 rounded-lg font-semibold"
                data-testid="run-walkforward-btn"
              >
                <Activity className="w-4 h-4 mr-2" />
                {loading ? "Running..." : "Walk-Forward (MTF)"}
              </Button>
            )}
          </div>
        </CardContent>
      </Card>

      {/* Results */}
      <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="backtest-results-card">
        <CardHeader>
          <CardTitle className="text-white">Recent Backtest Results</CardTitle>
          <CardDescription className="text-gray-400">Historical performance of your strategies</CardDescription>
        </CardHeader>
        <CardContent>
          {results.length === 0 ? (
            <div className="text-center py-12">
              <BarChart3 className="w-12 h-12 text-gray-500 mx-auto mb-4" />
              <p className="text-gray-400">No backtest results yet. Run your first backtest to see results.</p>
            </div>
          ) : (
            <div className="space-y-3">
              {results.map((result, index) => {
                const winRate = numOr(result.win_rate, 0);
                const totalReturn = numOr(result.total_return, 0);
                const maxDrawdown = numOr(result.max_drawdown, 0);
                const profitFactor = numOr(result.profit_factor, 0);
                return (
                  <div key={index} className="p-4 bg-white/5 rounded-lg border border-white/10 hover:bg-white/10 transition-all" data-testid={`result-row-${index}`}>
                    <div className="flex items-center justify-between">
                      <div>
                        <h4 className="text-white font-semibold">{result.strategy_name}</h4>
                        <p className="text-sm text-gray-400">{result.symbol} • {result.timeframe}</p>
                      </div>
                      <div className="flex items-center gap-6">
                        <div className="text-center">
                          <p className="text-xs text-gray-400">Win Rate</p>
                          <p className="text-lg font-bold text-emerald-400">{formatFixed(winRate, 1, "0.0")}%</p>
                        </div>
                        <div className="text-center">
                          <p className="text-xs text-gray-400">Return</p>
                          <p className={`text-lg font-bold ${totalReturn >= 0 ? 'text-cyan-400' : 'text-red-400'}`}>
                            {totalReturn >= 0 ? '+' : ''}{formatFixed(totalReturn, 2, "0.00")}%
                          </p>
                        </div>
                        <div className="text-center">
                          <p className="text-xs text-gray-400">Max DD</p>
                          <p className="text-lg font-bold text-red-400">{formatFixed(maxDrawdown, 2, "0.00")}%</p>
                        </div>
                        <div className="text-center">
                          <p className="text-xs text-gray-400">Trades</p>
                          <p className="text-lg font-bold text-white">{result.total_trades || 0}</p>
                        </div>
                        <div className="text-center">
                          <p className="text-xs text-gray-400">Profit Factor</p>
                          <p className="text-lg font-bold text-emerald-400">{formatFixed(profitFactor, 2, "0.00")}</p>
                        </div>
                        <Button variant="ghost" size="sm" className="text-emerald-400 hover:text-emerald-300">
                          <Download className="w-4 h-4" />
                        </Button>
                      </div>
                    </div>
                  </div>
                );
              })}
            </div>
          )}
        </CardContent>
      </Card>
    </div>
  );
};

export default Backtesting;
