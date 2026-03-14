/**
 * MongoDB Migration — Strategy Validation collection
 *
 * Run with:
 *   mongosh mongodb://localhost:27017/msi_meta5_db migration_mongodb.js
 *
 * Or inside Docker:
 *   docker exec -it trading-bot-mongodb mongosh msi_meta5_db /migration_mongodb.js
 */

const DB_NAME = "msi_meta5_db";
const COLL    = "strategy_validations";

// Switch to correct DB
db = db.getSiblingDB(DB_NAME);

print(`[Migration] Creating indexes on ${DB_NAME}.${COLL} ...`);

// 1. Unique compound index — one result per (strategy, symbol)
db[COLL].createIndex(
  { strategy_name: 1, symbol: 1 },
  { unique: true, background: true, name: "strategy_symbol_unique" }
);
print("  ✅ Unique index: (strategy_name, symbol)");

// 2. Walk-forward Sharpe — used for leaderboard sort
db[COLL].createIndex(
  { "tests.walk_forward_sharpe": -1 },
  { background: true, name: "wf_sharpe_desc" }
);
print("  ✅ Index: tests.walk_forward_sharpe DESC");

// 3. Approval status — used for live trading gate query
db[COLL].createIndex(
  { "tests.approved": 1 },
  { background: true, name: "approved_asc" }
);
print("  ✅ Index: tests.approved");

// 4. Validated timestamp — used for filtering recent runs
db[COLL].createIndex(
  { validated_at: -1 },
  { background: true, name: "validated_at_desc" }
);
print("  ✅ Index: validated_at DESC");

// Show final index list
const indexes = db[COLL].getIndexes();
print(`\n[Migration] Done — ${indexes.length} indexes on ${COLL}:`);
indexes.forEach((idx) => print(`  - ${idx.name}: ${JSON.stringify(idx.key)}`));
