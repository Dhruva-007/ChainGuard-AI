import { create } from "zustand";
import { subscribeWithSelector } from "zustand/middleware";
import type {
  DisruptionEvent,
  ShipmentStatus,
  ImmunityScore,
  CascadeResult,
  NetworkNode,
  NetworkEdge,
  FragilityScore,
  RedteamScenario,
} from "./api";

// ─────────────────────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────────────────────

export type RightTab  = "assistant" | "redteam" | "cascade";
export type LeftTab   = "threats"   | "metrics";
export type MapMode   = "live"      | "cascade" | "fragility";

export interface ChatMessage {
  id:        string;
  role:      "user" | "assistant" | "system";
  content:   string;
  timestamp: string;
}

export interface Notification {
  id:       string;
  type:     "info" | "success" | "warning" | "error";
  title:    string;
  message?: string;
}

// ─────────────────────────────────────────────────────────────────────────────
// Store interface
// ─────────────────────────────────────────────────────────────────────────────

export interface Store {
  // Graph data
  nodes:     NetworkNode[];
  edges:     NetworkEdge[];

  // Domain data
  disruptions:     DisruptionEvent[];
  shipments:       ShipmentStatus[];
  immunityScore:   ImmunityScore | null;
  cascadeResult:   CascadeResult | null;
  fragilities:     FragilityScore[];
  redteamScenarios: RedteamScenario[];

  // UI state
  selectedDisruption: DisruptionEvent | null;
  selectedNodeId:     string | null;
  rightTab:           RightTab;
  leftTab:            LeftTab;
  mapMode:            MapMode;
  language:           string;
  translations:       Record<string, string>;
  isCascadeActive:    boolean;

  // Chat
  chatMessages:  ChatMessage[];
  isChatLoading: boolean;

  // Loading flags
  loading: {
    disruptions:  boolean;
    shipments:    boolean;
    cascade:      boolean;
    redteam:      boolean;
    graph:        boolean;
  };

  // Notifications (toast)
  notifications: Notification[];

  // ── Actions ──────────────────────────────────────────────────────────
  setNodes:              (v: NetworkNode[])      => void;
  setEdges:              (v: NetworkEdge[])      => void;
  setDisruptions:        (v: DisruptionEvent[])  => void;
  addDisruption:         (v: DisruptionEvent)    => void;
  removeDisruption:      (id: string)            => void;
  setShipments:          (v: ShipmentStatus[])   => void;
  setImmunityScore:      (v: ImmunityScore)      => void;
  setCascadeResult:      (v: CascadeResult|null) => void;
  setFragilities:        (v: FragilityScore[])   => void;
  setRedteamScenarios:   (v: RedteamScenario[])  => void;
  setSelectedDisruption: (v: DisruptionEvent|null) => void;
  setSelectedNodeId:     (v: string|null)        => void;
  setRightTab:           (v: RightTab)           => void;
  setLeftTab:            (v: LeftTab)            => void;
  setMapMode:            (v: MapMode)            => void;
  setLanguage:           (v: string)             => void;
  setTranslations:       (v: Record<string, string>) => void;
  setIsCascadeActive:    (v: boolean)            => void;
  addChatMessage:        (v: ChatMessage)        => void;
  setChatLoading:        (v: boolean)            => void;
  clearChat:             ()                      => void;
  setLoading:            (key: keyof Store["loading"], v: boolean) => void;
  addNotification:       (n: Omit<Notification, "id">) => void;
  removeNotification:    (id: string) => void;
  reset:                 () => void;
}

// ─────────────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────────────

function uid(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
}

const initialLoading: Store["loading"] = {
  disruptions: false,
  shipments:   false,
  cascade:     false,
  redteam:     false,
  graph:       false,
};

// ─────────────────────────────────────────────────────────────────────────────
// Store
// ─────────────────────────────────────────────────────────────────────────────

export const useStore = create<Store>()(
  subscribeWithSelector((set) => ({
    // Data
    nodes:             [],
    edges:             [],
    disruptions:       [],
    shipments:         [],
    immunityScore:     null,
    cascadeResult:     null,
    fragilities:       [],
    redteamScenarios:  [],

    // UI
    selectedDisruption: null,
    selectedNodeId:     null,
    rightTab:           "assistant",
    leftTab:            "threats",
    mapMode:            "live",
    language:           "en",
    translations:       {},
    isCascadeActive:    false,

    // Chat
    chatMessages:  [],
    isChatLoading: false,

    // Loading
    loading: { ...initialLoading },

    // Notifications
    notifications: [],

    // Actions
    setNodes:     (v) => set({ nodes: v }),
    setEdges:     (v) => set({ edges: v }),

    setDisruptions: (v) => set({ disruptions: v }),
    addDisruption:  (v) =>
      set((s) => ({
        disruptions: s.disruptions.some((d) => d.id === v.id)
          ? s.disruptions.map((d) => (d.id === v.id ? v : d))
          : [v, ...s.disruptions],
      })),
    removeDisruption: (id) =>
      set((s) => ({
        disruptions:       s.disruptions.filter((d) => d.id !== id),
        selectedDisruption:
          s.selectedDisruption?.id === id ? null : s.selectedDisruption,
      })),

    setShipments:        (v) => set({ shipments: v }),
    setImmunityScore:    (v) => set({ immunityScore: v }),
    setCascadeResult:    (v) => set({ cascadeResult: v }),
    setFragilities:      (v) => set({ fragilities: v }),
    setRedteamScenarios: (v) => set({ redteamScenarios: v }),
    setSelectedDisruption: (v) => set({ selectedDisruption: v }),
    setSelectedNodeId:   (v) => set({ selectedNodeId: v }),
    setRightTab:         (v) => set({ rightTab: v }),
    setLeftTab:          (v) => set({ leftTab: v }),
    setMapMode:          (v) => set({ mapMode: v }),
    setLanguage:         (v) => set({ language: v }),
    setTranslations:     (v) => set({ translations: v }),
    setIsCascadeActive:  (v) => set({ isCascadeActive: v }),

    addChatMessage: (v) =>
      set((s) => ({
        chatMessages: [...s.chatMessages.slice(-99), v],
      })),
    setChatLoading: (v) => set({ isChatLoading: v }),
    clearChat:      ()  => set({ chatMessages: [] }),

    setLoading: (key, v) =>
      set((s) => ({ loading: { ...s.loading, [key]: v } })),

    addNotification: (n) =>
      set((s) => ({
        notifications: [
          ...s.notifications.slice(-4),
          { ...n, id: uid() },
        ],
      })),
    removeNotification: (id) =>
      set((s) => ({
        notifications: s.notifications.filter((n) => n.id !== id),
      })),

    reset: () =>
      set({
        disruptions:        [],
        shipments:          [],
        cascadeResult:      null,
        selectedDisruption: null,
        chatMessages:       [],
        loading:            { ...initialLoading },
        notifications:      [],
      }),
  }))
);

// Convenient typed selectors
export const selectActiveDisruptions = (s: Store) =>
  s.disruptions.filter((d) => d.is_active);

export const selectCriticalDisruptions = (s: Store) =>
  s.disruptions.filter((d) => d.is_active && d.severity >= 7);

export const selectImmunityScore = (s: Store) =>
  s.immunityScore?.score ?? 100;