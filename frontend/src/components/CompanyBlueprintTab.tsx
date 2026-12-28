import { useState } from "react";
import {
  type AccountPoolRead,
  type AgentDefinition,
  type SkillDefinition,
  updateAgentBinding,
} from "../lib/api";

interface CompanyBlueprintTabProps {
  agents: AgentDefinition[];
  skills: SkillDefinition[];
  pools: AccountPoolRead[];
  onSaved: () => Promise<void>;
}

interface DraftBinding {
  target_pool_name: string;
  model_override: string;
  max_steps: number;
}

export default function CompanyBlueprintTab({
  agents,
  skills,
  pools,
  onSaved,
}: CompanyBlueprintTabProps) {
  const [drafts, setDrafts] = useState<Record<string, DraftBinding>>({});
  const [savingId, setSavingId] = useState<string | null>(null);
  const [savedId, setSavedId] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [expandedAgent, setExpandedAgent] = useState<string | null>(null);
  const [expandedSkill, setExpandedSkill] = useState<string | null>(null);

  const getDraft = (agent: AgentDefinition): DraftBinding =>
    drafts[agent.slug] ?? {
      target_pool_name: agent.target_pool_name || "default",
      model_override: agent.model_override ?? "",
      max_steps: agent.max_steps || 6,
    };

  const patchDraft = (agent: AgentDefinition, partial: Partial<DraftBinding>) => {
    setDrafts((prev) => ({
      ...prev,
      [agent.slug]: { ...getDraft(agent), ...partial },
    }));
  };

  const handleSave = async (agent: AgentDefinition) => {
    const draft = getDraft(agent);
    setSavingId(agent.slug);
    setSavedId(null);
    setError(null);
    try {
      await updateAgentBinding(agent.slug, {
        target_pool_name: draft.target_pool_name,
        model_override: draft.model_override.trim() || null,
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

  const poolNames = Array.from(
    new Set(["default", ...pools.map((p) => p.name)])
  );

  return (
    <div className="space-y-10">
      {error && (
        <div
          role="alert"
          className="rounded-xl border border-rose-500/30 bg-rose-950/40 px-4 py-3 text-xs text-rose-200"
        >
          {error}
        </div>
      )}

      <section aria-labelledby="agents-heading" className="space-y-4">
        <div className="flex flex-wrap items-center justify-between gap-2">
          <div>
            <h2 id="agents-heading" className="text-lg font-semibold text-white">
              Virtual Employees &amp; Pool Bindings
            </h2>
            <p className="text-sm text-slate-400">
              Assign each employee to any connected Account Pool (e.g.,{" "}
              <code className="text-slate-300">codex-pool</code>,{" "}
              <code className="text-slate-300">antigravity-pool</code>, or{" "}
              <code className="text-slate-300">default</code>).
            </p>
          </div>
          <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
            {agents.length} employees
          </span>
        </div>

        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {agents.map((agent) => {
            const draft = getDraft(agent);
            const isExpanded = expandedAgent === agent.slug;
            const isSaving = savingId === agent.slug;
            const justSaved = savedId === agent.slug;
            const poolInfo = pools.find((p) => p.name === draft.target_pool_name);

            return (
              <article
                key={agent.slug}
                className="flex flex-col justify-between rounded-2xl border border-slate-800 bg-slate-900/75 p-5"
              >
                <div className="space-y-4">
                  <div className="flex items-start justify-between gap-3">
                    <div>
                      <h3 className="text-base font-semibold text-white">{agent.name}</h3>
                      <p className="text-sm text-indigo-300">{agent.role_title}</p>
                      <p className="text-xs text-slate-400">{agent.department}</p>
                    </div>
                    <span className="shrink-0 rounded-full bg-indigo-500/15 px-2.5 py-1 text-[11px] font-medium text-indigo-200 ring-1 ring-inset ring-indigo-500/30">
                      {agent.target_pool_name}
                    </span>
                  </div>

                  <div className="flex flex-wrap gap-1.5">
                    {(agent.enabled_skills.length > 0
                      ? agent.enabled_skills
                      : agent.skills
                    ).map((skillSlug) => (
                      <span
                        key={skillSlug}
                        className="rounded-md bg-emerald-500/10 px-2 py-0.5 text-[11px] text-emerald-300 ring-1 ring-inset ring-emerald-500/20"
                      >
                        {skillSlug}
                      </span>
                    ))}
                  </div>

                  <div className="grid grid-cols-1 gap-3 rounded-xl border border-slate-800 bg-slate-950/60 p-3.5 sm:grid-cols-3">
                    <label className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">Assigned Pool</span>
                      <select
                        value={draft.target_pool_name}
                        onChange={(e) =>
                          patchDraft(agent, { target_pool_name: e.target.value })
                        }
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white focus:border-indigo-500 focus:outline-none"
                      >
                        {poolNames.map((name) => {
                          const p = pools.find((item) => item.name === name);
                          return (
                            <option key={name} value={name}>
                              {name} {p ? `(${p.active_count} active)` : ""}
                            </option>
                          );
                        })}
                      </select>
                    </label>

                    <label className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">Model Override</span>
                      <input
                        type="text"
                        value={draft.model_override}
                        onChange={(e) =>
                          patchDraft(agent, { model_override: e.target.value })
                        }
                        placeholder="Pool default"
                        className="w-full rounded-lg border border-slate-700 bg-slate-900 px-2.5 py-1.5 text-xs text-white placeholder:text-slate-600 focus:border-indigo-500 focus:outline-none"
                      />
                    </label>

                    <label className="space-y-1 text-[11px]">
                      <span className="font-medium text-slate-400">Max Steps</span>
                      <input
                        type="number"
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

                    <div className="flex items-center justify-between gap-2 sm:col-span-3">
                      <span className="text-[11px] text-slate-500">
                        {poolInfo && poolInfo.active_count === 0
                          ? `⚠ No active accounts in '${draft.target_pool_name}'`
                          : poolInfo
                            ? `${poolInfo.active_count} active account(s) ready`
                            : "Select a pool"}
                      </span>
                      <button
                        type="button"
                        disabled={isSaving}
                        onClick={() => void handleSave(agent)}
                        className={`rounded-lg px-3 py-1.5 text-xs font-semibold transition disabled:opacity-50 ${
                          justSaved
                            ? "bg-emerald-600 text-white"
                            : "bg-indigo-600 text-white hover:bg-indigo-500"
                        }`}
                      >
                        {isSaving ? "Saving…" : justSaved ? "Saved ✓" : "Save Binding"}
                      </button>
                    </div>
                  </div>

                  {isExpanded && (
                    <pre className="whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-sans text-xs leading-relaxed text-slate-300 ring-1 ring-inset ring-slate-800">
                      {agent.system_prompt}
                    </pre>
                  )}
                </div>

                <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                  <code className="text-[11px] text-slate-500">{agent.source_file}</code>
                  <button
                    type="button"
                    onClick={() => setExpandedAgent(isExpanded ? null : agent.slug)}
                    className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                  >
                    {isExpanded ? "Hide Prompt" : "View Prompt"}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      </section>

      <section aria-labelledby="skills-heading" className="space-y-4">
        <div className="flex items-center justify-between">
          <div>
            <h2 id="skills-heading" className="text-lg font-semibold text-white">
              Engineering Skills
            </h2>
            <p className="text-sm text-slate-400">
              Injected automatically into employee system prompts from{" "}
              <code className="text-slate-300">/skills/*.md</code>.
            </p>
          </div>
          <span className="rounded-full bg-slate-900 px-3 py-1 text-xs font-medium text-slate-300 ring-1 ring-inset ring-slate-800">
            {skills.length} skills
          </span>
        </div>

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
                      <code className="text-xs text-slate-500">{skill.slug}</code>
                    </div>
                    <span className="rounded-full bg-slate-800 px-2 py-0.5 text-[11px] text-slate-300">
                      v{skill.version}
                    </span>
                  </div>
                  <p className="text-sm text-slate-400">{skill.description}</p>
                  {isExpanded && (
                    <pre className="max-h-72 overflow-y-auto whitespace-pre-wrap rounded-xl bg-slate-950 p-3 font-mono text-[11px] text-slate-300 ring-1 ring-inset ring-slate-800">
                      {skill.content}
                    </pre>
                  )}
                </div>
                <div className="mt-4 flex items-center justify-between border-t border-slate-800/80 pt-3">
                  <code className="text-[11px] text-slate-500">{skill.source_file}</code>
                  <button
                    type="button"
                    onClick={() => setExpandedSkill(isExpanded ? null : skill.slug)}
                    className="text-xs font-medium text-indigo-300 hover:text-indigo-200"
                  >
                    {isExpanded ? "Hide Checklist" : "View Checklist"}
                  </button>
                </div>
              </article>
            );
          })}
        </div>
      </section>
    </div>
  );
}
