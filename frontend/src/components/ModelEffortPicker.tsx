import { useEffect, useMemo, useRef, useState } from "react";
import type { EffortLevel, ModelOptionRead, PoolModelOptionRead } from "../lib/api";
import { useI18n } from "../lib/i18n";

type PickerModel = ModelOptionRead & Partial<Pick<PoolModelOptionRead, "available_accounts" | "plan_tiers">>;

interface ModelEffortPickerProps {
  models: PickerModel[];
  totalAccounts?: number;
  selectedModel: string | null;
  selectedEffort: EffortLevel | null;
  onChange: (model: string | null, effort: EffortLevel | null) => void;
  onSync?: () => Promise<void>;
  syncing?: boolean;
  compact?: boolean;
  allowCustom?: boolean;
}

export default function ModelEffortPicker({
  models,
  totalAccounts = 0,
  selectedModel,
  selectedEffort,
  onChange,
  onSync,
  syncing = false,
  compact = false,
  allowCustom = false,
}: ModelEffortPickerProps) {
  const { t } = useI18n();
  const [open, setOpen] = useState(false);
  const [customInput, setCustomInput] = useState("");
  const containerRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const onDocClick = (ev: MouseEvent) => {
      if (containerRef.current && !containerRef.current.contains(ev.target as Node)) {
        setOpen(false);
      }
    };
    document.addEventListener("mousedown", onDocClick);
    return () => document.removeEventListener("mousedown", onDocClick);
  }, [open]);

  const grouped = useMemo(() => {
    const map = new Map<string, PickerModel[]>();
    for (const m of models) {
      const fam = m.family || "Other";
      const list = map.get(fam) ?? [];
      list.push(m);
      map.set(fam, list);
    }
    return Array.from(map.entries());
  }, [models]);

  const activeEntry = models.find((m) => m.id === selectedModel) ?? null;

  const displayLabel = selectedModel
    ? activeEntry?.label ?? selectedModel
    : t("models.pool_default");

  const effortLabel = (lvl: EffortLevel) => t(`models.effort_${lvl}`);

  const handleSelectModel = (model: PickerModel) => {
    const nextEffort =
      model.effort_levels.length > 0
        ? selectedEffort && model.effort_levels.includes(selectedEffort)
          ? selectedEffort
          : model.default_effort ?? model.effort_levels[0]
        : null;
    onChange(model.id, nextEffort);
  };

  const handleApplyCustom = () => {
    const trimmed = customInput.trim();
    if (!trimmed) return;
    onChange(trimmed, selectedEffort);
    setCustomInput("");
    setOpen(false);
  };

  return (
    <div ref={containerRef} className="relative">
      <button
        type="button"
        onClick={() => setOpen((prev) => !prev)}
        className={`flex w-full items-center justify-between gap-2 rounded-lg border border-slate-700 bg-slate-900 text-start text-white transition hover:border-indigo-500/60 focus:border-indigo-500 focus:outline-none ${
          compact ? "px-2.5 py-1.5 text-xs" : "px-3 py-2 text-xs"
        }`}
      >
        <span className="flex min-w-0 items-center gap-1.5">
          <span dir="ltr" className="truncate font-medium">
            {displayLabel}
          </span>
          {selectedEffort && (
            <span
              dir="ltr"
              className="shrink-0 rounded bg-indigo-500/20 px-1.5 py-0.5 text-[10px] font-semibold text-indigo-200"
            >
              {selectedEffort}
            </span>
          )}
        </span>
        <span className="shrink-0 text-[10px] text-slate-400">▾</span>
      </button>

      {open && (
        <div
          dir="auto"
          className="absolute z-30 mt-1.5 w-80 max-w-[90vw] overflow-hidden rounded-xl border border-slate-700 bg-slate-900 shadow-2xl"
        >
          {/* Header + Pool Default */}
          <div className="flex items-center justify-between gap-2 border-b border-slate-800 bg-slate-950/70 px-3 py-2">
            <button
              type="button"
              onClick={() => {
                onChange(null, null);
                setOpen(false);
              }}
              className={`rounded-md px-2 py-1 text-[11px] font-medium transition ${
                !selectedModel
                  ? "bg-indigo-600 text-white"
                  : "bg-slate-800 text-slate-300 hover:bg-slate-700"
              }`}
            >
              {t("models.pool_default")}
            </button>
            {onSync && (
              <button
                type="button"
                disabled={syncing}
                onClick={() => void onSync()}
                className="rounded-md bg-slate-800 px-2 py-1 text-[11px] font-medium text-indigo-300 hover:bg-slate-700 disabled:opacity-50"
              >
                {syncing ? t("models.syncing") : t("models.sync_models")}
              </button>
            )}
          </div>

          {/* Model Families */}
          <div className="max-h-72 overflow-y-auto p-2 space-y-2">
            {grouped.length === 0 ? (
              <div className="space-y-2.5 rounded-lg border border-dashed border-slate-700 bg-slate-950/60 px-3 py-4 text-center">
                <p className="text-[11px] leading-relaxed text-slate-400">
                  {t("models.empty_pool_notice")}
                </p>
                {onSync && (
                  <button
                    type="button"
                    disabled={syncing}
                    onClick={() => void onSync()}
                    className="rounded-lg bg-indigo-600 px-3 py-1.5 text-[11px] font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
                  >
                    {syncing ? t("models.syncing") : t("models.sync_now")}
                  </button>
                )}
              </div>
            ) : (
              grouped.map(([family, familyModels]) => (
                <div key={family} className="space-y-1">
                  <p className="px-2 text-[10px] font-semibold uppercase tracking-wider text-slate-500">
                    {family}
                  </p>
                  {familyModels.map((model) => {
                    const isSelected = selectedModel === model.id;
                    return (
                      <div
                        key={model.id}
                        className={`rounded-lg border p-2 transition ${
                          isSelected
                            ? "border-indigo-500/60 bg-indigo-500/15"
                            : "border-transparent hover:bg-slate-800/70"
                        }`}
                      >
                        <button
                          type="button"
                          onClick={() => handleSelectModel(model)}
                          className="flex w-full items-start justify-between gap-2 text-start"
                        >
                          <div className="min-w-0">
                            <div className="flex flex-wrap items-center gap-1.5">
                              <span dir="ltr" className="text-xs font-medium text-white">
                                {model.label}
                              </span>
                              {model.badge && (
                                <span className="rounded bg-violet-500/20 px-1.5 py-0.5 text-[9px] font-semibold text-violet-200">
                                  {model.badge}
                                </span>
                              )}
                              {model.is_default && (
                                <span className="rounded bg-emerald-500/15 px-1.5 py-0.5 text-[9px] text-emerald-300">
                                  default
                                </span>
                              )}
                            </div>
                            <code dir="ltr" className="block truncate text-[10px] text-slate-500">
                              {model.id}
                            </code>
                          </div>

                          {typeof model.available_accounts === "number" && totalAccounts > 0 && (
                            <span
                              dir="ltr"
                              className="shrink-0 rounded bg-slate-950 px-1.5 py-0.5 text-[10px] text-slate-400"
                            >
                              {model.available_accounts}/{totalAccounts}
                            </span>
                          )}
                        </button>

                        {isSelected && model.effort_levels.length > 0 && (
                          <div className="mt-2 flex flex-wrap items-center gap-1 border-t border-slate-800/70 pt-2">
                            <span className="me-1 text-[10px] text-slate-400">
                              {t("models.effort")}:
                            </span>
                            {model.effort_levels.map((lvl) => (
                              <button
                                key={lvl}
                                type="button"
                                onClick={() => onChange(model.id, lvl)}
                                className={`rounded-md px-2 py-0.5 text-[10px] font-medium transition ${
                                  selectedEffort === lvl
                                    ? "bg-indigo-600 text-white"
                                    : "bg-slate-950 text-slate-300 hover:bg-slate-800"
                                }`}
                              >
                                {effortLabel(lvl)}
                              </button>
                            ))}
                          </div>
                        )}
                      </div>
                    );
                  })}
                </div>
              ))
            )}
          </div>

          {/* Custom Model Fallback (gateway/API pools only — never CLI pools) */}
          {allowCustom && (
            <div className="flex items-center gap-1.5 border-t border-slate-800 bg-slate-950/70 p-2">
              <input
                type="text"
                dir="ltr"
                value={customInput}
                onChange={(e) => setCustomInput(e.target.value)}
                onKeyDown={(e) => {
                  if (e.key === "Enter") {
                    e.preventDefault();
                    handleApplyCustom();
                  }
                }}
                placeholder={t("models.custom_id")}
                className="min-w-0 flex-1 rounded-md border border-slate-700 bg-slate-900 px-2 py-1 font-mono text-[11px] text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
              />
              <button
                type="button"
                onClick={handleApplyCustom}
                className="rounded-md bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
              >
                {t("models.apply_custom")}
              </button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}
