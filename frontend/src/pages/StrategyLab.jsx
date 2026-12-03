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

const fmtMin = (m) => (m == null || Number.isNaN(m) ? "—" : m < 60 ? `${Math.round(m)} min` : `${Math.floor(m / 60)} h ${Math.round(m % 60)} min`);
const minutesSince = (iso) => (iso ? (Date.now() - Date.parse(iso)) / 60000 : null);

// What a tuning run is doing now: each lane's search, settings simulated, time left once searches have finished.
function TuneProgress({ status }) {
  const lanes = Object.entries(status.lanes || {});
  return (
    <div className="space-y-1 text-xs text-slate-300">
      <div>
        Running for {fmtMin(minutesSince(status.started_at))} · {status.done}/{status.total} searches finished
        {status.simulations_this_run != null && ` · ${status.simulations_this_run} settings simulated this run (${status.simulations_total} saved in all)`}
        {status.seconds_left != null ? ` · about ${fmtMin(status.seconds_left / 60)} left`
          : status.done === 0 ? " · time left shown once the first searches finish (a search tries 28 to 150 settings)" : ""}
      </div>
      {lanes.length > 0 ? lanes.map(([k, l]) => (
        <div key={k}>
          Lane {Number(k) + 1}: <span className="text-white">{l.unit}</span>
          {l.simulations != null && ` — ${l.simulations} settings simulated`}
          {l.since && `, for ${fmtMin(minutesSince(l.since))}`}
        </div>
      )) : (
        <div className="text-slate-500">Each lane's search and the settings simulated show after the next backend restart.</div>
      )}
    </div>
  );
}

const TUNE_STYLE = { copied: "bg-emerald-700 text-white", rejected: "bg-red-800 text-white", kept: "bg-slate-600 text-white" };

// Tuning of the bot's own strategies: one setting a symbol; a winner becomes a CHALOM copy, the original untouched.
function TuneSection({ running, kind, onStarted }) {
  const [options, setOptions] = useState([]);
  const [results, setResults] = useState([]);
  const [chosen, setChosen] = useState({});

  const load = useCallback(async () => {
    try {
      const [o, r] = await Promise.all([axios.get(`${API}/tune/options`), axios.get(`${API}/tune/results`)]);
      setOptions(o.data.strategies || []);
      setResults(r.data.results || []);
    } catch (e) {
      toast.error(`Tuning data unavailable: ${e.message}`);
    }
  }, []);

  useEffect(() => {
    load();
    const id = setInterval(load, running && kind === "tune" ? 15000 : 60000);
    return () => clearInterval(id);
  }, [load, running, kind]);

  const usable = options.filter((o) => o.usable);
  const picked = usable.filter((o) => chosen[o.name]).map((o) => o.name);

  const start = async () => {
    try {
      const { data } = await axios.post(`${API}/tune/run`, { strategies: picked });
      toast.info(`Tuning: ${data.status}${data.message ? ` — ${data.message}` : ""}`);
      onStarted();
    } catch (e) {
      toast.error(`Tuning failed to start: ${e.message}`);
    }
  };

  return (
    <Card className="bg-slate-900/50 border-white/10">
      <CardHeader>
        <CardTitle className="text-white text-base">Tune the bot's strategies (CHALOM copies)</CardTitle>
        <p className="text-sm text-slate-400">
          Each strategy is searched symbol by symbol, one parameter at a time until nothing improves, then judged by
          walk-forward, plateau, costs x1.5, Deflated Sharpe and Benjamini-Hochberg over every setting tried, random
          entries and the final period once. A better setting becomes NAME_CHALOM_SYMBOL; the original file is never
          changed. Copies join the nightly validation and the best strategy per symbol.
        </p>
      </CardHeader>
      <CardContent className="space-y-4 text-sm">
        <div className="flex gap-2 flex-wrap">
          <Button variant="outline" onClick={() => setChosen(Object.fromEntries(usable.map((o) => [o.name, true])))}>Choose all</Button>
          <Button variant="outline" onClick={() => setChosen({})}>None</Button>
          <Button onClick={start} disabled={running || picked.length === 0}>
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
                <span className="text-slate-500"> · {o.params.length} parameters · {o.done}/18 symbols done</span>
                {o.left_out.length > 0 && <span className="block text-amber-400 text-xs">{o.left_out.length} parameter(s) left out (hover for why)</span>}
              </span>
            </label>
          ))}
        </div>
        {results.length > 0 && (
          <table className="w-full text-xs">
            <thead className="text-slate-400">
              <tr className="text-left"><th>Strategy</th><th>Symbol</th><th>Result</th><th>Setting found</th>
                <th className="text-right">Test trades</th><th className="text-right">Test % / own %</th>
                <th className="text-right">Settings tried</th><th className="pl-3">Reason</th></tr>
            </thead>
            <tbody>
              {results.map((r) => (
                <tr key={`${r.strategy}-${r.symbol}`} className="border-t border-white/10 align-top">
                  <td className="py-1 text-white">{r.strategy}</td>
                  <td>{r.symbol}</td>
                  <td><Badge className={TUNE_STYLE[r.status] || "bg-slate-700 text-white"}>{r.status}</Badge></td>
                  <td className="text-slate-300">{r.status === "kept" ? "file's own" : r.setting}</td>
                  <td className="text-right">{r.test_trades ?? "—"}</td>
                  <td className="text-right">{fmt(r.test_mean_pct)} / {fmt(r.own_mean_pct)}</td>
                  <td className="text-right">{r.trials}</td>
                  <td className="pl-3 text-slate-300">{r.copy ? <b className="text-emerald-400">{r.copy}</b> : r.reason}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
    const id = setInterval(load, status?.running ? 10000 : 60000);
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
              Sheets from strategies_incoming/, searched by the validator (walk-forward, plateau, every trial counted:{" "}
              {trials}). Most are expected to be rejected. Live is never reached from here.
            </p>
          </div>
        </div>
        <div className="flex gap-2">
          <Button variant="outline" onClick={() => post("import", "Import")}><Upload className="w-4 h-4 mr-1" />Import sheets</Button>
          <Button onClick={() => post("run", "Run")} disabled={status?.running}><Play className="w-4 h-4 mr-1" />Run search</Button>
          <Button variant="destructive" onClick={() => post("stop", "Stop")} disabled={!status?.running}><Square className="w-4 h-4 mr-1" />Stop</Button>
        </div>
      </div>

      <Card className="bg-slate-900/50 border-white/10">
        <CardHeader><CardTitle className="text-white text-base">Run</CardTitle></CardHeader>
        <CardContent className="text-sm text-slate-300 space-y-1">
          {status?.running ? (
            <>
              <div>
                Running{status.kind === "tune" ? " (tuning)" : ""}: {status.current || "starting"} — {status.done}/{status.total}{" "}
                {status.kind === "tune" ? "strategy x symbol searches" : "simulations"}
              </div>
              {status.kind === "tune" && <TuneProgress status={status} />}
              <div className="text-slate-500">
                {status.deadline ? `Stops starting work at ${status.deadline} (before the nightly validation)`
                  : "Runs until done; waits while the nightly validation runs"}
              </div>
            </>
          ) : (
            <div>
              Not running. Weekly slot: Saturday 12:00 to Sunday 01:30 UTC; a run stops at the next 01:30 UTC and
              never next to a validation.
              {status?.started_at && ` Last run started ${status.started_at}.`}
            </div>
          )}
          {(status?.finished || []).slice(-12).reverse().map((f, i) => (
            <div key={`${f.name}-${f.symbol || ""}-${i}`}>
              <StatusBadge status={f.status} /> {f.name}{f.symbol ? ` on ${f.symbol}` : ""}: {f.reason}
            </div>
          ))}
          {(status?.errors || []).map((e, i) => <div key={i} className="text-red-400">{e}</div>)}
        </CardContent>
      </Card>

      <TuneSection running={!!status?.running} kind={status?.kind} onStarted={load} />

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
