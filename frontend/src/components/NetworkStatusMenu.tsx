import { useState, type FormEvent } from "react";
import {
  type NetworkMode,
  type NetworkStatusResponse,
  updateNetworkSettings,
} from "../lib/api";

interface NetworkStatusMenuProps {
  status: NetworkStatusResponse | null;
  isOpen: boolean;
  onToggle: (open: boolean) => void;
  onRefresh: () => Promise<void>;
  onUpdated: (next: NetworkStatusResponse) => void;
}

const MODE_LABELS: Record<NetworkMode, string> = {
  direct: "Direct",
  system_env: "System Env",
  custom: "Custom Proxy",
};

export default function NetworkStatusMenu({
  status,
  isOpen,
  onToggle,
  onRefresh,
  onUpdated,
}: NetworkStatusMenuProps) {
  const [customUrl, setCustomUrl] = useState(
    status?.config.custom_proxy_url ?? status?.suggested_windows_proxy ?? ""
  );
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const activeMode = status?.config.mode ?? "direct";
  const isHealthy = status ? status.active_mode_ok : true;
  const hasWarning = Boolean(
    (status && !status.active_mode_ok) ||
      (status?.config.mode === "system_env" && status.env_proxy_is_localhost)
  );

  const applyMode = async (mode: NetworkMode, proxyUrl?: string | null) => {
    setBusy(true);
    setError(null);
    try {
      const next = await updateNetworkSettings({
        mode,
        custom_proxy_url: mode === "custom" ? proxyUrl?.trim() || null : null,
      });
      onUpdated(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update network mode.");
    } finally {
      setBusy(false);
    }
  };

  const handleCustomSubmit = async (event: FormEvent) => {
    event.preventDefault();
    await applyMode("custom", customUrl);
  };

  const runCheck = async () => {
    setBusy(true);
    setError(null);
    try {
      await onRefresh();
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="relative">
      <button
        type="button"
        onClick={() => onToggle(!isOpen)}
        className={`flex items-center gap-2 rounded-full px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition ${
          !status
            ? "bg-slate-900 text-slate-300 ring-slate-700 hover:bg-slate-800"
            : hasWarning
              ? "bg-amber-500/15 text-amber-200 ring-amber-500/40 hover:bg-amber-500/20"
              : isHealthy
                ? "bg-slate-900 text-emerald-300 ring-emerald-500/30 hover:bg-slate-800"
                : "bg-rose-500/15 text-rose-200 ring-rose-500/40 hover:bg-rose-500/20"
        }`}
      >
        <span
          className={`h-2 w-2 rounded-full ${
            !status
              ? "bg-slate-400"
              : hasWarning
                ? "bg-amber-400"
                : isHealthy
                  ? "bg-emerald-400"
                  : "bg-rose-400"
          }`}
        />
        <span>
          Network: {MODE_LABELS[activeMode]} {isHealthy && status ? "✓" : ""}
        </span>
      </button>

      {isOpen && (
        <div
          role="dialog"
          aria-label="Network and proxy settings"
          className="absolute right-0 z-50 mt-2 w-80 rounded-2xl border border-slate-700 bg-slate-900 p-4 shadow-2xl sm:w-96"
        >
          <div className="flex items-start justify-between gap-2 border-b border-slate-800 pb-3">
            <div>
              <h3 className="text-sm font-semibold text-white">Network &amp; Proxy</h3>
              <p className="mt-0.5 text-[11px] text-slate-400">
                Applies immediately to CLIs, OAuth logins, and API requests.
              </p>
            </div>
            <button
              type="button"
              onClick={() => onToggle(false)}
              className="text-xs text-slate-400 hover:text-white"
            >
              Close
            </button>
          </div>

          {error && (
            <div className="mt-3 rounded-lg border border-rose-500/30 bg-rose-950/40 px-3 py-2 text-xs text-rose-200">
              {error}
            </div>
          )}

          {status?.warning && (
            <div className="mt-3 rounded-lg border border-amber-500/30 bg-amber-950/30 px-3 py-2 text-[11px] text-amber-200">
              {status.warning}
            </div>
          )}

          <div className="mt-3 space-y-2">
            <button
              type="button"
              disabled={busy}
              onClick={() => void applyMode("direct")}
              className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition ${
                activeMode === "direct"
                  ? "border-emerald-500/50 bg-emerald-500/10 text-emerald-100"
                  : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
              }`}
            >
              <div>
                <p className="font-semibold">Direct (Recommended)</p>
                <p className="text-[10px] text-slate-400">
                  Strips dead WSL localhost proxies automatically
                </p>
              </div>
              {activeMode === "direct" && <span className="text-emerald-300">Active</span>}
            </button>

            {status?.suggested_windows_proxy && (
              <button
                type="button"
                disabled={busy}
                onClick={() => {
                  setCustomUrl(status.suggested_windows_proxy ?? "");
                  void applyMode("custom", status.suggested_windows_proxy);
                }}
                className="flex w-full items-center justify-between rounded-xl border border-indigo-500/40 bg-indigo-500/10 px-3 py-2 text-left text-xs text-indigo-100 transition hover:bg-indigo-500/20"
              >
                <div className="min-w-0">
                  <p className="font-semibold">Use Windows Proxy</p>
                  <p className="truncate font-mono text-[10px] text-indigo-200/80">
                    {status.suggested_windows_proxy}
                  </p>
                </div>
                <span className="shrink-0 text-[10px] font-medium text-indigo-200">
                  1-Click
                </span>
              </button>
            )}

            <button
              type="button"
              disabled={busy}
              onClick={() => void applyMode("system_env")}
              className={`flex w-full items-center justify-between rounded-xl border px-3 py-2 text-left text-xs transition ${
                activeMode === "system_env"
                  ? "border-indigo-500/50 bg-indigo-500/10 text-indigo-100"
                  : "border-slate-800 bg-slate-950/60 text-slate-300 hover:border-slate-700"
              }`}
            >
              <div>
                <p className="font-semibold">System Environment</p>
                <p className="text-[10px] text-slate-400">
                  {status?.detected_env_proxy
                    ? `Host env: ${status.detected_env_proxy}`
                    : "No proxy variable detected in host env"}
                </p>
              </div>
              {activeMode === "system_env" && <span className="text-indigo-300">Active</span>}
            </button>
          </div>

          <form onSubmit={(e) => void handleCustomSubmit(e)} className="mt-3 space-y-2">
            <label className="block text-[11px] font-medium text-slate-400">
              Custom Proxy URL
            </label>
            <div className="flex gap-2">
              <input
                type="text"
                value={customUrl}
                onChange={(e) => setCustomUrl(e.target.value)}
                placeholder={
                  status?.windows_host_ip
                    ? `http://${status.windows_host_ip}:10808`
                    : "http://172.30.192.1:10808"
                }
                className="min-w-0 flex-1 rounded-lg border border-slate-700 bg-slate-950 px-2.5 py-1.5 font-mono text-[11px] text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="submit"
                disabled={busy || !customUrl.trim()}
                className="shrink-0 rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-white hover:bg-slate-700 disabled:opacity-50"
              >
                Save
              </button>
            </div>
          </form>

          <div className="mt-4 space-y-2 border-t border-slate-800 pt-3 text-[11px]">
            <div className="flex items-center justify-between text-slate-400">
              <span>Google OAuth (direct)</span>
              <span className={status?.direct_google_ok ? "text-emerald-300" : "text-rose-300"}>
                {status?.direct_google_ok ? "Reachable" : "Unreachable"}
              </span>
            </div>
            <div className="flex items-center justify-between text-slate-400">
              <span>GitHub API (direct)</span>
              <span className={status?.direct_github_ok ? "text-emerald-300" : "text-rose-300"}>
                {status?.direct_github_ok ? "Reachable" : "Unreachable"}
              </span>
            </div>
            {status?.windows_host_ip && (
              <div className="flex items-center justify-between text-slate-500">
                <span>WSL Windows Host IP</span>
                <code className="text-slate-300">{status.windows_host_ip}</code>
              </div>
            )}

            <button
              type="button"
              disabled={busy}
              onClick={() => void runCheck()}
              className="mt-1 w-full rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 hover:bg-slate-700 disabled:opacity-50"
            >
              {busy ? "Checking…" : "Run Connectivity Test"}
            </button>
          </div>
        </div>
      )}
    </div>
  );
}
