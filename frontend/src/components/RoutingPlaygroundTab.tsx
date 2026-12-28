import { useEffect, useState } from "react";
import {
  type AccountPoolRead,
  ApiError,
  type FailoverTraceEvent,
  type GatewayCompleteResponse,
  gatewayComplete,
} from "../lib/api";

interface RoutingPlaygroundTabProps {
  pools: AccountPoolRead[];
  onAfterRun: () => Promise<void>;
}

interface PlaygroundEntry {
  index: number;
  ok: boolean;
  response?: GatewayCompleteResponse;
  error?: string;
  trace: FailoverTraceEvent[];
}

export default function RoutingPlaygroundTab({
  pools,
  onAfterRun,
}: RoutingPlaygroundTabProps) {
  const [selectedPool, setSelectedPool] = useState(pools[0]?.name ?? "default");
  const [prompt, setPrompt] = useState(
    "Summarize how AgentCorp separates agent personas from provider accounts."
  );
  const [modelOverride, setModelOverride] = useState("");
  const [running, setRunning] = useState(false);
  const [entries, setEntries] = useState<PlaygroundEntry[]>([]);

  useEffect(() => {
    if (pools.length > 0 && !pools.some((p) => p.name === selectedPool)) {
      setSelectedPool(pools[0].name);
    }
  }, [pools, selectedPool]);

  const runRequests = async (count: number) => {
    if (!prompt.trim() || !selectedPool) return;
    setRunning(true);
    setEntries([]);

    try {
      const tasks = Array.from({ length: count }, async (_, idx): Promise<PlaygroundEntry> => {
        const messageText = count > 1 ? `[Request #${idx + 1}] ${prompt.trim()}` : prompt.trim();
        try {
          const response = await gatewayComplete({
            pool_name: selectedPool,
            messages: [{ role: "user", content: messageText }],
            model_override: modelOverride.trim() || null,
          });
          return {
            index: idx + 1,
            ok: true,
            response,
            trace: response.failover_trace,
          };
        } catch (err) {
          let trace: FailoverTraceEvent[] = [];
          if (
            err instanceof ApiError &&
            err.detail &&
            typeof err.detail === "object" &&
            "failover_trace" in err.detail &&
            Array.isArray((err.detail as { failover_trace: unknown }).failover_trace)
          ) {
            trace = (err.detail as { failover_trace: FailoverTraceEvent[] }).failover_trace;
          }
          return {
            index: idx + 1,
            ok: false,
            error: err instanceof Error ? err.message : "Request failed.",
            trace,
          };
        }
      });

      const results = await Promise.all(tasks);
      setEntries(results);
      await onAfterRun();
    } finally {
      setRunning(false);
    }
  };

  return (
    <div className="space-y-6">
      <section className="rounded-2xl border border-slate-800 bg-slate-900/70 p-6">
        <h2 className="text-lg font-semibold text-white">Routing Playground</h2>
        <p className="mt-1 text-sm text-slate-400">
          Send single or parallel requests through <code className="text-slate-300">SmartPoolRouter</code>{" "}
          to inspect concurrency queuing, account distribution, and automatic failover traces.
        </p>

        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
          <label className="space-y-1 text-xs">
            <span className="font-medium text-slate-300">Target Pool</span>
            <select
              value={selectedPool}
              onChange={(e) => setSelectedPool(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            >
              {pools.map((pool) => (
                <option key={pool.id} value={pool.name}>
                  {pool.name} ({pool.strategy} · {pool.active_count} active)
                </option>
              ))}
            </select>
          </label>

          <label className="space-y-1 text-xs">
            <span className="font-medium text-slate-300">Model Override (optional)</span>
            <input
              type="text"
              value={modelOverride}
              onChange={(e) => setModelOverride(e.target.value)}
              placeholder="Leave blank for adapter default"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
            />
          </label>
        </div>

        <label className="mt-4 block space-y-1 text-xs">
          <span className="font-medium text-slate-300">Prompt</span>
          <textarea
            rows={4}
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
          />
        </label>

        <div className="mt-4 flex flex-wrap gap-3">
          <button
            type="button"
            disabled={running || pools.length === 0 || !prompt.trim()}
            onClick={() => void runRequests(1)}
            className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
          >
            {running ? "Running…" : "Send 1 Request"}
          </button>
          <button
            type="button"
            disabled={running || pools.length === 0 || !prompt.trim()}
            onClick={() => void runRequests(3)}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {running ? "Dispatching Parallel…" : "Send 3 Parallel Requests"}
          </button>
        </div>
      </section>

      {entries.length > 0 && (
        <section aria-label="Routing responses" className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {entries.map((entry) => (
            <article
              key={entry.index}
              className={`rounded-2xl border p-5 ${
                entry.ok
                  ? "border-slate-800 bg-slate-900/70"
                  : "border-rose-500/30 bg-rose-950/30"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-white">Request #{entry.index}</h3>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium ${
                    entry.ok
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-rose-500/20 text-rose-200"
                  }`}
                >
                  {entry.ok ? "succeeded" : "failed"}
                </span>
              </div>

              {entry.ok && entry.response ? (
                <div className="mt-3 space-y-3">
                  <div className="grid grid-cols-2 gap-2 rounded-xl bg-slate-950 p-3 text-xs">
                    <div>
                      <span className="text-slate-500">Account</span>
                      <div className="font-medium text-indigo-300">
                        {entry.response.used_account_label}
                      </div>
                    </div>
                    <div>
                      <span className="text-slate-500">Pool</span>
                      <div className="font-medium text-slate-200">
                        {entry.response.used_pool_name}
                      </div>
                    </div>
                    <div>
                      <span className="text-slate-500">Latency</span>
                      <div className="text-slate-200">{entry.response.latency_ms} ms</div>
                    </div>
                    <div>
                      <span className="text-slate-500">Attempts</span>
                      <div className="text-slate-200">{entry.response.attempts}</div>
                    </div>
                  </div>

                  <p className="rounded-xl bg-slate-950/70 p-3 text-xs leading-relaxed text-slate-200 ring-1 ring-inset ring-slate-800">
                    {entry.response.content}
                  </p>
                </div>
              ) : (
                <p className="mt-3 text-xs text-rose-200">{entry.error}</p>
              )}

              {entry.trace.length > 0 && (
                <div className="mt-4 border-t border-slate-800 pt-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    Failover Trace
                  </p>
                  <ul className="mt-2 space-y-1.5 text-[11px]">
                    {entry.trace.map((ev, traceIdx) => (
                      <li
                        key={`${ev.event}-${traceIdx}`}
                        className="rounded-lg bg-slate-950/80 px-2.5 py-1.5 text-slate-300 ring-1 ring-inset ring-slate-800"
                      >
                        <span className="font-semibold text-amber-300">{ev.event}</span>{" "}
                        {ev.account_label ? `(${ev.account_label})` : ""} — {ev.detail}
                      </li>
                    ))}
                  </ul>
                </div>
              )}
            </article>
          ))}
        </section>
      )}
    </div>
  );
}
