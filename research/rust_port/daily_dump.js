// Read-only export of what the daily check (backend/trading/daily_check.py) reads, for py_daily.py. One JSON object:
// each collection the check queries, cut to the fields it reads, and the check times the cases replay (nows).
// paper_signal_logs holds millions of rows: only the ones the check can read are exported, the logs within 30 min of
// each live order (twins) and each account's last log before each check time (quiet accounts).
//   MSYS_NO_PATHCONV=1 docker exec trading-bot-mongodb mongosh --quiet msi_meta5_db --eval "$(cat daily_dump.js)" > dump.json
const nows = [];
for (let d = Date.parse("2026-11-16T00:00:00Z"); d <= Date.parse("2026-12-14T00:00:00Z"); d += 86400e3) {
  nows.push(new Date(d).toISOString().slice(0, 10) + "T21:30:00.000417+00:00");   // the scheduled run, 21:30 UTC
}
nows.push("2026-11-23T08:00:00.5+00:00", "2026-11-26T19:00:00.25+00:00", "2026-12-01T12:00:00.75+00:00",
          "2026-12-04T16:00:00.1+00:00", "2026-11-22T22:15:00+00:00", "2026-12-14T17:00:00.5+00:00");
const iso = (ms) => new Date(ms).toISOString().replace("Z", "+00:00");
const out = {nows};
out.paper_accounts = db.paper_accounts.find({}, {_id: 0, account_id: 1, strategy: 1, symbols: 1, is_running: 1,
  assignments: 1, initial_balance: 1, balance: 1, risk_pct: 1}).toArray();
out.executed_trades = db.executed_trades.find({}, {_id: 0, ai_analysis: 0}).toArray();
out.signal_logs = db.signal_logs.find({timestamp: {$gte: "2026-11-14"}}, {_id: 0, strategy_name: 1, symbol: 1,
  signal: 1, signal_executed: 1, reason: 1, timestamp: 1}).toArray();
out.paper_trades = db.paper_trades.find({}, {_id: 0, account_id: 1, symbol: 1, strategy: 1, action: 1, volume: 1,
  entry_price: 1, exit_price: 1, initial_stop: 1, stop_loss: 1, gross_profit: 1, commission: 1, opened_at: 1,
  closed_at: 1, profit: 1}).toArray();
out.paper_positions = db.paper_positions.find({}, {_id: 0, account_id: 1, strategy: 1, symbol: 1, action: 1,
  opened_at: 1}).toArray();
const logFields = {_id: 0, account_id: 1, symbol: 1, signal: 1, executed: 1, reason: 1, timestamp: 1};
const seen = new Set();
const logs = [];
const keep = (d) => {
  const k = d.account_id + "|" + d.timestamp + "|" + d.symbol;
  if (!seen.has(k)) { seen.add(k); logs.push(d); }
};
const ids = out.paper_accounts.map((a) => a.account_id);
for (const o of out.executed_trades) {
  const t = Date.parse(o.timestamp);
  for (const id of ids) {
    db.paper_signal_logs.find({account_id: id, symbol: o.symbol,
      timestamp: {$gte: iso(t - 30 * 60e3), $lte: iso(t + 30 * 60e3)}}, logFields).forEach(keep);
  }
}
for (const now of nows) {
  for (const id of ids) {
    db.paper_signal_logs.find({account_id: id, timestamp: {$lt: now}}, logFields).sort({timestamp: -1}).limit(1).forEach(keep);
  }
}
out.paper_signal_logs = logs;
out.strategy_validations = db.strategy_validations.find({}, {_id: 0, strategy_name: 1, symbol: 1, validated_at: 1,
  error: 1, "controls.return_per_trade": 1}).toArray();
out.paper_signal_outcomes = db.paper_signal_outcomes.find({}, {_id: 0, gate: 1, closed_at: 1, r: 1}).toArray();
out.trade_excursions = db.trade_excursions.find({}, {_id: 0, source: 1, strategy: 1, mae_r: 1, mfe_r: 1, r: 1,
  account_id: 1}).toArray();
out.daily_checks = db.daily_checks.find({}, {_id: 0}).toArray();
out.user_settings = db.user_settings.find({key: {$in: ["live_run", "lab_run", "validation_run"]}}, {_id: 0}).toArray();
print(EJSON.stringify(out, {relaxed: true}));
