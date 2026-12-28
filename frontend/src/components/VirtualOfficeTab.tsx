import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  type AgentDefinition,
  type FileChangeProposalRead,
  type MissionDetailRead,
  type MissionMode,
  type MissionSummaryRead,
  type WorkspaceRead,
  applyProposal,
  cancelMission,
  createMission,
  createWorkspace,
  deleteWorkspace,
  fetchMissionDetail,
  fetchMissions,
  fetchWorkspaceTree,
  fetchWorkspaces,
  rejectProposal,
} from "../lib/api";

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

function DiffViewer({ diff }: { diff: string }) {
  const lines = diff.split("\n");
  return (
    <pre className="max-h-80 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] leading-relaxed">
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

export default function VirtualOfficeTab({ agents }: VirtualOfficeTabProps) {
  const [workspaces, setWorkspaces] = useState<WorkspaceRead[]>([]);
  const [selectedWorkspaceId, setSelectedWorkspaceId] = useState<string>("");
  const [treePreview, setTreePreview] = useState<string | null>(null);
  const [showWsModal, setShowWsModal] = useState(false);
  const [wsName, setWsName] = useState("");
  const [wsPath, setWsPath] = useState("");
  const [wsDesc, setWsDesc] = useState("");
  const [creatingWs, setCreatingWs] = useState(false);

  const [prompt, setPrompt] = useState("");
  const [selectedAgentIds, setSelectedAgentIds] = useState<string[]>(["code_reviewer"]);
  const [mode, setMode] = useState<MissionMode>("read_only");
  const [launching, setLaunching] = useState(false);

  const [missions, setMissions] = useState<MissionSummaryRead[]>([]);
  const [activeMissionId, setActiveMissionId] = useState<string | null>(null);
  const [activeMission, setActiveMission] = useState<MissionDetailRead | null>(null);
  const [selectedRunAgent, setSelectedRunAgent] = useState<string | null>(null);
  const [busyProposalId, setBusyProposalId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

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
      setSelectedRunAgent((curr) =>
        curr && detail.runs.some((r) => r.agent_id === curr)
          ? curr
          : detail.runs[0]?.agent_id ?? null
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed loading mission details.");
    }
  }, []);

  useEffect(() => {
    if (!activeMissionId) {
      setActiveMission(null);
      return;
    }
    void loadMissionDetail(activeMissionId);
  }, [activeMissionId, loadMissionDetail]);

  // Poll active mission every 1.2s while queued or running.
  useEffect(() => {
    if (
      !activeMissionId ||
      !activeMission ||
      !["queued", "running"].includes(activeMission.status)
    ) {
      return;
    }
    const timer = window.setInterval(async () => {
      await loadMissionDetail(activeMissionId);
      const list = await fetchMissions();
      setMissions(list);
    }, 1200);
    return () => window.clearInterval(timer);
  }, [activeMissionId, activeMission, loadMissionDetail]);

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

  const handleLaunch = async () => {
    if (!selectedWorkspaceId || !prompt.trim() || selectedAgentIds.length === 0) return;
    setLaunching(true);
    setError(null);
    try {
      const mission = await createMission({
        workspace_id: selectedWorkspaceId,
        prompt: prompt.trim(),
        agent_ids: selectedAgentIds,
        mode,
      });
      setActiveMissionId(mission.id);
      setActiveMission(mission);
      setSelectedRunAgent(mission.runs[0]?.agent_id ?? null);
      const list = await fetchMissions();
      setMissions(list);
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

  const handleProposalAction = async (
    proposal: FileChangeProposalRead,
    action: "apply" | "reject"
  ) => {
    setBusyProposalId(proposal.id);
    setError(null);
    try {
      if (action === "apply") {
        await applyProposal(proposal.id);
      } else {
        await rejectProposal(proposal.id);
      }
      if (activeMissionId) {
        await loadMissionDetail(activeMissionId);
      }
      setMissions(await fetchMissions());
    } catch (err) {
      setError(err instanceof Error ? err.message : `Failed to ${action} proposal.`);
    } finally {
      setBusyProposalId(null);
    }
  };

  const selectedRun =
    activeMission?.runs.find((r) => r.agent_id === selectedRunAgent) ??
    activeMission?.runs[0] ??
    null;

  return (
    <div className="space-y-6">
      {error && (
        <div
          role="alert"
          className="flex items-center justify-between gap-4 rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-xs text-rose-200"
        >
          <span>{error}</span>
          <button
            type="button"
            onClick={() => setError(null)}
            className="text-rose-300 hover:text-white"
          >
            Dismiss
          </button>
        </div>
      )}

      {/* Workspace Bar */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div className="flex flex-wrap items-center justify-between gap-3">
          <div className="flex min-w-0 flex-1 flex-wrap items-center gap-3">
            <span className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Project Folder
            </span>
            {workspaces.length === 0 ? (
              <span className="text-xs text-slate-500">
                No project registered yet. Add a local WSL folder to begin.
              </span>
            ) : (
              <select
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
                  {treePreview ? "Refresh Files" : "Preview Files"}
                </button>
                <button
                  type="button"
                  onClick={() => void handleRemoveWorkspace()}
                  className="rounded-lg bg-rose-500/15 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-rose-500/25"
                >
                  Remove
                </button>
              </>
            )}
            <button
              type="button"
              onClick={() => setShowWsModal(true)}
              className="rounded-lg bg-indigo-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-indigo-500"
            >
              + Add Project Folder
            </button>
          </div>
        </div>

        {treePreview && (
          <pre className="mt-3 max-h-48 overflow-auto rounded-xl border border-slate-800 bg-slate-950 p-3 font-mono text-[11px] text-slate-300">
            {treePreview}
          </pre>
        )}
      </section>

      {/* Mission Launcher */}
      <section className="rounded-2xl border border-slate-800 bg-slate-900/75 p-6">
        <div className="flex flex-wrap items-start justify-between gap-4">
          <div>
            <h2 className="text-lg font-semibold text-white">Launch Team Mission</h2>
            <p className="mt-0.5 text-sm text-slate-400">
              Select 1 employee or multiple employees to run in parallel using their bound
              Account Pools.
            </p>
          </div>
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
              Read-Only Audit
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
              Safe Review (Propose Diffs)
            </button>
          </div>
        </div>

        <div className="mt-4 grid grid-cols-1 gap-2.5 sm:grid-cols-2 lg:grid-cols-5">
          {agents.map((agent) => {
            const active = selectedAgentIds.includes(agent.slug);
            return (
              <button
                key={agent.slug}
                type="button"
                onClick={() => toggleAgent(agent.slug)}
                className={`rounded-xl border p-3 text-left transition ${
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
                <code className="mt-1.5 inline-block rounded bg-slate-900 px-1.5 py-0.5 text-[10px] text-indigo-300">
                  {agent.target_pool_name}
                </code>
              </button>
            );
          })}
        </div>

        <textarea
          rows={3}
          dir="auto"
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          placeholder="What should the team inspect, review, design, or propose?"
          className="mt-4 w-full rounded-xl border border-slate-700 bg-slate-950 px-4 py-3 text-sm text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
        />

        <div className="mt-4 flex flex-wrap items-center justify-between gap-3">
          <p className="text-xs text-slate-400">
            {mode === "safe_review"
              ? "Safe Review: file edits are staged as diffs — nothing writes to disk until you approve."
              : "Read-Only Audit: agents can inspect and search files, but cannot propose writes."}
          </p>
          <button
            type="button"
            disabled={
              launching ||
              !selectedWorkspaceId ||
              !prompt.trim() ||
              selectedAgentIds.length === 0
            }
            onClick={() => void handleLaunch()}
            className="rounded-lg bg-indigo-600 px-5 py-2.5 text-xs font-semibold text-white transition hover:bg-indigo-500 disabled:opacity-50"
          >
            {launching
              ? "Launching…"
              : selectedAgentIds.length > 1
                ? `Launch ${selectedAgentIds.length} Agents in Parallel`
                : "Launch Mission"}
          </button>
        </div>
      </section>

      {/* Live Mission Monitor */}
      {missions.length > 0 && (
        <section className="grid grid-cols-1 gap-6 lg:grid-cols-4">
          <aside className="space-y-2 rounded-2xl border border-slate-800 bg-slate-900/60 p-4">
            <h3 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
              Recent Missions
            </h3>
            <ul className="space-y-2">
              {missions.map((m) => (
                <li key={m.id}>
                  <button
                    type="button"
                    onClick={() => setActiveMissionId(m.id)}
                    className={`w-full rounded-xl border p-3 text-left text-xs transition ${
                      activeMissionId === m.id
                        ? "border-indigo-500/50 bg-indigo-500/10"
                        : "border-slate-800 bg-slate-950/60 hover:border-slate-700"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-2">
                      <span
                        className={`rounded-full px-2 py-0.5 text-[10px] font-medium ring-1 ring-inset ${
                          STATUS_STYLE[m.status] ?? STATUS_STYLE.queued
                        }`}
                      >
                        {m.status}
                      </span>
                      <span className="text-[10px] text-slate-500">
                        {m.completed_runs}/{m.run_count}
                      </span>
                    </div>
                    <p dir="auto" className="mt-1.5 line-clamp-2 text-slate-200">{m.prompt}</p>
                    {m.pending_proposals > 0 && (
                      <p className="mt-1 text-[10px] font-medium text-amber-300">
                        {m.pending_proposals} pending diff(s)
                      </p>
                    )}
                  </button>
                </li>
              ))}
            </ul>
          </aside>

          <div className="space-y-5 lg:col-span-3">
            {activeMission && (
              <>
                <div className="rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
                  <div className="flex flex-wrap items-start justify-between gap-3">
                    <div className="min-w-0 flex-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <span
                          className={`rounded-full px-2.5 py-0.5 text-xs font-medium ring-1 ring-inset ${
                            STATUS_STYLE[activeMission.status] ?? STATUS_STYLE.queued
                          }`}
                        >
                          {activeMission.status}
                        </span>
                        <span className="text-xs text-slate-400">
                          mode: <code className="text-slate-200">{activeMission.mode}</code>
                        </span>
                      </div>
                      <p dir="auto" className="mt-2 text-sm text-white">{activeMission.prompt}</p>
                    </div>
                    {["queued", "running"].includes(activeMission.status) && (
                      <button
                        type="button"
                        onClick={() => void handleCancel()}
                        className="rounded-lg bg-rose-500/20 px-3.5 py-1.5 text-xs font-semibold text-rose-200 ring-1 ring-inset ring-rose-500/40 hover:bg-rose-500/30"
                      >
                        Cancel Mission
                      </button>
                    )}
                  </div>

                  {/* Per-Employee Run Tabs */}
                  <div className="mt-4 flex flex-wrap gap-2 border-t border-slate-800 pt-4">
                    {activeMission.runs.map((run) => {
                      const active = selectedRun?.id === run.id;
                      return (
                        <button
                          key={run.id}
                          type="button"
                          onClick={() => setSelectedRunAgent(run.agent_id)}
                          className={`flex items-center gap-2 rounded-lg px-3 py-1.5 text-xs font-medium ring-1 ring-inset transition ${
                            active
                              ? "bg-indigo-500/20 text-white ring-indigo-500/50"
                              : "bg-slate-950 text-slate-300 ring-slate-800 hover:bg-slate-800"
                          }`}
                        >
                          <span>{run.agent_id}</span>
                          <span
                            className={`rounded-full px-1.5 py-0.5 text-[10px] ${
                              STATUS_STYLE[run.status] ?? STATUS_STYLE.queued
                            }`}
                          >
                            {run.status}
                          </span>
                        </button>
                      );
                    })}
                  </div>
                </div>

                {selectedRun && (
                  <div className="space-y-5 rounded-2xl border border-slate-800 bg-slate-900/70 p-5">
                    <div className="flex flex-wrap gap-x-6 gap-y-2 text-xs text-slate-400">
                      <span>
                        Pool: <code className="text-indigo-300">{selectedRun.pool_name}</code>
                      </span>
                      <span>
                        Steps: <strong className="text-white">{selectedRun.total_steps}</strong>
                      </span>
                      <span>
                        Latency:{" "}
                        <strong className="text-white">
                          {selectedRun.total_latency_ms}ms
                        </strong>
                      </span>
                      {selectedRun.accounts_used.length > 0 && (
                        <span>
                          Accounts:{" "}
                          <strong className="text-emerald-300">
                            {selectedRun.accounts_used.join(", ")}
                          </strong>
                        </span>
                      )}
                    </div>

                    {selectedRun.error_message && (
                      <div className="rounded-xl border border-rose-500/30 bg-rose-950/40 p-3 text-xs text-rose-200">
                        {selectedRun.error_message}
                      </div>
                    )}

                    {selectedRun.final_output && (
                      <div className="space-y-2">
                        <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                          Final Output
                        </h4>
                        <div
                          dir="auto"
                          className="whitespace-pre-wrap rounded-xl border border-slate-800 bg-slate-950/80 p-4 text-sm leading-relaxed text-slate-100"
                        >
                          {selectedRun.final_output}
                        </div>
                      </div>
                    )}

                    {selectedRun.proposals.length > 0 && (
                      <div className="space-y-3">
                        <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                          Proposed File Changes ({selectedRun.proposals.length})
                        </h4>
                        {selectedRun.proposals.map((prop) => (
                          <div
                            key={prop.id}
                            className="space-y-3 rounded-xl border border-slate-800 bg-slate-950/60 p-4"
                          >
                            <div className="flex flex-wrap items-center justify-between gap-2">
                              <div>
                                <div className="flex flex-wrap items-center gap-2">
                                  <code className="text-xs font-semibold text-white">
                                    {prop.relative_path}
                                  </code>
                                  <span className="rounded bg-slate-800 px-1.5 py-0.5 text-[10px] text-slate-300">
                                    {prop.action}
                                  </span>
                                  <span
                                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                                      prop.status === "applied"
                                        ? "bg-emerald-500/20 text-emerald-300"
                                        : prop.status === "rejected"
                                          ? "bg-rose-500/20 text-rose-300"
                                          : "bg-amber-500/20 text-amber-200"
                                    }`}
                                  >
                                    {prop.status}
                                  </span>
                                </div>
                                <p dir="auto" className="mt-1 text-xs text-slate-400">{prop.summary}</p>
                              </div>

                              {prop.status === "pending" && (
                                <div className="flex gap-2">
                                  <button
                                    type="button"
                                    disabled={busyProposalId === prop.id}
                                    onClick={() => void handleProposalAction(prop, "reject")}
                                    className="rounded-lg bg-slate-800 px-3 py-1.5 text-xs font-medium text-rose-300 hover:bg-slate-700 disabled:opacity-50"
                                  >
                                    Reject
                                  </button>
                                  <button
                                    type="button"
                                    disabled={busyProposalId === prop.id}
                                    onClick={() => void handleProposalAction(prop, "apply")}
                                    className="rounded-lg bg-emerald-600 px-3.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-500 disabled:opacity-50"
                                  >
                                    Apply to Disk
                                  </button>
                                </div>
                              )}
                            </div>

                            <DiffViewer diff={prop.unified_diff} />
                          </div>
                        ))}
                      </div>
                    )}

                    <div className="space-y-2">
                      <h4 className="text-xs font-semibold uppercase tracking-wider text-slate-400">
                        Step Timeline ({selectedRun.steps.length})
                      </h4>
                      <div className="space-y-2">
                        {selectedRun.steps.map((step) => (
                          <details
                            key={step.id}
                            className="rounded-xl border border-slate-800 bg-slate-950/60"
                          >
                            <summary className="flex cursor-pointer flex-wrap items-center justify-between gap-2 px-3.5 py-2.5 text-xs">
                              <span className="flex items-center gap-2">
                                <span className="font-mono text-slate-500">
                                  #{step.step_number}
                                </span>
                                <span className="font-semibold text-indigo-300">
                                  {step.kind}
                                </span>
                                {step.tool_name && (
                                  <code className="rounded bg-slate-900 px-1.5 py-0.5 text-[11px] text-emerald-300">
                                    {step.tool_name}
                                  </code>
                                )}
                              </span>
                              <span className="text-[11px] text-slate-500">
                                {step.account_label ? `${step.account_label} · ` : ""}
                                {step.latency_ms > 0 ? `${step.latency_ms}ms` : ""}
                              </span>
                            </summary>
                            <div className="border-t border-slate-800 p-3 text-xs">
                              {step.tool_args_json && (
                                <pre className="mb-2 overflow-x-auto rounded bg-slate-900 p-2 font-mono text-[11px] text-slate-300">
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
                Add Project Folder
              </h3>
              <button
                type="button"
                onClick={() => setShowWsModal(false)}
                className="text-xs text-slate-400 hover:text-white"
              >
                Close
              </button>
            </div>
            <form onSubmit={(e) => void handleCreateWorkspace(e)} className="mt-4 space-y-4">
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Project Name</span>
                <input
                  type="text"
                  required
                  value={wsName}
                  onChange={(e) => setWsName(e.target.value)}
                  placeholder="agent-corp"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-sm text-white focus:border-indigo-500 focus:outline-none"
                />
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Absolute WSL Folder Path</span>
                <input
                  type="text"
                  required
                  value={wsPath}
                  onChange={(e) => setWsPath(e.target.value)}
                  placeholder="/home/alaa/projects/agent-corp"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                />
                <span className="block text-[10px] text-slate-500">
                  Tip: Windows paths like <code>C:\Projects\app</code> map to{" "}
                  <code>/mnt/c/Projects/app</code> inside WSL.
                </span>
              </label>
              <label className="block space-y-1 text-xs">
                <span className="font-medium text-slate-300">Description (optional)</span>
                <input
                  type="text"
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
                  Cancel
                </button>
                <button
                  type="submit"
                  disabled={creatingWs}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {creatingWs ? "Validating…" : "Add Folder"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
