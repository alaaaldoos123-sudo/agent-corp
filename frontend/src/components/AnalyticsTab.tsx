import { useCallback, useEffect, useState } from "react";
import {
  type AnalyticsOverviewResponse,
  type AnalyticsWindow,
  clearAnalyticsLogs,
  fetchAnalyticsOverview,
} from "../lib/api";
import { useI18n } from "../lib/i18n";

const OUTCOME_STYLE: Record<string, string> = {
  success: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  rate_limited: "bg-amber-500/15 text-amber-200 ring-amber-500/30",
  auth_expired: "bg-rose-500/15 text-rose-200 ring-rose-500/30",
  timeout: "bg-orange-500/15 text-orange-200 ring-orange-500/30",
  error: "bg-rose-500/15 text-rose-200 ring-rose-500/30",
};

export default function AnalyticsTab() {
  const { t } = useI18n();
  const [windowKey, setWindowKey] = useState<AnalyticsWindow>("24h");
  const [data, setData] = useState<AnalyticsOverviewResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (w: AnalyticsWindow) => {
    setLoading(true);
    setError(null);
    try {
      const overview = await fetchAnalyticsOverview(w);
      setData(overview);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading analytics.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load(windowKey);
  }, [load, windowKey]);

  const handleReset = async () => {
    if (!window.confirm(t("analytics.confirm_reset"))) return;
    setError(null);
    try {
      await clearAnalyticsLogs();
      await load(windowKey);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed clearing logs.");
    }
  };

  const summary = data?.summary;

  return (
    <div className="space-y-6">
      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      {/* Header + Window Filter */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div>
          <h2 className="text-lg font-semibold text-white">{t("analytics.title")}</h2>
          <p className="mt-0.5 text-sm text-slate-400">{t("analytics.subtitle")}</p>
        </div>

        <div className="flex flex-wrap items-center gap-2">
          <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-inset ring-slate-800">
            {(["24h", "7d", "all"] as AnalyticsWindow[]).map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setWindowKey(w)}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  windowKey === w
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {t(`analytics.window_${w}`)}
              </button>
            ))}
          </div>

          <button
            type="button"
            onClick={() => void load(windowKey)}
            disabled={loading}
            className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
          >
            {t("app.refresh")}
          </button>
          <button
            type="button"
            onClick={() => void handleReset()}
            className="rounded-lg bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
          >
            {t("analytics.reset_logs")}
          </button>
        </div>
      </section>

      {/* KPI Cards */}
      {summary && (
        <section className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <p className="text-xs font-medium text-slate-400">{t("analytics.kpi_requests")}</p>
            <p dir="ltr" className="mt-2 text-3xl font-bold text-white">
              {summary.total_requests}
            </p>
            <p className="mt-1 text-[11px] text-slate-500">
              {summary.success_count} ✓ · {summary.failure_count} ✕
            </p>
          </div>
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <p className="text-xs font-medium text-slate-400">
              {t("analytics.kpi_success_rate")}
            </p>
            <p dir="ltr" className="mt-2 text-3xl font-bold text-emerald-300">
              {summary.success_rate_pct}%
            </p>
          </div>
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <p className="text-xs font-medium text-slate-400">
              {t("analytics.kpi_avg_latency")}
            </p>
            <p dir="ltr" className="mt-2 text-3xl font-bold text-indigo-300">
              {summary.avg_latency_ms}ms
            </p>
          </div>
          <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
            <p className="text-xs font-medium text-slate-400">{t("analytics.kpi_failovers")}</p>
            <p dir="ltr" className="mt-2 text-3xl font-bold text-amber-300">
              {summary.failover_count}
            </p>
            <p className="mt-1 text-[11px] text-slate-400">
              {t("analytics.health_counts", {
                a: summary.active_accounts,
                c: summary.cooldown_accounts,
                e: summary.expired_accounts,
              })}
            </p>
          </div>
        </section>
      )}

      {/* Empty State */}
      {data && data.summary.total_requests === 0 ? (
        <section className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/40 p-10 text-center">
          <h3 className="text-sm font-semibold text-slate-200">
            {t("analytics.empty_title")}
          </h3>
          <p className="mt-1 text-xs text-slate-500">{t("analytics.empty_hint")}</p>
        </section>
      ) : (
        data && (
          <>
            {/* Account Load Distribution */}
            <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                {t("analytics.account_load")}
              </h3>
              <div className="mt-4 space-y-4">
                {data.by_account.map((item) => {
                  const okRate = item.total_requests
                    ? Math.round((item.success_count / item.total_requests) * 100)
                    : 0;
                  return (
                    <div key={`${item.account_id ?? "none"}-${item.account_label}`} className="space-y-1.5">
                      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
                        <div className="flex flex-wrap items-center gap-2">
                          <span dir="ltr" className="font-semibold text-white">
                            {item.account_label}
                          </span>
                          <code
                            dir="ltr"
                            className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300"
                          >
                            {item.provider}
                          </code>
                          <span className="text-[10px] text-slate-500">{item.status}</span>
                        </div>
                        <div dir="ltr" className="flex items-center gap-3 text-[11px] text-slate-300">
                          <span>
                            {item.total_requests} {t("analytics.requests")} ({item.load_share_pct}%)
                          </span>
                          <span className="text-emerald-300">{okRate}% OK</span>
                          <span className="text-slate-400">{item.avg_latency_ms}ms</span>
                        </div>
                      </div>
                      <div className="h-2.5 w-full overflow-hidden rounded-full bg-slate-950">
                        <div
                          className="h-full rounded-full bg-gradient-to-r from-indigo-500 to-emerald-400 transition-all"
                          style={{ width: `${Math.max(2, item.load_share_pct)}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            </section>

            {/* Pool & Agent Breakdown */}
            <section className="grid grid-cols-1 gap-4 lg:grid-cols-2">
              <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {t("analytics.pool_breakdown")}
                </h3>
                <div className="mt-3 space-y-3">
                  {data.by_pool.map((pool) => (
                    <div
                      key={pool.pool_name}
                      className="rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 text-xs"
                    >
                      <div className="flex flex-wrap items-center justify-between gap-2">
                        <code dir="ltr" className="font-semibold text-indigo-300">
                          {pool.pool_name}
                        </code>
                        <span dir="ltr" className="text-[11px] text-slate-400">
                          {pool.total_requests} {t("analytics.requests")} · {pool.failover_count}{" "}
                          {t("analytics.failovers")} · {pool.avg_latency_ms}ms
                        </span>
                      </div>
                      <div className="mt-2 flex flex-wrap gap-1.5">
                        {pool.accounts_breakdown.map((b) => (
                          <span
                            key={b.account_label}
                            dir="ltr"
                            className="rounded-md bg-slate-900 px-2 py-0.5 text-[10px] text-slate-300 ring-1 ring-inset ring-slate-800"
                          >
                            {b.account_label}: {b.requests} ({b.share_pct}%)
                          </span>
                        ))}
                      </div>
                    </div>
                  ))}
                </div>
              </div>

              <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
                <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                  {t("analytics.agent_activity")}
                </h3>
                <div className="mt-3 overflow-x-auto">
                  <table className="w-full text-xs">
                    <thead>
                      <tr className="border-b border-slate-800 text-start text-[11px] text-slate-500">
                        <th className="py-2 text-start font-medium">{t("analytics.col_agent")}</th>
                        <th className="py-2 text-end font-medium">{t("analytics.requests")}</th>
                        <th className="py-2 text-end font-medium">✓ / ✕</th>
                        <th className="py-2 text-end font-medium">{t("analytics.col_latency")}</th>
                      </tr>
                    </thead>
                    <tbody className="divide-y divide-slate-800/60">
                      {data.by_agent.map((ag) => (
                        <tr key={ag.agent_id}>
                          <td className="py-2">
                            <code dir="ltr" className="text-indigo-300">
                              {ag.agent_id}
                            </code>
                          </td>
                          <td dir="ltr" className="py-2 text-end text-white">
                            {ag.total_requests}
                          </td>
                          <td dir="ltr" className="py-2 text-end text-slate-300">
                            <span className="text-emerald-300">{ag.success_count}</span> /{" "}
                            <span className="text-rose-300">{ag.failure_count}</span>
                          </td>
                          <td dir="ltr" className="py-2 text-end text-slate-400">
                            {ag.avg_latency_ms}ms
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </div>
            </section>

            {/* Recent Events Table */}
            <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
              <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                {t("analytics.recent_events")} ({data.recent_events.length})
              </h3>
              <div className="mt-3 overflow-x-auto">
                <table className="w-full text-xs">
                  <thead>
                    <tr className="border-b border-slate-800 text-[11px] text-slate-500">
                      <th className="py-2 text-start font-medium">{t("analytics.col_outcome")}</th>
                      <th className="py-2 text-start font-medium">{t("analytics.col_account")}</th>
                      <th className="py-2 text-start font-medium">{t("analytics.col_pool")}</th>
                      <th className="py-2 text-start font-medium">{t("analytics.col_agent")}</th>
                      <th className="py-2 text-end font-medium">{t("analytics.col_latency")}</th>
                      <th className="py-2 ps-3 text-start font-medium">
                        {t("analytics.col_detail")}
                      </th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-800/60">
                    {data.recent_events.map((ev) => (
                      <tr key={ev.id}>
                        <td className="py-2 pe-2">
                          <span
                            dir="ltr"
                            className={`inline-block rounded-full px-2 py-0.5 text-[10px] font-medium ring-1 ring-inset ${
                              OUTCOME_STYLE[ev.outcome] ?? OUTCOME_STYLE.error
                            }`}
                          >
                            {ev.outcome}
                          </span>
                        </td>
                        <td dir="ltr" className="py-2 pe-2 font-medium text-white">
                          {ev.account_label}
                        </td>
                        <td className="py-2 pe-2">
                          <code dir="ltr" className="text-[11px] text-indigo-300">
                            {ev.pool_name ?? "-"}
                          </code>
                        </td>
                        <td className="py-2 pe-2">
                          <code dir="ltr" className="text-[11px] text-slate-300">
                            {ev.agent_id ?? ev.source}
                          </code>
                        </td>
                        <td dir="ltr" className="py-2 text-end text-slate-400">
                          {ev.latency_ms}ms
                        </td>
                        <td
                          dir="ltr"
                          className="max-w-xs truncate py-2 ps-3 text-[11px] text-slate-400"
                          title={ev.error_excerpt ?? undefined}
                        >
                          {ev.error_excerpt ?? (ev.model_used || "OK")}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </>
        )
      )}
    </div>
  );
}
