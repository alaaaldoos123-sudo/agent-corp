import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import {
  type AgentDefinition,
  type ExecutionStrategy,
  type MissionDetailRead,
  type MissionMode,
  type MissionSummaryRead,
  type WorkspaceRead,
  cancelMission,
  createMission,
  createWorkspace,
  deleteWorkspace,
  fetchMissionDetail,
  fetchMissions,
  fetchWorkspaceTree,
  fetchWorkspaces,
  followUpMission,
  getMissionStreamUrl,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import BatchDiffPanel from "./BatchDiffPanel";
import MarkdownView from "./MarkdownView";

interface VirtualOfficeTabProps {
  agents: AgentDefinition[];
}

const STATUS_STYLE: Record<string, string> = {
  queued: "bg-slate-800 text-slate-300 ring-slate-700",
  running: "bg-indigo-500/20 text-indigo-200 ring-indigo-500/40",
  completed: "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30",
  partial: "bg-amber-500/15 text-amber-200 ring-amber-500/30",
  failed: "bg-rose-500/15 text-rose-200 ring-rose-500/30",
  cancelled: "bg-slate-800 text-slate-400 ring-slate-700",
};

const ORCH_PHASES = ["planning", "running_specialists", "synthesizing", "done"] as const;

export default function VirtualOfficeTab({ agents }: VirtualOfficeTabProps) {
  const { t } = useI18n();
  const [workspaces, setWorkspaces] = useState<WorkspaceRead[]>([]);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string>("");
  const [treePreview, setTreePreview] = useState<string | null>(null);
  const [showWsModal, setShowWsModal] = useState(false);
  const [wsName, setWsName] = useState("");
  const [wsPath, setWsPath] = useState("");
  const [wsDesc, setWsDesc] = useState("");
  const [creatingWs, setCreatingWs] = useState(false);

  const [strategy, setStrategy] = useState<ExecutionStrategy>("orchestrated");
  const [prompt, setPrompt] = useState("");
  const [selectedAgentIds, setSelectedAgentIds] = useState<string[]>([]);
  const [mode, setMode] = useState<MissionMode>("read_only");
  const [launching, setLaunching] = useState(false);

  const [missions, setMissions] = useState<MissionSummaryRead[]>([]);
  const [activeMissionId, setActiveMissionId] = useState<string | null>(null);
  const [activeMission, setActiveMission] = useState<MissionDetailRead | null>(null);
  const [selectedRunId, setSelectedRunId] = useState<string | null>(null);
  const [streamState, setStreamState] = useState<"idle" | "live" | "polling">("idle");

  const [followUpPrompt, setFollowUpPrompt] = useState("");
  const [sendingFollowUp, setSendingFollowUp] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sseRef = useRef<EventSource | null>(null);

  const refreshWorkspacesAndMissions = useCallback(async () => {
    try {
      const [wsList, missionList] = await Promise.all([
        fetchWorkspaces(),
        fetchMissions(),
      ]);
      setWorkspaces(wsList);
      setSelectedWorkspaceId((curr) =>
        curr && wsList.some((w) => w.id === curr) ? curr : wsList[0]?.id ?? ""
      );
      setMissions(missionList);
      setActiveMissionId((curr) => curr ?? missionList[0]?.id ?? null);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading workspace data.");
    }
  }, []);

  useEffect(() => {
    void refreshWorkspacesAndMissions();
  }, [refreshWorkspacesAndMissions]);

  const loadMissionDetail = useCallback(async (missionId: string) => {
    try {
      const detail = await fetchMissionDetail(missionId);
      setActiveMission(detail);
      setSelectedRunId((curr) =>
        curr && detail.runs.some((r) => r.id === curr)
          ? curr
          : detail.runs[0]?.id ?? null
      );
      return detail;
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading mission details.");
      return null;
    }
  }, []);

  useEffect(() => {
    if (!activeMissionId) {
      setActiveMission(null);
      setStreamState("idle");
      return;
    }
    void loadMissionDetail(activeMissionId);
  }, [activeMissionId, loadMissionDetail]);

  const isActiveMissionRunning = Boolean(
    activeMission && ["queued", "running"].includes(activeMission.status)
  );

  // Real-time SSE subscription while a mission is active, with automatic polling fallback.
  useEffect(() => {
    if (sseRef.current) {
      sseRef.current.close();
      sseRef.current = null;
    }
    if (!activeMissionId || !isActiveMissionRunning) {
      setStreamState("idle");
      return;
    }

    let fallbackTimer: number | null = null;
    let closed = false;

    const startPollingFallback = () => {
      if (closed || fallbackTimer !== null) return;
      setStreamState("polling");
      fallbackTimer = window.setInterval(async () => {
        const detail = await loadMissionDetail(activeMissionId);
        const list = await fetchMissions();
        setMissions(list);
        if (detail && !["queued", "running"].includes(detail.status)) {
          if (fallbackTimer !== null) window.clearInterval(fallbackTimer);
          fallbackTimer = null;
          setStreamState("idle");
        }
      }, 1500);
    };

    if (typeof EventSource === "undefined") {
      startPollingFallback();
      return () => {
        closed = true;
        if (fallbackTimer !== null) window.clearInterval(fallbackTimer);
      };
    }

    const source = new EventSource(getMissionStreamUrl(activeMissionId));
    sseRef.current = source;
    setStreamState("live");

    const syncFromServer = async () => {
      const detail = await loadMissionDetail(activeMissionId);
      const list = await fetchMissions();
      setMissions(list);
      if (detail && !["queued", "running"].includes(detail.status)) {
        source.close();
        sseRef.current = null;
        setStreamState("idle");
      }
    };

    const eventNames = [
      "snapshot",
      "mission_status",
      "plan_ready",
      "run_started",
      "run_finished",
      "step_created",
      "proposal_created",
      "proposal_updated",
      "executive_summary_ready",
    ];
    for (const ev of eventNames) {
      source.addEventListener(ev, () => {
        void syncFromServer();
      });
    }

    source.onerror = () => {
      source.close();
      sseRef.current = null;
      startPollingFallback();
    };

    return () => {
      closed = true;
      source.close();
      sseRef.current = null;
      if (fallbackTimer !== null) window.clearInterval(fallbackTimer);
    };
  }, [activeMissionId, isActiveMissionRunning, loadMissionDetail]);

  const toggleAgent = (slug: string) => {
    setSelectedAgentIds((prev) =>
      prev.includes(slug) ? prev.filter((id) => id !== slug) : [...prev, slug]
    );
  };

  const handleCreateWorkspace = async (event: FormEvent) => {
    event.preventDefault();
    setCreatingWs(true);
    setError(null);
    try {
      const created = await createWorkspace({
        name: wsName.trim(),
        root_path: wsPath.trim(),
        description: wsDesc.trim() || null,
      });
      setWsName("");
      setWsPath("");
      setWsDesc("");
      setShowWsModal(false);
      await refreshWorkspacesAndMissions();
      setSelectedWorkspaceId(created.id);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed adding workspace.");
    } finally {
      setCreatingWs(false);
    }
  };

  const handlePreviewTree = async () => {
    if (!selectedWorkspaceId) return;
    setError(null);
    try {
      const res = await fetchWorkspaceTree(selectedWorkspaceId);
      setTreePreview(res.tree);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed reading workspace tree.");
    }
  };

  const handleRemoveWorkspace = async () => {
    if (!selectedWorkspaceId) return;
    setError(null);
    try {
      await deleteWorkspace(selectedWorkspaceId);
      setTreePreview(null);
      await refreshWorkspacesAndMissions();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed removing workspace.");
    }
  };

  const canLaunch =
    Boolean(selectedWorkspaceId) &&
    prompt.trim().length > 0 &&
    (strategy === "orchestrated" || selectedAgentIds.length > 0);

  const handleLaunch = async () => {
    if (!canLaunch) return;
    setLaunching(true);
    setError(null);
    try {
      const mission = await createMission({
        workspace_id: selectedWorkspaceId,
        prompt: prompt.trim(),
        agent_ids: selectedAgentIds,
        mode,
        execution_strategy: strategy,
      });
      setActiveMissionId(mission.id);
      setActiveMission(mission);
      setSelectedRunId(mission.runs[0]?.id ?? null);
      setMissions(await fetchMissions());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed launching mission.");
    } finally {
      setLaunching(false);
    }
  };

  const handleCancel = async () => {
    if (!activeMissionId) return;
    setError(null);
    try {
      const updated = await cancelMission(activeMissionId);
      setActiveMission(updated);
      setMissions(await fetchMissions());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed cancelling mission.");
    }
  };

  const handleFollowUp = async (event: FormEvent) => {
    event.preventDefault();
    if (!activeMissionId || !followUpPrompt.trim()) return;
    setSendingFollowUp(true);
    setError(null);
    try {
      const next = await followUpMission(activeMissionId, {
        prompt: followUpPrompt.trim(),
      });
      setFollowUpPrompt("");
      setActiveMissionId(next.id);
      setActiveMission(next);
      setSelectedRunId(next.runs[0]?.id ?? null);
      setMissions(await fetchMissions());
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed sending follow-up.");
    } finally {
      setSendingFollowUp(false);
    }
  };

  const selectedRun =
    activeMission?.runs.find((r) => r.id === selectedRunId) ??
    activeMission?.runs[0] ??
    null;

  const displayedAgents =
    strategy === "orchestrated"
      ? agents.filter((a) => a.slug !== "planner")
      : agents;

  const currentPhaseIdx = activeMission?.orchestration_phase
    ? ORCH_PHASES.indexOf(activeMission.orchestration_phase)
    : -1;

  return (
    <div className="space-y-6">
      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-xs text-rose-200"
        >
          <span dir="auto">{error}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-rose-300 hover:text-white"
          >
            {t("office.dismiss")}
          </button>
        </div>
      )}

      {/* Workspace Bar */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              {t("office.project_folder")}
            </span>
            {workspaces.length === 0 ? (
              <span className="text-xs text-slate-500">{t("office.no_workspace")}</span>
            ) : (
              <select
                dir="ltr"
                value={selectedWorkspaceId}
                onChange={(e) => {
                  setSelectedWorkspaceId(e.target.value);
                  setTreePreview(null);
                }}
                className="max-w-md flex-1 rounded-lg border border-slate-700 bg-slate-950 px-3 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
              >
                {workspaces.map((ws) => (
                  <option key={ws.id} value={ws.id}>
                    {ws.name} — {ws.root_path} {ws.exists ? "" : "(missing)"}
                  </option>
                ))}
              </select>
            )}
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {selectedWorkspaceId && (
              <>
                <button
                  type="button"
                  onClick={() => void handlePreviewTree()}
                  className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  {treePreview ? t("office.refresh_files") : t("office.preview_files")}
                </button>
                <button
                  type="button"
                  onClick={() => void handleRemoveWorkspace()}
                  className="rounded-lg bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
                >
                  {t("office.remove")}
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setShowWsModal(true)}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
            >
              {t("office.add_folder")}
            </button>
          </div>
        </div>

        {treePreview && (
          <pre
            dir="ltr"
            className="mt-3 max-h-48 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300"
          >
            {treePreview}
          </pre>
        )}
      </section>

      {/* Mission Launcher */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div className="max-w-2xl">
            <h2 className="text-lg font-semibold text-white">{t("office.launch_title")}</h2>
            <p className="mt-0.5 text-sm text-slate-400">
              {strategy === "orchestrated"
                ? t("office.launch_subtitle_orchestrated")
                : t("office.launch_subtitle_direct")}
            </p>
          </div>

          <div className="flex flex-wrap items-center gap-2">
            {/* Execution Strategy Toggle */}
            <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-inset ring-slate-800">
              <button
                type="button"
                onClick={() => {
                  setStrategy("orchestrated");
                  setSelectedAgentIds((prev) => prev.filter((id) => id !== "planner"));
                }}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  strategy === "orchestrated"
                    ? "bg-violet-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {t("office.strategy_orchestrated")}
              </button>
              <button
                type="button"
                onClick={() => {
                  setStrategy("direct_parallel");
                  setSelectedAgentIds((prev) => (prev.length ? prev : ["code_reviewer"]));
                }}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  strategy === "direct_parallel"
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {t("office.strategy_direct")}
              </button>
            </div>

            {/* File Write Mode Toggle */}
            <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-inset ring-slate-800">
              <button
                type="button"
                onClick={() => setMode("read_only")}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  mode === "read_only"
                    ? "bg-indigo-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {t("office.mode_read_only")}
              </button>
              <button
                type="button"
                onClick={() => setMode("safe_review")}
                className={`rounded-md px-3 py-1.5 text-xs font-medium transition ${
                  mode === "safe_review"
                    ? "bg-emerald-600 text-white"
                    : "text-slate-400 hover:text-white"
                }`}
              >
                {t("office.mode_safe_review")}
              </button>
            </div>
          </div>
        </div>

        {strategy === "orchestrated" && (
          <p className="mt-4 text-xs text-slate-400">{t("office.specialists_optional")}</p>
        )}

        <div
          className={`mt-3 grid grid-cols-1 gap-2.5 sm:grid-cols-2 ${
            displayedAgents.length >= 5 ? "lg:grid-cols-5" : "lg:grid-cols-4"
          }`}
        >
          {displayedAgents.map((agent) => {
            const active = selectedAgentIds.includes(agent.slug);
            return (
              <button
                key={agent.slug}
                type="button"
                onClick={() => toggleAgent(agent.slug)}
                className={`rounded-xl border p-3 text-start transition ${
                  active
                    ? "border-indigo-500/60 bg-indigo-500/15"
                    : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                }`}
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="text-xs font-semibold text-white">{agent.name}</span>
                  <span
                    className={`h-2 w-2 rounded-full ${
                      active ? "bg-indigo-400" : "bg-slate-700"
                    }`}
                  />
                </div>
                <p className="mt-0.5 truncate text-[11px] text-slate-400">
                  {agent.role_title}
                </p>
                <div className="mt-1.5 flex flex-wrap gap-1">
                  <code
                    dir="ltr"
                    className="inline-block rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-indigo-300"
                  >
                    {agent.target_pool_name}
                  </code>
                  {agent.model_override && (
                    <code
                      dir="ltr"
                      className="inline-block rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-emerald-300"
                    >
                      {agent.model_override}
                    </code>
                  )}
                  {agent.effort_override && (
                    <code
                      dir="ltr"
                      className="inline-block rounded bg-violet-500/20 px-1.5 py-0.5 text-[10px] text-violet-200"
                    >
                      {agent.effort_override}
                    </code>
                  )}
                </div>
              </button>
            );
          })}
        </div>

        <textarea
          rows={3}
          dir="auto"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder={
            strategy === "orchestrated"
              ? t("office.prompt_placeholder_orchestrated")
              : t("office.prompt_placeholder_direct")
          }
          className="mt-4 w-full rounded-xl border border-slate-700 bg-slate-950 px-4 py-3 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
        />

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-slate-400">
            {mode === "safe_review"
              ? t("office.mode_desc_safe")
              : t("office.mode_desc_readonly")}
          </p>
          <button
            type="button"
            disabled={launching || !canLaunch}
            onClick={() => void handleLaunch()}
            className={`rounded-lg px-5 py-2.5 text-xs font-semibold text-white transition disabled:opacity-50 ${
              strategy === "orchestrated"
                ? "bg-violet-600 hover:bg-violet-500"
                : "bg-indigo-600 hover:bg-indigo-500"
            }`}
          >
            {launching
              ? t("office.launching")
              : strategy === "orchestrated"
                ? t("office.launch_orchestrated")
                : selectedAgentIds.length > 1
                  ? t("office.launch_direct_multi", { n: selectedAgentIds.length })
                  : t("office.launch_direct_single")}
          </button>
        </div>
      </section>

      {/* Live Mission Monitor */}
      {missions.length > 0 && (
        <section className="grid grid-cols-1 gap-6 lg:grid-cols-4">
          <aside className="space-y-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              {t("office.recent_missions")}
            </h3>
            <ul className="space-y-2">
              {missions.map((m) => (
                <li key={m.id}>
                  <button
                    type="button"
                    onClick={() => setActiveMissionId(m.id)}
                    className={`w-full rounded-xl border p-3 text-start text-xs transition ${
                      activeMissionId === m.id
                        ? "border-indigo-500/50 bg-indigo-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex flex-wrap items-center justify-between gap-1.5">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium ring-1 ring-inset ${
                          STATUS_STYLE[m.status] ?? STATUS_STYLE.queued
                        }`}
                      >
                        {t(`status.${m.status}`)}
                      </span>
                      <span dir="ltr" className="text-[10px] text-slate-500">
                        {m.iteration_number > 1 ? `#${m.iteration_number} · ` : ""}
                        {m.completed_runs}/{m.run_count}
                      </span>
                    </div>
                    <p dir="auto" className="mt-1.5 line-clamp-2 text-slate-200">
                      {m.prompt}
                    </p>
                    <div className="mt-1 flex flex-wrap items-center gap-2 text-[10px]">
                      {m.execution_strategy === "orchestrated" && (
                        <span className="text-violet-300">Auto</span>
                      )}
                      {m.pending_proposals > 0 && (
                        <span className="font-medium text-amber-300">
                          {t("office.pending_diffs", { n: m.pending_proposals })}
                        </span>
                      )}
                    </div>
                  </button>
                </li>
              ))}
            </ul>
          </aside>

          <div className="space-y-5 lg:col-span-3">
            {activeMission && (
              <>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
                  {/* Iteration Thread Breadcrumbs */}
                  {activeMission.thread_missions.length > 1 && (
                    <div className="mb-3 flex flex-wrap items-center gap-1.5 border-b border-slate-800 pb-3 text-[11px]">
                      <span className="me-1 font-semibold uppercase tracking-wider text-slate-500">
                        {t("office.thread")}:
                      </span>
                      {activeMission.thread_missions.map((node, idx) => (
                        <span key={node.id} className="inline-flex items-center gap-1.5">
                          {idx > 0 && <span className="text-slate-600">→</span>}
                          <button
                            type="button"
                            onClick={() => setActiveMissionId(node.id)}
                            className={`rounded-md px-2 py-0.5 font-medium transition ${
                              node.id === activeMission.id
                                ? "bg-indigo-600 text-white"
                                : "bg-slate-800 text-slate-300 hover:bg-slate-700"
                            }`}
                          >
                            {t("office.iteration")} #{node.iteration_number}
                          </button>
                        </span>
                      ))}
                    </div>
                  )}

                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
                            STATUS_STYLE[activeMission.status] ?? STATUS_STYLE.queued
                          }`}
                        >
                          {t(`status.${activeMission.status}`)}
                        </span>
                        {activeMission.execution_strategy === "orchestrated" && (
                          <span className="rounded-full bg-violet-500/20 px-2.5 py-0.5 text-[11px] font-medium text-violet-200 ring-1 ring-inset ring-violet-500/40">
                            {t("office.strategy_orchestrated")}
                          </span>
                        )}
                        <code
                          dir="ltr"
                          className="rounded bg-slate-950 px-2 py-0.5 text-[11px] text-slate-300"
                        >
                          {activeMission.mode}
                        </code>
                        {streamState === "live" && (
                          <span className="inline-flex items-center gap-1.5 rounded-full bg-emerald-500/15 px-2.5 py-0.5 text-[11px] font-medium text-emerald-300 ring-1 ring-inset ring-emerald-500/30">
                            <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-400" />
                            {t("office.live_stream")}
                          </span>
                        )}
                        {streamState === "polling" && (
                          <span className="rounded-full bg-amber-500/15 px-2.5 py-0.5 text-[11px] font-medium text-amber-200">
                            {t("office.polling_fallback")}
                          </span>
                        )}
                      </div>
                      <p dir="auto" className="mt-2 text-sm text-white">
                        {activeMission.prompt}
                      </p>
                    </div>
                    {isActiveMissionRunning && (
                      <button
                        type="button"
                        onClick={() => void handleCancel()}
                        className="rounded-lg bg-rose-500/20 px-3.5 py-1.5 text-xs font-semibold text-rose-200 ring-1 ring-inset ring-rose-500/40 hover:bg-rose-500/30"
                      >
                        {t("office.cancel_mission")}
                      </button>
                    )}
                  </div>

                  {/* Orchestration Phase Progress Stepper */}
                  {activeMission.execution_strategy === "orchestrated" && (
                    <div className="mt-4 flex flex-wrap items-center gap-2 border-t border-slate-800 pt-4">
                      {ORCH_PHASES.map((phase, idx) => {
                        const isDone =
                          currentPhaseIdx > idx ||
                          activeMission.orchestration_phase === "done";
                        const isCurrent =
                          activeMission.orchestration_phase === phase &&
                          phase !== "done";
                        return (
                          <div key={phase} className="flex items-center gap-2">
                            {idx > 0 && <span className="text-slate-700">→</span>}
                            <span
                              className={`rounded-full px-2.5 py-1 text-[11px] font-medium ring-1 ring-inset ${
                                isCurrent
                                  ? "animate-pulse bg-violet-500/25 text-violet-100 ring-violet-400/60"
                                  : isDone
                                    ? "bg-emerald-500/15 text-emerald-300 ring-emerald-500/30"
                                    : "bg-slate-950 text-slate-500 ring-slate-800"
                              }`}
                            >
                              {t(`office.phase_${phase}`)}
                            </span>
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {/* Per-Employee Run Tabs */}
                  <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-800 pt-4">
                    {activeMission.runs.map((run) => {
                      const active = selectedRun?.id === run.id;
                      return (
                        <button
                          key={run.id}
                          type="button"
                          onClick={() => setSelectedRunId(run.id)}
                          className={`flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition ${
                            active
                              ? "bg-indigo-500/20 text-white ring-indigo-500/50"
                              : "bg-slate-950 text-slate-300 ring-slate-800 hover:bg-slate-800"
                          }`}
                        >
                          <span dir="ltr">{run.agent_id}</span>
                          {activeMission.execution_strategy === "orchestrated" && (
                            <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[9px] text-slate-300">
                              {t(`stage.${run.role_stage}`)}
                            </span>
                          )}
                          <span
                            className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                              STATUS_STYLE[run.status] ?? STATUS_STYLE.queued
                            }`}
                          >
                            {t(`status.${run.status}`)}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {/* Executive Summary Card */}
                {activeMission.executive_summary && (
                  <div className="rounded-2xl border border-violet-500/40 bg-violet-950/20 p-5">
                    <h4 className="mb-3 text-xs font-semibold uppercase tracking-wider text-violet-300">
                      {t("office.exec_summary")}
                    </h4>
                    <MarkdownView content={activeMission.executive_summary} />
                  </div>
                )}

                {/* Delegation Plan Breakdown */}
                {activeMission.delegation_plan && (
                  <div className="rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
                    <div className="flex flex-wrap items-center gap-2">
                      <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-300">
                        {t("office.delegation_plan")}
                      </h4>
                      {activeMission.delegation_plan.used_fallback && (
                        <span className="rounded-full bg-amber-500/15 px-2 py-0.5 text-[10px] font-medium text-amber-200">
                          {t("office.fallback_badge")}
                        </span>
                      )}
                    </div>
                    {activeMission.delegation_plan.overview && (
                      <div className="mt-2">
                        <MarkdownView
                          content={activeMission.delegation_plan.overview}
                          className="text-xs text-slate-300"
                        />
                      </div>
                    )}
                    <div className="mt-3 grid grid-cols-1 gap-3 md:grid-cols-2">
                      {activeMission.delegation_plan.tasks.map((task, idx) => (
                        <div
                          key={`${task.agent_id}-${idx}`}
                          className="rounded-xl border border-slate-800 bg-slate-950/70 p-3 text-xs"
                        >
                          <div className="flex items-center justify-between gap-2">
                            <span dir="auto" className="font-semibold text-white">
                              {task.title}
                            </span>
                            <code
                              dir="ltr"
                              className="rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-indigo-300"
                            >
                              {task.agent_id}
                            </code>
                          </div>
                          <p dir="auto" className="mt-1.5 text-slate-400">
                            {task.task_prompt}
                          </p>
                          {task.focus_files.length > 0 && (
                            <p className="mt-2 text-[10px] text-slate-500">
                              {t("office.focus_files")}:{" "}
                              <code dir="ltr" className="text-emerald-300">
                                {task.focus_files.join(", ")}
                              </code>
                            </p>
                          )}
                        </div>
                      ))}
                    </div>
                  </div>
                )}

                {/* Unified Batch Diff Review & Workspace Verification */}
                <BatchDiffPanel
                  missionId={activeMission.id}
                  workspaceId={activeMission.workspace_id}
                  proposals={activeMission.proposals}
                  conflictingPaths={activeMission.conflicting_paths}
                  onUpdated={async () => {
                    await loadMissionDetail(activeMission.id);
                    setMissions(await fetchMissions());
                  }}
                  onError={setError}
                />

                {/* Selected Run Detail */}
                {selectedRun && (
                  <div className="space-y-5 rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
                    <div className="flex flex-wrap gap-x-6 gap-y-2 text-xs text-slate-400">
                      <span>
                        {t("office.pool")}:{" "}
                        <code dir="ltr" className="text-indigo-300">
                          {selectedRun.pool_name}
                        </code>
                      </span>
                      <span>
                        {t("office.steps")}:{" "}
                        <strong className="text-white">{selectedRun.total_steps}</strong>
                      </span>
                      <span>
                        {t("office.latency")}:{" "}
                        <strong dir="ltr" className="text-white">
                          {selectedRun.total_latency_ms}ms
                        </strong>
                      </span>
                      {selectedRun.accounts_used.length > 0 && (
                        <span>
                          {t("office.accounts")}:{" "}
                          <strong dir="ltr" className="text-emerald-300">
                            {selectedRun.accounts_used.join(", ")}
                          </strong>
                        </span>
                      )}
                    </div>

                    {selectedRun.assigned_task && (
                      <div className="rounded-xl border border-slate-800 bg-slate-950/60 p-3 text-xs">
                        <p className="font-semibold uppercase tracking-wider text-slate-500">
                          {t("office.assigned_task")}
                        </p>
                        <p dir="auto" className="mt-1 text-slate-200">
                          {selectedRun.assigned_task}
                        </p>
                      </div>
                    )}

                    {selectedRun.error_message && (
                      <div
                        dir="auto"
                        className="rounded-xl border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200"
                      >
                        {selectedRun.error_message}
                      </div>
                    )}

                    {selectedRun.final_output && (
                      <div className="space-y-2">
                        <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                          {t("office.final_output")}
                        </h4>
                        <div className="rounded-xl border border-slate-800 bg-slate-950/80 p-4">
                          <MarkdownView content={selectedRun.final_output} />
                        </div>
                      </div>
                    )}

                    <div className="space-y-2">
                      <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                        {t("office.step_timeline")} ({selectedRun.steps.length})
                      </h4>
                      <div className="space-y-2">
                        {selectedRun.steps.map((step) => (
                          <details
                            key={step.id}
                            className="rounded-xl border border-slate-800 bg-slate-950/60"
                          >
                            <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs">
                              <span className="flex items-center gap-2">
                                <span dir="ltr" className="font-mono text-slate-500">
                                  #{step.step_number}
                                </span>
                                <span dir="ltr" className="font-semibold text-indigo-300">
                                  {step.kind}
                                </span>
                                {step.tool_name && (
                                  <code
                                    dir="ltr"
                                    className="rounded bg-slate-900 px-1.5 py-0.5 text-[11px] text-emerald-300"
                                  >
                                    {step.tool_name}
                                  </code>
                                )}
                              </span>
                              <span dir="ltr" className="text-[11px] text-slate-500">
                                {step.account_label ? `${step.account_label} · ` : ""}
                                {step.latency_ms > 0 ? `${step.latency_ms}ms` : ""}
                              </span>
                            </summary>
                            <div className="border-t border-slate-800 p-3 text-xs">
                              {step.tool_args_json && (
                                <pre
                                  dir="ltr"
                                  className="mb-2 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-300"
                                >
                                  args: {step.tool_args_json}
                                </pre>
                              )}
                              <pre
                                dir="auto"
                                className="max-h-60 overflow-auto whitespace-pre-wrap font-mono text-[11px] text-slate-300"
                              >
                                {step.content}
                              </pre>
                            </div>
                          </details>
                        ))}
                      </div>
                    </div>
                  </div>
                )}

                {/* Follow-up Reply Bar */}
                {!isActiveMissionRunning && (
                  <form
                    onSubmit={(e) => void handleFollowUp(e)}
                    className="rounded-2xl border border-slate-800 bg-slate-900/75 p-4"
                  >
                    <label className="block text-xs font-semibold uppercase tracking-wider text-slate-400">
                      {t("office.followup_title")}
                    </label>
                    <div className="mt-2 flex flex-wrap gap-2">
                      <input
                        type="text"
                        dir="auto"
                        value={followUpPrompt}
                        onChange={(e) => setFollowUpPrompt(e.target.value)}
                        placeholder={t("office.followup_placeholder")}
                        className="min-w-0 flex-1 rounded-xl border border-slate-700 bg-slate-950 px-3.5 py-2.5 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                      />
                      <button
                        type="submit"
                        disabled={sendingFollowUp || !followUpPrompt.trim()}
                        className="rounded-xl bg-indigo-600 px-5 py-2.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
                      >
                        {sendingFollowUp
                          ? t("office.followup_sending")
                          : t("office.followup_send")}
                      </button>
                    </div>
                  </form>
                )}
              </>
            )}
          </div>
        </section>
      )}

      {/* Add Workspace Modal */}
      {showWsModal && (
        <div
          role="dialog"
          aria-modal="true"
          aria-labelledby="add-ws-title"
          className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="w-full max-w-md rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <div className="flex items-center justify-between border-b border-slate-800 pb-4">
              <h3 id="add-ws-title" className="text-base font-semibold text-white">
                {t("office.modal_add_ws_title")}
              </h3>
              <button
                type="button"
                onClick={() => setShowWsModal(false)}
                className="text-xs text-slate-400 hover:text-white"
              >
                {t("office.modal_close")}
              </button>
            </div>
            <form onSubmit={(e) => void handleCreateWorkspace(e)} className="mt-4 space-y-4">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">
                  {t("office.modal_project_name")}
                </span>
                <input
                  type="text"
                  required
                  dir="auto"
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                  placeholder="agent-corp"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">
                  {t("office.modal_wsl_path")}
                </span>
                <input
                  type="text"
                  required
                  dir="ltr"
                  value={wsPath}
                  onChange={(e) => setWsPath(e.target.value)}
                  placeholder="/home/alaa/projects/agent-corp"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">
                  {t("office.modal_desc")}
                </span>
                <input
                  type="text"
                  dir="auto"
                  value={wsDesc}
                  onChange={(e) => setWsDesc(e.target.value)}
                  placeholder="Main repository"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setShowWsModal(false)}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  {t("office.modal_cancel")}
                </button>
                <button
                  type="submit"
                  disabled={creatingWs}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {creatingWs ? t("office.modal_validating") : t("office.modal_add_btn")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
