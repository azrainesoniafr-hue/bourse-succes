"""A recorded tape served to botcore in pipe mode, the way the bot serves its real edges in production.

    python pipe_check.py paper-loop <tape.json> <backtest-data dir> <backend dir>
    python pipe_check.py live-loop  <tape.json> <backtest-data dir> <backend dir>
    python pipe_check.py daily-check <tape.json> <backend dir>

The file-mode checkers (paper_loop_check, live_check, daily_check) read the tape themselves. Here botcore asks
every question on its stdout and this script answers from the tape: the run must ask the same things, emit the
same events and end where the tape ends. Where the pipe has no order to follow (the paper's ticks, the daily
check's unordered reads) a call is matched by its arguments further on. Exit 1 at the first difference.
"""
import json
import subprocess
import sys
from datetime import datetime
from pathlib import Path

LOOSE = {"symbol_info_tick", "copy_rates_from_pos"}   # asked in the pipe's own order, matched by arguments
WINDOW = 400


def load(tape: Path):
    t = json.loads(tape.read_text(encoding="utf-8"))
    events = []
    for part in t["parts"]:
        events += json.loads((tape.parent / part).read_text(encoding="utf-8"))
    return t["header"], events


def epoch(iso: str) -> int:
    return int(datetime.fromisoformat(iso.replace("Z", "+00:00")).timestamp())


def main() -> int:
    cmd, tape = sys.argv[1], Path(sys.argv[2])
    header, events = load(tape)
    exe = Path(__file__).resolve().parents[2] / "rust" / "target" / "release" / "botcore.exe"
    proc = subprocess.Popen([str(exe), cmd, *sys.argv[3:]], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                            text=True, encoding="utf-8", bufsize=1)
    proc.stdin.write(json.dumps(header) + "\n")
    used = [False] * len(events)
    i = 0
    clock = epoch(header["start"]) if cmd == "live-loop" else None
    counts = {"call": 0, "emit": 0, "next": 0, "loose": 0}

    def head():
        nonlocal i
        while i < len(events) and used[i]:
            i += 1
        return i

    def fail(msg):
        proc.kill()
        print(f"DIFFERENCE after {sum(used)} of {len(events)} tape events:\n{msg}")
        return 1

    for line in proc.stdout:
        m = json.loads(line)
        k = m["k"]
        counts[k] += 1
        if k == "call" and m["fn"] == "clock":   # a tape's clock moves between two cycles only: botcore keeps its own
            proc.stdin.write(json.dumps({"res": True}) + "\n")
        elif k == "call":
            j = head()
            e = events[j] if j < len(events) else None
            if not (e and e["k"] == "call" and e["fn"] == m["fn"] and e["args"] == m["args"]):
                j = next((x for x in range(j, min(j + WINDOW, len(events)))
                          if not used[x] and events[x]["k"] == "call" and events[x]["fn"] == m["fn"]
                          and (m["fn"] in LOOSE or events[x].get("unordered")) and events[x]["args"] == m["args"]), None)
                if j is None:
                    return fail(f"botcore calls {m['fn']}{json.dumps(m['args'])[:400]}\n   the tape has {json.dumps(e)[:400]}")
                counts["loose"] += 1
            used[j] = True
            proc.stdin.write(json.dumps({"res": events[j]["res"]}) + "\n")
        elif k == "emit":
            j = head()
            e = events[j] if j < len(events) else None
            if e != m["event"] and m["event"].get("k") == "closed":   # Python's set order; the pipe sends them sorted
                x = j
                while x < len(events) and (used[x] or events[x]["k"] == "closed"):
                    if not used[x] and events[x] == m["event"]:
                        j, e = x, events[x]
                        counts["loose"] += 1
                        break
                    x += 1
            if e != m["event"]:
                return fail(f"botcore emits {json.dumps(m['event'])[:600]}\n   the tape has {json.dumps(e)[:600]}")
            used[j] = True
        elif k == "next":
            if cmd == "live-loop":   # after each sleep: the clock, or the end past the tape's end
                clock += header["check_interval"]
                answer = {"k": "clock", "now": clock} if clock <= epoch(header["end"]) else {"k": "end"}
            else:
                j = head()
                answer = events[j] if j < len(events) else {"k": "end"}
                if j < len(events):
                    used[j] = True
            proc.stdin.write(json.dumps(answer) + "\n")
        else:
            return fail(f"unknown message {line[:200]}")
    rc = proc.wait()
    left = len(events) - sum(used)
    if rc != 0 or left:
        print(f"DIFFERENCE: botcore exit {rc}, {left} tape events never asked for")
        return 1
    print(f"identical through the pipe: {len(events)} tape events, {counts}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
