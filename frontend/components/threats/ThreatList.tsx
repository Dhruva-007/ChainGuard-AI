"use client";

import React, { useState } from "react";
import { useStore, selectActiveDisruptions } from "@/lib/store";
import { api } from "@/lib/api";
import type { DisruptionEvent } from "@/lib/api";

function severityConfig(s: number) {
  if (s >= 8) return { label: "CRITICAL", color: "text-[#FF4444]", border: "border-[#FF4444]", badge: "bg-[#FF4444]/10 text-[#FF4444]" };
  if (s >= 6) return { label: "HIGH",     color: "text-[#FB923C]", border: "border-[#FB923C]", badge: "bg-[#FB923C]/10 text-[#FB923C]" };
  if (s >= 4) return { label: "MEDIUM",   color: "text-[#FACC15]", border: "border-[#FACC15]", badge: "bg-[#FACC15]/10 text-[#FACC15]" };
  return            { label: "LOW",       color: "text-[#00D4AA]", border: "border-[#00D4AA]", badge: "bg-[#00D4AA]/10 text-[#00D4AA]" };
}

const TYPE_ICONS: Record<string, string> = {
  WEATHER:        "🌪️",
  LABOR:          "⚠️",
  GEOPOLITICAL:   "🏛️",
  INFRASTRUCTURE: "🏗️",
  REGULATORY:     "📋",
  DEMAND_SPIKE:   "📈",
  UNKNOWN:        "❓",
};

function ThreatCard({ disruption }: { disruption: DisruptionEvent }) {
  const { setSelectedDisruption, setRightTab, removeDisruption, addNotification } = useStore();
  const cfg = severityConfig(disruption.severity);
  const [resolving, setResolving] = useState(false);

  const timeAgo = (() => {
    const diff = Date.now() - new Date(disruption.timestamp).getTime();
    const mins = Math.floor(diff / 60_000);
    if (mins < 60)  return `${mins}m ago`;
    const hrs = Math.floor(mins / 60);
    if (hrs < 24)   return `${hrs}h ago`;
    return `${Math.floor(hrs / 24)}d ago`;
  })();

  async function handleResolve(e: React.MouseEvent) {
    e.stopPropagation();
    setResolving(true);
    try {
      await api.resolveDisruption(disruption.id);
      removeDisruption(disruption.id);
      addNotification({ type: "success", title: "Disruption resolved" });
    } catch {
      addNotification({ type: "error", title: "Failed to resolve" });
    } finally {
      setResolving(false);
    }
  }

  return (
    <div
      className="
        mx-3 mb-2 p-3
        rounded-lg
        border border-[#1F2937]
        bg-[#111827]
        hover:border-[#374151]
        transition-all duration-200
        cursor-pointer
        group
      "
      onClick={() => {
        setSelectedDisruption(disruption);
        setRightTab("cascade");
      }}
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-2 mb-2">
        <div className="flex items-center gap-2 min-w-0">
          <span className="text-base flex-shrink-0">
            {TYPE_ICONS[disruption.type] ?? "❓"}
          </span>
          <p className="text-[11px] font-semibold text-white truncate">
            {disruption.title}
          </p>
        </div>
        <span className={`px-1.5 py-0.5 rounded text-[9px] font-bold uppercase tracking-wider ${cfg.badge}`}>
          {cfg.label} {disruption.severity.toFixed(1)}
        </span>
      </div>

      {/* Confidence bar */}
      <div className="mb-2">
        <div className="flex justify-between text-[9px] text-[#6B7280] mb-1">
          <span className="uppercase tracking-tighter">Confidence</span>
          <span className="font-mono">{Math.round(disruption.confidence * 100)}%</span>
        </div>
        <div className="h-1 bg-[#1F2937] rounded-full overflow-hidden">
          <div
            className="h-full bg-[#00D4AA] rounded-full transition-all duration-700"
            style={{ width: `${disruption.confidence * 100}%` }}
          />
        </div>
      </div>

      {/* Footer */}
      <div className="flex items-center justify-between pt-1">
        <span className="text-[9px] text-[#4B5563] font-medium">{timeAgo}</span>
        <button
          onClick={handleResolve}
          disabled={resolving}
          className="text-[10px] text-[#6B7280] hover:text-[#00D4AA] transition-colors duration-150 disabled:opacity-40 uppercase tracking-widest font-bold"
        >
          {resolving ? "..." : "Resolve ✓"}
        </button>
      </div>
    </div>
  );
}

function EmptyThreats() {
  return (
    <div className="flex flex-col items-center justify-center h-48 text-center px-4">
      <div className="w-12 h-12 rounded-full bg-[#00D4AA]/10 flex items-center justify-center mb-3">
        <svg className="w-6 h-6 text-[#00D4AA]" fill="none" stroke="currentColor" viewBox="0 0 24 24">
          <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M9 12l2 2 4-4m5.618-4.016A11.955 11.955 0 0112 2.944a11.955 11.955 0 01-8.618 3.04A12.02 12.02 0 003 9c0 5.591 3.824 10.29 9 11.622 5.176-1.332 9-6.03 9-11.622 0-1.042-.133-2.052-.382-3.016z" />
        </svg>
      </div>
      <p className="text-xs font-bold text-white uppercase tracking-widest">Immunity: 100%</p>
      <p className="text-[10px] text-[#6B7280] mt-1 uppercase tracking-tighter">No active threats detected</p>
    </div>
  );
}

export default function ThreatList() {
  const threats = useStore(selectActiveDisruptions);
  const { loading } = useStore();

  if (loading.disruptions && threats.length === 0) {
    return (
      <div className="px-3 space-y-2">
        {[1, 2, 3].map((i) => (
          <div key={i} className="h-24 rounded-lg bg-[#111827] animate-pulse border border-[#1F2937]" />
        ))}
      </div>
    );
  }

  if (threats.length === 0) return <EmptyThreats />;

  const sorted = [...threats].sort((a, b) => b.severity - a.severity);

  return (
    <div className="py-2 flex flex-col">
      {sorted.map((d) => (
        <ThreatCard key={d.id} disruption={d} />
      ))}
    </div>
  );
}