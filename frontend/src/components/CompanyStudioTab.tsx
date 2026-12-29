import { useCallback, useEffect, useState, type FormEvent } from "react";
import {
  type AccountPoolRead,
  type AgentDefinition,
  type EffortLevel,
  type PoolModelsResponse,
  type SkillDefinition,
  createAgent,
  createSkill,
  deleteAgent,
  deleteSkill,
  fetchPoolModels,
  syncAllAccountModels,
  updateAgent,
  updateAgentBinding,
  updateSkill,
} from "../lib/api";
import { useI18n } from "../lib/i18n";
import ModelEffortPicker from "./ModelEffortPicker";

interface CompanyStudioTabProps {
  agents: AgentDefinition[];
  skills: SkillDefinition[];
  pools: AccountPoolRead[];
  onSaved: () => Promise<void>;
}

interface DraftBinding {
  target_pool_name: string;
  model_override: string | null;
  effort_override: EffortLevel | null;
  max_steps: number;
}

interface AgentFormState {
  mode: "create" | "edit";
  slug: string;
  name: string;
  role_title: string;
  department: string;
  description: string;
  system_prompt: string;
  target_pool_name: string;
  model_override: string | null;
  effort_override: EffortLevel | null;
  max_steps: number;
  skills: string[];
}

interface SkillFormState {
  mode: "create" | "edit";
  slug: string;
  name: string;
  description: string;
  version: string;
  tags: string;
  content: string;
}

export default function CompanyStudioTab({
  agents,
  skills,
  pools,
  onSaved,
}: CompanyStudioTabProps) {
  const { t } = useI18n();
  const [subTab, setSubTab] = useState<"employees" | "skills">("employees");
  const [drafts, setDrafts] = useState<Record<string, DraftBinding>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);
  const [expandedAgent, setExpandedAgent] = useState<string | null>(null);
  const [expandedSkill, setExpandedSkill] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const [agentModal, setAgentModal] = useState<AgentFormState | null>(null);
  const [skillModal, setSkillModal] = useState<SkillFormState | null>(null);
  const [submitting, setSubmitting] = useState(false);
  const [poolModelsMap, setPoolModelsMap] = useState<Record<string, PoolModelsResponse>>({});
  const [syncingModels, setSyncingModels] = useState(false);

  const poolNames = Array.from(new Set(["default", ...pools.map((p) => p.name)]));

  const loadPoolModels = useCallback(async (name: string) => {
    try {
      const res = await fetchPoolModels(name);
      setPoolModelsMap((prev) => ({ ...prev, [name]: res }));
    } catch {
      // ignore missing/empty pool
    }
  }, []);

  useEffect(() => {
    for (const name of poolNames) {
      if (!poolModelsMap[name]) {
        void loadPoolModels(name);
      }
    }
  }, [poolNames.join(","), loadPoolModels]);

  const handleSyncAllModels = async () => {
    setSyncingModels(true);
    try {
      await syncAllAccountModels();
      await Promise.all(poolNames.map((n) => loadPoolModels(n)));
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed syncing models.");
    } finally {
      setSyncingModels(false);
    }
  };

  const getDraft = (agent: AgentDefinition): DraftBinding =>
    drafts[agent.slug] ?? {
      target_pool_name: agent.target_pool_name || "default",
      model_override: agent.model_override ?? null,
      effort_override: agent.effort_override ?? null,
      max_steps: agent.max_steps || 6,
    };

  const patchDraft = (agent: AgentDefinition, partial: Partial<DraftBinding>) => {
    setDrafts((prev) => ({
      ...prev,
      [agent.slug]: { ...getDraft(agent), ...partial },
    }));
  };

  const handleSaveBinding = async (agent: AgentDefinition) => {
    const draft = getDraft(agent);
    setSavingId(agent.slug);
    setSavedId(null);
    setError(null);
    try {
      await updateAgentBinding(agent.slug, {
        target_pool_name: draft.target_pool_name,
        model_override: draft.model_override?.trim() || null,
        effort_override: draft.effort_override ?? null,
        max_steps: Math.max(1, Math.min(15, draft.max_steps)),
      });
      await onSaved();
      setSavedId(agent.slug);
      window.setTimeout(() => {
        setSavedId((curr) => (curr === agent.slug ? null : curr));
      }, 2000);
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to save binding.");
    } finally {
      setSavingId(null);
    }
  };

  const openNewAgent = () => {
    setError(null);
    setAgentModal({
      mode: "create",
      slug: "",
      name: "",
      role_title: "",
      department: "Engineering",
      description: "",
      system_prompt: "",
      target_pool_name: poolNames[0] ?? "default",
      model_override: null,
      effort_override: null,
      max_steps: 6,
      skills: [],
    });
  };

  const openEditAgent = (agent: AgentDefinition) => {
    setError(null);
    setAgentModal({
      mode: "edit",
      slug: agent.slug,
      name: agent.name,
      role_title: agent.role_title,
      department: agent.department,
      description: agent.description ?? "",
      system_prompt: agent.system_prompt,
      target_pool_name: agent.target_pool_name || "default",
      model_override: agent.model_override ?? null,
      effort_override: agent.effort_override ?? null,
      max_steps: agent.max_steps || 6,
      skills: agent.enabled_skills.length > 0 ? [...agent.enabled_skills] : [...agent.skills],
    });
  };

  const openDuplicateAgent = (agent: AgentDefinition) => {
    setError(null);
    setAgentModal({
      mode: "create",
      slug: `${agent.slug}_copy`,
      name: `${agent.name} Copy`,
      role_title: agent.role_title,
      department: agent.department,
      description: agent.description ?? "",
      system_prompt: agent.system_prompt,
      target_pool_name: agent.target_pool_name || "default",
      model_override: agent.model_override ?? null,
      effort_override: agent.effort_override ?? null,
      max_steps: agent.max_steps || 6,
      skills: agent.enabled_skills.length > 0 ? [...agent.enabled_skills] : [...agent.skills],
    });
  };

  const handleSubmitAgent = async (event: FormEvent) => {
    event.preventDefault();
    if (!agentModal) return;
    setSubmitting(true);
    setError(null);
    try {
      if (agentModal.mode === "create") {
        await createAgent({
          slug: agentModal.slug.trim(),
          name: agentModal.name.trim(),
          role_title: agentModal.role_title.trim(),
          department: agentModal.department.trim() || "Engineering",
          description: agentModal.description.trim(),
          system_prompt: agentModal.system_prompt.trim(),
          skills: agentModal.skills,
          preferred_pool: agentModal.target_pool_name,
          target_pool_name: agentModal.target_pool_name,
          model_override: agentModal.model_override?.trim() || null,
          effort_override: agentModal.effort_override ?? null,
          max_steps: agentModal.max_steps,
        });
      } else {
        await updateAgent(agentModal.slug, {
          name: agentModal.name.trim(),
          role_title: agentModal.role_title.trim(),
          department: agentModal.department.trim() || "Engineering",
          description: agentModal.description.trim(),
          system_prompt: agentModal.system_prompt.trim(),
          skills: agentModal.skills,
          preferred_pool: agentModal.target_pool_name,
          target_pool_name: agentModal.target_pool_name,
          model_override: agentModal.model_override?.trim() || null,
          effort_override: agentModal.effort_override ?? null,
          max_steps: agentModal.max_steps,
        });
      }
      setAgentModal(null);
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed saving employee.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteAgent = async (agent: AgentDefinition) => {
    if (agent.slug === "planner") return;
    if (!window.confirm(t("studio.confirm_delete_agent", { name: agent.name, slug: agent.slug }))) {
      return;
    }
    setError(null);
    try {
      await deleteAgent(agent.slug);
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed deleting employee.");
    }
  };

  const openNewSkill = () => {
    setError(null);
    setSkillModal({
      mode: "create",
      slug: "",
      name: "",
      description: "",
      version: "1.0.0",
      tags: "",
      content: "# Checklist\n\n- [ ] Add actionable engineering guidelines here.",
    });
  };

  const openEditSkill = (skill: SkillDefinition) => {
    setError(null);
    setSkillModal({
      mode: "edit",
      slug: skill.slug,
      name: skill.name,
      description: skill.description,
      version: skill.version,
      tags: skill.tags.join(", "),
      content: skill.content,
    });
  };

  const handleSubmitSkill = async (event: FormEvent) => {
    event.preventDefault();
    if (!skillModal) return;
    setSubmitting(true);
    setError(null);
    const parsedTags = skillModal.tags
      .split(",")
      .map((s) => s.trim())
      .filter(Boolean);
    try {
      if (skillModal.mode === "create") {
        await createSkill({
          slug: skillModal.slug.trim(),
          name: skillModal.name.trim(),
          description: skillModal.description.trim(),
          version: skillModal.version.trim() || "1.0.0",
          tags: parsedTags,
          content: skillModal.content.trim(),
        });
      } else {
        await updateSkill(skillModal.slug, {
          name: skillModal.name.trim(),
          description: skillModal.description.trim(),
          version: skillModal.version.trim() || "1.0.0",
          tags: parsedTags,
          content: skillModal.content.trim(),
        });
      }
      setSkillModal(null);
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed saving skill.");
    } finally {
      setSubmitting(false);
    }
  };

  const handleDeleteSkill = async (skill: SkillDefinition) => {
    if (!window.confirm(t("studio.confirm_delete_skill", { name: skill.name, slug: skill.slug }))) {
      return;
    }
    setError(null);
    try {
      await deleteSkill(skill.slug);
      await onSaved();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed deleting skill.");
    }
  };

  const toggleModalSkill = (slug: string) => {
    setAgentModal((prev) => {
      if (!prev) return prev;
      const exists = prev.skills.includes(slug);
      return {
        ...prev,
        skills: exists ? prev.skills.filter((s) => s !== slug) : [...prev.skills, slug],
      };
    });
  };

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

      {/* Header + Sub-tabs */}
      <section className="flex flex-wrap items-center justify-between gap-4 rounded-2xl border border-slate-800 bg-slate-900/75 p-5">
        <div>
          <h2 className="text-lg font-semibold text-white">{t("studio.title")}</h2>
          <p className="mt-0.5 text-sm text-slate-400">{t("studio.subtitle")}</p>
        </div>

        <div className="flex flex-wrap items-center gap-3">
          <div className="inline-flex rounded-lg bg-slate-950 p-1 ring-1 ring-inset ring-slate-800">
            <button
              type="button"
              onClick={() => setSubTab("employees")}
              className={`rounded-md px-3.5 py-1.5 text-xs font-medium transition ${
                subTab === "employees"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              {t("studio.tab_employees")} ({agents.length})
            </button>
            <button
              type="button"
              onClick={() => setSubTab("skills")}
              className={`rounded-md px-3.5 py-1.5 text-xs font-medium transition ${
                subTab === "skills"
                  ? "bg-indigo-600 text-white"
                  : "text-slate-400 hover:text-white"
              }`}
            >
              {t("studio.tab_skills")} ({skills.length})
            </button>
          </div>

          <button
            type="button"
            onClick={subTab === "employees" ? openNewAgent : openNewSkill}
            className="rounded-lg bg-emerald-600 px-3.5 py-2 text-xs font-semibold text-white transition hover:bg-emerald-500"
          >
            {subTab === "employees" ? t("studio.new_employee") : t("studio.new_skill")}
          </button>
        </div>
      </section>

      {/* Employees View */}
      {subTab === "employees" ? (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {agents.map((agent) => {
            const draft = getDraft(agent);
            const isExpanded = expandedAgent === agent.slug;
            const isSaving = savingId === agent.slug;
            const justSaved = savedId === agent.slug;
            const isPlanner = agent.slug === "planner";

            return (
              <article
                key={agent.slug}
                className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5"
              >
                <div className="space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <div className="flex flex-wrap items-center gap-2">
                        <h3 className="text-base font-semibold text-white">{agent.name}</h3>
                        <span
                          className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${
                            agent.is_builtin
                              ? "bg-slate-800 text-slate-300"
                              : "bg-violet-500/20 text-violet-200"
                          }`}
                        >
                          {agent.is_builtin ? t("studio.builtin") : t("studio.custom")}
                        </span>
                      </div>
                      <p className="text-sm text-indigo-300">{agent.role_title}</p>
                      <p className="text-xs text-slate-400">{agent.department}</p>
                      {agent.description && (
                        <p dir="auto" className="mt-1 text-xs text-slate-500">
                          {agent.description}
                        </p>
                      )}
                    </div>
                    <code
                      dir="ltr"
                      className="shrink-0 rounded-full bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30"
                    >
                      {agent.target_pool_name}
                    </code>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {(agent.enabled_skills.length > 0 ? agent.enabled_skills : agent.skills).map(
                      (skillSlug) => (
                        <code
                          key={skillSlug}
                          dir="ltr"
                          className="rounded-md bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300 ring-1 ring-inset ring-emerald-500/20"
                        >
                          {skillSlug}
                        </code>
                      )
                    )}
                  </div>

                  <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 sm:grid-cols-3">
                    <label className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">
                        {t("studio.assigned_pool")}
                      </span>
                      <select
                        dir="ltr"
                        value={draft.target_pool_name}
                        onChange={(e) =>
                          patchDraft(agent, { target_pool_name: e.target.value })
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                      >
                        {poolNames.map((name) => (
                          <option key={name} value={name}>
                            {name}
                          </option>
                        ))}
                      </select>
                    </label>

                    <div className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">
                        {t("studio.model_override")}
                      </span>
                      <ModelEffortPicker
                        compact
                        models={poolModelsMap[draft.target_pool_name]?.models ?? []}
                        totalAccounts={
                          poolModelsMap[draft.target_pool_name]?.active_accounts ?? 0
                        }
                        allowCustom={
                          poolModelsMap[draft.target_pool_name]?.has_gateway_accounts ?? false
                        }
                        selectedModel={draft.model_override}
                        selectedEffort={draft.effort_override}
                        onChange={(model, effort) =>
                          patchDraft(agent, {
                            model_override: model,
                            effort_override: effort,
                          })
                        }
                        onSync={handleSyncAllModels}
                        syncing={syncingModels}
                      />
                    </div>

                    <label className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">{t("studio.max_steps")}</span>
                      <input
                        type="number"
                        dir="ltr"
                        min={1}
                        max={15}
                        value={draft.max_steps}
                        onChange={(e) =>
                          patchDraft(agent, {
                            max_steps: Math.max(1, Math.min(15, Number(e.target.value) || 6)),
                          })
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                      />
                    </label>

                    <div className="flex justify-end sm:col-span-3">
                      <button
                        type="button"
                        disabled={isSaving}
                        onClick={() => void handleSaveBinding(agent)}
                        className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition disabled:opacity-50 ${
                          justSaved
                            ? "bg-emerald-600 text-white"
                            : "bg-indigo-600 text-white hover:bg-indigo-500"
                        }`}
                      >
                        {isSaving
                          ? t("studio.saving")
                          : justSaved
                            ? t("studio.saved")
                            : t("studio.save_binding")}
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <pre
                      dir="auto"
                      className="whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-sans text-xs leading-relaxed text-slate-300 ring-1 ring-inset ring-slate-800"
                    >
                      {agent.system_prompt}
                    </pre>
                  )}
                </div>

                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3">
                  <code dir="ltr" className="text-[11px] text-slate-500">
                    {agent.source_file}
                  </code>
                  <div className="flex flex-wrap items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setExpandedAgent(isExpanded ? null : agent.slug)}
                      className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                    >
                      {isExpanded ? t("studio.hide_prompt") : t("studio.view_prompt")}
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditAgent(agent)}
                      className="rounded-md bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                    >
                      {t("studio.edit")}
                    </button>
                    <button
                      type="button"
                      onClick={() => openDuplicateAgent(agent)}
                      className="rounded-md bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                    >
                      {t("studio.duplicate")}
                    </button>
                    <button
                      type="button"
                      disabled={isPlanner}
                      title={isPlanner ? t("studio.protected_planner") : undefined}
                      onClick={() => void handleDeleteAgent(agent)}
                      className="rounded-md bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/25 disabled:cursor-not-allowed disabled:opacity-40"
                    >
                      {t("studio.delete")}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      ) : (
        /* Skills View */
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
                      <h3 className="text-base font-semibold text-white">{skill.name}</h3>
                      <code dir="ltr" className="text-xs text-slate-500">
                        {skill.slug}
                      </code>
                    </div>
                    <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[10px] text-slate-300">
                      {skill.is_builtin ? t("studio.builtin") : t("studio.custom")}
                    </span>
                  </div>
                  <p dir="auto" className="text-sm text-slate-400">
                    {skill.description}
                  </p>
                  {isExpanded && (
                    <pre
                      dir="auto"
                      className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-mono text-[11px] text-slate-300 ring-1 ring-inset ring-slate-800"
                    >
                      {skill.content}
                    </pre>
                  )}
                </div>
                <div className="mt-4 flex flex-wrap items-center justify-between gap-2 border-t border-slate-800/80 pt-3">
                  <code dir="ltr" className="text-[11px] text-slate-500">
                    {skill.source_file}
                  </code>
                  <div className="flex items-center gap-2">
                    <button
                      type="button"
                      onClick={() => setExpandedSkill(isExpanded ? null : skill.slug)}
                      className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                    >
                      {isExpanded ? t("studio.hide_checklist") : t("studio.view_checklist")}
                    </button>
                    <button
                      type="button"
                      onClick={() => openEditSkill(skill)}
                      className="rounded-md bg-slate-800 px-2.5 py-1 text-[11px] font-medium text-slate-200 hover:bg-slate-700"
                    >
                      {t("studio.edit")}
                    </button>
                    <button
                      type="button"
                      onClick={() => void handleDeleteSkill(skill)}
                      className="rounded-md bg-rose-500/15 px-2.5 py-1 text-[11px] font-medium text-rose-300 hover:bg-rose-500/25"
                    >
                      {t("studio.delete")}
                    </button>
                  </div>
                </div>
              </article>
            );
          })}
        </div>
      )}

      {/* Agent Create / Edit Modal */}
      {agentModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <h3 className="text-base font-semibold text-white">
              {agentModal.mode === "create"
                ? t("studio.modal_new_employee")
                : t("studio.modal_edit_employee")}
            </h3>
            <form onSubmit={(e) => void handleSubmitAgent(e)} className="mt-4 space-y-3.5 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.field_slug")}</span>
                  <input
                    type="text"
                    required
                    dir="ltr"
                    disabled={agentModal.mode === "edit"}
                    value={agentModal.slug}
                    onChange={(e) =>
                      setAgentModal((p) => (p ? { ...p, slug: e.target.value } : p))
                    }
                    placeholder="qa_engineer"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white disabled:opacity-60"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.field_name")}</span>
                  <input
                    type="text"
                    required
                    dir="auto"
                    value={agentModal.name}
                    onChange={(e) =>
                      setAgentModal((p) => (p ? { ...p, name: e.target.value } : p))
                    }
                    placeholder="Nova"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.field_role")}</span>
                  <input
                    type="text"
                    required
                    dir="auto"
                    value={agentModal.role_title}
                    onChange={(e) =>
                      setAgentModal((p) => (p ? { ...p, role_title: e.target.value } : p))
                    }
                    placeholder="Senior QA Engineer"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">
                    {t("studio.field_department")}
                  </span>
                  <input
                    type="text"
                    required
                    dir="auto"
                    value={agentModal.department}
                    onChange={(e) =>
                      setAgentModal((p) => (p ? { ...p, department: e.target.value } : p))
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </label>
              </div>

              <label className="block space-y-1">
                <span className="font-medium text-slate-300">{t("studio.field_description")}</span>
                <input
                  type="text"
                  dir="auto"
                  value={agentModal.description}
                  onChange={(e) =>
                    setAgentModal((p) => (p ? { ...p, description: e.target.value } : p))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </label>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.assigned_pool")}</span>
                  <select
                    dir="ltr"
                    value={agentModal.target_pool_name}
                    onChange={(e) =>
                      setAgentModal((p) =>
                        p ? { ...p, target_pool_name: e.target.value } : p
                      )
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  >
                    {poolNames.map((name) => (
                      <option key={name} value={name}>
                        {name}
                      </option>
                    ))}
                  </select>
                </label>
                <div className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.model_override")}</span>
                  <ModelEffortPicker
                    models={poolModelsMap[agentModal.target_pool_name]?.models ?? []}
                    totalAccounts={
                      poolModelsMap[agentModal.target_pool_name]?.active_accounts ?? 0
                    }
                    allowCustom={
                      poolModelsMap[agentModal.target_pool_name]?.has_gateway_accounts ?? false
                    }
                    selectedModel={agentModal.model_override}
                    selectedEffort={agentModal.effort_override}
                    onChange={(model, effort) =>
                      setAgentModal((p) =>
                        p ? { ...p, model_override: model, effort_override: effort } : p
                      )
                    }
                    onSync={handleSyncAllModels}
                    syncing={syncingModels}
                  />
                </div>
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.max_steps")}</span>
                  <input
                    type="number"
                    dir="ltr"
                    min={1}
                    max={15}
                    value={agentModal.max_steps}
                    onChange={(e) =>
                      setAgentModal((p) =>
                        p
                          ? {
                              ...p,
                              max_steps: Math.max(1, Math.min(15, Number(e.target.value) || 6)),
                            }
                          : p
                      )
                    }
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </label>
              </div>

              <div className="space-y-1.5">
                <span className="font-medium text-slate-300">{t("studio.field_skills")}</span>
                <div className="flex flex-wrap gap-2">
                  {skills.map((skill) => {
                    const checked = agentModal.skills.includes(skill.slug);
                    return (
                      <label
                        key={skill.slug}
                        className={`inline-flex cursor-pointer items-center gap-1.5 rounded-lg border px-2.5 py-1.5 text-[11px] ${
                          checked
                            ? "border-emerald-500/50 bg-emerald-500/15 text-emerald-200"
                            : "border-slate-700 bg-slate-950 text-slate-400"
                        }`}
                      >
                        <input
                          type="checkbox"
                          checked={checked}
                          onChange={() => toggleModalSkill(skill.slug)}
                          className="accent-emerald-500"
                        />
                        <code dir="ltr">{skill.slug}</code>
                      </label>
                    );
                  })}
                </div>
              </div>

              <label className="block space-y-1">
                <span className="font-medium text-slate-300">
                  {t("studio.field_instructions")}
                </span>
                <textarea
                  rows={6}
                  required
                  dir="auto"
                  value={agentModal.system_prompt}
                  onChange={(e) =>
                    setAgentModal((p) => (p ? { ...p, system_prompt: e.target.value } : p))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </label>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setAgentModal(null)}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  {t("studio.cancel")}
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {submitting
                    ? t("studio.saving")
                    : agentModal.mode === "create"
                      ? t("studio.create")
                      : t("studio.save")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      {/* Skill Create / Edit Modal */}
      {skillModal && (
        <div
          role="dialog"
          aria-modal="true"
          className="fixed inset-0 z-40 flex items-center justify-center bg-slate-950/80 p-4 backdrop-blur-sm"
        >
          <div className="max-h-[90vh] w-full max-w-2xl overflow-y-auto rounded-2xl border border-slate-800 bg-slate-900 p-6 shadow-2xl">
            <h3 className="text-base font-semibold text-white">
              {skillModal.mode === "create"
                ? t("studio.modal_new_skill")
                : t("studio.modal_edit_skill")}
            </h3>
            <form onSubmit={(e) => void handleSubmitSkill(e)} className="mt-4 space-y-3.5 text-xs">
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.field_slug")}</span>
                  <input
                    type="text"
                    required
                    dir="ltr"
                    disabled={skillModal.mode === "edit"}
                    value={skillModal.slug}
                    onChange={(e) =>
                      setSkillModal((p) => (p ? { ...p, slug: e.target.value } : p))
                    }
                    placeholder="api_testing_checklist"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white disabled:opacity-60"
                  />
                </label>
                <label className="space-y-1">
                  <span className="font-medium text-slate-300">{t("studio.field_name")}</span>
                  <input
                    type="text"
                    required
                    dir="auto"
                    value={skillModal.name}
                    onChange={(e) =>
                      setSkillModal((p) => (p ? { ...p, name: e.target.value } : p))
                    }
                    placeholder="API Testing Checklist"
                    className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                  />
                </label>
              </div>
              <label className="block space-y-1">
                <span className="font-medium text-slate-300">{t("studio.field_description")}</span>
                <input
                  type="text"
                  dir="auto"
                  value={skillModal.description}
                  onChange={(e) =>
                    setSkillModal((p) => (p ? { ...p, description: e.target.value } : p))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-slate-300">{t("studio.field_tags")}</span>
                <input
                  type="text"
                  dir="ltr"
                  value={skillModal.tags}
                  onChange={(e) =>
                    setSkillModal((p) => (p ? { ...p, tags: e.target.value } : p))
                  }
                  placeholder="testing, qa, api"
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 text-xs text-white"
                />
              </label>
              <label className="block space-y-1">
                <span className="font-medium text-slate-300">{t("studio.field_checklist")}</span>
                <textarea
                  rows={8}
                  required
                  dir="auto"
                  value={skillModal.content}
                  onChange={(e) =>
                    setSkillModal((p) => (p ? { ...p, content: e.target.value } : p))
                  }
                  className="w-full rounded-lg border border-slate-700 bg-slate-950 px-3 py-2 font-mono text-xs text-white"
                />
              </label>

              <div className="flex justify-end gap-2 pt-2">
                <button
                  type="button"
                  onClick={() => setSkillModal(null)}
                  className="rounded-lg bg-slate-800 px-4 py-2 text-xs font-medium text-slate-200 hover:bg-slate-700"
                >
                  {t("studio.cancel")}
                </button>
                <button
                  type="submit"
                  disabled={submitting}
                  className="rounded-lg bg-indigo-600 px-4 py-2 text-xs font-semibold text-white hover:bg-indigo-500 disabled:opacity-50"
                >
                  {submitting
                    ? t("studio.saving")
                    : skillModal.mode === "create"
                      ? t("studio.create")
                      : t("studio.save")}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}
    </div>
  );
}
