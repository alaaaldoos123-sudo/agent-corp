import { useCallback, useEffect, useState } from "react";
import AnalyticsTab from "./components/AnalyticsTab";
import CompanyStudioTab from "./components/CompanyStudioTab";
import ConnectionsTab from "./components/ConnectionsTab";
import NetworkStatusMenu from "./components/NetworkStatusMenu";
import TestVerifyTab from "./components/TestVerifyTab";
import VirtualOfficeTab from "./components/VirtualOfficeTab";
import {
  type AccountIdentityRead,
  type AccountPoolRead,
  type AccountRead,
  type AgentDefinition,
  type CLIStatusRead,
  type HealthResponse,
  type NetworkStatusResponse,
  type SkillDefinition,
  fetchAccounts,
  fetchAgents,
  fetchCLIStatus,
  fetchHealth,
  fetchIdentities,
  fetchNetworkStatus,
  fetchPools,
  fetchSkills,
} from "./lib/api";
import { useI18n } from "./lib/i18n";

type ActiveTab = "office" | "studio" | "analytics" | "connections" | "test";

export default function App() {
  const { lang, setLang, t } = useI18n();
  const [activeTab, setActiveTab] = useState<ActiveTab>("office");
  const [health, setHealth] = useState<HealthResponse | null>(null);
  const [networkStatus, setNetworkStatus] = useState<NetworkStatusResponse | null>(null);
  const [networkMenuOpen, setNetworkMenuOpen] = useState(false);
  const [agents, setAgents] = useState<AgentDefinition[]>([]);
  const [skills, setSkills] = useState<SkillDefinition[]>([]);
  const [accounts, setAccounts] = useState<AccountRead[]>([]);
  const [pools, setPools] = useState<AccountPoolRead[]>([]);
  const [identities, setIdentities] = useState<AccountIdentityRead[]>([]);
  const [cliStatuses, setCliStatuses] = useState<CLIStatusRead[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadNetwork = useCallback(async (signal?: AbortSignal) => {
    try {
      const net = await fetchNetworkStatus(signal);
      setNetworkStatus(net);
    } catch {
      // keep existing status if transient
    }
  }, []);

  const loadSnapshot = useCallback(async (signal?: AbortSignal) => {
    setLoading(true);
    setError(null);
    try {
      const [healthData, agentData, skillData, accountData, poolData, idData, cliData] =
        await Promise.all([
          fetchHealth(signal),
          fetchAgents(signal),
          fetchSkills(signal),
          fetchAccounts(signal),
          fetchPools(signal),
          fetchIdentities(signal),
          fetchCLIStatus(signal),
        ]);
      setHealth(healthData);
      setAgents(agentData.agents);
      setSkills(skillData.skills);
      setAccounts(accountData);
      setPools(poolData);
      setIdentities(idData);
      setCliStatuses(cliData);
    } catch (err) {
      if (err instanceof DOMException && err.name === "AbortError") {
        return;
      }
      setHealth(null);
      setError(
        err instanceof Error
          ? err.message
          : "Unable to connect to the AgentCorp backend API."
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadSnapshot(controller.signal);
    void loadNetwork(controller.signal);
    return () => controller.abort();
  }, [loadSnapshot, loadNetwork]);

  const isHealthy = health?.status === "ok" && health.database === "connected";
  const activeAccountsCount = accounts.filter((a) => a.status === "active").length;

  const tabs: Array<{ id: ActiveTab; label: string }> = [
    { id: "office", label: t("nav.office") },
    { id: "studio", label: t("nav.studio") },
    { id: "analytics", label: t("nav.analytics") },
    { id: "connections", label: `${t("nav.connections")} (${activeAccountsCount})` },
    { id: "test", label: t("nav.test") },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-20 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-500/20 text-sm font-bold text-indigo-300 ring-1 ring-inset ring-indigo-500/40">
              AC
            </div>
            <div>
              <h1 className="text-lg font-semibold tracking-tight text-white">
                AgentCorp
              </h1>
              <p className="text-xs text-slate-400">{t("app.subtitle")}</p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
            <div
              dir="ltr"
              role="group"
              aria-label="Language switcher"
              className="inline-flex rounded-lg bg-slate-900 p-0.5 ring-1 ring-inset ring-slate-700"
            >
              <button
                type="button"
                onClick={() => setLang("en")}
                className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                  lang === "en"
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                EN
              </button>
              <button
                type="button"
                onClick={() => setLang("ar")}
                className={`rounded-md px-2.5 py-1 text-[11px] font-semibold transition ${
                  lang === "ar"
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                عربي
              </button>
            </div>

            <NetworkStatusMenu
              status={networkStatus}
              isOpen={networkMenuOpen}
              onToggle={setNetworkMenuOpen}
              onRefresh={() => loadNetwork()}
              onUpdated={(next) => setNetworkStatus(next)}
            />

            <div
              className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-medium ring-1 ring-inset ${
                loading
                  ? "bg-slate-900 text-slate-300 ring-slate-700"
                  : isHealthy
                    ? "bg-emerald-500/10 text-emerald-300 ring-emerald-500/30"
                    : "bg-rose-500/10 text-rose-300 ring-rose-500/30"
              }`}
              role="status"
              aria-live="polite"
            >
              <span
                className={`h-2 w-2 rounded-full ${
                  loading
                    ? "animate-pulse bg-slate-400"
                    : isHealthy
                      ? "bg-emerald-400"
                      : "bg-rose-400"
                }`}
              />
              {loading
                ? t("app.connecting")
                : isHealthy
                  ? `${t("app.online")} · ${activeAccountsCount} ${t("app.active")}`
                  : t("app.offline")}
            </div>

            <button
              type="button"
              onClick={() => {
                void loadSnapshot();
                void loadNetwork();
              }}
              disabled={loading}
              className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
            >
              {t("app.refresh")}
            </button>
          </div>
        </div>

        <nav
          aria-label="Primary navigation"
          className="mx-auto flex max-w-7xl gap-1 overflow-x-auto px-6 pb-2"
        >
          {tabs.map((tab) => {
            const active = activeTab === tab.id;
            return (
              <button
                key={tab.id}
                type="button"
                onClick={() => setActiveTab(tab.id)}
                className={`whitespace-nowrap rounded-lg px-3.5 py-2 text-xs font-medium transition ${
                  active
                    ? "bg-indigo-500/20 text-indigo-200 ring-1 ring-inset ring-indigo-500/40"
                    : "text-slate-400 hover:bg-slate-900 hover:text-slate-200"
                }`}
              >
                {tab.label}
              </button>
            );
          })}
        </nav>
      </header>

      <main className="mx-auto max-w-7xl space-y-10 px-6 py-8">
        {error && (
          <section
            role="alert"
            className="rounded-2xl border border-rose-500/30 bg-rose-950/30 p-5 text-sm text-rose-100"
          >
            <h2 className="font-semibold text-rose-200">{t("app.backend_unavailable")}</h2>
            <p className="mt-1 text-rose-200/80">{error}</p>
            <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-950/80 px-3 py-2 font-mono text-xs text-indigo-300 ring-1 ring-inset ring-slate-800">
              cd backend &amp;&amp; .venv/bin/uvicorn app.main:app --reload --host
              127.0.0.1 --port 8000
            </pre>
          </section>
        )}

        {activeTab === "office" ? (
          <VirtualOfficeTab agents={agents} />
        ) : activeTab === "studio" ? (
          <CompanyStudioTab
            agents={agents}
            skills={skills}
            pools={pools}
            onSaved={async () => {
              await loadSnapshot();
            }}
          />
        ) : activeTab === "analytics" ? (
          <AnalyticsTab />
        ) : activeTab === "connections" ? (
          <ConnectionsTab
            accounts={accounts}
            pools={pools}
            identities={identities}
            cliStatuses={cliStatuses}
            onChanged={async () => {
              await loadSnapshot();
            }}
            onOpenNetworkSettings={() => setNetworkMenuOpen(true)}
          />
        ) : (
          <TestVerifyTab
            pools={pools}
            accounts={accounts}
            onAfterRun={async () => {
              await loadSnapshot();
            }}
          />
        )}
      </main>
    </div>
  );
}
