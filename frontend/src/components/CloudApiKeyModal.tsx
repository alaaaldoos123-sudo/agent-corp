import { useState, type FormEvent } from "react";
import {
  type AccountPoolRead,
  type DiscoverModelsResponse,
  type ProviderType,
  createAccount,
  discoverModels,
} from "../lib/api";

interface CloudApiKeyModalProps {
  pools: AccountPoolRead[];
  onClose: () => void;
  onSaved: () => Promise<void>;
}

interface CloudPreset {
  id: string;
  name: string;
  provider: ProviderType;
  baseUrl: string;
  defaultLabel: string;
  placeholderModel: string;
  keyHint: string;
}

const CLOUD_PRESETS: CloudPreset[] = [
  {
    id: "openrouter",
    name: "OpenRouter",
    provider: "openai_compatible",
    baseUrl: "https://openrouter.ai/api/v1",
    defaultLabel: "OpenRouter Key",
    placeholderModel: "meta-llama/llama-3.3-70b-instruct:free",
    keyHint: "sk-or-...",
  },
  {
    id: "gemini",
    name: "Google Gemini",
    provider: "gemini",
    baseUrl: "https://generativelanguage.googleapis.com/v1beta",
    defaultLabel: "Gemini API Key",
    placeholderModel: "gemini-2.0-flash",
    keyHint: "AIza...",
  },
  {
    id: "openai",
    name: "OpenAI",
    provider: "openai_compatible",
    baseUrl: "https://api.openai.com/v1",
    defaultLabel: "OpenAI API Key",
    placeholderModel: "gpt-4o-mini",
    keyHint: "sk-proj-...",
  },
];

export default function CloudApiKeyModal({
  pools,
  onClose,
  onSaved,
}: CloudApiKeyModalProps) {
  const [preset, setPreset] = useState<CloudPreset>(CLOUD_PRESETS[0]);
  const [label, setLabel] = useState(CLOUD_PRESETS[0].defaultLabel);
  const [baseUrl, setBaseUrl] = useState(CLOUD_PRESETS[0].baseUrl);
  const [apiKey, setApiKey] = useState("");
  const [defaultModel, setDefaultModel] = useState("");
  const [selectedPools, setSelectedPools] = useState<string[]>(
    pools.some((p) => p.name === "default") ? ["default"] : []
  );

  const [probing, setProbing] = useState(false);
  const [saving, setSaving] = useState(false);
  const [probeResult, setProbeResult] = useState<DiscoverModelsResponse | null>(null);
  const [error, setError] = useState<string | null>(null);

  const selectPreset = (next: CloudPreset) => {
    setPreset(next);
    setLabel(next.defaultLabel);
    setBaseUrl(next.baseUrl);
    setDefaultModel("");
    setProbeResult(null);
    setError(null);
  };

  const togglePool = (name: string) => {
    setSelectedPools((prev) =>
      prev.includes(name) ? prev.filter((item) => item !== name) : [...prev, name]
    );
  };

  const handleDiscover = async () => {
    if (!apiKey.trim()) {
      setError("Paste your API key before testing.");
      return;
    }
    setProbing(true);
    setError(null);
    setProbeResult(null);
    try {
      const res = await discoverModels({
        provider: preset.provider,
        base_url: baseUrl.trim(),
        api_key: apiKey.trim(),
        probe_windows_host: false,
      });
      setProbeResult(res);
      if (res.ok && !defaultModel && res.models.length > 0) {
        setDefaultModel(res.models[0]);
      } else if (!res.ok && res.error) {
        setError(res.error);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to verify API key.");
    } finally {
      setProbing(false);
    }
  };

  const handleSubmit = async (event: FormEvent) => {
    event.preventDefault();
    if (!apiKey.trim()) {
      setError("API key is required.");
      return;
    }
    setSaving(true);
    setError(null);
    try {
      await createAccount({
        label: label.trim(),
        provider: preset.provider,
        auth_type: "api_key",
        base_url: baseUrl.trim() || null,
        default_model: defaultModel.trim() || null,
        max_concurrency: 2,
        pool_names: selectedPools,
        credentials: { api_key: apiKey.trim() },
      });
      await onSaved();
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save API key account.");
    } finally {
      setSaving(false);
    }
  };

  return (
    <div
      role="dialog"
      aria-modal="true"
      aria-labelledby="cloud-key-title"
      className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
    >
      <div className="max-h-[92vh] w-full max-w-lg overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
        <div className="flex items-start justify-between border-b border-slate-800 pb-4">
          <div>
            <h3 id="cloud-key-title" className="text-base font-semibold text-white">
              Connect Cloud API Key
            </h3>
            <p className="mt-0.5 text-xs text-slate-400">
              Encrypted locally with Fernet. Plaintext keys are never returned by the API.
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
          {CLOUD_PRESETS.map((item) => (
            <button
              key={item.id}
              type="button"
              onClick={() => selectPreset(item)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition ${
                preset.id === item.id
                  ? "bg-indigo-500/20 text-indigo-200 ring-indigo-500/40"
                  : "bg-slate-800 text-slate-300 ring-slate-700 hover:bg-slate-700"
              }`}
            >
              {item.name}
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
              Key verified in {probeResult.latency_ms}ms — discovered{" "}
              {probeResult.models.length} models.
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
            <span className="font-medium text-slate-300">API Base URL</span>
            <input
              type="url"
              required
              value={baseUrl}
              onChange={(e) => setBaseUrl(e.target.value)}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white focus:border-indigo-500 focus:outline-none"
            />
          </label>

          <label className="block space-y-1 text-xs">
            <span className="font-medium text-slate-300">API Key</span>
            <input
              type="password"
              required
              value={apiKey}
              onChange={(e) => setApiKey(e.target.value)}
              placeholder={preset.keyHint}
              className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
            />
          </label>

          <button
            type="button"
            disabled={probing || !apiKey.trim()}
            onClick={() => void handleDiscover()}
            className="w-full rounded-lg bg-slate-800 px-4 py-2 text-xs font-semibold text-indigo-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
          >
            {probing ? "Verifying & Fetching Models…" : "Test & Fetch Models"}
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
                placeholder={preset.placeholderModel}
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
              {saving ? "Encrypting & Saving…" : "Save Account"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
