import { useCallback, useEffect, useState } from "react";
import {
  type AccountPoolRead,
  type AccountRead,
  ApiError,
  type EffortLevel,
  type FailoverTraceEvent,
  type GatewayCompleteResponse,
  type PoolModelsResponse,
  fetchPoolModels,
  gatewayComplete,
  syncAccountModels,
  syncAllAccountModels,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import ModelEffortPicker from "./ModelEffortPicker";

interface TestVerifyTabProps {
  pools: AccountPoolRead[];
  accounts: AccountRead[];
  onAfterRun: () => Promise<void>;
}

interface TestEntry {
  index: number;
  ok: boolean;
  response?: GatewayCompleteResponse;
  error?: string;
  trace: FailoverTraceEvent[];
}

export default function TestVerifyTab({
  pools,
  accounts,
  onAfterRun,
}: TestVerifyTabProps) {
  const { t } = useI18n();
  const [targetType, setTargetType] = useState<"pool" | "account">("pool");
  const [selectedPool, setSelectedPool] = useState(pools[0]?.name ?? "default");
  const [selectedAccountId, setSelectedAccountId] = useState(accounts[0]?.id ?? "");
  const [prompt, setPrompt] = useState("Reply in one short sentence confirming you are online.");
  const [modelOverride, setModelOverride] = useState<string | null>(null);
  const [effort, setEffort] = useState<EffortLevel | null>(null);
  const [poolModels, setPoolModels] = useState<PoolModelsResponse | null>(null);
  const [syncing, setSyncing] = useState(false);
  const [running, setRunning] = useState(false);
  const [entries, setEntries] = useState<TestEntry[]>([]);

  const reloadPoolModels = useCallback(async (name: string) => {
    try {
      setPoolModels(await fetchPoolModels(name));
    } catch {
      setPoolModels(null);
    }
  }, []);

  useEffect(() => {
    if (targetType === "pool" && selectedPool) {
      void reloadPoolModels(selectedPool);
    }
  }, [targetType, selectedPool, reloadPoolModels]);

  const handleSync = async () => {
    setSyncing(true);
    try {
      if (targetType === "account" && selectedAccountId) {
        await syncAccountModels(selectedAccountId);
      } else {
        await syncAllAccountModels();
        if (selectedPool) await reloadPoolModels(selectedPool);
      }
      await onAfterRun();
    } finally {
      setSyncing(false);
    }
  };

  useEffect(() => {
    if (pools.length > 0 && !pools.some((p) => p.name === selectedPool)) {
      setSelectedPool(pools[0].name);
    }
  }, [pools, selectedPool]);

  useEffect(() => {
    if (accounts.length > 0 && !accounts.some((a) => a.id === selectedAccountId)) {
      setSelectedAccountId(accounts[0].id);
    }
  }, [accounts, selectedAccountId]);

  const canSend =
    prompt.trim().length > 0 &&
    (targetType === "pool" ? Boolean(selectedPool) : Boolean(selectedAccountId));

  const runMessages = async (count: number) => {
    if (!canSend) return;
    setRunning(true);
    setEntries([]);

    try {
      const tasks = Array.from({ length: count }, async (_, idx): Promise<TestEntry> => {
        const messageText = count > 1 ? `[Test #${idx + 1}] ${prompt.trim()}` : prompt.trim();
        try {
          const response = await gatewayComplete({
            pool_name: selectedPool || "default",
            account_id: targetType === "account" ? selectedAccountId : null,
            messages: [{ role: "user", content: messageText }],
            model_override: modelOverride?.trim() || null,
            effort: effort ?? null,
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
      <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold text-white">{t("test.title")}</h2>
            <p className="mt-1 text-sm text-slate-400">{t("test.subtitle")}</p>
          </div>
          <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-inset ring-slate-800">
            <button
              type="button"
              onClick={() => setTargetType("pool")}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                targetType === "pool"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Target Pool
            </button>
            <button
              type="button"
              onClick={() => setTargetType("account")}
              className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                targetType === "account"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              Specific Account
            </button>
          </div>
        </div>

        <div className="mt-5 grid grid-cols-1 gap-4 md:grid-cols-2">
          {targetType === "pool" ? (
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Pool</span>
              <select
                value={selectedPool}
                onChange={(e) => setSelectedPool(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                {pools.map((pool) => (
                  <option key={pool.id} value={pool.name}>
                    {pool.name} ({pool.active_count} active · {pool.strategy})
                  </option>
                ))}
              </select>
            </label>
          ) : (
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Account</span>
              {accounts.length === 0 ? (
                <div className="rounded-lg border border-dashed border-slate-700 px-3 py-2 text-xs text-slate-400">
                  No accounts connected yet.
                </div>
              ) : (
                <select
                  value={selectedAccountId}
                  onChange={(e) => setSelectedAccountId(e.target.value)}
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                >
                  {accounts.map((acc) => (
                    <option key={acc.id} value={acc.id}>
                      {acc.label} ({acc.provider} · {acc.status})
                    </option>
                  ))}
                </select>
              )}
            </label>
          )}

          <div className="space-y-1 text-xs">
            <span className="font-medium text-slate-300">
              {t("studio.model_override")} &amp; {t("models.effort")}
            </span>
            <ModelEffortPicker
              models={
                targetType === "account"
                  ? accounts.find((a) => a.id === selectedAccountId)?.available_models ?? []
                  : poolModels?.models ?? []
              }
              totalAccounts={targetType === "pool" ? poolModels?.active_accounts ?? 0 : 0}
              allowCustom={
                targetType === "account"
                  ? accounts.find((a) => a.id === selectedAccountId)?.auth_type !== "cli_bridge"
                  : poolModels?.has_gateway_accounts ?? false
              }
              selectedModel={modelOverride}
              selectedEffort={effort}
              onChange={(m, ef) => {
                setModelOverride(m);
                setEffort(ef);
              }}
              onSync={handleSync}
              syncing={syncing}
            />
          </div>
        </div>

        <label className="mt-4 block space-y-1 text-xs">
          <span className="font-medium text-slate-300">Message</span>
          <textarea
            rows={3}
            dir="auto"
            value={prompt}
            onChange={(e) => setPrompt(e.target.value)}
            className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
          />
        </label>

        <div className="mt-4 flex flex-wrap gap-3">
          <button
            type="button"
            disabled={running || !canSend}
            onClick={() => void runMessages(1)}
            className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {running ? "Sending…" : "Send 1 Test Message"}
          </button>
          <button
            type="button"
            disabled={running || !canSend}
            onClick={() => void runMessages(3)}
            className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
          >
            {running ? "Running Parallel…" : "Send 3 Parallel Messages"}
          </button>
        </div>
      </section>

      {entries.length > 0 && (
        <section
          aria-label="Test responses"
          className={`grid grid-cols-1 gap-4 ${entries.length > 1 ? "lg:grid-cols-3" : ""}`}
        >
          {entries.map((entry) => (
            <article
              key={entry.index}
              className={`rounded-2xl border p-5 ${
                entry.ok
                  ? "border-slate-800 bg-slate-900/75"
                  : "border-rose-500/30 bg-rose-950/30"
              }`}
            >
              <div className="flex items-center justify-between gap-2">
                <h3 className="text-sm font-semibold text-white">
                  Message #{entry.index}
                </h3>
                <span
                  className={`rounded-full px-2.5 py-0.5 text-[11px] font-medium ${
                    entry.ok
                      ? "bg-emerald-500/15 text-emerald-300"
                      : "bg-rose-500/20 text-rose-200"
                  }`}
                >
                  {entry.ok ? "replied" : "failed"}
                </span>
              </div>

              {entry.ok && entry.response ? (
                <div className="mt-3 space-y-3">
                  <div className="flex flex-wrap gap-x-4 gap-y-1 rounded-xl bg-slate-950 px-3 py-2 text-xs">
                    <span className="text-slate-400">
                      Account:{" "}
                      <strong className="text-indigo-300">
                        {entry.response.used_account_label}
                      </strong>
                    </span>
                    <span className="text-slate-400">
                      Model: <code className="text-slate-200">{entry.response.model}</code>
                    </span>
                    <span className="text-slate-400">
                      Time: <strong className="text-slate-200">{entry.response.latency_ms}ms</strong>
                    </span>
                  </div>

                  <div
                    dir="auto"
                    className="whitespace-pre-wrap rounded-xl bg-slate-950/80 p-4 text-sm leading-relaxed text-slate-100 ring-1 ring-inset ring-slate-800"
                  >
                    {entry.response.content}
                  </div>
                </div>
              ) : (
                <p className="mt-3 rounded-xl bg-rose-950/50 p-3 text-xs leading-relaxed text-rose-200">
                  {entry.error}
                </p>
              )}

              {entry.trace.length > 0 && (
                <div className="mt-4 border-t border-slate-800 pt-3">
                  <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                    Failover &amp; Routing Trace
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
