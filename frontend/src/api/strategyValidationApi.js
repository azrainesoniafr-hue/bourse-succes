/**
 * Strategy Validation API — axios calls to /api/strategy-validation/*
 */
import axios from "axios";

const BASE_URL = process.env.REACT_APP_BACKEND_URL || "http://localhost:8000";
const API = `${BASE_URL}/api/strategy-validation`;

/**
 * Launch validations in background.
 * @param {string[]} [strategies] - optional subset of strategies (null = all)
 * @param {string[]} [symbols]    - optional subset of symbols (null = all)
 */
export const runValidations = (strategies = null, symbols = null) =>
  axios.post(`${API}/run`, { strategies, symbols });

/**
 * Force-stop an in-progress validation run.
 */
export const getForwardTest = () =>
  axios.get(`${API}/forward`);

export const getPbo = () =>
  axios.get(`${API}/pbo`);

export const getPortfolio = () =>
  axios.get(`${API}/portfolio`);

export const stopValidations = () =>
  axios.post(`${API}/stop`);

/**
 * Get available validation strategies and symbols.
 */
export const getValidationOptions = () =>
  axios.get(`${API}/options`);

/**
 * Get current validation run progress.
 * Returns: { total, done, running, current, started_at, errors }
 */
export const getStatus = () =>
  axios.get(`${API}/status`);

/**
 * Get all validation results from MongoDB.
 * @param {Object} filters - { strategy, symbol, approved }
 */
export const getResults = (filters = {}) =>
  axios.get(`${API}/results`, { params: filters });

/**
 * Get top 5 strategies by walk-forward Sharpe.
 * @param {number} limit - number of strategies to return (default 5)
 */
export const getLeaderboard = (limit = 5) =>
  axios.get(`${API}/leaderboard`, { params: { limit } });

/**
 * Get Recharts-ready chart data for one strategy × symbol.
 * @param {string} strategy - strategy name
 * @param {string} symbol   - symbol (e.g. "EURUSD")
 */
export const getChartData = (strategy, symbol) =>
  axios.get(`${API}/charts/${encodeURIComponent(strategy)}/${encodeURIComponent(symbol)}`);

/**
 * Run validation for a single strategy × symbol (may take 30–120s).
 */
export const runSingle = (strategy, symbol) =>
  axios.post(`${API}/run-single/${encodeURIComponent(strategy)}/${encodeURIComponent(symbol)}`);
