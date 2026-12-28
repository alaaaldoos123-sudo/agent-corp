import { useState, type FormEvent } from "react";
import {
  type AccountPoolRead,
  type DiscoverModelsResponse,
  createAccount,
  discoverModels,
} from "../lib/api";

interface LocalGatewayModalProps {
  pools: AccountPoolRead[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}

const PRESETS = [
  { name: "OmniRoute", url: "http://127.0.0.1:20128/v1", label: "OmniRoute Local" },
  { name: "Ollama", url: "http://127.0.0.1:11434/v1", label: "Ollama Local" },
  { name: "LiteLLM", url: "http://127.0.0.1:4000/v1", label: "LiteLLM Gateway" },
  { name: "Custom", url: "", label: "Local Gateway" },
];

export default function LocalGatewayModal({
  pools,
  onClose,
  onSaved,
}: LocalGatewayModalProps) {
  const [label, setLabel] = useState("OmniRoute Local");
  const [baseUrl, setBaseUrl] = useState("http://127.0.0.1:20128/v1");
  const [apiKey, setApiKey] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [maxConcurrency, setMaxConcurrency] = useState(2);
  const [selectedPools, setSelectedPools] = useState<string[]>(
    pools.some((p) => p.name === "default") ? ["default"] : []
  );

  const [probing, setProbing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probeResult, setProbeResult] = useState<DiscoverModelsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const togglePool = (name: string) => {
    setSelectedPools((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name]
    );
  };

  const handleDiscover = async () => {
    if (!baseUrl.trim()) {
      setError("Enter a gateway URL first.");
      return;
    }
    setProbing(true);
    setError(null);
    setProbeResult(null);
    try {
      const res = await discoverModels({
        provider: "openai_compatible",
        base_url: baseUrl.trim(),
        api_key: apiKey.trim() || null,
        probe_windows_host: true,
      });
      setProbeResult(res);
      if (res.ok) {
        if (res.used_windows_host_fallback) {
          setBaseUrl(res.resolved_base_url);
        }
        if (!defaultModel && res.models.length > 0) {
          setDefaultModel(res.models[0]);
        }
      } else if (res.error) {
        setError(res.error);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to connect to gateway.");
    } finally {
      setProbing(false);
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    setSaving(true);
    setError(null);
    try {
      const creds: Record<string, unknown> = {};
      if (apiKey.trim()) creds.api_key = apiKey.trim();
      await createAccount({
        label: label.trim(),
        provider: "openai_compatible",
        auth_type: "local_gateway",
        base_url: baseUrl.trim(),
        default_model: defaultModel.trim() || null,
        max_concurrency: Math.max(1, maxConcurrency),
        pool_names: selectedPools,
        credentials: Object.keys(creds).length > 0 ? creds : null,
      });
      await onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save local gateway.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="local-gw-title"
      className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
    >
      <div className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-800 pb-4">
          <div>
            <h3 id="local-gw-title" className="text-base font-semibold text-white">
              Connect Local Gateway
            </h3>
            <p className="mt-0.5 text-xs text-slate-400">
              Auto-detects Windows Host IP if localhost isn&apos;t reachable from WSL.
            </p>
          </div>
          <button
            type="button"
            onClick={onClose}
            className="text-xs text-slate-400 hover:text-white"
          >
            Close
          </button>
        </div>

        <div className="mt-4 flex flex-wrap gap-2">
          {PRESETS.map((preset) => (
            <button
              key={preset.name}
              type="button"
              onClick={() => {
                setLabel(preset.label);
                setBaseUrl(preset.url);
                setProbeResult(null);
              }}
              className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 hover:bg-slate-700"
            >
              {preset.name}
              {preset.url ? ` :${new URL(preset.url).port}` : ""}
            </button>
          ))}
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="mt-4 space-y-4">
          {error && (
            <div className="rounded-xl border border-rose-500/30 bg-rose-950/40 px-3.5 py-2.5 text-xs text-rose-200">
              {error}
            </div>
          )}

          {probeResult?.ok && (
            <div className="rounded-xl border border-emerald-500/30 bg-emerald-950/30 px-3.5 py-2.5 text-xs text-emerald-200">
              Connected in {probeResult.latency_ms}ms — found {probeResult.models.length}{" "}
              model{probeResult.models.length === 1 ? "" : "s"}.
              {probeResult.used_windows_host_fallback && (
                <p className="mt-1 text-emerald-300">
                  Auto-switched URL to Windows host:{" "}
                  <code className="font-mono">{probeResult.resolved_base_url}</code>
                </p>
              )}
            </div>
          )}

          <label className="block space-y-1 text-xs">
            <span className="font-medium text-slate-300">Display Name</span>
            <input
              type="text"
              required
              value={label}
              onChange={(e) => setLabel(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
            />
          </label>

          <label className="block space-y-1 text-xs">
            <span className="font-medium text-slate-300">Gateway Base URL</span>
            <input
              type="url"
              required
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              placeholder="http://127.0.0.1:20128/v1"
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
            />
          </label>

          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <label className="space-y-1 text-xs sm:col-span-2">
              <span className="font-medium text-slate-300">API Key (optional)</span>
              <input
                type="password"
                value={apiKey}
                onChange={(e) => setApiKey(e.target.value)}
                placeholder="Optional for local gateways"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            </label>
            <label className="space-y-1 text-xs">
              <span className="font-medium text-slate-300">Max Parallel</span>
              <input
                type="number"
                min={1}
                max={32}
                value={maxConcurrency}
                onChange={(e) =>
                  setMaxConcurrency(Math.max(1, Number(e.target.value) || 1))
                }
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-indigo-500 focus:outline-none"
              />
            </label>
          </div>

          <button
            type="button"
            disabled={probing || !baseUrl.trim()}
            onClick={() => void handleDiscover()}
            className="w-full rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-indigo-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
          >
            {probing ? "Testing & Discovering Models…" : "Test & Fetch Models"}
          </button>

          <label className="block space-y-1 text-xs">
            <span className="font-medium text-slate-300">Default Model</span>
            {probeResult && probeResult.models.length > 0 ? (
              <select
                value={defaultModel}
                onChange={(e) => setDefaultModel(e.target.value)}
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white focus:border-indigo-500 focus:outline-none"
              >
                {probeResult.models.map((model) => (
                  <option key={model} value={model}>
                    {model}
                  </option>
                ))}
              </select>
            ) : (
              <input
                type="text"
                value={defaultModel}
                onChange={(e) => setDefaultModel(e.target.value)}
                placeholder="e.g., llama3.2, gpt-4o-mini, or click Test & Fetch Models"
                className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
            )}
          </label>

          <div className="space-y-2">
            <p className="text-xs font-medium text-slate-300">Assign to Pools</p>
            <div className="flex flex-wrap gap-2">
              {pools.map((pool) => {
                const checked = selectedPools.includes(pool.name);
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
                      onChange={() => togglePool(pool.name)}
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
              onClick={onClose}
              className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
            >
              Cancel
            </button>
            <button
              type="submit"
              disabled={saving}
              className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
            >
              {saving ? "Saving…" : "Save & Connect"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
