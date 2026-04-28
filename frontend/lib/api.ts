/**
 * ChainGuard AI — typed API client.
 * All requests go through this module; no component imports fetch/axios directly.
 */

import axios, {
  type AxiosError,
  type AxiosInstance,
  type InternalAxiosRequestConfig,
} from "axios";

// ─────────────────────────────────────────────────────────────────────────────
// Domain types (mirror backend Pydantic schemas)
// ─────────────────────────────────────────────────────────────────────────────

export enum DisruptionType {
  WEATHER        = "WEATHER",
  LABOR          = "LABOR",
  GEOPOLITICAL   = "GEOPOLITICAL",
  INFRASTRUCTURE = "INFRASTRUCTURE",
  REGULATORY     = "REGULATORY",
  DEMAND_SPIKE   = "DEMAND_SPIKE",
  UNKNOWN        = "UNKNOWN",
}

export interface DisruptionEvent {
  id:                       string;
  type:                     DisruptionType | string;
  severity:                 number;
  title:                    string;
  affected_regions:         string[];
  affected_node_ids:        string[];
  estimated_duration_days:  number;
  confidence:               number;
  summary:                  string;
  source:                   string;
  timestamp:                string;
  is_active:                boolean;
  urgency?:                 "MONITOR" | "ACT_SOON" | "ACT_NOW";
  estimated_revenue_at_risk_usd?: number;
}

export interface ShipmentStatus {
  id:                  string;
  origin_node_id:      string;
  destination_node_id: string;
  current_node_id:     string;
  cargo_description:   string;
  priority:            number;
  estimated_arrival:   string;
  status:              string;
  delay_hours:         number;
  revenue_value:       number;
  customer_id:         string;
  carrier_id?:         string;
  route_ids?:          string[];
}

export interface AffectedNodeDetail {
  node_name:             string;
  node_type:             string;
  severity:              number;
  delay_hours:           number;
  time_to_impact_hours:  number;
  probability_of_impact: number;
  affected_shipment_ids: string[];
  depth_from_origin:     number;
}

export interface CascadeResult {
  disruption_id:            string;
  origin_nodes:             string[];
  disruption_type:          string;
  affected_nodes:           Record<string, AffectedNodeDetail>;
  total_affected_shipments: number;
  total_revenue_at_risk:    number;
  max_delay_hours:          number;
  cascade_depth:            number;
  generated_at:             string;
}

export interface ResponseRecommendation {
  rank:                         number;
  action_type:                  string;
  description:                  string;
  estimated_cost_usd:           number;
  estimated_time_savings_hours: number;
  confidence:                   number;
  tradeoffs:                    string;
  auto_executable:              boolean;
}

export interface ImmunityScore {
  score:               number;
  active_threats:      number;
  auto_resolved_today: number;
  cascades_prevented:  number;
  revenue_protected:   number;
  last_updated:        string;
}

export interface FragilityScore {
  node_id:             string;
  node_name:           string;
  node_type:           string;
  fragility_score:     number;
  affected_shipments:  number;
  revenue_at_risk:     number;
  max_delay_hours:     number;
  cascade_depth:       number;
}

export interface NetworkNode {
  id:                   string;
  name:                 string;
  type:                 string;
  lat:                  number;
  lng:                  number;
  capacity:             number;
  reliability_score:    number;
  avg_processing_hours: number;
  current_congestion:   number;
  region:               string;
  country:              string;
}

export interface NetworkEdge {
  id:                   string;
  source_node_id:       string;
  target_node_id:       string;
  mode:                 string;
  avg_transit_hours:    number;
  reliability_weight:   number;
  capacity_utilization: number;
  cost_per_unit:        number;
  is_active:            boolean;
}

export interface RedteamScenario {
  scenario_title:       string;
  scenario_description: string;
  probability_percent:  number;
  severity_if_occurs:   number;
  affected_node_ids:    string[];
  early_warning_signs:  string;
  recommended_hedge:    string;
  time_horizon_days:    number;
}

export interface Language {
  code: string;
  name: string;
}

// ─────────────────────────────────────────────────────────────────────────────
// Custom error
// ─────────────────────────────────────────────────────────────────────────────

export class ApiError extends Error {
  status: number;
  detail: unknown;
  constructor(message: string, status: number, detail?: unknown) {
    super(message);
    this.name   = "ApiError";
    this.status = status;
    this.detail = detail;
    Object.setPrototypeOf(this, ApiError.prototype);
  }
}

// ─────────────────────────────────────────────────────────────────────────────
// Axios instance
// ─────────────────────────────────────────────────────────────────────────────

const BASE_URL =
  typeof window !== "undefined"
    ? (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000")
    : (process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000");

const http: AxiosInstance = axios.create({
  baseURL: BASE_URL,
  timeout: 30_000,
  headers: { "Content-Type": "application/json" },
});

http.interceptors.request.use((cfg: InternalAxiosRequestConfig) => cfg);

http.interceptors.response.use(
  (r) => r,
  (err: AxiosError<{ detail?: string | unknown[] }>) => {
    if (!err.response) {
      throw new ApiError(err.message ?? "Network error", 0);
    }
    const { status, data } = err.response;
    let msg = `Request failed (${status})`;
    if (typeof data?.detail === "string") msg = data.detail;
    else if (Array.isArray(data?.detail) && data.detail.length > 0) {
      const first = data.detail[0] as { msg?: string };
      if (first.msg) msg = first.msg;
    }
    throw new ApiError(msg, status, data?.detail);
  }
);

async function get<T>(path: string, params?: Record<string, unknown>): Promise<T> {
  const r = await http.get<T>(path, { params });
  return r.data;
}

async function post<T>(path: string, body?: unknown, params?: Record<string, unknown>): Promise<T> {
  const r = await http.post<T>(path, body, { params });
  return r.data;
}

async function del<T>(path: string): Promise<T> {
  const r = await http.delete<T>(path);
  return r.data;
}

async function patch<T>(path: string, body?: unknown): Promise<T> {
  const r = await http.patch<T>(path, body);
  return r.data;
}

// ─────────────────────────────────────────────────────────────────────────────
// API surface
// ─────────────────────────────────────────────────────────────────────────────

export const api = {
  // Health
  getHealth: ()       => get<Record<string, unknown>>("/health/"),
  getMetrics: ()      => get<Record<string, unknown>>("/health/metrics"),

  // Graph
  getNodes: ()        => get<{ nodes: NetworkNode[]; total: number }>("/graph/nodes").catch(() => ({ nodes: [], total: 0 })),
  getEdges: ()        => get<{ edges: NetworkEdge[]; total: number }>("/graph/edges").catch(() => ({ edges: [], total: 0 })),
  getGraphSummary: () => get<Record<string, unknown>>("/graph/summary"),

  // Disruptions
  getDisruptions: ()  => get<{ disruptions: DisruptionEvent[]; total: number }>("/disruptions/"),
  getDisruptionById: (id: string, runCascade = true) =>
    get<{ disruption: DisruptionEvent; cascade_result: CascadeResult | null }>(`/disruptions/${id}`, { run_cascade: runCascade }),
  createDisruption: (data: Partial<DisruptionEvent>) => post<{ disruption: DisruptionEvent }>("/disruptions/", data),
  injectDemoDisruption: (idx?: number) =>
    post<{ disruption: DisruptionEvent }>("/disruptions/demo", undefined, idx !== undefined ? { scenario_index: idx } : undefined),
  resolveDisruption: (id: string) => del<{ id: string; is_active: boolean }>(`/disruptions/${id}`),
  getRecommendations: (id: string) =>
    get<{ disruption_id: string; recommendations: ResponseRecommendation[]; cascade_summary: Record<string, number> }>(`/disruptions/${id}/recommendations`),

  // Shipments
  getShipments: ()    => get<{ shipments: ShipmentStatus[]; total: number }>("/shipments/"),
  getAtRiskShipments: () => get<{ shipments: ShipmentStatus[]; total: number }>("/shipments/at-risk"),
  getAnomalies: ()    => get<Record<string, unknown>>("/shipments/anomalies"),
  updateShipment: (id: string, updates: Record<string, unknown>) => patch<unknown>(`/shipments/${id}`, updates),

  // Cascade
  simulateCascade: (data: {
    node_ids: string[];
    severity: number;
    disruption_type: string;
    duration_hours: number;
  }) => post<CascadeResult>("/cascade/simulate", data),
  getFragilityScores: () => get<{ fragility_scores: FragilityScore[]; total: number }>("/cascade/fragility"),
  explainCascade: (data: { cascade_result: CascadeResult; disruption: Partial<DisruptionEvent> }) =>
    post<{ explanation: string }>("/cascade/explain", data),
  getRedteamAnalysis: (forceRefresh = false) =>
    get<{ scenarios: RedteamScenario[]; timestamp: string }>("/cascade/redteam", { force_refresh: forceRefresh }),

  // Assistant
  chat: (clientId: string, message: string) =>
    post<{ response: string; timestamp: string }>("/assistant/chat", { client_id: clientId, message }),
  getSuggestedQuestions: () =>
    get<{ questions: string[] }>("/assistant/suggested-questions"),
  whatIf: (data: { scenario: string; affected_nodes: string[]; severity?: number; duration_hours?: number }) =>
    post<{ analysis: string; predicted_cascade: CascadeResult }>("/assistant/what-if", data),

  // Translation
  getLanguages: ()    => get<{ languages: Language[] }>("/translate/languages"),
  translateText: (text: string, target: string) =>
    post<{ translated: string }>("/translate/text", { text, target_language: target }),
  translateDisruption: (disruption: DisruptionEvent, target: string) =>
    post<{ disruption: DisruptionEvent }>("/translate/disruption", { disruption, target_language: target }),
  translateBatch: (texts: string[], target: string) =>
    post<{ translations: Record<string, string> }>("/translate/batch", { texts, target_language: target }),
} as const;

export { http as axiosInstance };