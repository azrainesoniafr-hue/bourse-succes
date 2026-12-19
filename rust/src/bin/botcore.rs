//! The bot's entry point to the Rust core: one job per call, the result as JSON on stdout, errors on stderr with exit 1.
//!
//! botcore validate <STRATEGY> <SYMBOL> <N_TRIALS> <backtest-data dir> <backend dir>
//!     StrategyValidator.validate(STRATEGY, SYMBOL) as the nightly validation stores it, with the shuffled-prices
//!     control when nothing else rejects the pair (Python skips it, and the optimiser, when its time limit is near:
//!     Rust always has the time). N_TRIALS is the night's N_VALIDATION_TRIALS. stderr ends with the seconds taken
//!     and the peak memory.
//!
//! botcore rows <backtest-data dir> <backend dir> <HOLDOUT_START, RFC 3339>
//!     The lab's simulations, one request a line on stdin until it closes: {"out", "symbol", "setting": [[param,
//!     value], ...] and "name" (a bot strategy, strategy_lab/tune.py) or "sheet" (a lab sheet, param_search.py)}.
//!     Writes the setting's trades before HOLDOUT_START to "out" as tune.trades / param_search.simulate_one save
//!     them (tmp file, then renamed) and answers one line: {"ok": true, "trades", "seconds"} or {"ok": false,
//!     "error"}; the bot simulates in Python then. Bars of one symbol held at a time.
//!
//! botcore backtest <BacktestConfig JSON> <backtest-data dir> <backend dir>
//!     The Backtest page's BacktestEngine.run_backtest: BacktestResult.to_dict() without id, job_id and created_at
//!     on stdout; a config with strategy parameters is refused (exit 1), Python runs it then.
//!
//! botcore paper-loop <backtest-data dir> <backend dir>
//!     The paper monitor's loop (botcore::paper_loop) on the bot's real edges, in pipe mode (botcore::live::Tape::pipe):
//!     the first stdin line is the header {"start", "end", "poll", "forward_start", "telegram": true}; then every
//!     question goes out on stdout as one JSON line and its answer comes back on stdin, until the bot answers
//!     {"k": "end"} to a {"k": "next"}. Exit 1 with the reason on stderr when the engine stops on an error.
//!
//! botcore live-loop <backtest-data dir> <backend dir>
//!     The live engine (botcore::live) the same way; the header is py_live.py's (start, end, check_interval,
//!     dry_run, rules, symbols, max_positions), and after each sleep the bot answers {"k": "clock", "now": epoch}.
//!
//! botcore reports
//!     The validation page's reports (botcore::reports::page): stdin holds {"context": py_reports.py's context.json,
//!     "files": {query name: documents}} as research/rust_port/reports_dump.sh reads them; stdout the reports.
//!
//! botcore daily-check <backend dir>
//!     The daily check (botcore::daily_check) the same way; the header is py_daily.py's (ftmo_initial_capital,
//!     telegram_chat_id, frozen, fingerprints), each {"k": "next"} is answered with a case or the end.

use botcore::costs::CostData;
use botcore::data::{self, Frame};
use botcore::sim::Market;
use botcore::strategies;
use chrono::NaiveDate;
use std::path::Path;
use std::time::Instant;

fn main() {
    let args: Vec<String> = std::env::args().collect();
    match args.get(1).map(String::as_str) {
        Some("validate") if args.len() == 7 => validate(&args[2], &args[3], &args[4], Path::new(&args[5]), Path::new(&args[6])),
        Some("rows") if args.len() == 5 => rows_server(Path::new(&args[2]), Path::new(&args[3]), &args[4]),
        Some("backtest") if args.len() == 5 => backtest(&args[2], Path::new(&args[3]), Path::new(&args[4])),
        Some("paper-loop") if args.len() == 4 => paper_loop(Path::new(&args[2]), Path::new(&args[3])),
        Some("live-loop") if args.len() == 4 => live_loop(Path::new(&args[2]), Path::new(&args[3])),
        Some("daily-check") if args.len() == 3 => daily_check(Path::new(&args[2])),
        Some("reports") if args.len() == 2 => reports(),
        _ => fail("usage: botcore validate <STRATEGY> <SYMBOL> <N_TRIALS> <backtest-data dir> <backend dir>\n       \
                   botcore rows <backtest-data dir> <backend dir> <HOLDOUT_START>\n       \
                   botcore backtest <BacktestConfig JSON> <backtest-data dir> <backend dir>\n       \
                   botcore paper-loop <backtest-data dir> <backend dir>\n       \
                   botcore live-loop <backtest-data dir> <backend dir>\n       \
                   botcore daily-check <backend dir>\n       \
                   botcore reports"),
    }
}

fn validate(name: &str, symbol: &str, n_trials: &str, data_dir: &Path, backend_dir: &Path) {
    let started = Instant::now();
    let n_trials: u64 = n_trials.parse().unwrap_or_else(|_| fail("N_TRIALS: a whole number"));
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    // validator.FORWARD_START: the forward period stays unseen by the validation.
    let forward_start = NaiveDate::from_ymd_opt(2026, 11, 7).unwrap().and_hms_opt(0, 0, 0).unwrap().and_utc().timestamp();
    let m1 = data::load_m1(data_dir, symbol).unwrap_or_else(|e| fail(&e));
    let m15 = Frame::new(data::resample(&m1, botcore::clock::M15).before(forward_start), 300); // _RUNTIME_BAR_COUNTS M15
    if name.starts_with("MACRO_") {
        botcore::macro_data::init(data_dir).unwrap_or_else(|e| fail(&e)); // backtest-data/macro, local files only
    }
    let mut strategy = strategies::create(name, symbol).unwrap_or_else(|| fail(&format!("{name} not ported")));
    let frames: Vec<Frame> = strategy.frames().iter().map(|tf| tf.frame(&m1)).collect();
    let other_frames: Vec<(String, Frame)> = strategy.others().map_or(Vec::new(), |(tf, names)| {
        names.iter().map(|o| (o.clone(), tf.frame(&data::load_m1(data_dir, o).unwrap_or_else(|e| fail(&e))))).collect()
    });
    let others: Vec<(&str, &Frame)> = other_frames.iter().map(|(o, f)| (o.as_str(), f)).collect();
    let market = Market { symbol, m15: &m15, frames: frames.iter().collect(), others, m1: &m1, costs: &costs };

    let mut out = botcore::validation::validate(&market, strategy.as_mut(), n_trials);
    if out["tests"]["approved_before_shuffled_prices"].as_bool() == Some(true) {
        let p = botcore::validation::shuffled_m1(&m1, *m15.bars.t.last().unwrap()).and_then(|fine| {
            botcore::validation::shuffled_prices(name, symbol, &fine, forward_start, market.others.clone(), &costs)
        });
        botcore::validation::finish_with_shuffled(&mut out, p.map(|x| x.0));
    }
    // the keys validator.validate adds around the computed ones
    out["strategy_name"] = name.into();
    out["symbol"] = symbol.into();
    out["validated_at"] = now_iso().into();
    out["tests"]["leaderboard_rank"] = serde_json::Value::Null;
    out["error"] = serde_json::Value::Null;
    println!("{out}");
    eprintln!("botcore validate {name} {symbol}: {:.2}s, peak memory {} MB", started.elapsed().as_secs_f64(), peak_mb());
}

fn reports() {
    let input: serde_json::Value = serde_json::from_reader(std::io::stdin().lock()).unwrap_or_else(|e| fail(&format!("input: {e}")));
    let c = &input["context"];
    let object = |k: &str| c[k].as_object().cloned().unwrap_or_default();
    let reg = botcore::reports::Registry {
        frozen: object("frozen"),
        fingerprints: object("fingerprints"),
        available: c["available"].as_array().into_iter().flatten().filter_map(|s| s.as_str().map(str::to_string)).collect(),
        n_validation_trials: c["n_validation_trials"].as_u64().unwrap_or_else(|| fail("context n_validation_trials")),
    };
    let now = botcore::reports::epoch_micros(c["now"].as_str().unwrap_or_else(|| fail("context now")));
    let files = input["files"].as_object().cloned().unwrap_or_else(|| fail("files"));
    let out = botcore::reports::page(&files, &reg, now);
    println!("{}", serde_json::Value::Object(out));
}

/// Pipe mode: the header on stdin's first line, then the questions on stdout and the answers on stdin.
fn pipe_tape() -> botcore::live::Tape {
    use std::io::BufRead;
    let mut input = std::io::BufReader::new(std::io::stdin());
    let mut line = String::new();
    input.read_line(&mut line).unwrap_or_else(|e| fail(&e.to_string()));
    let header: serde_json::Value = serde_json::from_str(&line).unwrap_or_else(|e| fail(&format!("header: {e}")));
    let pipe = botcore::live::Pipe { input: Box::new(input), output: Box::new(std::io::BufWriter::new(std::io::stdout())) };
    botcore::live::Tape::pipe(header, pipe)
}

fn daily_check(backend_dir: &Path) {
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    let mut tape = pipe_tape();
    let h = tape.header.clone();
    let object = |k: &str| h[k].as_object().cloned().unwrap_or_default();
    // only the freeze manifest and the fingerprints matter to forward_report
    let registry = botcore::reports::Registry { frozen: object("frozen"), fingerprints: object("fingerprints"), available: Vec::new(), n_validation_trials: 0 };
    let setup = botcore::daily_check::Setup {
        costs: &costs,
        registry: &registry,
        ftmo_initial_capital: h["ftmo_initial_capital"].as_f64().unwrap_or_else(|| fail("header ftmo_initial_capital")),
        telegram_chat_id: h["telegram_chat_id"].clone(),
    };
    match botcore::daily_check::replay(&mut tape, &setup) {
        Ok(n) => eprintln!("botcore daily-check: {n} checks"),
        Err(e) => fail(&format!("botcore daily-check: {e}")),
    }
}

fn live_loop(data_dir: &Path, backend_dir: &Path) {
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    let mut engine = botcore::live::Engine::new(pipe_tape(), data_dir, &costs).unwrap_or_else(|e| fail(&e));
    match engine.run() {
        Ok(()) => eprintln!("botcore live-loop: stopped by the bot at {} after {:?}", engine.now(), engine.counts),
        Err(e) => fail(&format!("botcore live-loop at {}: {e}", engine.now())),
    }
}

fn paper_loop(data_dir: &Path, backend_dir: &Path) {
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    let mut engine = botcore::paper_loop::Engine::new(pipe_tape(), data_dir, &costs).unwrap_or_else(|e| fail(&e));
    match engine.run() {
        Ok(()) => eprintln!("botcore paper-loop: stopped by the bot at {} after {} cycles", engine.now(), engine.counts.cycles),
        Err(e) => fail(&format!("botcore paper-loop at {}: {e}", engine.now())),
    }
}

fn backtest(config: &str, data_dir: &Path, backend_dir: &Path) {
    let started = Instant::now();
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    let cfg: botcore::backtest::Config = serde_json::from_str(config).unwrap_or_else(|e| fail(&format!("config: {e}")));
    let mut m1 = botcore::backtest::M1Cache::new(data_dir);
    let out = botcore::backtest::run(&cfg, &mut m1, &costs).unwrap_or_else(|e| fail(&e));
    println!("{}", out.result);
    eprintln!("botcore backtest {} {}: {:.2}s, peak memory {} MB", cfg.strategy_name, cfg.symbol,
              started.elapsed().as_secs_f64(), peak_mb());
}

fn rows_server(data_dir: &Path, backend_dir: &Path, holdout: &str) {
    use std::io::{BufRead, Write};
    let costs = CostData::load(backend_dir).unwrap_or_else(|e| fail(&e));
    let holdout = chrono::DateTime::parse_from_rfc3339(holdout).unwrap_or_else(|e| fail(&format!("{holdout}: {e}"))).timestamp();
    let mut held: Option<(String, botcore::tune::Bars)> = None;
    let mut out = std::io::stdout().lock();
    for line in std::io::stdin().lock().lines() {
        let Ok(line) = line else { return };
        let started = Instant::now();
        let answer = std::panic::catch_unwind(std::panic::AssertUnwindSafe(|| one_rows(&line, data_dir, holdout, &costs, &mut held)))
            .unwrap_or_else(|_| {
                held = None; // a panic may leave the bars half loaded
                Err("botcore panicked".into())
            });
        let answer = match answer {
            Ok(n) => serde_json::json!({"ok": true, "trades": n, "seconds": started.elapsed().as_secs_f64()}),
            Err(e) => serde_json::json!({"ok": false, "error": e}),
        };
        if writeln!(out, "{answer}").and_then(|_| out.flush()).is_err() {
            return;
        }
    }
}

fn one_rows(line: &str, data_dir: &Path, holdout: i64, costs: &CostData, held: &mut Option<(String, botcore::tune::Bars)>)
    -> Result<usize, String> {
    use serde_json::Value;
    let req: Value = serde_json::from_str(line).map_err(|e| format!("request: {e}"))?;
    let text = |k: &str| req[k].as_str().ok_or_else(|| format!("request without {k}"));
    let (path, symbol) = (std::path::PathBuf::from(text("out")?), text("symbol")?);
    let setting: Vec<(String, f64)> = req["setting"].as_array().ok_or("request without setting")?.iter()
        .map(|p| Some((p.get(0)?.as_str()?.to_string(), p.get(1)?.as_f64()?)))
        .collect::<Option<_>>().ok_or("setting: [[param, number], ...]")?;
    if held.as_ref().is_none_or(|(s, _)| s != symbol) {
        *held = Some((symbol.to_string(), botcore::tune::Bars::new(data_dir.to_path_buf(), holdout)));
    }
    let bars = &mut held.as_mut().unwrap().1;
    let trades = if req["sheet"].is_object() {
        let lab = strategies::lab::Lab::new(&req["sheet"], &setting)?;
        bars.run(Box::new(lab), symbol, costs)?
    } else {
        bars.trades(text("name")?, symbol, &setting, costs)?
    };
    let rows = botcore::tune::rows(symbol, &trades);
    // serde_json writes a NaN or an infinity as null: Python's own file would hold NaN, so Python simulates it
    if rows.iter().any(|r| r.as_array().is_some_and(|r| r.iter().any(Value::is_null))) {
        return Err("a trade with a value that is not a finite number".into());
    }
    let tmp = path.with_extension("tmp");
    std::fs::write(&tmp, serde_json::to_string(&rows).unwrap()).map_err(|e| format!("{}: {e}", tmp.display()))?;
    std::fs::rename(&tmp, &path).map_err(|e| format!("{}: {e}", path.display()))?;
    Ok(rows.len())
}

/// datetime.now(timezone.utc).isoformat(): microseconds, left out when they are 0 (chrono has no clock feature here).
fn now_iso() -> String {
    let d = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap();
    let t = chrono::DateTime::from_timestamp(d.as_secs() as i64, d.subsec_micros() * 1000).unwrap();
    t.format(if d.subsec_micros() == 0 { "%Y-%m-%dT%H:%M:%S+00:00" } else { "%Y-%m-%dT%H:%M:%S%.6f+00:00" }).to_string()
}

/// VmHWM of /proc/self/status (Linux); 0 elsewhere.
fn peak_mb() -> u64 {
    std::fs::read_to_string("/proc/self/status")
        .ok()
        .and_then(|s| s.lines().find(|l| l.starts_with("VmHWM:")).and_then(|l| l.split_whitespace().nth(1)?.parse::<u64>().ok()))
        .map_or(0, |kb| kb / 1024)
}

fn fail(msg: &str) -> ! {
    eprintln!("{msg}");
    std::process::exit(1);
}
