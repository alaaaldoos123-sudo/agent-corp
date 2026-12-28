export interface HealthResponse {
  status: "ok" | "degraded";
  app_name: string;
  version: string;
  database: "connected" | "unavailable";
  agents_count: number;
  skills_count: number;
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

const API_BASE = "/api/v1";

export async function fetchJson<T>(path: string, signal?: AbortSignal): Promise<T> {
  const response = await fetch(`${API_BASE}${path}`, {
    headers: { Accept: "application/json" },
    signal,
  });

  if (!response.ok) {
    throw new Error(`API request failed (${response.status}): ${path}`);
  }

  return (await response.json()) as T;
}

export function fetchHealth(signal?: AbortSignal): Promise<HealthResponse> {
  return fetchJson<HealthResponse>("/health", signal);
}

export function fetchAgents(signal?: AbortSignal): Promise<AgentListResponse> {
  return fetchJson<AgentListResponse>("/agents", signal);
}

export function fetchSkills(signal?: AbortSignal): Promise<SkillListResponse> {
  return fetchJson<SkillListResponse>("/skills", signal);
}
