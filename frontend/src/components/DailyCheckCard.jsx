import { useCallback, useEffect, useState } from "react";
import axios from "axios";
import { AlertTriangle, CheckCircle2, RefreshCw } from "lucide-react";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";

// The daily read-only check (backend trading/daily_check.py): live/paper twins, lots against the risk rule,
// run health and drift. It runs at 21:30 UTC and sends the same summary to Telegram.
const API = `${process.env.REACT_APP_BACKEND_URL}/api`;

const List = ({ items, className }) => (
  <ul className={`space-y-1 text-sm ${className}`}>
    {items.map((text, i) => <li key={i} className="break-words">{text}</li>)}
  </ul>
);

export default function DailyCheckCard() {
  const [check, setCheck] = useState(null);
  const [running, setRunning] = useState(false);
  const [error, setError] = useState(null);

  const load = useCallback(async () => {
    try {
      const { data } = await axios.get(`${API}/checks/latest`, { timeout: 15000 });
      setCheck(data.check);
      setRunning(data.running);
      setError(null);
    } catch (e) {
      setError("Daily check not readable: " + (e.message || "error"));
    }
  }, []);

  useEffect(() => { load(); }, [load]);
  useEffect(() => {   // while a run is going, look again every 5 s
    if (!running) return undefined;
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, [running, load]);

  const runNow = async () => {
    try {
      await axios.post(`${API}/checks/run`);
      setRunning(true);
    } catch (e) {
      setError("Run refused: " + (e.message || "error"));
    }
  };

  const alerts = check?.alerts || [];
  const twins = check?.twins;
  const lots = check?.lots;

  return (
    <Card className="bg-white/5 border-white/10 backdrop-blur-sm" data-testid="daily-check-card">
      <CardHeader className="flex flex-row items-start justify-between gap-4 space-y-0">
        <div>
          <CardTitle className="text-white flex items-center gap-2" style={{ fontFamily: "Space Grotesk, sans-serif" }}>
            Daily check
            {check && (alerts.length
              ? <span className="text-xs px-2 py-0.5 rounded bg-red-500/20 text-red-300">{alerts.length} alert{alerts.length > 1 ? "s" : ""}</span>
              : <span className="text-xs px-2 py-0.5 rounded bg-emerald-500/20 text-emerald-300">nothing abnormal</span>)}
          </CardTitle>
          <CardDescription className="text-gray-400">
            Live vs paper trades, lots vs the risk rule, runs and drift · every day at 21:30 UTC, read-only
            {check && <> · last {new Date(check.at).toLocaleString()}{check.notified ? " · sent to Telegram" : ""}</>}
          </CardDescription>
        </div>
        <button onClick={runNow} disabled={running}
                className="shrink-0 flex items-center gap-2 px-3 py-2 rounded-lg text-sm bg-white/10 hover:bg-white/20 text-white disabled:opacity-50">
          <RefreshCw className={`w-4 h-4 ${running ? "animate-spin" : ""}`} />
          {running ? "Checking…" : "Run now"}
        </button>
      </CardHeader>
      <CardContent className="space-y-4">
        {error && <p className="text-sm text-yellow-300">{error}</p>}
        {!check && !error && <p className="text-sm text-gray-400">No check yet: the first runs at 21:30 UTC, or press Run now.</p>}
        {check && (
          <>
            {alerts.length > 0 ? (
              <div className="p-3 rounded-lg bg-red-500/10 border border-red-500/30">
                <div className="flex items-center gap-2 text-red-300 font-medium mb-2"><AlertTriangle className="w-4 h-4" /> Alerts</div>
                <List items={alerts} className="text-red-100" />
              </div>
            ) : (
              <div className="flex items-center gap-2 text-emerald-300 text-sm"><CheckCircle2 className="w-4 h-4" /> Every gap was explained by the logs.</div>
            )}
            <div className="grid grid-cols-2 md:grid-cols-4 gap-3 text-sm">
              <div className="p-3 rounded-lg bg-white/5"><p className="text-gray-400 text-xs">Twins matched</p><p className="text-white text-lg">{twins?.matched ?? 0}</p></div>
              <div className="p-3 rounded-lg bg-white/5"><p className="text-gray-400 text-xs">Gaps explained</p><p className="text-white text-lg">{twins?.explained?.length ?? 0}</p></div>
              <div className="p-3 rounded-lg bg-white/5"><p className="text-gray-400 text-xs">Gaps unexplained</p><p className="text-white text-lg">{twins?.unexplained?.length ?? 0}</p></div>
              <div className="p-3 rounded-lg bg-white/5"><p className="text-gray-400 text-xs">Lots checked / over</p><p className="text-white text-lg">{lots?.checked ?? 0} / {lots?.over?.length ?? 0}</p></div>
            </div>
            {(twins?.explained?.length > 0 || check.info?.length > 0) && (
              <details className="text-gray-300">
                <summary className="cursor-pointer text-sm text-gray-400">Explained gaps and information</summary>
                <List items={[...(twins?.explained || []), ...(check.info || [])]} className="mt-2 text-gray-300" />
              </details>
            )}
          </>
        )}
      </CardContent>
    </Card>
  );
}
