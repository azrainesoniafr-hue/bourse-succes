/**
 * Strategy Lab — strategies imported from JSON sheets, searched by the validator, tracked by status.
 * Live is never reached from here: freezing (forward) and paper wait for the owner's explicit yes.
 */
import React, { useCallback, useEffect, useState } from "react";
import axios from "axios";
import { toast } from "sonner";
import { FlaskConical, Play, Square, Upload, ChevronDown, ChevronRight } from "lucide-react";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";

const API = `${process.env.REACT_APP_BACKEND_URL || "http://localhost:8000"}/api/strategy-lab`;

const STATUS_STYLE = {
  paper: "bg-emerald-700 text-white",
  forward: "bg-teal-700 text-white",
  validated: "bg-sky-700 text-white",
  candidate: "bg-slate-600 text-white",
  to_clarify: "bg-amber-700 text-white",
  rejected: "bg-red-800 text-white",
};

const fmt = (x, d = 3) => (x === null || x === undefined ? "—" : Number(x).toFixed(d));

function StatusBadge({ status }) {
  return <Badge className={STATUS_STYLE[status] || "bg-slate-700 text-white"}>{status}</Badge>;
}

function Details({ row }) {
  return (
    <div className="space-y-3 text-sm text-slate-300 p-3 bg-slate-900/60 rounded">
      <div>
        <span className="text-slate-500">Idea: </span>{row.idea}{" "}
        <a href={row.source} target="_blank" rel="noreferrer" className="text-sky-400 underline">source</a>
      </div>
      {row.holdout && (
        <div>
          <span className="text-slate-500">Final period: </span>
          {row.holdout.trades} trades, {fmt(row.holdout.mean_pct)} % a trade,{" "}
          {fmt(row.holdout.stress_mean_pct)} % with costs x1.5
        </div>
      )}
      <div>
        <div className="text-slate-500 mb-1">History</div>
        <table className="w-full text-xs">
          <thead className="text-slate-500">
            <tr><th className="text-left">Date (UTC)</th><th>v</th><th className="text-left">Verdict</th>
              <th className="text-left">Status</th><th className="text-left">Reason</th></tr>
          </thead>
          <tbody>
            {row.history.map((h, i) => (
              <tr key={i} className="border-t border-white/5 align-top">
                <td className="py-1 pr-2 whitespace-nowrap">{h.at.replace("T", " ").slice(0, 16)}</td>
                <td className="text-center">{h.version}</td>
                <td className="pr-2">{h.verdict}</td>
                <td className="pr-2 whitespace-nowrap">{h.status_from ? `${h.status_from} → ` : ""}{h.status_to}</td>
                <td className="whitespace-pre-wrap">{h.reason}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <div className="text-xs text-slate-500">
        Versions: {row.versions.map((v) => `v${v.version} ${v.at.slice(0, 10)} (${v.fingerprint.slice(0, 8)})`).join(" · ")}
      </div>
    </div>
  );
}

const minutesSince = (iso) => (iso ? (Date.now() - Date.parse(iso)) / 60000 : null);
const fmtDuration = (seconds) => {
  if (seconds == null || Number.isNaN(seconds)) return "—";
  const m = Math.round(seconds / 60);
  if (m < 1) return "under a minute";
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  if (h < 48) return `${h} h ${m % 60} min`;
  return `${Math.floor(h / 24)} d ${h % 24} h`;
};
const fmtWhen = (iso) => (iso ? new Date(iso).toLocaleString([], { dateStyle: "short", timeStyle: "short" }) : "—");

function ProgressBar({ done, total, tone = "bg-sky-500" }) {
  const pct = total > 0 ? Math.min(100, (100 * done) / total) : 0;
  return (
    <div className="w-full h-3 rounded-full bg-slate-800 overflow-hidden">
      <div className={`h-full ${tone} transition-all duration-700`} style={{ width: `${pct}%` }} />
    </div>
  );
}

// The run in progress: overall bar (earlier runs' work counted), time left, each lane's search.
function RunCard({ status }) {
  const [showDone, setShowDone] = useState(false);
  if (!status) return <Card className="bg-slate-900/50 border-white/10"><CardContent className="p-5 text-sm text-slate-400">Loading…</CardContent></Card>;
  const tuning = status.kind === "tune";
  const waiting = /validation/.test(status.current || "");
  const pct = status.total > 0 ? (100 * status.done) / status.total : 0;
  const finished = (status.finished || []).slice(-12).reverse();
  return (
    <Card className="bg-slate-900/50 border-white/10">
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <CardTitle className="text-white text-base">
            {status.running ? (tuning ? `Tuning ${status.names?.length ?? ""} strategies` : "Sheet search") : "No run in progress"}
          </CardTitle>
          {status.running && (
            <Badge className={waiting ? "bg-amber-700 text-white" : "bg-emerald-700 text-white"}>
              {waiting ? "paused: a validation runs" : "running"}
            </Badge>
          )}
        </div>
      </CardHeader>
      <CardContent className="text-sm text-slate-300 space-y-3">
        {status.running ? (
          <>
            <div className="space-y-1">
              <div className="flex justify-between text-xs text-slate-400">
                <span>{status.done} / {status.total} {tuning ? "strategy × symbol searches" : "simulations"} · {pct.toFixed(1)} %</span>
                <span>
                  {status.seconds_left != null
                    ? <>≈ <b className="text-white">{fmtDuration(status.seconds_left)}</b> left · ends around {fmtWhen(new Date(Date.now() + status.seconds_left * 1000).toISOString())}</>
                    : tuning ? "time left: estimating (a setting takes 30 to 50 min a lane)" : status.deadline ? `stops starting work at ${fmtWhen(status.deadline)}` : ""}
                </span>
              </div>
              <ProgressBar done={status.done} total={status.total} tone={waiting ? "bg-amber-500" : "bg-sky-500"} />
            </div>
            <div className="text-xs text-slate-400">
              Started {fmtWhen(status.first_started_at || status.started_at)}
              {status.resumed_at && <> · resumed after a restart at {fmtWhen(status.resumed_at)}</>}
              {tuning && status.simulations_this_run != null && <> · {status.simulations_this_run} settings simulated since then ({status.simulations_total} saved)</>}
              {tuning && " · pauses while a validation runs, goes on by itself after a restart"}
            </div>
            {tuning && Object.keys(status.lanes || {}).length > 0 && (
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2">
                {Object.entries(status.lanes).map(([k, l]) => (
                  <div key={k} className="rounded border border-white/10 bg-slate-950/40 px-3 py-2 text-xs">
                    <div className="text-slate-500">Lane {Number(k) + 1}</div>
                    <div className="text-white truncate" title={l.unit}>{l.unit}</div>
                    <div className="text-slate-400">
                      {l.simulations != null && `${l.simulations} settings`}{l.since && ` · ${fmtDuration(minutesSince(l.since) * 60)}`}
                    </div>
                  </div>
                ))}
              </div>
            )}
            {!tuning && status.current && <div className="text-xs text-slate-400">Now: {status.current}</div>}
          </>
        ) : (
          <div className="text-slate-400">
            Weekly sheet search: Saturday 12:00 to Sunday 01:30 UTC, never next to a validation. A tuning runs until done.
            {status.started_at && ` Last run started ${fmtWhen(status.started_at)}.`}
          </div>
        )}
        {finished.length > 0 && (
          <div>
            <button className="text-xs text-sky-400 hover:underline" onClick={() => setShowDone((v) => !v)}>
              {showDone ? "Hide" : "Show"} the last {finished.length} results of this run
            </button>
            {showDone && (
              <div className="mt-2 space-y-1 text-xs">
                {finished.map((f, i) => (
                  <div key={`${f.name}-${f.symbol || ""}-${i}`}>
                    <StatusBadge status={f.status} /> {f.name}{f.symbol ? ` on ${f.symbol}` : ""}: <span className="text-slate-400">{f.reason}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        )}
        {(status.errors || []).map((e, i) => <div key={i} className="text-red-400 text-xs">{e}</div>)}
      </CardContent>
    </Card>
  );
}

const TUNE_STYLE = { copied: "bg-emerald-700 text-white", rejected: "bg-red-800 text-white", kept: "bg-slate-600 text-white" };

// Tuning of the bot's own strategies: one setting a symbol; a winner becomes a CHALOM copy, the original untouched.
function TuneSection({ running, onStarted }) {
  const [options, setOptions] = useState([]);
  const [results, setResults] = useState([]);
  const [chosen, setChosen] = useState({});
  const [pickerOpen, setPickerOpen] = useState(false);
  const [howOpen, setHowOpen] = useState(false);
  const [filter, setFilter] = useState("");

  const loadOptions = useCallback(async () => {   // the strategy files: read once, they rarely change
    try {
      setOptions((await axios.get(`${API}/tune/options`)).data.strategies || []);
    } catch (e) {
      toast.error(`Tuning options unavailable: ${e.message}`);
    }
  }, []);
  const loadResults = useCallback(async () => {
    try {
      setResults((await axios.get(`${API}/tune/results`)).data.results || []);
    } catch (e) {
      toast.error(`Tuning results unavailable: ${e.message}`);
    }
  }, []);

  useEffect(() => { loadOptions(); }, [loadOptions]);
  useEffect(() => {
    loadResults();
    const id = setInterval(loadResults, running ? 30000 : 120000);
    return () => clearInterval(id);
  }, [loadResults, running]);

  const usable = options.filter((o) => o.usable);
  const picked = usable.filter((o) => chosen[o.name]).map((o) => o.name);
  const doneBy = results.reduce((acc, r) => ({ ...acc, [r.strategy]: (acc[r.strategy] || 0) + 1 }), {});
  const counts = results.reduce((acc, r) => ({ ...acc, [r.status]: (acc[r.status] || 0) + 1 }), {});
  const shown = filter ? results.filter((r) => r.status === filter) : results;

  const start = async () => {
    try {
      const { data } = await axios.post(`${API}/tune/run`, { strategies: picked });
      toast.info(`Tuning: ${data.status}${data.message ? ` — ${data.message}` : ""}`);
      setPickerOpen(false);
      onStarted();
    } catch (e) {
      toast.error(`Tuning failed to start: ${e.message}`);
    }
  };

  return (
    <Card className="bg-slate-900/50 border-white/10">
      <CardHeader className="pb-2">
        <div className="flex items-center justify-between gap-3 flex-wrap">
          <CardTitle className="text-white text-base">Tuning of the bot's strategies (CHALOM copies)</CardTitle>
          <div className="flex gap-2 text-xs">
            {["copied", "rejected", "kept"].map((k) => (
              <Badge key={k} className={TUNE_STYLE[k]}>{counts[k] || 0} {k}</Badge>
            ))}
          </div>
        </div>
        <p className="text-sm text-slate-400">
          Each strategy is searched on each symbol; a better setting becomes NAME_CHALOM_SYMBOL, the original file is never changed.{" "}
          <button className="text-sky-400 hover:underline" onClick={() => setHowOpen((v) => !v)}>{howOpen ? "Less" : "How it is judged"}</button>
        </p>
        {howOpen && (
          <p className="text-xs text-slate-400">
            One parameter at a time until nothing improves, then walk-forward, plateau, costs x1.5, Deflated Sharpe and
            Benjamini-Hochberg over every setting tried, random entries and the final period once. Copies join the
            nightly validation and the best strategy per symbol.
          </p>
        )}
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <div>
          <button className="flex items-center gap-1 text-slate-300 hover:text-white" onClick={() => setPickerOpen((v) => !v)}>
            {pickerOpen ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}
            Start a tuning ({usable.length} strategies can be tuned){running ? " — a run is in progress" : ""}
          </button>
          {pickerOpen && (
            <div className="mt-3 space-y-3">
              <div className="flex gap-2 flex-wrap">
                <Button variant="outline" size="sm" onClick={() => setChosen(Object.fromEntries(usable.map((o) => [o.name, true])))}>Choose all</Button>
                <Button variant="outline" size="sm" onClick={() => setChosen({})}>None</Button>
                <Button size="sm" onClick={start} disabled={running || picked.length === 0}>
                  <Play className="w-4 h-4 mr-1" />Tune {picked.length} strateg{picked.length === 1 ? "y" : "ies"}
                </Button>
              </div>
              <div className="grid grid-cols-1 md:grid-cols-2 xl:grid-cols-3 gap-2">
                {options.map((o) => (
                  <label key={o.name} title={[o.note, ...o.left_out].filter(Boolean).join("\n")}
                         className={`flex items-start gap-2 p-2 rounded border border-white/10 ${o.usable ? "cursor-pointer hover:bg-white/5" : "opacity-50"}`}>
                    <input type="checkbox" disabled={!o.usable} checked={!!chosen[o.name]}
                           onChange={(e) => setChosen((c) => ({ ...c, [o.name]: e.target.checked }))} className="mt-1" />
                    <span>
                      <span className="text-white">{o.name}</span>
                      <span className="text-slate-500"> · {o.params.length} parameters · {doneBy[o.name] || 0}/18 symbols done</span>
                      {o.left_out.length > 0 && <span className="block text-amber-400 text-xs">{o.left_out.length} parameter(s) left out (hover for why)</span>}
                    </span>
                  </label>
                ))}
              </div>
            </div>
          )}
        </div>
        {results.length > 0 && (
          <div className="space-y-2">
            <div className="flex items-center gap-2 text-xs">
              <span className="text-slate-400">Results ({shown.length})</span>
              <select value={filter} onChange={(e) => setFilter(e.target.value)}
                      className="bg-slate-800 border border-white/10 rounded px-2 py-1 text-white">
                <option value="">all</option>
                <option value="copied">copied</option>
                <option value="rejected">rejected</option>
                <option value="kept">kept</option>
              </select>
            </div>
            <div className="max-h-96 overflow-y-auto rounded border border-white/10">
              <table className="w-full text-xs">
                <thead className="text-slate-400 bg-slate-900 sticky top-0">
                  <tr className="text-left"><th className="p-2">Strategy</th><th>Symbol</th><th>Result</th><th>Setting found</th>
                    <th className="text-right">Test trades</th><th className="text-right">Test % / own %</th>
                    <th className="text-right">Settings tried</th><th className="pl-3">Reason</th></tr>
                </thead>
                <tbody className="text-slate-200">
                  {shown.map((r) => (
                    <tr key={`${r.strategy}-${r.symbol}`} className="border-t border-white/10 align-top hover:bg-white/5">
                      <td className="p-2 text-white whitespace-nowrap">{r.strategy}</td>
                      <td className="py-2 pr-2 text-slate-200 whitespace-nowrap">{r.symbol}</td>
                      <td className="py-2"><Badge className={TUNE_STYLE[r.status] || "bg-slate-700 text-white"}>{r.status}</Badge></td>
                      <td className="py-2 pr-2 text-slate-300 font-mono text-[11px] min-w-[14rem] max-w-[22rem]">{r.status === "kept" ? "file's own" : String(r.setting || "").replaceAll(",", ", ")}</td>
                      <td className="py-2 text-right">{r.test_trades ?? "—"}</td>
                      <td className="py-2 text-right">{fmt(r.test_mean_pct)} / {fmt(r.own_mean_pct)}</td>
                      <td className="py-2 text-right">{r.trials}</td>
                      <td className="py-2 pl-3 pr-2 text-slate-300 min-w-[18rem]">{r.copy ? <b className="text-emerald-400">{r.copy}</b> : r.reason}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

export default function StrategyLab() {
  const [rows, setRows] = useState([]);
  const [trials, setTrials] = useState(0);
  const [status, setStatus] = useState(null);
  const [open, setOpen] = useState({});

  const load = useCallback(async () => {
    try {
      const [board, prog] = await Promise.all([axios.get(`${API}/leaderboard`), axios.get(`${API}/status`)]);
      setRows(board.data.strategies || []);
      setTrials(board.data.lab_trials || 0);
      setStatus(prog.data);
    } catch (e) {
      toast.error(`Strategy lab unavailable: ${e.message}`);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, status?.running ? 15000 : 60000);
    return () => clearInterval(id);
  }, [load, status?.running]);

  const post = async (path, label) => {
    try {
      const { data } = await axios.post(`${API}/${path}`);
      if (path === "import") {
        const counts = (data.reports || []).reduce((acc, r) => ({ ...acc, [r.outcome]: (acc[r.outcome] || 0) + 1 }), {});
        const text = Object.entries(counts).map(([k, n]) => `${n} ${k}`).join(", ");
        toast.success(text ? `Sheets: ${text}` : "No sheet in strategies_incoming/");
      } else {
        toast.info(`${label}: ${data.status}${data.message ? ` — ${data.message}` : ""}`);
      }
      load();
    } catch (e) {
      toast.error(`${label} failed: ${e.message}`);
    }
  };

  return (
    <div className="p-6 space-y-6">
      <div className="flex items-center justify-between flex-wrap gap-3">
        <div className="flex items-center gap-3">
          <FlaskConical className="w-7 h-7 text-sky-400" />
          <div>
            <h1 className="text-2xl font-bold text-white">Strategy Lab</h1>
            <p className="text-sm text-slate-400">
              Strategy sheets and the bot's own strategies, searched by the validator ({trials} trials counted).
              Live is never reached from here.
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => post("import", "Import")}><Upload className="w-4 h-4 mr-1" />Import sheets</Button>
          <Button onClick={() => post("run", "Run")} disabled={status?.running}><Play className="w-4 h-4 mr-1" />Run sheet search</Button>
          <Button variant="destructive" disabled={!status?.running}
                  onClick={() => window.confirm("Stop the run? It will not resume by itself; what it saved is kept.") && post("stop", "Stop")}>
            <Square className="w-4 h-4 mr-1" />Stop
          </Button>
        </div>
      </div>

      <RunCard status={status} />

      <TuneSection running={!!status?.running} onStarted={load} />

      <Card className="bg-slate-900/50 border-white/10">
        <CardHeader><CardTitle className="text-white text-base">Strategies ({rows.length})</CardTitle></CardHeader>
        <CardContent>
          {rows.length === 0 ? (
            <p className="text-slate-400 text-sm">No strategy yet: drop JSON sheets in backend/strategies_incoming/ (format in its README), then Import sheets.</p>
          ) : (
            <table className="w-full text-sm">
              <thead className="text-slate-400 text-xs">
                <tr className="text-left">
                  <th></th><th>Strategy</th><th>Status</th><th>v</th><th>Markets</th><th>Kept setting</th>
                  <th className="text-right">Test trades</th><th className="text-right">Test % a trade</th>
                  <th className="text-right">Deflated Sharpe</th><th className="pl-3">Last verdict</th>
                </tr>
              </thead>
              <tbody>
                {rows.map((r) => (
                  <React.Fragment key={r.name}>
                    <tr className="border-t border-white/10 align-top cursor-pointer hover:bg-white/5"
                        onClick={() => setOpen((o) => ({ ...o, [r.name]: !o[r.name] }))}>
                      <td className="py-2">{open[r.name] ? <ChevronDown className="w-4 h-4" /> : <ChevronRight className="w-4 h-4" />}</td>
                      <td className="py-2 text-white font-medium">{r.name}</td>
                      <td><StatusBadge status={r.status} /></td>
                      <td>{r.version}</td>
                      <td className="text-slate-300">{r.markets.join(", ")}</td>
                      <td className="text-slate-300 text-xs">
                        {r.setting ?? "—"}{r.kept_default ? " (sheet's own)" : ""}
                      </td>
                      <td className="text-right">{r.test_trades ?? "—"}</td>
                      <td className="text-right">{fmt(r.test_mean_pct)}</td>
                      <td className="text-right">{fmt(r.deflated_sharpe)}</td>
                      <td className="pl-3 text-slate-300 text-xs max-w-md">
                        <span className="text-slate-500">{r.verdict}: </span>{r.reason}
                      </td>
                    </tr>
                    {open[r.name] && (
                      <tr><td colSpan={10} className="pb-3"><Details row={r} /></td></tr>
                    )}
                  </React.Fragment>
                ))}
              </tbody>
            </table>
          )}
        </CardContent>
      </Card>
    </div>
  );
}
