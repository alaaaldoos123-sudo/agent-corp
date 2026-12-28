export type ProviderType =
  | "gemini"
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
  label: string;
  provider: ProviderType;
  auth_type: AuthType;
  base_url: string | null;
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
