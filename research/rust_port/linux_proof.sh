#!/bin/sh
# Every Rust check again, with the Linux build of rust/ (glibc, as the bot's container), against the Python
# references already recorded in <val dir>. Read-only for the bot: run it in an isolated copy of the backend image:
#
#   MSYS_NO_PATHCONV=1 docker run --rm --network none --cpus 4 --memory 3500m -e USE_REAL_MT5=false \
#     -v <repo>/rust/target/linux/release:/bc:ro -v <repo>/research/rust_port:/rp:ro \
#     -v <repo>/backend:/app:ro -v <repo>/backtest-data:/backtest-data:ro -v <val dir>:/val -w /app \
#     bot-emergeant-maine-dec-rentable-backend sh /rp/linux_proof.sh [section ...]
#
# Sections (all by default): validation shuffled research backtest paper reports live daily paperloop tune lab.
# Each prints its compare's last line; outputs go to /val/linux/. The Linux binaries come from:
#   docker run --rm --network none -v <repo>/rust:/src -v ~/.cargo/registry:/hostreg:ro -e CARGO_TARGET_DIR=/src/target/linux \
#     -w /src rust:1-slim-trixie sh -c 'mkdir -p $CARGO_HOME/registry && cp -r /hostreg/index /hostreg/cache \
#     $CARGO_HOME/registry/ && cargo build --release --offline'
set -u
B=/bc; D=/backtest-data; A=/app; V=/val; O=/val/linux; P=4
mkdir -p $O
sections=${*:-"validation shuffled research backtest paper reports live daily paperloop tune lab"}
say() { echo "== $1: $(date -u +%H:%M:%S)"; }
# a compare's output in $1: how many lines say identical, and every other line (the total-time line aside)
tally() { echo "$(grep -ci identical "$1") identical"; grep -vi "identical\|total simulate" "$1"; }
sym_of() { echo "${1##*_}"; }              # RULE_NAME_SYMBOL -> SYMBOL (no symbol holds an underscore)
rule_of() { echo "${1%_*}"; }

for s in $sections; do case $s in
validation)   # the production entry point, as the nightly run would call it
    say validation; rm -rf $O/val; mkdir -p $O/val
    while read -r name syms; do for sym in $(echo "$syms" | tr ',' ' '); do echo "$name $sym"; done; done < $V/pairs_lf.txt |
        xargs -P $P -L 1 sh -c "$B/botcore validate \$0 \$1 37779 $D $A > $O/val/\$0_\$1_validation.json 2>> $O/val.err || echo FAILED \$0 \$1"
    grep -h "peak memory" $O/val.err | sort -t' ' -k6 -n | tail -3
    python /rp/validation_compare.py $O/val $V/ref_1212.jsonl | tail -2 ;;
shuffled)
    say shuffled
    for set in sh sh19 r1 r2 r3 r4; do
        rm -rf $O/sh_$set; mkdir -p $O/sh_$set
        for f in $V/rust_$set/*_shuffled.json; do
            pair=$(basename "$f" _shuffled.json)
            $B/simulate "$(rule_of "$pair")" "$(sym_of "$pair")" $D $A $O/sh_$set --validate 37779 --shuffled > /dev/null 2>> $O/sh.err || echo "FAILED $pair"
        done
        python /rp/shuffled_compare.py $O/sh_$set $V/py_$set > $O/sh_$set.txt 2>&1; echo "set $set: $(tally $O/sh_$set.txt)"
    done ;;
research)
    say research
    for run in "res --days 7" "res_oct --from 2026-10-01 --to 2026-11-01" "xau" "xau_week --days 7"; do
        set -- $run; dir=$1; shift
        rm -rf $O/$dir; mkdir -p $O/$dir
        for f in $V/py_$dir/*.json; do
            pair=$(basename "$f" .json)
            $B/simulate "$(rule_of "$pair")" "$(sym_of "$pair")" $D $A $O/$dir "$@" > /dev/null 2>> $O/research.err || echo "FAILED $pair"
        done
        python /rp/compare.py $V/py_$dir $O/$dir > $O/$dir.txt 2>&1; echo "$dir: $(tally $O/$dir.txt)"
    done
    rm -rf $O/sig; mkdir -p $O/sig
    for f in $V/py_sig/*_sig.json; do
        pair=$(basename "$f" _sig.json)
        $B/research_sig "$(rule_of "$pair")" "$(sym_of "$pair")" $D $O/sig/${pair}_sig.json --from 2026-10-01 --to 2026-11-01 --every 8 > /dev/null 2>> $O/research.err || echo "FAILED $pair"
    done
    python /rp/research_sig.py compare $V/py_sig $O/sig > $O/sig.txt 2>&1; echo "sig: $(tally $O/sig.txt)" ;;
backtest)
    say backtest
    for c in "cases py" "live_cases py_live" "qnn_pick py_qnn_pick"; do
        set -- $c
        $B/backtest $V/bt/$1.json $D $A $O/bt_$1.json > /dev/null 2>> $O/bt.err
        echo "$1: $(python /rp/py_backtest.py compare $V/bt/$2.json $O/bt_$1.json 2>&1 | tail -1)"
    done ;;
paper)
    say paper; $B/paper_check $V/paper/cases.json $D $A $O/paper.json > /dev/null 2>> $O/paper.err
    python /rp/py_paper.py compare $V/paper/py.json $O/paper.json > $O/paper.txt 2>&1; echo "sections: $(tally $O/paper.txt)" ;;
reports)
    say reports; $B/reports $V/rep $O/reports.json > /dev/null 2>> $O/reports.err
    python /rp/py_reports.py compare $V/py_reports.json $O/reports.json > $O/reports.txt 2>&1; echo "sections: $(tally $O/reports.txt)" ;;
live)
    say live
    for t in A B C M Q1 Q2 Q3 Q4 Q5; do echo "$t: $($B/live_check $V/live/$t/tape.json $D $A 2>&1 | tail -1)"; done ;;   # D: never recorded
daily)
    say daily
    for t in final final2 full full2; do echo "$t: $($B/daily_check $V/daily/$t/tape.json $A 2>&1 | tail -1)"; done ;;
paperloop)
    say paperloop
    for t in s1 a1 x1 w1 m1 q1 w2 m2 b1; do
        [ -f $V/paperloop/$t/tape.json ] && echo "$t: $($B/paper_loop_check $V/paperloop/$t/tape.json $D $A 2>&1 | tail -1)"
    done ;;
tune)
    say tune
    # 4 threads passed 3.5 GB on the 5 463 files; the one known difference (MovingAverage GBPJPY, np.polyfit) is listed
    $B/tune_rows $V/tune/units.json $V/tune/fresh.txt $V/tune/tune_runs $D $A --threads 2 > $O/tune_rows.txt 2>&1
    echo "rows: $(tail -1 $O/tune_rows.txt)"; grep "^DIFFERENCE" $O/tune_rows.txt | cut -c1-160
    echo "RSI sample: $($B/tune_rows $V/tune/sample.json $V/tune/sample_fresh.txt $V/tune/sample_runs $D $A RSI --threads $P 2>&1 | tail -1)"
    for u in units synth; do
        $B/tune_judge $V/tune/$u.json $O/${u}_rs.json > /dev/null 2>> $O/tune.err
        echo "judge $u: $(python /rp/py_tune.py compare $V/tune/$u.json $O/${u}_rs.json 2>&1 | tail -1)"
    done ;;
lab)
    say lab
    echo "rows: $($B/lab_rows $A/strategy_lab/registry $V/tune/lab_runs $D $A --threads $P 2>&1 | tail -1)"
    echo "judge: $($B/lab_judge $V/tune/lab_cases.json $A/strategy_lab/runs 2>&1 | tail -1)" ;;
*) echo "unknown section $s" ;;
esac; done
say end
