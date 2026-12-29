import { useEffect, useMemo, useState } from "react";
import {
  type FileChangeProposalRead,
  type VerificationRunRead,
  type WorkspaceCheckInfo,
  applyProposal,
  batchApplyProposals,
  fetchWorkspaceChecks,
  rejectProposal,
  runWorkspaceCheck,
} from "../lib/api";
import { useI18n } from "../lib/i18n";

interface BatchDiffPanelProps {
  missionId: string;
  workspaceId: string;
  proposals: FileChangeProposalRead[];
  conflictingPaths: string[];
  onUpdated: () => Promise<void>;
  onError: (message: string) => void;
}

export function DiffViewer({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  return (
    <pre
      dir="ltr"
      className="max-h-80 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed"
    >
      {lines.map((line, idx) => {
        let color = "text-slate-300";
        if (line.startsWith("+++") || line.startsWith("---")) {
          color = "text-slate-400 font-semibold";
        } else if (line.startsWith("@@")) {
          color = "text-sky-300";
        } else if (line.startsWith("+")) {
          color = "bg-emerald-500/10 text-emerald-300 block px-1";
        } else if (line.startsWith("-")) {
          color = "bg-rose-500/10 text-rose-300 block px-1";
        }
        return (
          <span key={idx} className={color}>
            {line}
            {"\n"}
          </span>
        );
      })}
    </pre>
  );
}

export default function BatchDiffPanel({
  missionId,
  workspaceId,
  proposals,
  conflictingPaths,
  onUpdated,
  onError,
}: BatchDiffPanelProps) {
  const { t } = useI18n();
  const [selectedIds, setSelectedIds] = useState<string[]>([]);
  const [busyId, setBusyId] = useState<string | null>(null);
  const [batchBusy, setBatchBusy] = useState(false);

  const [checks, setChecks] = useState<WorkspaceCheckInfo[]>([]);
  const [runningCheckId, setRunningCheckId] = useState<string | null>(null);
  const [lastVerification, setLastVerification] = useState<VerificationRunRead | null>(null);

  const conflictSet = useMemo(() => new Set(conflictingPaths), [conflictingPaths]);
  const pendingProposals = useMemo(
    () => proposals.filter((p) => p.status === "pending"),
    [proposals]
  );
  const safePendingIds = useMemo(
    () =>
      pendingProposals
        .filter((p) => !conflictSet.has(p.relative_path))
        .map((p) => p.id),
    [pendingProposals, conflictSet]
  );

  // Clean up selected IDs when proposals transition out of pending.
  useEffect(() => {
    const pendingSet = new Set(pendingProposals.map((p) => p.id));
    setSelectedIds((prev) => prev.filter((id) => pendingSet.has(id)));
  }, [pendingProposals]);

  useEffect(() => {
    let active = true;
    fetchWorkspaceChecks(workspaceId)
      .then((list) => {
        if (active) setChecks(list);
      })
      .catch(() => {
        if (active) setChecks([]);
      });
    return () => {
      active = false;
    };
  }, [workspaceId]);

  const toggleSelect = (id: string) => {
    setSelectedIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : [...prev, id]
    );
  };

  const handleSingleAction = async (
    prop: FileChangeProposalRead,
    action: "apply" | "reject"
  ) => {
    setBusyId(prop.id);
    try {
      if (action === "apply") {
        await applyProposal(prop.id);
      } else {
        await rejectProposal(prop.id);
      }
      await onUpdated();
    } catch (err) {
      onError(err instanceof Error ? err.message : `Failed to ${action} proposal.`);
    } finally {
      setBusyId(null);
    }
  };

  const handleBatchApply = async (ids: string[]) => {
    if (ids.length === 0) return;
    setBatchBusy(true);
    try {
      const res = await batchApplyProposals(missionId, ids);
      if (res.errors.length > 0) {
        onError(res.errors.map((e) => e.error).join(" | "));
      }
      setSelectedIds([]);
      await onUpdated();
    } catch (err) {
      onError(err instanceof Error ? err.message : "Batch apply failed.");
    } finally {
      setBatchBusy(false);
    }
  };

  const handleRunCheck = async (checkId: string) => {
    setRunningCheckId(checkId);
    try {
      const result = await runWorkspaceCheck(workspaceId, checkId, missionId);
      setLastVerification(result);
    } catch (err) {
      onError(err instanceof Error ? err.message : "Verification check failed.");
    } finally {
      setRunningCheckId(null);
    }
  };

  const availableChecks = checks.filter((c) => c.available);

  return (
    <div className="space-y-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
      {proposals.length > 0 && (
        <div className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                {t("diff.title")} ({proposals.length})
              </h4>
              {conflictingPaths.length > 0 && (
                <p className="mt-1 rounded-lg bg-amber-500/15 px-2.5 py-1 text-[11px] text-amber-200 ring-1 ring-inset ring-amber-500/30">
                  {t("diff.conflict_warning", { n: conflictingPaths.length })}{" "}
                  <code dir="ltr" className="font-mono text-amber-100">
                    {conflictingPaths.join(", ")}
                  </code>
                </p>
              )}
            </div>

            {pendingProposals.length > 0 && (
              <div className="flex flex-wrap gap-2">
                <button
                  type="button"
                  disabled={batchBusy || selectedIds.length === 0}
                  onClick={() => void handleBatchApply(selectedIds)}
                  className="rounded-lg bg-indigo-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-40"
                >
                  {batchBusy
                    ? t("diff.applying")
                    : t("diff.apply_selected", { n: selectedIds.length })}
                </button>
                <button
                  type="button"
                  disabled={batchBusy || safePendingIds.length === 0}
                  onClick={() => void handleBatchApply(safePendingIds)}
                  className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white transition hover:bg-emerald-500 disabled:opacity-40"
                >
                  {t("diff.apply_all_safe", { n: safePendingIds.length })}
                </button>
              </div>
            )}
          </div>

          <div className="space-y-3">
            {proposals.map((prop) => {
              const isConflict =
                prop.status === "pending" && conflictSet.has(prop.relative_path);
              const checked = selectedIds.includes(prop.id);
              return (
                <div
                  key={prop.id}
                  className={`space-y-3 rounded-xl border p-4 ${
                    isConflict
                      ? "border-amber-500/50 bg-amber-950/15"
                      : "border-slate-800 bg-slate-950/60"
                  }`}
                >
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="flex items-start gap-2.5">
                      {prop.status === "pending" && (
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleSelect(prop.id)}
                          className="mt-1 h-4 w-4 rounded border-slate-600 bg-slate-900 accent-indigo-500"
                        />
                      )}
                      <div>
                        <div className="flex flex-wrap items-center gap-2">
                          <code
                            dir="ltr"
                            className="text-xs font-semibold text-white"
                          >
                            {prop.relative_path}
                          </code>
                          <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                            {prop.action}
                          </span>
                          {prop.agent_id && (
                            <code
                              dir="ltr"
                              className="rounded bg-indigo-500/15 px-1.5 py-0.5 text-[10px] text-indigo-300"
                            >
                              {prop.agent_id}
                            </code>
                          )}
                          {isConflict && (
                            <span className="rounded-full bg-amber-500/20 px-2 py-0.5 text-[10px] font-semibold text-amber-200 ring-1 ring-inset ring-amber-500/40">
                              {t("diff.conflict_badge")}
                            </span>
                          )}
                          <span
                            className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                              prop.status === "applied"
                                ? "bg-emerald-500/20 text-emerald-300"
                                : prop.status === "rejected"
                                  ? "bg-rose-500/20 text-rose-300"
                                  : "bg-slate-800 text-amber-200"
                            }`}
                          >
                            {t(`status.${prop.status}`)}
                          </span>
                        </div>
                        <p dir="auto" className="mt-1 text-xs text-slate-400">
                          {prop.summary}
                        </p>
                      </div>
                    </div>

                    {prop.status === "pending" && (
                      <div className="flex gap-2">
                        <button
                          type="button"
                          disabled={busyId === prop.id || batchBusy}
                          onClick={() => void handleSingleAction(prop, "reject")}
                          className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-slate-700 disabled:opacity-50"
                        >
                          {t("diff.reject")}
                        </button>
                        <button
                          type="button"
                          disabled={busyId === prop.id || batchBusy}
                          onClick={() => void handleSingleAction(prop, "apply")}
                          className="rounded-lg bg-emerald-600 px-3 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                        >
                          {t("diff.apply")}
                        </button>
                      </div>
                    )}
                  </div>
                  <DiffViewer diff={prop.unified_diff} />
                </div>
              );
            })}
          </div>
        </div>
      )}

      {/* Safe Allow-Listed Workspace Verification Toolbar */}
      {availableChecks.length > 0 && (
        <div
          className={`space-y-3 ${
            proposals.length > 0 ? "border-t border-slate-800 pt-4" : ""
          }`}
        >
          <div className="flex flex-wrap items-center justify-between gap-2">
            <div>
              <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                {t("diff.verify_title")}
              </h4>
              <p className="text-[11px] text-slate-500">{t("diff.verify_subtitle")}</p>
            </div>
            <div className="flex flex-wrap gap-2">
              {availableChecks.map((check) => {
                const running = runningCheckId === check.check_id;
                return (
                  <button
                    key={check.check_id}
                    type="button"
                    disabled={runningCheckId !== null}
                    onClick={() => void handleRunCheck(check.check_id)}
                    title={check.command_display}
                    className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 ring-1 ring-inset ring-slate-700 transition hover:bg-slate-700 disabled:opacity-50"
                  >
                    {running ? t("diff.running_check") : check.label}
                  </button>
                );
              })}
            </div>
          </div>

          {lastVerification && (
            <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-3 text-xs">
              <div className="flex flex-wrap items-center justify-between gap-2">
                <div className="flex items-center gap-2">
                  <code dir="ltr" className="font-mono text-indigo-300">
                    {lastVerification.command_display}
                  </code>
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-semibold ${
                      lastVerification.exit_code === 0
                        ? "bg-emerald-500/20 text-emerald-300"
                        : "bg-rose-500/20 text-rose-300"
                    }`}
                  >
                    {t("diff.exit_code")}: {lastVerification.exit_code}
                  </span>
                </div>
                <span dir="ltr" className="text-[11px] text-slate-500">
                  {lastVerification.duration_ms}ms
                </span>
              </div>
              {(lastVerification.stdout_excerpt || lastVerification.stderr_excerpt) ? (
                <div className="mt-2 space-y-2">
                  {lastVerification.stdout_excerpt && (
                    <pre
                      dir="ltr"
                      className="max-h-56 overflow-auto whitespace-pre-wrap rounded-lg bg-slate-900 p-2.5 font-mono text-[11px] text-slate-200"
                    >
                      {lastVerification.stdout_excerpt}
                    </pre>
                  )}
                  {lastVerification.stderr_excerpt && (
                    <pre
                      dir="ltr"
                      className="max-h-40 overflow-auto whitespace-pre-wrap rounded-lg bg-rose-950/40 p-2.5 font-mono text-[11px] text-rose-200"
                    >
                      {lastVerification.stderr_excerpt}
                    </pre>
                  )}
                </div>
              ) : (
                <p className="mt-2 text-[11px] text-slate-500">{t("diff.no_output")}</p>
              )}
            </div>
          )}
        </div>
      )}
    </div>
  );
}
