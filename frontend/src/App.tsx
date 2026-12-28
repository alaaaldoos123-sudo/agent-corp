import { useCallback, useEffect, useState } from "react";
import ConnectionsTab from "./components/ConnectionsTab";
import NetworkStatusMenu from "./components/NetworkStatusMenu";
import TestVerifyTab from "./components/TestVerifyTab";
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

type ActiveTab = "connections" | "test" | "blueprint";

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("connections");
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
  const [expandedAgent, setExpandedAgent] = useState<string | null>(null);
  const [expandedSkill, setExpandedSkill] = useState<string | null>(null);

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
    { id: "connections", label: `Connections (${activeAccountsCount})` },
    { id: "test", label: "Test & Verify" },
    { id: "blueprint", label: "Company Blueprint" },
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
              <p className="text-xs text-slate-400">
                Virtual AI Software Company · Local-First Orchestrator
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-2.5">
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
                ? "Connecting…"
                : isHealthy
                  ? `Backend Online · ${activeAccountsCount} Active`
                  : "Backend Offline"}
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
              Refresh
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
            <h2 className="font-semibold text-rose-200">Backend unavailable</h2>
            <p className="mt-1 text-rose-200/80">{error}</p>
            <pre className="mt-3 overflow-x-auto rounded-lg bg-slate-950/80 px-3 py-2 font-mono text-xs text-indigo-300 ring-1 ring-inset ring-slate-800">
              cd backend &amp;&amp; .venv/bin/uvicorn app.main:app --reload --host
              127.0.0.1 --port 8000
            </pre>
          </section>
        )}

        {activeTab === "connections" ? (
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
        ) : activeTab === "test" ? (
          <TestVerifyTab
            pools={pools}
            accounts={accounts}
            onAfterRun={async () => {
              await loadSnapshot();
            }}
          />
        ) : (
          <div className="space-y-10">
            <section aria-labelledby="agents-heading" className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 id="agents-heading" className="text-lg font-semibold text-white">
                    Virtual Employees
                  </h2>
                  <p className="text-sm text-slate-400">
                    Declarative roles loaded from{" "}
                    <code className="text-slate-300">/agents/*.yaml</code> — each routes
                    to its preferred pool automatically.
                  </p>
                </div>
                <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
                  {agents.length} employees
                </span>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                {agents.map((agent) => {
                  const isExpanded = expandedAgent === agent.slug;
                  return (
                    <article
                      key={agent.slug}
                      className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/70 p-5"
                    >
                      <div className="space-y-3">
                        <div className="flex items-start justify-between gap-3">
                          <div>
                            <h3 className="text-base font-semibold text-white">
                              {agent.name}
                            </h3>
                            <p className="text-sm text-indigo-300">{agent.role_title}</p>
                            <p className="text-xs text-slate-400">{agent.department}</p>
                          </div>
                          <span className="shrink-0 rounded-full bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                            {agent.preferred_pool}
                          </span>
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {agent.skills.map((skillSlug) => (
                            <span
                              key={skillSlug}
                              className="rounded-md bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300 ring-1 ring-inset ring-emerald-500/20"
                            >
                              {skillSlug}
                            </span>
                          ))}
                        </div>
                        {isExpanded && (
                          <pre className="whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-sans text-xs leading-relaxed text-slate-300 ring-1 ring-inset ring-slate-800">
                            {agent.system_prompt}
                          </pre>
                        )}
                      </div>
                      <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                        <code className="text-[11px] text-slate-500">
                          {agent.source_file}
                        </code>
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedAgent(isExpanded ? null : agent.slug)
                          }
                          className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                        >
                          {isExpanded ? "Hide Prompt" : "View Prompt"}
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            </section>

            <section aria-labelledby="skills-heading" className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 id="skills-heading" className="text-lg font-semibold text-white">
                    Engineering Skills
                  </h2>
                  <p className="text-sm text-slate-400">
                    Reusable checklists loaded from{" "}
                    <code className="text-slate-300">/skills/*.md</code>.
                  </p>
                </div>
                <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
                  {skills.length} skills
                </span>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                {skills.map((skill) => {
                  const isExpanded = expandedSkill === skill.slug;
                  return (
                    <article
                      key={skill.slug}
                      className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/70 p-5"
                    >
                      <div className="space-y-3">
                        <div className="flex items-start justify-between gap-2">
                          <div>
                            <h3 className="text-base font-semibold text-white">
                              {skill.name}
                            </h3>
                            <code className="text-xs text-slate-500">{skill.slug}</code>
                          </div>
                          <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                            v{skill.version}
                          </span>
                        </div>
                        <p className="text-sm text-slate-400">{skill.description}</p>
                        {isExpanded && (
                          <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-mono text-[11px] text-slate-300 ring-1 ring-inset ring-slate-800">
                            {skill.content}
                          </pre>
                        )}
                      </div>
                      <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                        <code className="text-[11px] text-slate-500">
                          {skill.source_file}
                        </code>
                        <button
                          type="button"
                          onClick={() =>
                            setExpandedSkill(isExpanded ? null : skill.slug)
                          }
                          className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                        >
                          {isExpanded ? "Hide Checklist" : "View Checklist"}
                        </button>
                      </div>
                    </article>
                  );
                })}
              </div>
            </section>
          </div>
        )}
      </main>
    </div>
  );
}
