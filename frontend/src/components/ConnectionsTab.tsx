import { useEffect, useRef, useState, type FormEvent } from "react";
import {
  type AccountIdentityRead,
  type AccountPoolRead,
  type AccountRead,
  type AccountStatus,
  type AccountTestResponse,
  type CLIStatusRead,
  type PoolStrategy,
  type ServiceName,
  createAccount,
  createIdentity,
  createPool,
  deleteAccount,
  deleteIdentity,
  deletePool,
  resetAccountStatus,
  syncAccountModels,
  syncAllAccountModels,
  testAccount,
  updateAccountPlanTier,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import CloudApiKeyModal from "./CloudApiKeyModal";
import LocalGatewayModal from "./LocalGatewayModal";
import LoginSessionModal from "./LoginSessionModal";

interface ConnectionsTabProps {
  accounts: AccountRead[];
  pools: AccountPoolRead[];
  identities: AccountIdentityRead[];
  cliStatuses: CLIStatusRead[];
  onChanged: () => Promise<void>;
  onOpenNetworkSettings: () => void;
}

const STATUS_BADGE: Record<AccountStatus, string> = {
  active: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  cooldown: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  expired: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
  disabled: "bg-slate-800 text-slate-400 ring-slate-700",
};

const STRATEGIES: PoolStrategy[] = ["least_busy", "round_robin", "failover", "priority"];

const PLAN_TIER_OPTIONS: Record<string, string[]> = {
  antigravity: ["Free", "Google AI Pro", "Google AI Ultra"],
  codex: ["ChatGPT Free", "ChatGPT Plus", "ChatGPT Pro"],
  copilot: ["Copilot Free", "Copilot Pro", "Copilot Pro+", "Copilot Enterprise"],
};

function formatRemaining(cooldownUntil: string | null, nowMs: number): string | null {
  if (!cooldownUntil) return null;
  const target = new Date(cooldownUntil).getTime();
  const diffSec = Math.ceil((target - nowMs) / 1000);
  if (Number.isNaN(diffSec) || diffSec <= 0) return "ready";
  return `${diffSec}s`;
}

export default function ConnectionsTab({
  accounts,
  pools,
  identities,
  cliStatuses,
  onChanged,
  onOpenNetworkSettings,
}: ConnectionsTabProps) {
  const { t } = useI18n();
  const identitiesRef = useRef<HTMLElement | null>(null);
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [syncingAll, setSyncingAll] = useState(false);
  const [expandedModelsId, setExpandedModelsId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, AccountTestResponse>>({});

  // Modals
  const [showIdentityModal, setShowIdentityModal] = useState(false);
  const [showLocalGwModal, setShowLocalGwModal] = useState(false);
  const [showCloudKeyModal, setShowCloudKeyModal] = useState(false);
  const [showPoolForm, setShowPoolForm] = useState(false);
  const [activeLogin, setActiveLogin] = useState<{
    identity: AccountIdentityRead;
    service: ServiceName;
  } | null>(null);

  // Identity form state
  const [idLabel, setIdLabel] = useState("");
  const [idEmail, setIdEmail] = useState("");
  const [idNotes, setIdNotes] = useState("");
  const [creatingIdentity, setCreatingIdentity] = useState(false);

  // Pool form state
  const [poolName, setPoolName] = useState("");
  const [poolStrategy, setPoolStrategy] = useState<PoolStrategy>("least_busy");
  const [poolFallback, setPoolFallback] = useState("");
  const [poolDescription, setPoolDescription] = useState("");
  const [creatingPool, setCreatingPool] = useState(false);

  useEffect(() => {
    if (!accounts.some((acc) => acc.status === "cooldown")) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [accounts]);

  const handleCreateIdentity = async (event: FormEvent) => {
    event.preventDefault();
    setActionError(null);
    setCreatingIdentity(true);
    try {
      await createIdentity({
        label: idLabel.trim(),
        email: idEmail.trim() || null,
        notes: idNotes.trim() || null,
      });
      setIdLabel("");
      setIdEmail("");
      setIdNotes("");
      setShowIdentityModal(false);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to create identity.");
    } finally {
      setCreatingIdentity(false);
    }
  };

  const handleDeleteIdentity = async (identityId: string) => {
    setActionError(null);
    setBusyId(identityId);
    try {
      await deleteIdentity(identityId, false);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to delete identity.");
    } finally {
      setBusyId(null);
    }
  };

  const handleCreatePool = async (event: FormEvent) => {
    event.preventDefault();
    setActionError(null);
    setCreatingPool(true);
    try {
      await createPool({
        name: poolName.trim(),
        strategy: poolStrategy,
        fallback_pool_name: poolFallback.trim() || null,
        description: poolDescription.trim() || null,
      });
      setPoolName("");
      setPoolFallback("");
      setPoolDescription("");
      setShowPoolForm(false);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to create pool.");
    } finally {
      setCreatingPool(false);
    }
  };

  const handleAddDevMock = async () => {
    setActionError(null);
    setBusyId("dev-mock");
    try {
      const nextIdx = accounts.filter((a) => a.provider === "mock").length + 1;
      await createAccount({
        label: `mock-dev-${nextIdx}`,
        provider: "mock",
        auth_type: "local_gateway",
        pool_names: pools.some((p) => p.name === "default") ? ["default"] : [],
        max_concurrency: 1,
        credentials: { mock_mode: "ok" },
      });
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to add mock account.");
    } finally {
      setBusyId(null);
    }
  };

  const handleTest = async (accountId: string) => {
    setActionError(null);
    setBusyId(accountId);
    try {
      const result = await testAccount(accountId);
      setTestResults((prev) => ({ ...prev, [accountId]: result }));
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Health check failed.");
    } finally {
      setBusyId(null);
    }
  };

  const handleReset = async (accountId: string) => {
    setActionError(null);
    setBusyId(accountId);
    try {
      await resetAccountStatus(accountId);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to reset account.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeleteAccount = async (accountId: string) => {
    setActionError(null);
    setBusyId(accountId);
    try {
      await deleteAccount(accountId);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to delete account.");
    } finally {
      setBusyId(null);
    }
  };

  const handleDeletePool = async (poolId: string) => {
    setActionError(null);
    setBusyId(poolId);
    try {
      await deletePool(poolId);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to delete pool.");
    } finally {
      setBusyId(null);
    }
  };

  const handleSyncOne = async (accountId: string) => {
    setActionError(null);
    setBusyId(`sync-${accountId}`);
    try {
      const res = await syncAccountModels(accountId);
      if (!res.ok) {
        setActionError(res.detail);
      }
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed syncing account models.");
    } finally {
      setBusyId(null);
    }
  };

  const handleSyncAll = async () => {
    setActionError(null);
    setSyncingAll(true);
    try {
      await syncAllAccountModels();
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed syncing models.");
    } finally {
      setSyncingAll(false);
    }
  };

  const handlePlanTierChange = async (accountId: string, tier: string) => {
    setActionError(null);
    setBusyId(`tier-${accountId}`);
    try {
      await updateAccountPlanTier(accountId, tier);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed updating plan tier.");
    } finally {
      setBusyId(null);
    }
  };

  return (
    <div className="space-y-10">
      {actionError && (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
        >
          <span>{actionError}</span>
          <button
            type="button"
            onClick={() => setActionError(null)}
            className="text-xs font-medium text-rose-300 hover:text-white"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* 1. Quick Connect Hub */}
      <section aria-labelledby="quick-connect-heading" className="space-y-4">
        <div>
          <h2 id="quick-connect-heading" className="text-lg font-semibold text-white">
            Quick Connect Hub
          </h2>
          <p className="mt-0.5 text-sm text-slate-400">
            Choose how you want to connect AI accounts — mix and match any combination.
          </p>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
          {/* Card A */}
          <article className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5 transition hover:border-slate-700">
            <div className="space-y-3">
              <div className="flex items-center justify-between">
                <span className="rounded-full bg-indigo-500/15 px-2.5 py-0.5 text-[11px] font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                  No API Key
                </span>
                <div className="flex items-center gap-2 text-[11px]">
                  {cliStatuses.map((cli) => (
                    <span
                      key={cli.service}
                      title={cli.binary_path ?? cli.install_hint}
                      className="inline-flex items-center gap-1 text-slate-300"
                    >
                      <span
                        className={`h-2 w-2 rounded-full ${
                          cli.installed ? "bg-emerald-400" : "bg-rose-400"
                        }`}
                      />
                      {cli.service === "antigravity" ? "agy" : cli.service}
                    </span>
                  ))}
                </div>
              </div>
              <h3 className="text-base font-semibold text-white">
                Standard Account Login
              </h3>
              <p className="text-xs leading-relaxed text-slate-400">
                Sign in with your Google, ChatGPT, or GitHub accounts using isolated
                profiles (<code className="text-slate-300">agy</code>,{" "}
                <code className="text-slate-300">codex</code>,{" "}
                <code className="text-slate-300">copilot</code>).
              </p>
            </div>
            <button
              type="button"
              onClick={() => {
                if (identities.length === 0) {
                  setShowIdentityModal(true);
                } else {
                  identitiesRef.current?.scrollIntoView({ behavior: "smooth" });
                }
              }}
              className="mt-5 w-full rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500"
            >
              {identities.length === 0 ? "+ Add Email Identity" : "Manage Email Identities"}
            </button>
          </article>

          {/* Card B */}
          <article className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5 transition hover:border-slate-700">
            <div className="space-y-3">
              <span className="inline-block rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-200 ring-1 ring-inset ring-emerald-500/30">
                Fastest Setup
              </span>
              <h3 className="text-base font-semibold text-white">
                Local Gateway
              </h3>
              <p className="text-xs leading-relaxed text-slate-400">
                Connect OmniRoute, Ollama, LM Studio, or LiteLLM running on WSL or
                Windows. Auto-discovers your Windows Host IP &amp; models in 1 click.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowLocalGwModal(true)}
              className="mt-5 w-full rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700"
            >
              Connect Local Gateway
            </button>
          </article>

          {/* Card C */}
          <article className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5 transition hover:border-slate-700">
            <div className="space-y-3">
              <span className="inline-block rounded-full bg-sky-500/15 px-2.5 py-0.5 text-[11px] font-medium text-sky-200 ring-1 ring-inset ring-sky-500/30">
                Encrypted Vault
              </span>
              <h3 className="text-base font-semibold text-white">
                Cloud API Key
              </h3>
              <p className="text-xs leading-relaxed text-slate-400">
                Paste an API key from OpenRouter (free models available), Google AI Studio
                (Gemini), or OpenAI. Stored locally with Fernet encryption.
              </p>
            </div>
            <button
              type="button"
              onClick={() => setShowCloudKeyModal(true)}
              className="mt-5 w-full rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-white ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700"
            >
              Add API Key
            </button>
          </article>
        </div>
      </section>

      {/* 2. Email Identities */}
      <section ref={identitiesRef} aria-labelledby="identities-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="identities-heading" className="text-lg font-semibold text-white">
              Email Identities
            </h2>
            <p className="text-sm text-slate-400">
              Each identity keeps its own private profile folder so multiple accounts never
              overwrite each other.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowIdentityModal(true)}
            className="rounded-lg bg-slate-800 px-3.5 py-2 text-xs font-semibold text-white ring-1 ring-inset ring-slate-700 hover:bg-slate-700"
          >
            + Add Email Identity
          </button>
        </div>

        {identities.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-6 text-center text-sm text-slate-400">
            No email identities yet. Add one above to sign in with Antigravity, Codex, or
            Copilot without API keys.
          </div>
        ) : (
          <div className="grid grid-cols-1 gap-4 xl:grid-cols-2">
            {identities.map((identity) => (
              <article
                key={identity.id}
                className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5"
              >
                <div className="flex items-start justify-between gap-3">
                  <div>
                    <div className="flex flex-wrap items-center gap-2">
                      <h3 className="text-base font-semibold text-white">
                        {identity.label}
                      </h3>
                      <code className="rounded bg-slate-950 px-2 py-0.5 text-[11px] text-slate-400 ring-1 ring-inset ring-slate-800">
                        {identity.slug}
                      </code>
                    </div>
                    {identity.email && (
                      <p className="mt-0.5 text-xs text-slate-400">{identity.email}</p>
                    )}
                  </div>
                  <button
                    type="button"
                    disabled={busyId === identity.id}
                    onClick={() => void handleDeleteIdentity(identity.id)}
                    className="text-xs font-medium text-rose-300 hover:text-rose-200 disabled:opacity-50"
                  >
                    Remove
                  </button>
                </div>

                <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {identity.services.map((slot) => {
                    const statusLabel = !slot.connected
                      ? "Not Connected"
                      : slot.account_status === "active"
                        ? "Connected"
                        : slot.account_status === "cooldown"
                          ? "Cooldown"
                          : "Needs Login";
                    const badgeClass = !slot.connected
                      ? "bg-slate-800 text-slate-400 ring-slate-700"
                      : slot.account_status === "active"
                        ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                        : slot.account_status === "cooldown"
                          ? "bg-amber-500/15 text-amber-300 ring-amber-500/30"
                          : "bg-rose-500/15 text-rose-300 ring-rose-500/30";

                    return (
                      <div
                        key={slot.service}
                        className="flex flex-col justify-between rounded-xl border border-slate-800 bg-slate-950/70 p-3"
                      >
                        <div>
                          <p className="text-xs font-semibold text-white">
                            {slot.display_name}
                          </p>
                          <span
                            className={`mt-1.5 inline-block rounded-full px-2 py-0.5 text-[10px] font-medium ring-1 ring-inset ${badgeClass}`}
                          >
                            {statusLabel}
                          </span>
                        </div>
                        <button
                          type="button"
                          onClick={() =>
                            setActiveLogin({ identity, service: slot.service })
                          }
                          className="mt-3 w-full rounded-lg bg-slate-800 px-2.5 py-1.5 text-xs font-medium text-indigo-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700"
                        >
                          {slot.connected ? "Reconnect" : "Connect"}
                        </button>
                      </div>
                    );
                  })}
                </div>
              </article>
            ))}
          </div>
        )}
      </section>

      {/* 3. Connected Accounts & Pools */}
      <section aria-labelledby="accounts-pools-heading" className="space-y-6">
        <div className="flex flex-wrap items-end justify-between gap-3">
          <div>
            <h2 id="accounts-pools-heading" className="text-lg font-semibold text-white">
              Connected Accounts &amp; Pools
            </h2>
            <p className="mt-0.5 text-sm text-slate-400">
              Pools group your accounts so virtual employees automatically share load and
              switch accounts when one hits a quota limit.
            </p>
          </div>
          <div className="flex flex-wrap gap-2">
            <button
              type="button"
              disabled={syncingAll || accounts.length === 0}
              onClick={() => void handleSyncAll()}
              className="rounded-lg bg-indigo-600/20 px-3.5 py-2 text-xs font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/40 hover:bg-indigo-600/30 disabled:opacity-50"
            >
              {syncingAll ? t("models.syncing") : t("models.sync_all")}
            </button>
            <button
              type="button"
              onClick={() => setShowPoolForm((prev) => !prev)}
              className="rounded-lg bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 hover:bg-slate-700"
            >
              {showPoolForm ? "Close Pool Form" : "+ New Pool"}
            </button>
          </div>
        </div>

        {showPoolForm && (
          <form
            onSubmit={(e) => void handleCreatePool(e)}
            className="grid grid-cols-1 gap-4 rounded-2xl border border-slate-800 bg-slate-900/80 p-5 md:grid-cols-4"
          >
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Pool Name</span>
              <input
                type="text"
                required
                value={poolName}
                onChange={(e) => setPoolName(e.target.value)}
                placeholder="architects"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Strategy</span>
              <select
                value={poolStrategy}
                onChange={(e) => setPoolStrategy(e.target.value as PoolStrategy)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              >
                {STRATEGIES.map((s) => (
                  <option key={s} value={s}>
                    {s}
                  </option>
                ))}
              </select>
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Fallback Pool</span>
              <input
                type="text"
                value={poolFallback}
                onChange={(e) => setPoolFallback(e.target.value)}
                placeholder="default"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Description</span>
              <input
                type="text"
                value={poolDescription}
                onChange={(e) => setPoolDescription(e.target.value)}
                placeholder="Optional note"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <div className="flex justify-end md:col-span-4">
              <button
                type="submit"
                disabled={creatingPool}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
              >
                {creatingPool ? "Creating…" : "Create Pool"}
              </button>
            </div>
          </form>
        )}

        {/* Pools grid */}
        <div className="grid grid-cols-1 gap-3 sm:grid-cols-2 xl:grid-cols-4">
          {pools.map((pool) => (
            <article
              key={pool.id}
              className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/60 p-4"
            >
              <div>
                <div className="flex items-start justify-between gap-2">
                  <h3 className="text-sm font-semibold text-white">{pool.name}</h3>
                  <span className="rounded-full bg-indigo-500/15 px-2 py-0.5 text-[10px] font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                    {pool.strategy}
                  </span>
                </div>
                <div className="mt-2 flex flex-wrap gap-1.5 text-[11px]">
                  <span className="rounded bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                    {pool.active_count} active
                  </span>
                  {pool.cooldown_count > 0 && (
                    <span className="rounded bg-amber-500/10 px-2 py-0.5 text-amber-300">
                      {pool.cooldown_count} cooldown
                    </span>
                  )}
                  {pool.expired_count > 0 && (
                    <span className="rounded bg-rose-500/10 px-2 py-0.5 text-rose-300">
                      {pool.expired_count} expired
                    </span>
                  )}
                </div>
                {pool.fallback_pool_name && (
                  <p className="mt-2 text-[11px] text-slate-500">
                    Fallback: <code className="text-slate-300">{pool.fallback_pool_name}</code>
                  </p>
                )}
              </div>
              <div className="mt-3 flex items-center justify-between border-t border-slate-800/80 pt-2.5">
                <span className="text-[11px] text-slate-500">
                  {pool.members.length} account{pool.members.length === 1 ? "" : "s"}
                </span>
                <button
                  type="button"
                  disabled={busyId === pool.id}
                  onClick={() => void handleDeletePool(pool.id)}
                  className="text-[11px] font-medium text-rose-300 hover:text-rose-200 disabled:opacity-50"
                >
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>

        {/* Connected Accounts Table */}
        {accounts.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 bg-slate-900/30 p-8 text-center text-sm text-slate-400">
            No accounts connected yet. Use one of the 3 options in{" "}
            <strong className="text-slate-200">Quick Connect Hub</strong> above.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-slate-800 bg-slate-900/60">
            <table className="min-w-full divide-y divide-slate-800 text-left text-sm">
              <thead className="bg-slate-950/60 text-xs uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3 font-medium">Name</th>
                  <th className="px-4 py-3 font-medium">Type / Provider</th>
                  <th className="px-4 py-3 font-medium">Plan &amp; Models</th>
                  <th className="px-4 py-3 font-medium">Pools</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 text-right font-medium">Actions</th>
                </tr>
              </thead>
              <tbody className="divide-y divide-slate-800/80">
                {accounts.map((acc) => {
                  const remaining =
                    acc.status === "cooldown"
                      ? formatRemaining(acc.cooldown_until, nowMs)
                      : null;
                  const testResult = testResults[acc.id];
                  const syncedModels = acc.available_models ?? [];
                  const isExpanded = expandedModelsId === acc.id;
                  const tierOptions = PLAN_TIER_OPTIONS[acc.provider] ?? [];
                  return (
                    <tr key={acc.id} className="align-top hover:bg-slate-900/80">
                      <td className="px-4 py-3">
                        <div className="font-medium text-white">{acc.label}</div>
                        <div className="mt-0.5 font-mono text-[11px] text-slate-500">
                          {acc.credential_hint ?? acc.base_url ?? "no secret"}
                        </div>
                        {acc.last_error && (
                          <div
                            dir="ltr"
                            className="mt-1 max-w-xs truncate text-[11px] text-rose-300"
                            title={acc.last_error}
                          >
                            {acc.last_error}
                          </div>
                        )}
                        {testResult && (
                          <div
                            className={`mt-1 text-[11px] ${
                              testResult.ok ? "text-emerald-300" : "text-rose-300"
                            }`}
                          >
                            {testResult.ok ? "✓" : "✗"} {testResult.latency_ms}ms —{" "}
                            {testResult.detail}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3 text-xs">
                        <div className="font-medium text-indigo-300">{acc.provider}</div>
                        <div className="text-slate-400">{acc.auth_type}</div>
                      </td>
                      <td className="px-4 py-3 text-xs">
                        <div className="flex flex-wrap items-center gap-1.5">
                          {acc.plan_tier && (
                            <span className="rounded-full bg-violet-500/15 px-2 py-0.5 text-[10px] font-medium text-violet-200 ring-1 ring-inset ring-violet-500/30">
                              {acc.plan_tier}
                            </span>
                          )}
                          <button
                            type="button"
                            onClick={() =>
                              setExpandedModelsId(isExpanded ? null : acc.id)
                            }
                            className="rounded-md bg-slate-800 px-2 py-0.5 text-[11px] text-indigo-200 hover:bg-slate-700"
                          >
                            {syncedModels.length > 0
                              ? t("models.synced_count", { n: syncedModels.length })
                              : t("models.not_synced")}
                          </button>
                        </div>
                        {isExpanded && (
                          <div className="mt-2 space-y-2 rounded-xl border border-slate-800 bg-slate-950/90 p-2.5">
                            {acc.plan_source && (
                              <p className="text-[10px] text-slate-500">
                                source:{" "}
                                <span className="text-slate-300">
                                  {t(`models.source_${acc.plan_source}`)}
                                </span>
                              </p>
                            )}
                            {tierOptions.length > 0 && (
                              <label className="flex items-center gap-2 text-[10px] text-slate-400">
                                <span>{t("models.plan_tier")}:</span>
                                <select
                                  dir="ltr"
                                  value={acc.plan_tier ?? tierOptions[0]}
                                  disabled={busyId === `tier-${acc.id}`}
                                  onChange={(e) =>
                                    void handlePlanTierChange(acc.id, e.target.value)
                                  }
                                  className="rounded border border-slate-700 bg-slate-900 px-1.5 py-0.5 text-[11px] text-white"
                                >
                                  {tierOptions.map((opt) => (
                                    <option key={opt} value={opt}>
                                      {opt}
                                    </option>
                                  ))}
                                </select>
                              </label>
                            )}
                            {syncedModels.length > 0 && (
                              <ul className="max-h-40 space-y-1 overflow-y-auto">
                                {syncedModels.map((m) => (
                                  <li
                                    key={m.id}
                                    className="flex flex-wrap items-center justify-between gap-2 text-[11px]"
                                  >
                                    <code dir="ltr" className="text-slate-200">
                                      {m.label}
                                    </code>
                                    {m.effort_levels.length > 0 && (
                                      <span dir="ltr" className="text-[10px] text-slate-500">
                                        {m.effort_levels.join("/")}
                                      </span>
                                    )}
                                  </li>
                                ))}
                              </ul>
                            )}
                          </div>
                        )}
                      </td>
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-1">
                          {acc.pool_names.map((name) => (
                            <span
                              key={name}
                              className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200"
                            >
                              {name}
                            </span>
                          ))}
                        </div>
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center gap-1 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_BADGE[acc.status]}`}
                        >
                          {acc.status}
                          {remaining ? ` (${remaining})` : ""}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-1.5">
                          <button
                            type="button"
                            disabled={busyId === `sync-${acc.id}`}
                            onClick={() => void handleSyncOne(acc.id)}
                            className="rounded-md bg-indigo-600/20 px-2.5 py-1 text-xs font-medium text-indigo-200 hover:bg-indigo-600/30 disabled:opacity-50"
                          >
                            {busyId === `sync-${acc.id}` ? "…" : "Sync"}
                          </button>
                          <button
                            type="button"
                            disabled={busyId === acc.id}
                            onClick={() => void handleTest(acc.id)}
                            className="rounded-md bg-slate-800 px-2.5 py-1 text-xs font-medium text-slate-200 hover:bg-slate-700 disabled:opacity-50"
                          >
                            Test
                          </button>
                          {(acc.status === "cooldown" || acc.status === "expired") && (
                            <button
                              type="button"
                              disabled={busyId === acc.id}
                              onClick={() => void handleReset(acc.id)}
                              className="rounded-md bg-amber-500/20 px-2.5 py-1 text-xs font-medium text-amber-200 hover:bg-amber-500/30 disabled:opacity-50"
                            >
                              Reset
                            </button>
                          )}
                          <button
                            type="button"
                            disabled={busyId === acc.id}
                            onClick={() => void handleDeleteAccount(acc.id)}
                            className="rounded-md bg-rose-500/15 px-2.5 py-1 text-xs font-medium text-rose-300 hover:bg-rose-500/25 disabled:opacity-50"
                          >
                            Delete
                          </button>
                        </div>
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}

        <div className="flex justify-end">
          <button
            type="button"
            disabled={busyId === "dev-mock"}
            onClick={() => void handleAddDevMock()}
            className="text-xs text-slate-500 underline-offset-4 hover:text-slate-300 hover:underline disabled:opacity-50"
          >
            Developer: Add Mock Account
          </button>
        </div>
      </section>

      {/* Modals */}
      {showIdentityModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-identity-title"
          className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-4">
              <h3 id="add-identity-title" className="text-base font-semibold text-white">
                Add Email Identity
              </h3>
              <button
                type="button"
                onClick={() => setShowIdentityModal(false)}
                className="text-xs text-slate-400 hover:text-white"
              >
                Close
              </button>
            </div>
            <form onSubmit={(e) => void handleCreateIdentity(e)} className="mt-4 space-y-4">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Label</span>
                <input
                  type="text"
                  required
                  value={idLabel}
                  onChange={(e) => setIdLabel(e.target.value)}
                  placeholder="Google-01"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Email (optional)</span>
                <input
                  type="email"
                  value={idEmail}
                  onChange={(e) => setIdEmail(e.target.value)}
                  placeholder="user1@gmail.com"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Notes (optional)</span>
                <input
                  type="text"
                  value={idNotes}
                  onChange={(e) => setIdNotes(e.target.value)}
                  placeholder="Personal Pro / Free tier"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowIdentityModal(false)}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creatingIdentity}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {creatingIdentity ? "Creating…" : "Create Identity"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {showLocalGwModal && (
        <LocalGatewayModal
          pools={pools}
          onClose={() => setShowLocalGwModal(false)}
          onSaved={onChanged}
        />
      )}

      {showCloudKeyModal && (
        <CloudApiKeyModal
          pools={pools}
          onClose={() => setShowCloudKeyModal(false)}
          onSaved={onChanged}
        />
      )}

      {activeLogin && (
        <LoginSessionModal
          identity={activeLogin.identity}
          service={activeLogin.service}
          cliStatus={cliStatuses.find((s) => s.service === activeLogin.service)}
          onClose={() => setActiveLogin(null)}
          onAuthenticated={onChanged}
          onOpenNetworkSettings={() => {
            setActiveLogin(null);
            onOpenNetworkSettings();
          }}
        />
      )}
    </div>
  );
}
