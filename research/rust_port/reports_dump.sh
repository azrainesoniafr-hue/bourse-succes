#!/usr/bin/env bash
# Read-only export of what the validation page's reports read (api/routes/validation_routes.py), one file a query,
# for py_reports.py and rust/src/bin/reports.rs. Each query is the report's own: same filter, sort and limit.
#   bash reports_dump.sh <out dir>
set -euo pipefail
out=$1
mkdir -p "$out"
export MSYS_NO_PATHCONV=1
q() {  # file collection filter fields [sort] [limit]: the repository's to_list(length=5000) where it has one
  docker exec trading-bot-mongodb mongoexport --quiet -d msi_meta5_db -c "$2" -q "$3" -f "$4" ${5:+--sort "$5"} \
    ${6:+--limit "$6"} --jsonArray > "$out/$1.json"
}
FWD='"2026-11-07T00:00:00+00:00"'   # forward_test.FORWARD_START
q weekly strategy_validations '{"weekly_returns": {"$exists": true}, "error": null, "tests.in_sample_trades": {"$gte": 30}}' weekly_returns '' 5000
q bh_rows strategy_validations '{"optimizer.p_value": {"$type": "number"}}' strategy_name,symbol,optimizer.p_value,optimizer.verdict '' 5000
q results strategy_validations '{}' strategy_name,symbol,optimizer '{"tests.walk_forward_sharpe": -1}' 5000
q accounts paper_accounts '{}' strategy,initial_balance,account_id,assignments
q fwd_trades paper_trades "{\"opened_at\": {\"\$gte\": $FWD}}" strategy,symbol,profit,closed_at,account_id '{"closed_at": 1}'
q rpt strategy_validations '{"controls.return_per_trade": {"$exists": true}}' strategy_name,symbol,validated_at,controls.return_per_trade,controls.r_per_trade,tests
# forward_gate's query for every pair at once: only py_reports.py and bin/reports read it (the gate runs in Python)
q solo_signals paper_signal_outcomes "{\"gate\": {\"\$in\": [\"taken\", \"position_rule\", \"position_open\"]}, \"opened_at\": {\"\$gte\": $FWD}, \"closed_at\": {\"\$ne\": null}}" strategy,symbol,gate,account_id,opened_at,closed_at,r,entry_price,initial_stop '{"opened_at": 1, "_id": 1}'
q outcomes paper_signal_outcomes '{}' gate,closed_at,r
q excursions trade_excursions '{}' source,strategy,mae_r,mfe_r,r,account_id
q portfolio strategy_validations '{"portfolio_trades": {"$exists": true}, "error": null}' strategy_name,symbol,validated_at,data_range,portfolio_trades
wc -c "$out"/*.json
