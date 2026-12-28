import { useCallback, useEffect, useState } from "react";
import AccountsPoolsTab from "./components/AccountsPoolsTab";
import RoutingPlaygroundTab from "./components/RoutingPlaygroundTab";
import {
  type AccountIdentityRead,
  type AccountPoolRead,
  type AccountRead,
  type AgentDefinition,
  type CLIStatusRead,
  type HealthResponse,
  type SkillDefinition,
  fetchAccounts,
  fetchAgents,
  fetchCLIStatus,
  fetchHealth,
  fetchIdentities,
  fetchPools,
  fetchSkills,
} from "./lib/api";

type ActiveTab = "overview" | "accounts" | "playground";

const OPERATING_MODES = [
  {
    id: "mode-1",
    title: "Single Account · Parallel Agents",
    description:
      "One provider account drives multiple specialized personas concurrently through an async rate-limited queue.",
  },
  {
    id: "mode-2",
    title: "Multi-Account · Single Provider",
    description:
      "Pool multiple accounts from the same provider to unlock true parallelism with automatic cooldown failover.",
  },
  {
    id: "mode-3",
    title: "Multi-Account · Multi-Provider",
    description:
      "Route roles like Planner, UI Designer, and Security Auditor to dedicated pools backed by any provider.",
  },
] as const;

export default function App() {
  const [activeTab, setActiveTab] = useState<ActiveTab>("overview");
  const [health, setHealth] = useState<HealthResponse | null>(null);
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
    return () => controller.abort();
  }, [loadSnapshot]);

  const isHealthy = health?.status === "ok" && health.database === "connected";

  const tabs: Array<{ id: ActiveTab; label: string }> = [
    { id: "overview", label: "Overview (Agents & Skills)" },
    { id: "accounts", label: `Accounts & Pools (${accounts.length}/${pools.length})` },
    { id: "playground", label: "Routing Playground" },
  ];

  return (
    <div className="min-h-screen bg-slate-950 text-slate-100">
      <header className="sticky top-0 z-10 border-b border-slate-800/80 bg-slate-950/90 backdrop-blur">
        <div className="mx-auto flex max-w-7xl flex-wrap items-center justify-between gap-4 px-6 py-4">
          <div className="flex items-center gap-3">
            <div className="flex h-10 w-10 items-center justify-center rounded-xl bg-indigo-500/20 text-sm font-bold text-indigo-300 ring-1 ring-inset ring-indigo-500/40">
              AC
            </div>
            <div>
              <div className="flex items-center gap-2.5">
                <h1 className="text-lg font-semibold tracking-tight text-white">
                  AgentCorp
                </h1>
                <span className="rounded-full bg-indigo-500/15 px-2.5 py-0.5 text-xs font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                  Phase 1.5 · Identities &amp; Vault
                </span>
              </div>
              <p className="text-xs text-slate-400">
                Virtual AI Software Company &amp; Multi-Account Orchestrator
              </p>
            </div>
          </div>

          <div className="flex flex-wrap items-center gap-3">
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
                ? "Checking backend…"
                : isHealthy
                  ? `API Online · ${health.accounts_count} Accounts · ${health.pools_count} Pools · ${health.agents_count} Agents`
                  : "Backend Offline"}
            </div>

            <button
              type="button"
              onClick={() => void loadSnapshot()}
              disabled={loading}
              className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500 disabled:cursor-not-allowed disabled:opacity-50"
            >
              Refresh
            </button>
          </div>
        </div>

        <nav
          aria-label="Primary sections"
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
            <h2 className="font-semibold text-rose-200">
              Backend connection unavailable
            </h2>
            <p className="mt-1 text-rose-200/80">{error}</p>
            <p className="mt-3 text-xs text-slate-300">
              Start the FastAPI server inside WSL with:
            </p>
            <pre className="mt-1.5 overflow-x-auto rounded-lg bg-slate-950/80 px-3 py-2 font-mono text-xs text-indigo-300 ring-1 ring-inset ring-slate-800">
              cd backend &amp;&amp; .venv/bin/uvicorn app.main:app --reload --host
              127.0.0.1 --port 8000
            </pre>
          </section>
        )}

        {activeTab === "accounts" ? (
          <AccountsPoolsTab
            accounts={accounts}
            pools={pools}
            identities={identities}
            cliStatuses={cliStatuses}
            onChanged={async () => {
              await loadSnapshot();
            }}
          />
        ) : activeTab === "playground" ? (
          <RoutingPlaygroundTab
            pools={pools}
            onAfterRun={async () => {
              await loadSnapshot();
            }}
          />
        ) : (
          <>
            <section aria-labelledby="modes-heading" className="space-y-4">
              <div>
                <h2
                  id="modes-heading"
                  className="text-sm font-semibold uppercase tracking-wider text-slate-400"
                >
                  Supported Operating Modes
                </h2>
                <p className="mt-1 text-sm text-slate-400">
                  Agent personas bind to logical pools rather than hardcoded accounts,
                  keeping all three modes zero-code-change.
                </p>
              </div>

              <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                {OPERATING_MODES.map((mode) => (
                  <article
                    key={mode.id}
                    className="rounded-2xl border border-slate-800/80 bg-slate-900/60 p-5"
                  >
                    <h3 className="text-sm font-semibold text-white">{mode.title}</h3>
                    <p className="mt-2 text-sm leading-relaxed text-slate-400">
                      {mode.description}
                    </p>
                  </article>
                ))}
              </div>
            </section>

            <section aria-labelledby="agents-heading" className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 id="agents-heading" className="text-lg font-semibold text-white">
                    Virtual Employees
                  </h2>
                  <p className="text-sm text-slate-400">
                    Loaded declaratively from{" "}
                    <code className="text-slate-300">/agents/*.yaml</code> and synced
                    safely into SQLite on startup.
                  </p>
                </div>
                <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
                  {agents.length} loaded
                </span>
              </div>

              {loading ? (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                  {[1, 2, 3].map((idx) => (
                    <div
                      key={idx}
                      className="h-56 animate-pulse rounded-2xl border border-slate-800/60 bg-slate-900/40"
                    />
                  ))}
                </div>
              ) : agents.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
                  No agents loaded yet.
                </div>
              ) : (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                  {agents.map((agent) => {
                    const isExpanded = expandedAgent === agent.slug;
                    return (
                      <article
                        key={agent.slug}
                        className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/70 p-5 transition hover:border-slate-700"
                      >
                        <div className="space-y-4">
                          <div className="flex items-start justify-between gap-3">
                            <div>
                              <h3 className="text-base font-semibold text-white">
                                {agent.name}
                              </h3>
                              <p className="text-sm text-indigo-300">
                                {agent.role_title}
                              </p>
                              <p className="mt-0.5 text-xs text-slate-400">
                                {agent.department}
                              </p>
                            </div>
                            <span className="shrink-0 rounded-full bg-indigo-500/15 px-2.5 py-1 text-xs font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                              pool: {agent.preferred_pool}
                            </span>
                          </div>

                          <div className="space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                              Linked Skills
                            </p>
                            <div className="flex flex-wrap gap-1.5">
                              {agent.skills.map((skillSlug) => (
                                <span
                                  key={skillSlug}
                                  className="rounded-md bg-emerald-500/10 px-2 py-0.5 text-xs text-emerald-300 ring-1 ring-inset ring-emerald-500/20"
                                >
                                  {skillSlug}
                                </span>
                              ))}
                            </div>
                          </div>

                          <div className="space-y-2">
                            <p className="text-[11px] font-semibold uppercase tracking-wider text-slate-500">
                              Allowed Tools
                            </p>
                            <div className="flex flex-wrap gap-1.5">
                              {agent.allowed_tools.map((tool) => (
                                <code
                                  key={tool}
                                  className="rounded-md bg-slate-950 px-2 py-0.5 text-[11px] text-slate-300 ring-1 ring-inset ring-slate-800"
                                >
                                  {tool}
                                </code>
                              ))}
                            </div>
                          </div>

                          {isExpanded && (
                            <div className="rounded-xl bg-slate-950 p-3 text-xs leading-relaxed text-slate-300 ring-1 ring-inset ring-slate-800">
                              <pre className="whitespace-pre-wrap font-sans">
                                {agent.system_prompt}
                              </pre>
                            </div>
                          )}
                        </div>

                        <div className="mt-5 flex items-center justify-between border-t border-slate-800/80 pt-3">
                          <code className="text-[11px] text-slate-500">
                            {agent.source_file}
                          </code>
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedAgent(isExpanded ? null : agent.slug)
                            }
                            aria-expanded={isExpanded}
                            className="text-xs font-medium text-indigo-300 transition hover:text-indigo-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
                          >
                            {isExpanded ? "Hide Prompt" : "View Prompt"}
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>

            <section aria-labelledby="skills-heading" className="space-y-4">
              <div className="flex items-center justify-between">
                <div>
                  <h2 id="skills-heading" className="text-lg font-semibold text-white">
                    Domain Skills
                  </h2>
                  <p className="text-sm text-slate-400">
                    Reusable Markdown checklists parsed from{" "}
                    <code className="text-slate-300">/skills/*.md</code> with YAML
                    frontmatter.
                  </p>
                </div>
                <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
                  {skills.length} loaded
                </span>
              </div>

              {loading ? (
                <div className="grid grid-cols-1 gap-4 md:grid-cols-3">
                  {[1, 2, 3].map((idx) => (
                    <div
                      key={idx}
                      className="h-44 animate-pulse rounded-2xl border border-slate-800/60 bg-slate-900/40"
                    />
                  ))}
                </div>
              ) : skills.length === 0 ? (
                <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
                  No skills loaded yet.
                </div>
              ) : (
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
                              <code className="text-xs text-slate-500">
                                {skill.slug}
                              </code>
                            </div>
                            <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] font-medium text-slate-300">
                              v{skill.version}
                            </span>
                          </div>

                          <p className="text-sm leading-relaxed text-slate-400">
                            {skill.description}
                          </p>

                          <div className="flex flex-wrap gap-1.5">
                            {skill.tags.map((tag) => (
                              <span
                                key={tag}
                                className="rounded-md bg-slate-950 px-2 py-0.5 text-[11px] text-slate-300 ring-1 ring-inset ring-slate-800"
                              >
                                #{tag}
                              </span>
                            ))}
                          </div>

                          {isExpanded && (
                            <div className="max-h-72 overflow-y-auto rounded-xl bg-slate-950 p-3 text-xs leading-relaxed text-slate-300 ring-1 ring-inset ring-slate-800">
                              <pre className="whitespace-pre-wrap font-mono text-[11px]">
                                {skill.content}
                              </pre>
                            </div>
                          )}
                        </div>

                        <div className="mt-5 flex items-center justify-between border-t border-slate-800/80 pt-3">
                          <code className="text-[11px] text-slate-500">
                            {skill.source_file}
                          </code>
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedSkill(isExpanded ? null : skill.slug)
                            }
                            aria-expanded={isExpanded}
                            className="text-xs font-medium text-indigo-300 transition hover:text-indigo-200 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
                          >
                            {isExpanded ? "Hide Checklist" : "View Checklist"}
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              )}
            </section>
          </>
        )}
      </main>
    </div>
  );
}
