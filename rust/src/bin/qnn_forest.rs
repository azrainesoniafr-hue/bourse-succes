//! QNN_REGIME's H4 features and forest for one symbol, trained on the first L H4 bars, as JSON for
//! research/rust_port/qnn_forest_compare.py (against sklearn in the backend image).
//!
//! qnn_forest <SYMBOL> <backtest-data dir> <L1,L2,..> <out.json>

use botcore::data;
use botcore::strategies::qnn_regime;
use serde_json::json;
use std::path::Path;

fn main() {
    let a: Vec<String> = std::env::args().collect();
    let m1 = data::load_m1(Path::new(&a[2]), &a[1]).expect("M1 bars");
    let h4 = data::resample(&m1, botcore::clock::H4);
    let feat = qnn_regime::h4_features(&h4);
    let fits: Vec<_> = a[3]
        .split(',')
        .map(|l| {
            // -N: N bars before the end
            let len: usize = l.strip_prefix('-').map_or_else(|| l.parse().expect("L"), |k| h4.len() - k.parse::<usize>().expect("L"));
            match qnn_regime::fit(&feat, &h4.close, len) {
                None => json!({"len": len, "model": null}),
                Some((None, acc)) => json!({"len": len, "acc": acc, "trees": []}),
                Some((Some(forest), acc)) => {
                    let trees: Vec<_> = forest
                        .trees
                        .iter()
                        .map(|t| {
                            let n = &t.nodes;
                            json!({
                                "feature": n.iter().map(|x| if x.children.is_some() { x.feature as i64 } else { -2 }).collect::<Vec<_>>(),
                                "threshold": n.iter().map(|x| if x.children.is_some() { x.threshold } else { -2.0 }).collect::<Vec<_>>(),
                                "left": n.iter().map(|x| x.children.map_or(-1, |c| c.0 as i64)).collect::<Vec<_>>(),
                                "value": n.iter().map(|x| x.value[1]).collect::<Vec<_>>(),
                            })
                        })
                        .collect();
                    let p_up: Vec<Option<f64>> = feat
                        .iter()
                        .map(|f| if f.iter().any(|v| v.is_nan()) { None } else { Some(forest.proba(&qnn_regime::row(f))[1]) })
                        .collect();
                    json!({"len": len, "acc": acc, "trees": trees, "p_up": p_up})
                }
            }
        })
        .collect();
    let feat: Vec<Vec<Option<f64>>> = feat.iter().map(|r| r.iter().map(|&v| if v.is_nan() { None } else { Some(v) }).collect()).collect();
    let out = json!({"t": h4.t, "feat": feat, "fits": fits});
    std::fs::write(&a[4], out.to_string()).expect("write");
}
