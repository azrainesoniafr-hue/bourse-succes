//! Computing core of the bot in Rust (step 1 of the migration, owner 2026-12-12: "par étapes").
//!
//! Each module mirrors one Python file and says which. The rule is the same trades as Python, bit for bit:
//! research/rust_port/compare.py checks it on every symbol before anything uses this code.

pub mod backtest;
pub mod clock;
pub mod costs;
pub mod daily_check;
pub mod data;
pub mod indicators;
pub mod lab_search;
pub mod live;
pub mod macro_data;
pub mod normal;
pub mod nprandom;
pub mod optimizer;
pub mod paper;
pub mod paper_loop;
pub mod pyfloat;
pub mod reports;
pub mod sim;
pub mod sizing;
pub mod sklearn_rf;
pub mod strategies;
pub mod tune;
pub mod validation;
