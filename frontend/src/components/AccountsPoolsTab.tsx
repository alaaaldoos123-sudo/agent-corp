import { useEffect, useState, type FormEvent } from "react";
import {
  type AccountIdentityRead,
  type AccountPoolRead,
  type AccountRead,
  type AccountStatus,
  type AccountTestResponse,
  type AuthType,
  type CLIStatusRead,
  type PoolStrategy,
  type ProviderType,
  type ServiceName,
  createAccount,
  createIdentity,
  createPool,
  deleteAccount,
  deleteIdentity,
  deletePool,
  resetAccountStatus,
  testAccount,
} from "../lib/api";
import LoginSessionModal from "./LoginSessionModal";

interface AccountsPoolsTabProps {
  accounts: AccountRead[];
  pools: AccountPoolRead[];
  identities: AccountIdentityRead[];
  cliStatuses: CLIStatusRead[];
  onChanged: () => Promise<void>;
}

type MockMode = "ok" | "slow" | "rate_limit" | "auth_error" | "transient_error";

const STATUS_BADGE: Record<AccountStatus, string> = {
  active: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  cooldown: "bg-amber-500/15 text-amber-300 ring-amber-500/30",
  expired: "bg-rose-500/15 text-rose-300 ring-rose-500/30",
  disabled: "bg-slate-800 text-slate-400 ring-slate-700",
};

const PROVIDERS: Array<{ value: ProviderType; label: string }> = [
  { value: "mock", label: "Mock (Zero-Cost Demo / Test)" },
  { value: "antigravity", label: "Antigravity CLI (agy)" },
  { value: "openai_compatible", label: "OpenAI-Compatible Gateway" },
  { value: "gemini", label: "Google Gemini (REST API)" },
  { value: "codex", label: "Codex / OpenAI Proxy" },
  { value: "copilot", label: "GitHub Copilot" },
  { value: "anthropic", label: "Anthropic (Proxy/API)" },
];

const AUTH_TYPES: Array<{ value: AuthType; label: string }> = [
  { value: "api_key", label: "API Key" },
  { value: "oauth", label: "OAuth Token" },
  { value: "local_gateway", label: "Local Gateway" },
  { value: "cli_bridge", label: "CLI Bridge" },
];

const STRATEGIES: PoolStrategy[] = ["least_busy", "round_robin", "failover", "priority"];

function formatRemaining(cooldownUntil: string | null, nowMs: number): string | null {
  if (!cooldownUntil) return null;
  const target = new Date(cooldownUntil).getTime();
  const diffSec = Math.ceil((target - nowMs) / 1000);
  if (Number.isNaN(diffSec) || diffSec <= 0) return "ready";
  return `${diffSec}s`;
}

export default function AccountsPoolsTab({
  accounts,
  pools,
  identities,
  cliStatuses,
  onChanged,
}: AccountsPoolsTabProps) {
  const [nowMs, setNowMs] = useState(() => Date.now());
  const [actionError, setActionError] = useState<string | null>(null);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [testResults, setTestResults] = useState<Record<string, AccountTestResponse>>({});
  const [copiedHint, setCopiedHint] = useState<string | null>(null);

  // Identity modal & login modal state
  const [showIdentityModal, setShowIdentityModal] = useState(false);
  const [idLabel, setIdLabel] = useState("");
  const [idEmail, setIdEmail] = useState("");
  const [idNotes, setIdNotes] = useState("");
  const [creatingIdentity, setCreatingIdentity] = useState(false);
  const [activeLogin, setActiveLogin] = useState<{
    identity: AccountIdentityRead;
    service: ServiceName;
  } | null>(null);

  // Create Pool form state
  const [showPoolForm, setShowPoolForm] = useState(false);
  const [poolName, setPoolName] = useState("");
  const [poolStrategy, setPoolStrategy] = useState<PoolStrategy>("least_busy");
  const [poolFallback, setPoolFallback] = useState("");
  const [poolDescription, setPoolDescription] = useState("");
  const [creatingPool, setCreatingPool] = useState(false);

  // Add Account modal state
  const [showAccountModal, setShowAccountModal] = useState(false);
  const [accLabel, setAccLabel] = useState("");
  const [accProvider, setAccProvider] = useState<ProviderType>("mock");
  const [accAuthType, setAccAuthType] = useState<AuthType>("local_gateway");
  const [accBaseUrl, setAccBaseUrl] = useState("");
  const [accMaxConcurrency, setAccMaxConcurrency] = useState(1);
  const [accSelectedPools, setAccSelectedPools] = useState<string[]>(["default"]);
  const [accApiKey, setAccApiKey] = useState("");
  const [accOauthToken, setAccOauthToken] = useState("");
  const [accDefaultModel, setAccDefaultModel] = useState("");
  const [accCliCommand, setAccCliCommand] = useState("");
  const [accCliEnv, setAccCliEnv] = useState("");
  const [accMockMode, setAccMockMode] = useState<MockMode>("ok");
  const [accMockDelay, setAccMockDelay] = useState("0.25");
  const [creatingAccount, setCreatingAccount] = useState(false);

  useEffect(() => {
    const hasCooldown = accounts.some((acc) => acc.status === "cooldown");
    if (!hasCooldown) return;
    const timer = window.setInterval(() => setNowMs(Date.now()), 1000);
    return () => window.clearInterval(timer);
  }, [accounts]);

  const togglePoolSelection = (name: string) => {
    setAccSelectedPools((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name]
    );
  };

  const resetAccountForm = () => {
    setAccLabel("");
    setAccProvider("mock");
    setAccAuthType("local_gateway");
    setAccBaseUrl("");
    setAccMaxConcurrency(1);
    setAccSelectedPools(pools.some((p) => p.name === "default") ? ["default"] : []);
    setAccApiKey("");
    setAccOauthToken("");
    setAccDefaultModel("");
    setAccCliCommand("");
    setAccCliEnv("");
    setAccMockMode("ok");
    setAccMockDelay("0.25");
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

  const handleDeletePool = async (pool: AccountPoolRead) => {
    setActionError(null);
    setBusyId(pool.id);
    try {
      await deletePool(pool.id);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to delete pool.");
    } finally {
      setBusyId(null);
    }
  };

  const handleCreateAccount = async (event: FormEvent) => {
    event.preventDefault();
    setActionError(null);
    setCreatingAccount(true);
    try {
      const credentials: Record<string, unknown> = {};

      if (accProvider === "mock") {
        credentials.mock_mode = accMockMode;
        if (accMockMode === "slow") {
          const parsedDelay = Number.parseFloat(accMockDelay);
          credentials.delay_seconds = Number.isFinite(parsedDelay) ? parsedDelay : 0.25;
        }
      } else if (accAuthType === "cli_bridge") {
        const parts = accCliCommand
          .trim()
          .split(/\s+/)
          .filter(Boolean);
        if (parts.length === 0) {
          throw new Error("Enter a CLI command (space-separated argv, e.g., gemini --prompt).");
        }
        credentials.cli_command = parts;
        if (accCliEnv.trim()) {
          const parsedEnv = JSON.parse(accCliEnv) as Record<string, string>;
          if (typeof parsedEnv !== "object" || parsedEnv === null || Array.isArray(parsedEnv)) {
            throw new Error("CLI env must be a JSON object.");
          }
          credentials.env = parsedEnv;
        }
      } else if (accAuthType === "oauth") {
        if (accOauthToken.trim()) credentials.oauth_token = accOauthToken.trim();
      } else {
        if (accApiKey.trim()) credentials.api_key = accApiKey.trim();
      }

      if (accDefaultModel.trim()) {
        credentials.default_model = accDefaultModel.trim();
      }

      await createAccount({
        label: accLabel.trim(),
        provider: accProvider,
        auth_type: accAuthType,
        base_url: accBaseUrl.trim() || null,
        max_concurrency: Math.max(1, accMaxConcurrency),
        pool_names: accSelectedPools,
        credentials: Object.keys(credentials).length > 0 ? credentials : null,
      });

      resetAccountForm();
      setShowAccountModal(false);
      await onChanged();
    } catch (err) {
      setActionError(err instanceof Error ? err.message : "Failed to create account.");
    } finally {
      setCreatingAccount(false);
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
      setActionError(err instanceof Error ? err.message : "Failed to reset account status.");
    } finally {
      setBusyId(null);
    }
  };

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

  const handleCopyInstall = async (service: string, hint: string) => {
    try {
      await navigator.clipboard.writeText(hint);
      setCopiedHint(service);
      window.setTimeout(() => setCopiedHint(null), 1600);
    } catch {
      setCopiedHint(null);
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

  return (
    <div className="space-y-8">
      {actionError && (
        <div
          role="alert"
          className="flex items-center justify-between rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-sm text-rose-200"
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

      {/* CLI Doctor Banner */}
      <section
        aria-label="CLI Doctor status"
        className="rounded-2xl border border-slate-800 bg-slate-900/60 p-4"
      >
        <div className="flex flex-wrap items-center justify-between gap-2">
          <h2 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
            CLI Doctor (WSL)
          </h2>
          <span className="text-[11px] text-slate-500">
            Browser / device login requires no API keys
          </span>
        </div>
        <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-3">
          {cliStatuses.map((item) => (
            <div
              key={item.service}
              className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs"
            >
              <div className="flex items-center justify-between gap-2">
                <span className="font-semibold text-white">{item.display_name}</span>
                <span
                  className={`rounded-full px-2 py-0.5 text-[11px] font-medium ring-1 ring-inset ${
                    item.installed
                      ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                      : "bg-amber-500/15 text-amber-300 ring-amber-500/30"
                  }`}
                >
                  {item.installed ? "installed" : "missing"}
                </span>
              </div>
              {item.installed ? (
                <p className="mt-1.5 truncate font-mono text-[11px] text-slate-400">
                  {item.binary_path}
                </p>
              ) : (
                <div className="mt-2 flex items-center gap-2">
                  <code className="min-w-0 flex-1 truncate rounded bg-slate-900 px-2 py-1 font-mono text-[10px] text-amber-200">
                    {item.install_hint}
                  </code>
                  <button
                    type="button"
                    onClick={() => void handleCopyInstall(item.service, item.install_hint)}
                    className="shrink-0 rounded bg-slate-800 px-2 py-1 text-[10px] font-medium text-slate-200 hover:bg-slate-700"
                  >
                    {copiedHint === item.service ? "Copied" : "Copy"}
                  </button>
                </div>
              )}
            </div>
          ))}
        </div>
      </section>

      {/* Account Identities Section */}
      <section aria-labelledby="identities-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="identities-heading" className="text-lg font-semibold text-white">
              Google / Multi-Service Identities
            </h2>
            <p className="text-sm text-slate-400">
              One isolated profile per Google account powering Antigravity (agy), Codex, and
              standalone GitHub Copilot side-by-side without session collisions.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowIdentityModal(true)}
            className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500"
          >
            + Add Identity
          </button>
        </div>

        {identities.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 p-6 text-center text-sm text-slate-400">
            No identities added yet. Click{" "}
            <strong className="text-slate-200">+ Add Identity</strong> to create your first
            isolated Google profile and connect Antigravity (agy), Codex, and Copilot.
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
                    Delete
                  </button>
                </div>

                <div className="mt-4 grid grid-cols-1 gap-3 sm:grid-cols-3">
                  {identity.services.map((slot) => {
                    const statusLabel = !slot.connected
                      ? "Not Connected"
                      : slot.account_status === "active"
                        ? "Connected · Active"
                        : slot.account_status === "cooldown"
                          ? "Cooldown"
                          : slot.account_status === "expired"
                            ? "Expired"
                            : String(slot.account_status ?? "Connected");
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
                          <p className="mt-1.5 text-[10px] text-slate-500">
                            pool: {slot.default_pool}
                          </p>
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

      {/* Pools Section */}
      <section aria-labelledby="pools-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="pools-heading" className="text-lg font-semibold text-white">
              Account Pools
            </h2>
            <p className="text-sm text-slate-400">
              Logical pools decouple agent personas from concrete accounts and control failover.
            </p>
          </div>
          <button
            type="button"
            onClick={() => setShowPoolForm((prev) => !prev)}
            className="rounded-lg bg-slate-800 px-3.5 py-2 text-xs font-medium text-slate-100 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
          >
            {showPoolForm ? "Close Form" : "+ Create Pool"}
          </button>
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
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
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
              <span className="font-medium text-slate-300">Fallback Pool (optional)</span>
              <input
                type="text"
                value={poolFallback}
                onChange={(e) => setPoolFallback(e.target.value)}
                placeholder="default"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </label>

            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Description</span>
              <input
                type="text"
                value={poolDescription}
                onChange={(e) => setPoolDescription(e.target.value)}
                placeholder="Role pool description"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </label>

            <div className="flex justify-end gap-2 md:col-span-4">
              <button
                type="submit"
                disabled={creatingPool}
                className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
              >
                {creatingPool ? "Creating…" : "Create Pool"}
              </button>
            </div>
          </form>
        )}

        <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
          {pools.map((pool) => (
            <article
              key={pool.id}
              className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/70 p-5"
            >
              <div className="space-y-3">
                <div className="flex items-start justify-between gap-2">
                  <div>
                    <h3 className="text-base font-semibold text-white">{pool.name}</h3>
                    {pool.description && (
                      <p className="mt-0.5 text-xs text-slate-400">{pool.description}</p>
                    )}
                  </div>
                  <span className="rounded-full bg-indigo-500/15 px-2.5 py-0.5 text-xs font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                    {pool.strategy}
                  </span>
                </div>

                {pool.fallback_pool_name && (
                  <p className="text-xs text-slate-400">
                    Fallback:{" "}
                    <code className="rounded bg-slate-950 px-1.5 py-0.5 text-slate-200">
                      {pool.fallback_pool_name}
                    </code>
                  </p>
                )}

                <div className="flex flex-wrap gap-2 text-xs">
                  <span className="rounded-md bg-emerald-500/10 px-2 py-0.5 text-emerald-300">
                    {pool.active_count} active
                  </span>
                  <span className="rounded-md bg-amber-500/10 px-2 py-0.5 text-amber-300">
                    {pool.cooldown_count} cooldown
                  </span>
                  <span className="rounded-md bg-rose-500/10 px-2 py-0.5 text-rose-300">
                    {pool.expired_count} expired
                  </span>
                </div>

                {pool.members.length > 0 && (
                  <ul className="space-y-1 border-t border-slate-800/80 pt-2.5 text-xs">
                    {pool.members.map((member) => (
                      <li
                        key={member.account_id}
                        className="flex items-center justify-between text-slate-300"
                      >
                        <span className="truncate">
                          {member.label}{" "}
                          <span className="text-slate-500">(p{member.priority})</span>
                        </span>
                        <span className="text-[11px] text-slate-400">{member.status}</span>
                      </li>
                    ))}
                  </ul>
                )}
              </div>

              <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                <span className="text-[11px] text-slate-500">
                  {pool.members.length} member{pool.members.length === 1 ? "" : "s"}
                </span>
                <button
                  type="button"
                  disabled={busyId === pool.id}
                  onClick={() => void handleDeletePool(pool)}
                  className="text-xs font-medium text-rose-300 hover:text-rose-200 disabled:opacity-50"
                >
                  Delete
                </button>
              </div>
            </article>
          ))}
        </div>
      </section>

      {/* Accounts Section */}
      <section aria-labelledby="accounts-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div>
            <h2 id="accounts-heading" className="text-lg font-semibold text-white">
              Provider Accounts
            </h2>
            <p className="text-sm text-slate-400">
              Credentials are encrypted at rest with Fernet and never returned by the API.
            </p>
          </div>
          <button
            type="button"
            onClick={() => {
              resetAccountForm();
              setShowAccountModal(true);
            }}
            className="rounded-lg bg-indigo-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-indigo-500 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-2 focus-visible:outline-indigo-500"
          >
            + Add Account
          </button>
        </div>

        {accounts.length === 0 ? (
          <div className="rounded-2xl border border-dashed border-slate-800 p-8 text-center text-sm text-slate-400">
            No accounts configured yet. Add a <strong className="text-slate-200">Mock</strong>{" "}
            account for instant zero-cost testing or connect a real provider / local gateway.
          </div>
        ) : (
          <div className="overflow-x-auto rounded-2xl border border-slate-800 bg-slate-900/60">
            <table className="min-w-full divide-y divide-slate-800 text-left text-sm">
              <thead className="bg-slate-950/60 text-xs uppercase tracking-wider text-slate-400">
                <tr>
                  <th className="px-4 py-3 font-medium">Account</th>
                  <th className="px-4 py-3 font-medium">Provider / Auth</th>
                  <th className="px-4 py-3 font-medium">Pools</th>
                  <th className="px-4 py-3 font-medium">Credential</th>
                  <th className="px-4 py-3 font-medium">Status</th>
                  <th className="px-4 py-3 font-medium">Load</th>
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
                  return (
                    <tr key={acc.id} className="align-top hover:bg-slate-900/80">
                      <td className="px-4 py-3">
                        <div className="font-medium text-white">{acc.label}</div>
                        {acc.base_url && (
                          <div className="mt-0.5 max-w-[220px] truncate font-mono text-[11px] text-slate-500">
                            {acc.base_url}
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
                      <td className="px-4 py-3">
                        <div className="flex flex-wrap gap-1">
                          {acc.pool_names.length === 0 ? (
                            <span className="text-xs text-slate-500">none</span>
                          ) : (
                            acc.pool_names.map((name) => (
                              <span
                                key={name}
                                className="rounded bg-slate-800 px-2 py-0.5 text-[11px] text-slate-200"
                              >
                                {name}
                              </span>
                            ))
                          )}
                        </div>
                      </td>
                      <td className="px-4 py-3 font-mono text-xs text-slate-300">
                        {acc.has_credentials ? acc.credential_hint ?? "encrypted" : "none"}
                      </td>
                      <td className="px-4 py-3">
                        <span
                          className={`inline-flex items-center gap-1.5 rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${STATUS_BADGE[acc.status]}`}
                        >
                          {acc.status}
                          {remaining ? ` (${remaining})` : ""}
                        </span>
                      </td>
                      <td className="px-4 py-3 text-xs text-slate-300">
                        {acc.in_flight} / {acc.max_concurrency}
                      </td>
                      <td className="px-4 py-3 text-right">
                        <div className="inline-flex items-center gap-2">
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
      </section>

      {/* Add Identity Modal */}
      {showIdentityModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-identity-title"
          className="fixed inset-0 z-30 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-4">
              <h3 id="add-identity-title" className="text-base font-semibold text-white">
                Add Google / Multi-Service Identity
              </h3>
              <button
                type="button"
                onClick={() => setShowIdentityModal(false)}
                className="text-sm text-slate-400 hover:text-white"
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
                  placeholder="Google 01"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Email (optional)</span>
                <input
                  type="email"
                  value={idEmail}
                  onChange={(e) => setIdEmail(e.target.value)}
                  placeholder="user1@gmail.com"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Notes (optional)</span>
                <input
                  type="text"
                  value={idNotes}
                  onChange={(e) => setIdNotes(e.target.value)}
                  placeholder="Personal Pro / Free tier"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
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

      {/* Interactive Login Modal */}
      {activeLogin && (
        <LoginSessionModal
          identity={activeLogin.identity}
          service={activeLogin.service}
          cliStatus={cliStatuses.find((s) => s.service === activeLogin.service)}
          onClose={() => setActiveLogin(null)}
          onAuthenticated={onChanged}
        />
      )}

      {/* Add Account Modal */}
      {showAccountModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-account-title"
          className="fixed inset-0 z-30 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="max-h-[90vh] w-full max-w-xl overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-4">
              <h3 id="add-account-title" className="text-base font-semibold text-white">
                Add Provider Account
              </h3>
              <button
                type="button"
                onClick={() => setShowAccountModal(false)}
                className="text-sm text-slate-400 hover:text-white"
              >
                Close
              </button>
            </div>

            <form onSubmit={(e) => void handleCreateAccount(e)} className="mt-5 space-y-4">
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-2">
                <label className="space-y-1 text-xs sm:col-span-2">
                  <span className="font-medium text-slate-300">Label</span>
                  <input
                    type="text"
                    required
                    value={accLabel}
                    onChange={(e) => setAccLabel(e.target.value)}
                    placeholder="gemini-work-1"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                  />
                </label>

                <label className="space-y-1 text-xs">
                  <span className="font-medium text-slate-300">Provider</span>
                  <select
                    value={accProvider}
                    onChange={(e) => setAccProvider(e.target.value as ProviderType)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                  >
                    {PROVIDERS.map((p) => (
                      <option key={p.value} value={p.value}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1 text-xs">
                  <span className="font-medium text-slate-300">Auth Type</span>
                  <select
                    value={accAuthType}
                    onChange={(e) => setAccAuthType(e.target.value as AuthType)}
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                  >
                    {AUTH_TYPES.map((a) => (
                      <option key={a.value} value={a.value}>
                        {a.label}
                      </option>
                    ))}
                  </select>
                </label>

                <label className="space-y-1 text-xs">
                  <span className="font-medium text-slate-300">Max Concurrency</span>
                  <input
                    type="number"
                    min={1}
                    max={64}
                    value={accMaxConcurrency}
                    onChange={(e) =>
                      setAccMaxConcurrency(Math.max(1, Number(e.target.value) || 1))
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                  />
                </label>

                {accProvider !== "mock" && accAuthType !== "cli_bridge" && (
                  <label className="space-y-1 text-xs">
                    <span className="font-medium text-slate-300">Default Model (optional)</span>
                    <input
                      type="text"
                      value={accDefaultModel}
                      onChange={(e) => setAccDefaultModel(e.target.value)}
                      placeholder={
                        accProvider === "gemini" ? "gemini-2.0-flash" : "gpt-4o-mini"
                      }
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                )}
              </div>

              {accProvider === "mock" ? (
                <div className="grid grid-cols-1 gap-4 rounded-xl border border-slate-800 bg-slate-950/60 p-4 sm:grid-cols-2">
                  <label className="space-y-1 text-xs">
                    <span className="font-medium text-slate-300">Mock Mode</span>
                    <select
                      value={accMockMode}
                      onChange={(e) => setAccMockMode(e.target.value as MockMode)}
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                    >
                      <option value="ok">ok (instant success)</option>
                      <option value="slow">slow (concurrency test)</option>
                      <option value="rate_limit">rate_limit (simulate 429)</option>
                      <option value="auth_error">auth_error (simulate 401)</option>
                      <option value="transient_error">transient_error (simulate 503)</option>
                    </select>
                  </label>
                  {accMockMode === "slow" && (
                    <label className="space-y-1 text-xs">
                      <span className="font-medium text-slate-300">Delay (seconds)</span>
                      <input
                        type="number"
                        step="0.05"
                        min="0.05"
                        max="5"
                        value={accMockDelay}
                        onChange={(e) => setAccMockDelay(e.target.value)}
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  )}
                </div>
              ) : accAuthType === "cli_bridge" ? (
                <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                  <label className="block space-y-1 text-xs">
                    <span className="font-medium text-slate-300">
                      CLI Command (argv separated by spaces; no shell)
                    </span>
                    <input
                      type="text"
                      required
                      value={accCliCommand}
                      onChange={(e) => setAccCliCommand(e.target.value)}
                      placeholder={
                        accProvider === "antigravity"
                          ? "agy --output-format text -p"
                          : "codex exec --skip-git-repo-check --ephemeral --color never"
                      }
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                  <label className="block space-y-1 text-xs">
                    <span className="font-medium text-slate-300">
                      Isolated Env JSON (optional)
                    </span>
                    <textarea
                      rows={2}
                      value={accCliEnv}
                      onChange={(e) => setAccCliEnv(e.target.value)}
                      placeholder='{"HOME": "/home/user/.profiles/acc1"}'
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                    />
                  </label>
                </div>
              ) : (
                <div className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4">
                  <label className="block space-y-1 text-xs">
                    <span className="font-medium text-slate-300">
                      Base URL {accAuthType === "local_gateway" ? "(recommended)" : "(optional)"}
                    </span>
                    <input
                      type="url"
                      value={accBaseUrl}
                      onChange={(e) => setAccBaseUrl(e.target.value)}
                      placeholder={
                        accProvider === "gemini"
                          ? "https://generativelanguage.googleapis.com/v1beta"
                          : "http://127.0.0.1:20128/v1"
                      }
                      className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                    />
                  </label>

                  {accAuthType === "oauth" ? (
                    <label className="block space-y-1 text-xs">
                      <span className="font-medium text-slate-300">OAuth Access Token</span>
                      <input
                        type="password"
                        value={accOauthToken}
                        onChange={(e) => setAccOauthToken(e.target.value)}
                        placeholder="Stored encrypted via Fernet"
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  ) : (
                    <label className="block space-y-1 text-xs">
                      <span className="font-medium text-slate-300">
                        API Key {accAuthType === "local_gateway" ? "(optional)" : ""}
                      </span>
                      <input
                        type="password"
                        value={accApiKey}
                        onChange={(e) => setAccApiKey(e.target.value)}
                        placeholder="sk-..."
                        className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                      />
                    </label>
                  )}
                </div>
              )}

              <div className="space-y-2">
                <p className="text-xs font-medium text-slate-300">Assign to Pools</p>
                <div className="flex flex-wrap gap-2">
                  {pools.map((pool) => {
                    const checked = accSelectedPools.includes(pool.name);
                    return (
                      <label
                        key={pool.id}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg px-2.5 py-1.5 text-xs ring-1 ring-inset ${
                          checked
                            ? "bg-indigo-500/20 text-indigo-200 ring-indigo-500/40"
                            : "bg-slate-950 text-slate-400 ring-slate-800"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => togglePoolSelection(pool.name)}
                          className="accent-indigo-500"
                        />
                        {pool.name}
                      </label>
                    );
                  })}
                </div>
              </div>

              <div className="flex justify-end gap-2 border-t border-slate-800 pt-4">
                <button
                  type="button"
                  onClick={() => setShowAccountModal(false)}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creatingAccount}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {creatingAccount ? "Encrypting & Saving…" : "Save Account"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
