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

export interface AgentDefinition {
  slug: string;
  name: string;
  role_title: string;
  department: string;
  preferred_pool: string;
  model_override: string | null;
  skills: string[];
  allowed_tools: string[];
  system_prompt: string;
  source_file: string;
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
