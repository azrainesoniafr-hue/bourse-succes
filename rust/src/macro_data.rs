//! FRED series cached by backend/data/fetch_macro_openbb.py in backtest-data/macro/ (research/macro_2026_12_19),
//! point in time: each observation is its FIRST published value and counts from its publication (ALFRED), never from
//! the period it covers. Loaded once by `init` (botcore validate); no network here.

use chrono::NaiveDateTime;
use std::collections::HashMap;
use std::path::Path;
use std::sync::OnceLock;

pub struct Series {
    /// Server seconds from which each observation is known, in observation order, made non-decreasing: an
    /// observation counts once every earlier one is out too (never earlier than its own publication).
    pub known_from: Vec<i64>,
    pub value: Vec<f64>,
}

impl Series {
    /// The observations known at server time `t`, oldest first.
    pub fn known(&self, t: i64) -> &[f64] {
        &self.value[..self.known_from.partition_point(|&x| x <= t)]
    }

    pub fn new(mut known_from: Vec<i64>, value: Vec<f64>) -> Series {
        for i in 1..known_from.len() {
            known_from[i] = known_from[i].max(known_from[i - 1]);
        }
        Series { known_from, value }
    }
}

/// `<dir>/<NAME>.csv`: observation_date, first_release_date, available_at_server, first_value, latest_value.
pub fn load(dir: &Path) -> Result<HashMap<String, Series>, String> {
    let mut out = HashMap::new();
    for entry in std::fs::read_dir(dir).map_err(|e| format!("{}: {e}", dir.display()))? {
        let path = entry.map_err(|e| e.to_string())?.path();
        if path.extension().and_then(|x| x.to_str()) != Some("csv") {
            continue;
        }
        let text = std::fs::read_to_string(&path).map_err(|e| format!("{}: {e}", path.display()))?;
        let mut lines = text.lines();
        if lines.next() != Some("observation_date,first_release_date,available_at_server,first_value,latest_value") {
            return Err(format!("{}: unexpected header", path.display()));
        }
        let (mut obs, mut from, mut value) = (Vec::new(), Vec::new(), Vec::new());
        for line in lines {
            let cells: Vec<&str> = line.split(',').collect();
            let at = NaiveDateTime::parse_from_str(cells[2], "%Y-%m-%dT%H:%M:%S").map_err(|e| format!("{line:?}: {e}"))?;
            obs.push(cells[0].to_string());
            from.push(at.and_utc().timestamp());
            value.push(cells[3].parse::<f64>().map_err(|e| format!("{line:?}: {e}"))?);
        }
        if obs.windows(2).any(|w| w[0] >= w[1]) {
            return Err(format!("{}: observations not in order", path.display()));
        }
        let name = path.file_stem().unwrap().to_string_lossy().to_string();
        out.insert(name, Series::new(from, value));
    }
    Ok(out)
}

static MACRO: OnceLock<HashMap<String, Series>> = OnceLock::new();

/// Loads `<data_dir>/macro/` when it exists (only the macro research rules read it).
pub fn init(data_dir: &Path) -> Result<(), String> {
    let dir = data_dir.join("macro");
    if dir.is_dir() && MACRO.get().is_none() {
        let _ = MACRO.set(load(&dir)?);
    }
    Ok(())
}

pub fn series(name: &str) -> &'static Series {
    MACRO
        .get()
        .and_then(|m| m.get(name))
        .unwrap_or_else(|| panic!("macro series {name} not loaded: run backend/data/fetch_macro_openbb.py"))
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn a_value_counts_only_from_its_publication_and_after_the_earlier_ones() {
        // the 3rd observation came out before the 2nd: it waits for the 2nd
        let s = Series::new(vec![100, 300, 200, 400], vec![1.0, 2.0, 3.0, 4.0]);
        assert_eq!(s.known(99), &[] as &[f64]);
        assert_eq!(s.known(100), &[1.0]);
        assert_eq!(s.known(250), &[1.0]);
        assert_eq!(s.known(300), &[1.0, 2.0, 3.0]);
        assert_eq!(s.known(1_000), &[1.0, 2.0, 3.0, 4.0]);
    }
}
