"use client";

import React, { useEffect, useRef, useState, useCallback, useMemo } from "react";
import dynamic from "next/dynamic";
import { useStore, selectActiveDisruptions } from "@/lib/store";
import { api } from "@/lib/api";
import { useWebSocket } from "@/lib/websocket";
import TopBar from "@/components/layout/TopBar";
import LeftPanel from "@/components/layout/LeftPanel";
import RightPanel from "@/components/layout/RightPanel";
import NotificationStack from "@/components/ui/NotificationStack";

// Heavy map — dynamic import (no SSR)
const SupplyChainGlobe = dynamic(
  () => import("@/components/map/SupplyChainGlobe"),
  {
    ssr: false,
    loading: () => (
      <div className="w-full h-full flex items-center justify-center bg-[#0A0E1A]">
        <div className="text-[#00D4AA] text-sm animate-pulse">
          Initializing Supply Chain Network...
        </div>
      </div>
    )
  }
);

// ─────────────────────────────────────────────────────────────────────────────
// MapViewToggle
// ─────────────────────────────────────────────────────────────────────────────
function MapViewToggle() {
  const { mapMode, setMapMode } = useStore();
  const modes = [
    { id: "live", label: "Live" },
    { id: "cascade", label: "Cascade" },
    { id: "fragility", label: "Fragility" },
  ] as const;

  return (
    <div className="flex items-center gap-1 bg-white/5 backdrop-blur-md border border-white/10 rounded-xl p-1 shadow-lg">
      {modes.map((m) => (
        <button
          key={m.id}
          onClick={() => setMapMode(m.id)}
          className={`px-3 py-1.5 text-[10px] font-medium uppercase tracking-widest rounded-md transition-all duration-150 ${mapMode === m.id
            ? "text-white bg-white/10"
            : "text-gray-400 hover:text-white hover:bg-white/5"
            }`}
        >
          {m.label}
        </button>
      ))}
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Main dashboard page
// ─────────────────────────────────────────────────────────────────────────────

const WS_CLIENT_ID = `dashboard-${Date.now()}`;
const POLL_MS = { disruptions: 30_000, immunity: 60_000, shipments: 120_000 };

export default function DashboardPage() {
  const {
    nodes, edges, setNodes, setEdges,
    disruptions, setDisruptions,
    shipments, setShipments,
    setImmunityScore,
    fragilities, setFragilities,
    cascadeResult, setCascadeResult,
    selectedDisruption,
    setLoading, isCascadeActive,
    setIsCascadeActive,
    mapMode,
  } = useStore();

  const activeDisruptions = useStore(selectActiveDisruptions);
  const cascadeDebounce = useRef<ReturnType<typeof setTimeout> | null>(null);
  const [isBooting, setIsBooting] = useState(true);

  // WebSocket
  const { connected } = useWebSocket(WS_CLIENT_ID);

  // ── Initial load ───────────────────────────────────────────────────────
  useEffect(() => {
    let alive = true;

    async function boot() {
      try {
        const [disRes, shipRes, graphRes] = await Promise.allSettled([
          api.getDisruptions(),
          api.getShipments(),
          api.getHealth(),
        ]);

        if (!alive) return;

        if (disRes.status === "fulfilled") setDisruptions(disRes.value.disruptions);
        if (shipRes.status === "fulfilled") setShipments(shipRes.value.shipments);

        const [nodeRes, edgeRes, fragRes] = await Promise.allSettled([
          api.getNodes(),
          api.getEdges(),
          api.getFragilityScores(),
        ]);

        if (!alive) return;

        if (nodeRes.status === "fulfilled") setNodes(nodeRes.value.nodes);
        if (edgeRes.status === "fulfilled") setEdges(edgeRes.value.edges);
        if (fragRes.status === "fulfilled") setFragilities(fragRes.value.fragility_scores);

        if (graphRes.status === "fulfilled") {
          const h = graphRes.value as any;
          // FIX: Use null check, not truthy — score of 0 is valid
          if (h.immunity_score != null) setImmunityScore(h.immunity_score);
        }
      } catch { /* silent */ } finally {
        if (alive) setIsBooting(false);
      }
    }

    boot();
    return () => { alive = false; };
  }, []);

  // ── Polling ────────────────────────────────────────────────────────────
  useEffect(() => {
    const disruptionTimer = setInterval(async () => {
      setLoading("disruptions", true);
      try {
        const r = await api.getDisruptions();
        setDisruptions(r.disruptions);
      } catch { /* silent */ } finally {
        setLoading("disruptions", false);
      }
    }, POLL_MS.disruptions);

    const immunityTimer = setInterval(async () => {
      try {
        const h = await api.getHealth() as any;
        // FIX: Use null check, not truthy — score of 0 is valid
        if (h.immunity_score != null) setImmunityScore(h.immunity_score);
      } catch { /* silent */ }
    }, POLL_MS.immunity);

    const shipmentTimer = setInterval(async () => {
      setLoading("shipments", true);
      try {
        const r = await api.getShipments();
        setShipments(r.shipments);
      } catch { /* silent */ } finally {
        setLoading("shipments", false);
      }
    }, POLL_MS.shipments);

    return () => {
      clearInterval(disruptionTimer);
      clearInterval(immunityTimer);
      clearInterval(shipmentTimer);
    };
  }, []);

  // ── Cascade on disruption select ───────────────────────────────────────
  const runCascade = useCallback(async (d: typeof selectedDisruption) => {
    if (!d) return;
    if (cascadeDebounce.current) clearTimeout(cascadeDebounce.current);

    cascadeDebounce.current = setTimeout(async () => {
      setLoading("cascade", true);
      setIsCascadeActive(true);
      try {
        const result = await api.simulateCascade({
          node_ids: d.affected_node_ids ?? [],
          severity: d.severity,
          disruption_type: d.type as string,
          duration_hours: (d.estimated_duration_days ?? 2) * 24,
        });
        setCascadeResult(result);
      } catch { /* silent */ } finally {
        setLoading("cascade", false);
      }
    }, 400);
  }, [setLoading, setIsCascadeActive, setCascadeResult]);

  useEffect(() => {
    if (selectedDisruption) runCascade(selectedDisruption);
  }, [selectedDisruption, runCascade]);

  // Issue 2: Translation effect
  const { language, setTranslations, translations } = useStore();
  useEffect(() => {
    async function runTranslate() {
      const apiBase = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";
      const { translateDashboard } = await import("@/lib/translate");
      const results = await translateDashboard(language, apiBase);
      setTranslations(results);
    }
    runTranslate();
  }, [language, setTranslations]);

  if (isBooting) {
    return (
      <div className="fixed inset-0 bg-[#0A0E1A] flex items-center justify-center z-[100]">
        <div className="flex flex-col items-center gap-4">
          <div className="w-10 h-10 rounded-full border-2 border-[#00D4AA] border-t-transparent animate-spin" />
          <p className="text-[#6B7280] text-xs tracking-widest uppercase">Initializing Intelligence...</p>
        </div>
      </div>
    );
  }

  return (
    <div className="flex flex-col h-screen bg-[#0A0E1A] overflow-hidden">

      {/* TOP BAR - fixed height */}
      <header className="h-14 flex-shrink-0 flex items-center justify-between 
        px-4 border-b border-[#1F2937] bg-[#0A0E1A] z-40">
        <TopBar connected={connected} />
      </header>

      {/* MAIN CONTENT - fills remaining height */}
      <main className="flex-1 flex overflow-hidden min-h-0">

        {/* LEFT PANEL */}
        <aside className="w-[280px] flex-shrink-0 flex flex-col 
          border-r border-[#1F2937] overflow-y-auto overflow-x-hidden
          bg-[#0A0E1A]">
          <LeftPanel />
        </aside>

        {/* CENTER MAP - flex-1 fills remaining */}
        <div className="flex-1 relative min-w-0 overflow-hidden bg-[#0A0E1A]">

          {/* MAP OVERLAYS */}
          <div className="absolute top-4 left-1/2 -translate-x-1/2 z-20">
            <MapViewToggle />
          </div>

          {mapMode === "cascade" && cascadeResult && (
            <div className="absolute bottom-6 left-1/2 -translate-x-1/2 z-20 pointer-events-none">
              <div className="flex items-center gap-2 bg-[#FF4444]/10 border border-[#FF4444]/30 px-4 py-2 rounded-full backdrop-blur-md">
                <div className="w-2 h-2 rounded-full bg-[#FF4444] animate-pulse" />
                <span className="text-[10px] text-[#FF4444] font-bold uppercase tracking-widest">
                  Cascade Simulation Active
                </span>
              </div>
            </div>
          )}

          {/* THE MAP */}
          <div className="relative w-full h-full" style={{ isolation: 'isolate' }}>
            <SupplyChainGlobe
              nodes={nodes}
              edges={edges}
              shipments={shipments}
              disruptions={activeDisruptions}
              cascadeResult={cascadeResult}
              selectedMode={mapMode}
              onNodeSelect={(node) => useStore.getState().setSelectedNodeId(node.id)}
              isCascadeAnimating={isCascadeActive}
              fragilityScores={fragilities}
            />
          </div>
        </div>

        {/* RIGHT PANEL */}
        <aside className="w-[320px] flex-shrink-0 flex flex-col 
          border-l border-[#1F2937] overflow-hidden
          bg-[#0A0E1A]">
          <RightPanel />
        </aside>

      </main>

      {/* Toast notifications */}
      <div className="fixed bottom-0 right-0 z-[60]">
        <NotificationStack />
      </div>
    </div>
  );
}