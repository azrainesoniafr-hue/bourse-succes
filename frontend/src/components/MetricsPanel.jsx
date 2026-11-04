import React, { useState, useEffect, useCallback } from 'react';
import axios from 'axios';
import { Card, CardContent } from './ui/card';
import { Badge } from './ui/badge';

const BACKEND_URL = process.env.REACT_APP_BACKEND_URL;
const API = `${BACKEND_URL}/api`;

const toFiniteNumber = (value) => {
  if (typeof value === 'number') {
    return Number.isFinite(value) ? value : null;
  }
  if (typeof value === 'string' && value.trim() !== '') {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : null;
  }
  return null;
};

const numOr = (value, fallback = 0) => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n;
};

const formatFixed = (value, digits = 2, fallback = '0') => {
  const n = toFiniteNumber(value);
  return n === null ? fallback : n.toFixed(digits);
};

const MetricCard = ({ label, value, suffix, color, small }) => (
  <div className={`text-center ${small ? 'min-w-[80px]' : 'min-w-[100px]'}`}>
    <p className="text-[10px] text-gray-400 uppercase tracking-wider mb-0.5">{label}</p>
    <p className={`font-bold text-sm ${color || 'text-white'}`}>
      {value}{suffix || ''}
    </p>
  </div>
);

const MetricsPanel = () => {
  const [metrics, setMetrics] = useState(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState(null);

  const fetchMetrics = useCallback(async () => {
    try {
      const response = await axios.get(`${API}/optimization/performance/metrics?period_days=30`);
      if (response.data.success) {
        setMetrics(response.data);
        setError(null);
      }
    } catch (err) {
      setError('Failed to load metrics');
      console.error('MetricsPanel error:', err);
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    fetchMetrics();
    const interval = setInterval(fetchMetrics, 30000); // Refresh every 30s
    return () => clearInterval(interval);
  }, [fetchMetrics]);

  if (loading) {
    return (
      <div className="flex items-center gap-3 px-4 py-2 bg-white/5 rounded-lg border border-white/10">
        <span className="text-xs text-gray-400 animate-pulse">Loading metrics...</span>
      </div>
    );
  }

  if (error || !metrics || !metrics.metrics || !metrics.metrics.total_trades) {
    return (
      <div className="flex items-center gap-3 px-4 py-2 bg-white/5 rounded-lg border border-white/10">
        <span className="text-xs text-gray-500">No closed live trades in the last 30 days</span>
      </div>
    );
  }

  const m = metrics.metrics;
  const winRate = numOr(m.win_rate, 0);
  const sharpeRatio = numOr(m.sharpe_ratio, 0);
  const profitFactor = m.profit_factor === Infinity ? Infinity : numOr(m.profit_factor, 0);
  const maxDrawdown = numOr(m.max_drawdown, 0);
  const netPnl = numOr(m.net_pnl, 0);
  const winRateColor = winRate > 0.6 ? 'text-emerald-400' : winRate > 0.5 ? 'text-amber-400' : 'text-red-400';
  const sharpeColor = sharpeRatio > 1.5 ? 'text-emerald-400' : sharpeRatio > 1.0 ? 'text-amber-400' : 'text-red-400';
  const pfColor = profitFactor > 2.0 ? 'text-emerald-400' : profitFactor > 1.5 ? 'text-amber-400' : 'text-red-400';

  return (
    <div className="flex items-center gap-4 px-4 py-2 bg-white/5 rounded-lg border border-white/10 overflow-x-auto">
      <div className="flex items-center gap-1 shrink-0">
        <span className="text-xs font-semibold text-gray-300">Performance</span>
        <Badge variant="outline" className="text-[9px] text-gray-500 border-gray-600 px-1 py-0">
          {metrics.period?.replace('last_', '').replace('_', ' ')}
        </Badge>
      </div>

      <div className="h-6 w-px bg-white/10 shrink-0" />

      <MetricCard
        label="Trades"
        value={m.total_trades}
        color="text-blue-400"
        small
      />
      <MetricCard
        label="Win Rate"
        value={formatFixed(winRate * 100, 1, '0.0')}
        suffix="%"
        color={winRateColor}
      />
      <MetricCard
        label="Sharpe"
        value={formatFixed(sharpeRatio, 2, '0')}
        color={sharpeColor}
        small
      />
      <MetricCard
        label="Profit Factor"
        value={profitFactor === Infinity ? '∞' : formatFixed(profitFactor, 2, '0')}
        color={pfColor}
      />
      <MetricCard
        label="Max DD"
        value={formatFixed(maxDrawdown * 100, 1, '0.0')}
        suffix="%"
        color="text-red-400"
        small
      />
      <MetricCard
        label="Avg Win"
        value={formatFixed(m.avg_win, 1, '0')}
        color="text-emerald-400"
        small
      />
      <MetricCard
        label="Avg Loss"
        value={formatFixed(m.avg_loss, 1, '0')}
        color="text-red-400"
        small
      />
      <MetricCard
        label="Max Losses"
        value={m.max_consecutive_losses || 0}
        color="text-orange-400"
        small
      />
      <MetricCard
        label="Net P&L"
        value={formatFixed(netPnl, 0, '0')}
        color={netPnl > 0 ? 'text-emerald-400' : 'text-red-400'}
      />

      {/* Signals breakdown */}
      {metrics.signals_breakdown && (
        <>
          <div className="h-6 w-px bg-white/10 shrink-0" />
          <div className="flex items-center gap-1 shrink-0">
            <Badge variant="outline" className="text-[9px] text-emerald-400 border-emerald-400/30 px-1 py-0">
              BUY {metrics.signals_breakdown.buy}
            </Badge>
            <Badge variant="outline" className="text-[9px] text-red-400 border-red-400/30 px-1 py-0">
              SELL {metrics.signals_breakdown.sell}
            </Badge>
            <Badge variant="outline" className="text-[9px] text-blue-400 border-blue-400/30 px-1 py-0">
              HOLD {metrics.signals_breakdown.hold}
            </Badge>
          </div>
        </>
      )}
    </div>
  );
};

export default MetricsPanel;
