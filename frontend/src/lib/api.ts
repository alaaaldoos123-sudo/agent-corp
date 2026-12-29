export type ProviderType =
  | "gemini"
  | "antigravity"
  | "copilot"
  | "codex"
  | "openai_compatible"
  | "anthropic"
  | "mock";

export type AuthType =
  | "oauth"
  | "api_key"
  | "cli_bridge"
  | "local_gateway"
  | "session";

export type AccountStatus = "active" | "cooldown" | "expired" | "disabled";

export type PoolStrategy = "round_robin" | "least_busy" | "failover" | "priority";

export type ServiceName = "antigravity" | "codex" | "copilot";

export type LoginSessionStatus =
  | "starting"
  | "awaiting_user"
  | "authenticated"
  | "failed"
  | "cancelled";

export interface CLIStatusRead {
  service: ServiceName;
  display_name: string;
  installed: boolean;
  detected_binary: string | null;
  binary_path: string | null;
  default_login_cmd: string[];
  default_run_cmd: string[];
  default_prompt_mode: "arg" | "stdin";
  default_pool: string;
  install_hint: string;
}

export interface IdentityServiceSlot {
  service: ServiceName;
  display_name: string;
  connected: boolean;
  account_id: string | null;
  account_status: AccountStatus | null;
  pool_names: string[];
  default_pool: string;
}

export interface AccountIdentityCreatePayload {
  label: string;
  email?: string | null;
  notes?: string | null;
}

export interface AccountIdentityRead {
  id: string;
  slug: string;
  label: string;
  email: string | null;
  profile_dir: string;
  notes: string | null;
  services: IdentityServiceSlot[];
  created_at: string;
  updated_at: string;
}

export interface ConnectServicePayload {
  login_command?: string[];
  completion_command?: string[];
  prompt_mode?: "arg" | "stdin";
}

export type NetworkMode = "direct" | "system_env" | "custom";

export interface NetworkConfig {
  mode: NetworkMode;
  custom_proxy_url: string | null;
}

export interface NetworkStatusResponse {
  config: NetworkConfig;
  windows_host_ip: string | null;
  detected_env_proxy: string | null;
  env_proxy_is_localhost: boolean;
  suggested_windows_proxy: string | null;
  direct_google_ok: boolean;
  direct_github_ok: boolean;
  active_mode_ok: boolean;
  warning: string | null;
}

export interface DiscoverModelsPayload {
  provider: ProviderType;
  base_url?: string | null;
  api_key?: string | null;
  probe_windows_host?: boolean;
}

export interface DiscoverModelsResponse {
  ok: boolean;
  resolved_base_url: string;
  models: string[];
  latency_ms: number;
  used_windows_host_fallback: boolean;
  error: string | null;
}

export interface LoginSessionRead {
  session_id: string;
  identity_id: string;
  identity_label: string;
  service: ServiceName;
  status: LoginSessionStatus;
  auth_url: string | null;
  device_code: string | null;
  output_lines: string[];
  login_command: string[];
  completion_command: string[];
  prompt_mode: "arg" | "stdin";
  created_account_id: string | null;
  error_message: string | null;
  friendly_error: string | null;
  exit_code: number | null;
  started_at: string;
  finished_at: string | null;
}

export interface HealthResponse {
  status: "ok" | "degraded";
  app_name: string;
  version: string;
  database: "connected" | "unavailable";
  agents_count: number;
  skills_count: number;
  accounts_count: number;
  pools_count: number;
  timestamp: string;
}

export type EffortLevel = "low" | "medium" | "high" | "xhigh";

export interface ModelOptionRead {
  id: string;
  label: string;
  family: string;
  effort_levels: EffortLevel[];
  default_effort: EffortLevel | null;
  is_default: boolean;
  badge: string | null;
  source: string;
}

export interface PoolModelOptionRead extends ModelOptionRead {
  available_accounts: number;
  account_labels: string[];
  plan_tiers: string[];
}

export interface PoolModelsResponse {
  pool_name: string;
  active_accounts: number;
  synced_accounts: number;
  models: PoolModelOptionRead[];
}

export interface AccountSyncResponse {
  ok: boolean;
  detail: string;
  account: AccountRead;
}

export interface SyncAllResponse {
  total: number;
  succeeded: number;
  failed: number;
  results: AccountSyncResponse[];
}

export interface AgentDefinition {
  slug: string;
  name: string;
  role_title: string;
  department: string;
  description: string;
  preferred_pool: string;
  model_override: string | null;
  effort_override: EffortLevel | null;
  skills: string[];
  allowed_tools: string[];
  system_prompt: string;
  source_file: string;
  is_builtin: boolean;
  target_pool_name: string;
  enabled_skills: string[];
  max_steps: number;
}

export interface AgentCreatePayload {
  slug: string;
  name: string;
  role_title: string;
  department: string;
  description?: string;
  system_prompt: string;
  skills: string[];
  allowed_tools?: string[];
  preferred_pool?: string;
  target_pool_name?: string;
  model_override?: string | null;
  effort_override?: EffortLevel | null;
  max_steps?: number;
}

export interface AgentUpdatePayload {
  name: string;
  role_title: string;
  department: string;
  description?: string;
  system_prompt: string;
  skills: string[];
  allowed_tools?: string[];
  preferred_pool?: string;
  target_pool_name?: string;
  model_override?: string | null;
  effort_override?: EffortLevel | null;
  max_steps?: number;
}

export interface SkillCreatePayload {
  slug: string;
  name: string;
  description?: string;
  version?: string;
  tags?: string[];
  content: string;
}

export interface SkillUpdatePayload {
  name: string;
  description?: string;
  version?: string;
  tags?: string[];
  content: string;
}

export type AnalyticsWindow = "24h" | "7d" | "all";

export interface AnalyticsSummary {
  total_requests: number;
  success_count: number;
  failure_count: number;
  failover_count: number;
  success_rate_pct: number;
  avg_latency_ms: number;
  total_prompt_chars: number;
  total_response_chars: number;
  active_accounts: number;
  cooldown_accounts: number;
  expired_accounts: number;
}

export interface AccountAnalyticsItem {
  account_id: string | null;
  account_label: string;
  provider: string;
  status: string;
  total_requests: number;
  success_count: number;
  failure_count: number;
  load_share_pct: number;
  avg_latency_ms: number;
  last_used_at: string | null;
}

export interface PoolAccountShare {
  account_label: string;
  requests: number;
  share_pct: number;
}

export interface PoolAnalyticsItem {
  pool_name: string;
  total_requests: number;
  success_count: number;
  failover_count: number;
  avg_latency_ms: number;
  accounts_breakdown: PoolAccountShare[];
}

export interface AgentAnalyticsItem {
  agent_id: string;
  total_requests: number;
  success_count: number;
  failure_count: number;
  avg_latency_ms: number;
}

export interface UsageEventRead {
  id: string;
  account_id: string | null;
  account_label: string;
  provider: string;
  pool_name: string | null;
  agent_id: string | null;
  source: string;
  model_used: string | null;
  outcome: string;
  latency_ms: number;
  prompt_chars: number;
  response_chars: number;
  error_excerpt: string | null;
  created_at: string;
}

export interface AnalyticsOverviewResponse {
  window: AnalyticsWindow;
  summary: AnalyticsSummary;
  by_account: AccountAnalyticsItem[];
  by_pool: PoolAnalyticsItem[];
  by_agent: AgentAnalyticsItem[];
  recent_events: UsageEventRead[];
}

export interface AgentBindingUpdatePayload {
  target_pool_name?: string;
  model_override?: string | null;
  effort_override?: EffortLevel | null;
  enabled_skills?: string[];
  max_steps?: number;
}

export interface AgentBindingRead {
  agent_id: string;
  target_pool_name: string;
  model_override: string | null;
  effort_override: EffortLevel | null;
  enabled_skills_json: string[];
  max_steps: number;
  updated_at: string;
}

export type MissionMode = "read_only" | "safe_review";
export type ExecutionStrategy = "direct_parallel" | "orchestrated";

export interface DelegatedTaskRead {
  agent_id: string;
  title: string;
  task_prompt: string;
  focus_files: string[];
}

export interface DelegationPlanRead {
  overview: string;
  tasks: DelegatedTaskRead[];
  used_fallback: boolean;
}

export interface MissionThreadItem {
  id: string;
  iteration_number: number;
  prompt: string;
  status: "queued" | "running" | "completed" | "partial" | "failed" | "cancelled";
  execution_strategy: ExecutionStrategy;
  created_at: string;
}

export interface WorkspaceCheckInfo {
  check_id: string;
  label: string;
  command_display: string;
  available: boolean;
  reason: string | null;
}

export interface VerificationRunRead {
  id: string;
  workspace_id: string;
  mission_id: string | null;
  check_id: string;
  command_display: string;
  exit_code: number;
  stdout_excerpt: string;
  stderr_excerpt: string;
  duration_ms: number;
  created_at: string;
}

export interface BatchApplyResponse {
  applied: FileChangeProposalRead[];
  errors: Array<{ proposal_id: string; error: string }>;
}

export interface WorkspaceRead {
  id: string;
  name: string;
  root_path: string;
  description: string | null;
  default_mode: MissionMode;
  exists: boolean;
  created_at: string;
  updated_at: string;
}

export interface WorkspaceCreatePayload {
  name: string;
  root_path: string;
  description?: string | null;
  default_mode?: MissionMode;
}

export interface WorkspaceTreeResponse {
  workspace_id: string;
  root_path: string;
  tree: string;
}

export interface RunStepRead {
  id: string;
  run_id: string;
  step_number: number;
  kind: "llm_call" | "tool_call" | "final_answer" | "error";
  tool_name: string | null;
  tool_args_json: string | null;
  content: string;
  account_label: string | null;
  model_used: string | null;
  latency_ms: number;
  created_at: string;
}

export interface FileChangeProposalRead {
  id: string;
  run_id: string;
  agent_id: string | null;
  workspace_id: string;
  relative_path: string;
  action: "create" | "modify";
  summary: string;
  proposed_content: string;
  unified_diff: string;
  status: "pending" | "applied" | "rejected";
  applied_at: string | null;
  created_at: string;
}

export interface AgentRunRead {
  id: string;
  mission_id: string;
  agent_id: string;
  pool_name: string;
  role_stage: "lead_plan" | "specialist" | "lead_synthesis";
  assigned_task: string | null;
  status: "queued" | "running" | "completed" | "failed" | "cancelled";
  final_output: string | null;
  error_message: string | null;
  total_steps: number;
  total_latency_ms: number;
  accounts_used: string[];
  created_at: string;
  completed_at: string | null;
  steps: RunStepRead[];
  proposals: FileChangeProposalRead[];
}

export interface MissionSummaryRead {
  id: string;
  workspace_id: string;
  prompt: string;
  mode: MissionMode;
  status: "queued" | "running" | "completed" | "partial" | "failed" | "cancelled";
  execution_strategy: ExecutionStrategy;
  orchestration_phase: "planning" | "running_specialists" | "synthesizing" | "done" | null;
  parent_mission_id: string | null;
  iteration_number: number;
  run_count: number;
  completed_runs: number;
  pending_proposals: number;
  created_at: string;
  completed_at: string | null;
}

export interface MissionDetailRead {
  id: string;
  workspace_id: string;
  prompt: string;
  mode: MissionMode;
  status: "queued" | "running" | "completed" | "partial" | "failed" | "cancelled";
  execution_strategy: ExecutionStrategy;
  orchestration_phase: "planning" | "running_specialists" | "synthesizing" | "done" | null;
  delegation_plan: DelegationPlanRead | null;
  executive_summary: string | null;
  parent_mission_id: string | null;
  iteration_number: number;
  conflicting_paths: string[];
  thread_missions: MissionThreadItem[];
  created_at: string;
  completed_at: string | null;
  runs: AgentRunRead[];
  proposals: FileChangeProposalRead[];
}

export interface MissionCreatePayload {
  workspace_id: string;
  prompt: string;
  agent_ids: string[];
  mode: MissionMode;
  execution_strategy?: ExecutionStrategy;
}

export interface MissionFollowUpPayload {
  prompt: string;
  mode?: MissionMode | null;
  execution_strategy?: ExecutionStrategy | null;
  agent_ids?: string[] | null;
}

export interface AgentListResponse {
  count: number;
  agents: AgentDefinition[];
}

export interface SkillDefinition {
  slug: string;
  name: string;
  description: string;
  version: string;
  tags: string[];
  content: string;
  source_file: string;
  is_builtin: boolean;
}

export interface SkillListResponse {
  count: number;
  skills: SkillDefinition[];
}

export interface AccountRead {
  id: string;
  identity_id: string | null;
  label: string;
  provider: ProviderType;
  auth_type: AuthType;
  base_url: string | null;
  default_model: string | null;
  status: AccountStatus;
  cooldown_until: string | null;
  last_error?: string | null;
  plan_tier?: string | null;
  plan_source?: string | null;
  available_models?: ModelOptionRead[];
  usage_snapshot?: Record<string, unknown> | null;
  models_synced_at?: string | null;
  max_concurrency: number;
  in_flight: number;
  last_used_at: string | null;
  has_credentials: boolean;
  credential_hint: string | null;
  pool_names: string[];
  created_at: string;
  updated_at: string;
}

export interface AccountCreatePayload {
  label: string;
  provider: ProviderType;
  auth_type: AuthType;
  pool_names: string[];
  base_url?: string | null;
  default_model?: string | null;
  max_concurrency: number;
  credentials?: Record<string, unknown> | null;
}

export interface AccountTestResponse {
  ok: boolean;
  latency_ms: number;
  detail: string;
}

export interface PoolMemberRead {
  account_id: string;
  label: string;
  provider: ProviderType;
  auth_type: AuthType;
  status: AccountStatus;
  priority: number;
  in_flight: number;
}

export interface AccountPoolRead {
  id: string;
  name: string;
  strategy: PoolStrategy;
  fallback_pool_name: string | null;
  description: string | null;
  members: PoolMemberRead[];
  active_count: number;
  cooldown_count: number;
  expired_count: number;
  disabled_count: number;
  created_at: string;
  updated_at: string;
}

export interface AccountPoolCreatePayload {
  name: string;
  strategy: PoolStrategy;
  fallback_pool_name?: string | null;
  description?: string | null;
}

export interface FailoverTraceEvent {
  pool_name: string;
  account_id?: string | null;
  account_label?: string | null;
  provider?: string | null;
  event: string;
  detail: string;
  retry_after?: number | null;
}

export interface TokenUsage {
  prompt_tokens: number;
  completion_tokens: number;
  total_tokens: number;
}

export interface GatewayCompletePayload {
  pool_name: string;
  account_id?: string | null;
  messages: Array<{ role: "system" | "user" | "assistant" | "tool"; content: string }>;
  model_override?: string | null;
  effort?: EffortLevel | null;
  temperature?: number | null;
  max_tokens?: number | null;
}

export interface GatewayCompleteResponse {
  content: string;
  model: string;
  provider: string;
  usage: TokenUsage;
  used_account_id: string;
  used_account_label: string;
  used_pool_name: string;
  latency_ms: number;
  attempts: number;
  failover_trace: FailoverTraceEvent[];
}

export class ApiError extends Error {
  status: number;
  detail: unknown;

  constructor(message: string, status: number, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
  }
}

const API_BASE = "/api/v1";

export async function fetchJson<T>(
  path: string,
  options?: {
    method?: string;
    body?: unknown;
    signal?: AbortSignal;
  }
): Promise<T> {
  const headers: Record<string, string> = { Accept: "application/json" };
  let body: string | undefined;
  if (options?.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(options.body);
  }

  const response = await fetch(`${API_BASE}${path}`, {
    method: options?.method ?? "GET",
    headers,
    body,
    signal: options?.signal,
  });

  if (!response.ok) {
    let parsedDetail: unknown = null;
    let message = `API request failed (${response.status}): ${path}`;
    try {
      const data = (await response.json()) as { detail?: unknown };
      parsedDetail = data.detail ?? data;
      if (typeof data.detail === "string") {
        message = data.detail;
      } else if (
        data.detail &&
        typeof data.detail === "object" &&
        "message" in data.detail &&
        typeof (data.detail as { message: unknown }).message === "string"
      ) {
        message = (data.detail as { message: string }).message;
      }
    } catch {
      // keep generic message
    }
    throw new ApiError(message, response.status, parsedDetail);
  }

  if (response.status === 204) {
    return undefined as T;
  }

  return (await response.json()) as T;
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/health", { signal });
}

export function fetchAgents(signal?: AbortSignal): Promise<AgentListResponse> {
  return fetchJson<AgentListResponse>("/agents", { signal });
}

export function fetchSkills(signal?: AbortSignal): Promise<SkillListResponse> {
  return fetchJson<SkillListResponse>("/skills", { signal });
}

export function fetchAccounts(signal?: AbortSignal): Promise<AccountRead[]> {
  return fetchJson<AccountRead[]>("/accounts", { signal });
}

export function createAccount(payload: AccountCreatePayload): Promise<AccountRead> {
  return fetchJson<AccountRead>("/accounts", { method: "POST", body: payload });
}

export function resetAccountStatus(accountId: string): Promise<AccountRead> {
  return fetchJson<AccountRead>(`/accounts/${accountId}/reset-status`, {
    method: "POST",
  });
}

export function testAccount(accountId: string): Promise<AccountTestResponse> {
  return fetchJson<AccountTestResponse>(`/accounts/${accountId}/test`, {
    method: "POST",
  });
}

export function deleteAccount(accountId: string): Promise<void> {
  return fetchJson<void>(`/accounts/${accountId}`, { method: "DELETE" });
}

export function fetchPools(signal?: AbortSignal): Promise<AccountPoolRead[]> {
  return fetchJson<AccountPoolRead[]>("/pools", { signal });
}

export function createPool(payload: AccountPoolCreatePayload): Promise<AccountPoolRead> {
  return fetchJson<AccountPoolRead>("/pools", { method: "POST", body: payload });
}

export function deletePool(poolId: string): Promise<void> {
  return fetchJson<void>(`/pools/${poolId}`, { method: "DELETE" });
}

export function gatewayComplete(
  payload: GatewayCompletePayload
): Promise<GatewayCompleteResponse> {
  return fetchJson<GatewayCompleteResponse>("/gateway/complete", {
    method: "POST",
    body: payload,
  });
}

export function fetchCLIStatus(signal?: AbortSignal): Promise<CLIStatusRead[]> {
  return fetchJson<CLIStatusRead[]>("/identities/cli-status", { signal });
}

export function fetchIdentities(signal?: AbortSignal): Promise<AccountIdentityRead[]> {
  return fetchJson<AccountIdentityRead[]>("/identities", { signal });
}

export function createIdentity(
  payload: AccountIdentityCreatePayload
): Promise<AccountIdentityRead> {
  return fetchJson<AccountIdentityRead>("/identities", { method: "POST", body: payload });
}

export function deleteIdentity(
  identityId: string,
  deleteAccounts = false
): Promise<void> {
  const qs = deleteAccounts ? "?delete_accounts=true" : "";
  return fetchJson<void>(`/identities/${identityId}${qs}`, { method: "DELETE" });
}

export function startIdentityLogin(
  identityId: string,
  service: ServiceName,
  payload?: ConnectServicePayload
): Promise<LoginSessionRead> {
  return fetchJson<LoginSessionRead>(`/identities/${identityId}/connect/${service}`, {
    method: "POST",
    body: payload ?? {},
  });
}

export function fetchLoginSession(
  sessionId: string,
  signal?: AbortSignal
): Promise<LoginSessionRead> {
  return fetchJson<LoginSessionRead>(`/identities/login-sessions/${sessionId}`, { signal });
}

export function sendLoginSessionInput(
  sessionId: string,
  text: string,
  appendNewline = true
): Promise<LoginSessionRead> {
  return fetchJson<LoginSessionRead>(`/identities/login-sessions/${sessionId}/input`, {
    method: "POST",
    body: { text, append_newline: appendNewline },
  });
}

export function confirmLoginSession(sessionId: string): Promise<LoginSessionRead> {
  return fetchJson<LoginSessionRead>(`/identities/login-sessions/${sessionId}/confirm`, {
    method: "POST",
  });
}

export function cancelLoginSession(sessionId: string): Promise<LoginSessionRead> {
  return fetchJson<LoginSessionRead>(`/identities/login-sessions/${sessionId}/cancel`, {
    method: "POST",
  });
}

export function fetchNetworkStatus(signal?: AbortSignal): Promise<NetworkStatusResponse> {
  return fetchJson<NetworkStatusResponse>("/network/status", { signal });
}

export function updateNetworkSettings(payload: {
  mode: NetworkMode;
  custom_proxy_url?: string | null;
}): Promise<NetworkStatusResponse> {
  return fetchJson<NetworkStatusResponse>("/network/settings", {
    method: "PATCH",
    body: payload,
  });
}

export function discoverModels(
  payload: DiscoverModelsPayload
): Promise<DiscoverModelsResponse> {
  return fetchJson<DiscoverModelsResponse>("/accounts/discover-models", {
    method: "POST",
    body: payload,
  });
}

export function updateAgentBinding(
  agentId: string,
  payload: AgentBindingUpdatePayload
): Promise<AgentBindingRead> {
  return fetchJson<AgentBindingRead>(`/agents/${agentId}/binding`, {
    method: "PATCH",
    body: payload,
  });
}

export function fetchWorkspaces(signal?: AbortSignal): Promise<WorkspaceRead[]> {
  return fetchJson<WorkspaceRead[]>("/workspaces", { signal });
}

export function createWorkspace(payload: WorkspaceCreatePayload): Promise<WorkspaceRead> {
  return fetchJson<WorkspaceRead>("/workspaces", { method: "POST", body: payload });
}

export function deleteWorkspace(workspaceId: string): Promise<void> {
  return fetchJson<void>(`/workspaces/${workspaceId}`, { method: "DELETE" });
}

export function fetchWorkspaceTree(workspaceId: string): Promise<WorkspaceTreeResponse> {
  return fetchJson<WorkspaceTreeResponse>(`/workspaces/${workspaceId}/tree`);
}

export function fetchMissions(signal?: AbortSignal): Promise<MissionSummaryRead[]> {
  return fetchJson<MissionSummaryRead[]>("/missions", { signal });
}

export function fetchMissionDetail(
  missionId: string,
  signal?: AbortSignal
): Promise<MissionDetailRead> {
  return fetchJson<MissionDetailRead>(`/missions/${missionId}`, { signal });
}

export function createMission(payload: MissionCreatePayload): Promise<MissionDetailRead> {
  return fetchJson<MissionDetailRead>("/missions", { method: "POST", body: payload });
}

export function cancelMission(missionId: string): Promise<MissionDetailRead> {
  return fetchJson<MissionDetailRead>(`/missions/${missionId}/cancel`, { method: "POST" });
}

export function applyProposal(proposalId: string): Promise<FileChangeProposalRead> {
  return fetchJson<FileChangeProposalRead>(`/proposals/${proposalId}/apply`, {
    method: "POST",
  });
}

export function rejectProposal(proposalId: string): Promise<FileChangeProposalRead> {
  return fetchJson<FileChangeProposalRead>(`/proposals/${proposalId}/reject`, {
    method: "POST",
  });
}

export function followUpMission(
  missionId: string,
  payload: MissionFollowUpPayload
): Promise<MissionDetailRead> {
  return fetchJson<MissionDetailRead>(`/missions/${missionId}/follow-up`, {
    method: "POST",
    body: payload,
  });
}

export function batchApplyProposals(
  missionId: string,
  proposalIds: string[]
): Promise<BatchApplyResponse> {
  return fetchJson<BatchApplyResponse>(`/missions/${missionId}/proposals/batch-apply`, {
    method: "POST",
    body: { proposal_ids: proposalIds },
  });
}

export function fetchWorkspaceChecks(workspaceId: string): Promise<WorkspaceCheckInfo[]> {
  return fetchJson<WorkspaceCheckInfo[]>(`/workspaces/${workspaceId}/checks`);
}

export function runWorkspaceCheck(
  workspaceId: string,
  checkId: string,
  missionId?: string | null
): Promise<VerificationRunRead> {
  return fetchJson<VerificationRunRead>(`/workspaces/${workspaceId}/checks/${checkId}`, {
    method: "POST",
    body: { mission_id: missionId ?? null },
  });
}

export function getMissionStreamUrl(missionId: string): string {
  return `${API_BASE}/missions/${missionId}/stream`;
}

export function createAgent(payload: AgentCreatePayload): Promise<AgentDefinition> {
  return fetchJson<AgentDefinition>("/agents", { method: "POST", body: payload });
}

export function updateAgent(
  agentId: string,
  payload: AgentUpdatePayload
): Promise<AgentDefinition> {
  return fetchJson<AgentDefinition>(`/agents/${agentId}`, { method: "PUT", body: payload });
}

export function deleteAgent(agentId: string): Promise<void> {
  return fetchJson<void>(`/agents/${agentId}`, { method: "DELETE" });
}

export function createSkill(payload: SkillCreatePayload): Promise<SkillDefinition> {
  return fetchJson<SkillDefinition>("/skills", { method: "POST", body: payload });
}

export function updateSkill(
  skillId: string,
  payload: SkillUpdatePayload
): Promise<SkillDefinition> {
  return fetchJson<SkillDefinition>(`/skills/${skillId}`, { method: "PUT", body: payload });
}

export function deleteSkill(skillId: string): Promise<void> {
  return fetchJson<void>(`/skills/${skillId}`, { method: "DELETE" });
}

export function fetchAnalyticsOverview(
  window: AnalyticsWindow = "24h",
  signal?: AbortSignal
): Promise<AnalyticsOverviewResponse> {
  return fetchJson<AnalyticsOverviewResponse>(`/analytics/overview?window=${window}`, {
    signal,
  });
}

export function clearAnalyticsLogs(): Promise<{ deleted: number }> {
  return fetchJson<{ deleted: number }>("/analytics/logs", { method: "DELETE" });
}

export function syncAccountModels(accountId: string): Promise<AccountSyncResponse> {
  return fetchJson<AccountSyncResponse>(`/accounts/${accountId}/sync-models`, {
    method: "POST",
  });
}

export function syncAllAccountModels(): Promise<SyncAllResponse> {
  return fetchJson<SyncAllResponse>("/accounts/sync-all", {
    method: "POST",
  });
}

export function updateAccountPlanTier(
  accountId: string,
  planTier: string
): Promise<AccountRead> {
  return fetchJson<AccountRead>(`/accounts/${accountId}`, {
    method: "PATCH",
    body: { plan_tier: planTier },
  });
}

export function fetchPoolModels(
  poolName: string,
  signal?: AbortSignal
): Promise<PoolModelsResponse> {
  return fetchJson<PoolModelsResponse>(`/pools/${encodeURIComponent(poolName)}/models`, {
    signal,
  });
}
