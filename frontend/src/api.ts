/** Typed access to the NOVA backend.
 *
 * Every failure is turned into a `NovaError` carrying a machine-readable kind,
 * so the UI can show the right calm explanation instead of a stack trace.
 */

export type Tone = "neutral" | "accent" | "warn" | "danger" | "good";

export interface SourceRef {
  kind: string;
  id: string;
  label: string;
  occurred_at?: string | null;
}

export interface ChangeView {
  id: string;
  change_type: string;
  entity_key: string;
  entity_name: string;
  headline: string;
  previous_value: string | null;
  new_value: string | null;
  delta: string | null;
  delta_amount: number | null;
  annualized_impact: number | null;
  significance: number;
  evidence: string[];
  sources: SourceRef[];
  occurs_at: string | null;
  detected_at: string;
  language: string;
}

export interface ActionView {
  id: string;
  action_type: string;
  label: string;
  description: string;
  status: string;
  requires_confirmation: boolean;
  is_irreversible: boolean;
  is_externally_visible: boolean;
  payload: Record<string, unknown>;
  result: string | null;
}

export interface AgentRunView {
  id: string;
  created_at: string;
  agent: string;
  model_id: string;
  trace_id: string;
  duration_ms: number;
  input_tokens: number;
  output_tokens: number;
  cycles: number;
  tool_calls: { name: string; input: Record<string, unknown>; success: boolean }[];
  decision_summary: string | null;
  error: string | null;
}

export interface AttentionItem {
  id: string;
  status: string;
  priority: string;
  score: number;
  category: string;
  title: string;
  what_happened: string;
  why_it_matters: string;
  recommendation: string;
  reasoning: string;
  language: string;
  change: ChangeView | null;
  sources: SourceRef[];
  actions: ActionView[];
  security_flag: Record<string, unknown> | null;
  agent_runs: AgentRunView[];
  created_at: string;
}

export interface TimelineEvent {
  id: string;
  occurs_at: string;
  kind: string;
  title: string;
  subtitle: string | null;
  detail: string | null;
  entity_key: string | null;
  category: string;
  priority: string;
  attention_item_id: string | null;
}

export interface PlanStep {
  id: string;
  occurs_at: string;
  title: string;
  detail: string | null;
  step_kind: string;
  is_estimate: boolean;
  estimate_basis: string | null;
  creates_reminder: boolean;
  reminder: ReminderView | null;
}

export interface Assumption {
  key: string;
  label: string;
  minutes: number | null;
  source: string;
  is_estimate: boolean;
}

export interface PlanView {
  id: string;
  plan_type: string;
  title: string;
  summary: string;
  status: string;
  anchor_at: string;
  anchor_title: string;
  assumptions: Assumption[];
  steps: PlanStep[];
  attention_item_id: string | null;
}

export interface ReminderView {
  id: string;
  kind: "reminder" | "alarm";
  title: string;
  body: string;
  fire_at: string;
  status: string;
  plan_id: string | null;
}

export interface EngineStatus {
  engine: "bedrock" | "local";
  provider_setting: string;
  model_id: string;
  region: string;
  degraded: boolean;
  reason: string | null;
}

export interface HomeData {
  greeting: string;
  user_name: string | null;
  language: string;
  data_mode: "demo" | "live";
  reasoning: EngineStatus;
  needs_attention: AttentionItem[];
  today: TimelineEvent[];
  upcoming: TimelineEvent[];
  plans: PlanView[];
  changes: ChangeView[];
  handled: { id: string; title: string; category: string; score: number }[];
  watching_count: number;
  attention: { reviewed_this_week: number; surfaced: number; handled_quietly: number };
  last_pulse: { at: string | null; stats: Record<string, unknown> };
}

export interface SettingsData {
  language: string;
  sensitivity: "high" | "balanced" | "low";
  autonomy: "assisted" | "balanced" | "autopilot";
  timezone: string;
  store_content: boolean;
  retention_days: number;
  onboarded: boolean;
  data_mode: "demo" | "live";
  display_name: string | null;
  languages: { code: string; name: string; nativeName: string }[];
  reasoning: EngineStatus;
}

export interface EntityView {
  entity_key: string;
  kind: string;
  name: string;
  vendor: string | null;
  amount: number | null;
  currency: string;
  billing_period: string;
  next_occurrence: string | null;
  first_seen: string;
  last_seen: string;
  history: { amount?: number | null; at?: string; currency?: string }[];
  active: boolean;
}

export interface FilteredRow {
  id: string;
  title: string;
  summary: string;
  sender: string;
  category: string;
  disposition: string;
  importance: number;
  received_at: string;
}

export interface AuditRow {
  id: string;
  action_type: string;
  actor: string;
  outcome: string;
  authority: string;
  subject: string | null;
  created_at: string;
}

export interface IntegrationRow {
  provider: string;
  connected: boolean;
  status: string;
  account_email: string | null;
  scopes: string[];
  last_sync_at: string | null;
  error: string | null;
}

/** A permission NOVA asks Google for, in words the user can check against the
 *  consent screen they are about to see. */
export interface GoogleScope {
  scope: string;
  label?: string;
  detail?: string;
}

export interface GoogleConnect {
  authorization_url: string;
  expires_in_seconds: number;
  scopes: GoogleScope[];
}

export interface GoogleProviderStatus {
  status: string;
  account_email: string | null;
  last_sync_at: string | null;
  expires_at: string | null;
  scopes: string[];
}

export type GoogleStatus = Record<"gmail" | "google_calendar", GoogleProviderStatus>;

export class NovaError extends Error {
  constructor(
    public kind: string,
    public status: number,
    message?: string,
  ) {
    super(message ?? kind);
    this.name = "NovaError";
  }
}

let language = "en";
export function setApiLanguage(code: string) {
  language = code;
}

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api${path}`, {
      ...init,
      headers: {
        "Content-Type": "application/json",
        "X-NOVA-Language": language,
        ...(init?.headers ?? {}),
      },
    });
  } catch {
    throw new NovaError("offline", 0);
  }

  if (!response.ok) {
    let kind = `http_${response.status}`;
    try {
      const body = await response.json();
      const detail = body?.detail;
      if (typeof detail === "string") kind = detail;
      else if (detail?.kind) kind = detail.kind;
    } catch {
      /* the body was not JSON; the status code is enough */
    }
    throw new NovaError(kind, response.status);
  }

  if (response.status === 204) return undefined as T;
  return (await response.json()) as T;
}

const post = <T>(path: string, body?: unknown) =>
  request<T>(path, { method: "POST", body: body ? JSON.stringify(body) : "{}" });

export const api = {
  health: () => request<{ reasoning: EngineStatus }>("/health"),
  home: () => request<HomeData>("/home"),
  attention: (status = "needs_attention") =>
    request<{ items: AttentionItem[] }>(`/attention?status=${status}`),
  attentionDetail: (id: string) =>
    request<AttentionItem & { plans: PlanView[]; related_timeline: TimelineEvent[] }>(
      `/attention/${id}`,
    ),
  explain: (id: string) =>
    request<{
      title: string;
      reasoning: string;
      steps: { kind: string; text: string }[];
      agent_runs: AgentRunView[];
      engine: string;
      security_flag: Record<string, unknown> | null;
    }>(`/explain/${id}`),
  setItemStatus: (id: string, status: string) =>
    post<AttentionItem>(`/attention/${id}/status`, { status }),

  timeline: () => request<{ now: string; events: TimelineEvent[]; plans: PlanView[] }>("/timeline"),
  changes: () => request<{ changes: ChangeView[] }>("/changes"),
  watching: () =>
    request<{
      entities: EntityView[];
      subscription_count: number;
      estimated_monthly_usd: number;
    }>("/watching"),

  /** What NOVA read and deliberately did not surface. */
  filtered: () =>
    request<{ count: number; by_disposition: Record<string, number>; items: FilteredRow[] }>(
      "/filtered",
    ),

  activity: () => request<{ runs: AgentRunView[]; engine: string }>("/activity"),

  plans: () => request<{ plans: PlanView[] }>("/plans"),
  decidePlan: (id: string, accept: boolean) =>
    post<PlanView>(`/plans/${id}/decision`, { accept, set_reminders: true }),

  reminders: () =>
    request<{ reminders: ReminderView[]; delivery: Record<string, unknown> }>("/reminders"),
  setReminder: (id: string, status: string) =>
    post<ReminderView>(`/reminders/${id}/status`, { status }),

  prepareAction: (id: string) =>
    post<{ action: ActionView; confirmation_token: string; warning: Record<string, unknown> }>(
      `/actions/${id}/prepare`,
    ),
  executeAction: (id: string, token: string, parameters: Record<string, unknown> = {}) =>
    post<ActionView>(`/actions/${id}/execute`, {
      confirmation_token: token,
      parameters,
    }),
  rejectAction: (id: string) => post<ActionView>(`/actions/${id}/reject`),

  ask: (question: string) =>
    post<{ answer: string; highlights: string[]; agent_run: AgentRunView; engine: string }>(
      "/ask",
      { question },
    ),

  pulse: () => post<Record<string, number>>("/pulse"),

  settings: () => request<SettingsData>("/settings"),
  updateSettings: (patch: Partial<SettingsData>) =>
    request<SettingsData>("/settings", { method: "PUT", body: JSON.stringify(patch) }),

  integrations: () =>
    request<{ integrations: IntegrationRow[]; oauth_configured: boolean; data_mode: string }>(
      "/integrations",
    ),
  connectGoogle: () => request<GoogleConnect>("/integrations/google/connect"),
  googleStatus: () => request<GoogleStatus>("/integrations/google/status"),
  /** One grant covers Gmail and Calendar, so disconnecting is one act: revoke
   *  at Google, destroy both stored credentials, fall back to demo data. */
  disconnectGoogle: () =>
    post<{
      disconnected: boolean;
      revoked_at_google: boolean;
      credentials_deleted: number;
      data_mode: "demo";
    }>("/integrations/google/disconnect"),
  disconnect: (provider: string) =>
    request<{ disconnected: boolean }>(`/integrations/${provider}`, { method: "DELETE" }),

  demoStatus: () => request<{ seeded: boolean; scenarios: unknown[] }>("/demo/status"),
  seedDemo: () => post<Record<string, unknown>>("/demo/seed"),

  auditLog: () => request<{ events: AuditRow[] }>("/privacy/audit"),
  exportData: () => request<Record<string, unknown>>("/privacy/export"),
  deleteData: () => post<{ deleted: Record<string, number> }>("/privacy/delete", { confirm: "DELETE" }),
};
