"use client";

import React from "react";
import { useStore, selectActiveDisruptions } from "@/lib/store";
import ImmunityScoreCard from "@/components/dashboard/ImmunityScoreCard";
import ThreatList from "@/components/threats/ThreatList";
import MetricsPanel from "@/components/dashboard/MetricsPanel";

export default function LeftPanel() {
  const { leftTab, setLeftTab } = useStore();
  const activeDisruptions = useStore(selectActiveDisruptions);

  return (
    <div className="flex flex-col h-full bg-[#0A0E1A]">
      {/* Immunity Score */}
      <div className="p-3 border-b border-[#1F2937] flex-shrink-0">
        <ImmunityScoreCard />
      </div>

      {/* Tabs */}
      <div className="flex border-b border-[#1F2937] flex-shrink-0">
        <button
          onClick={() => setLeftTab("threats")}
          className={`flex-1 py-3 text-[10px] font-bold uppercase tracking-widest transition-all duration-200 ${leftTab === "threats"
            ? "text-[#00D4AA] border-b-2 border-[#00D4AA]"
            : "text-[#6B7280] hover:text-white"
            }`}
        >
          Threats
        </button>
        <button
          onClick={() => setLeftTab("metrics")}
          className={`flex-1 py-3 text-[10px] font-bold uppercase tracking-widest transition-all duration-200 ${leftTab === "metrics"
            ? "text-[#00D4AA] border-b-2 border-[#00D4AA]"
            : "text-[#6B7280] hover:text-white"
            }`}
        >
          Metrics
        </button>
      </div>

      {/* Tab content */}
      <div className="flex-1 overflow-y-auto overflow-x-hidden min-h-0">
        {leftTab === "threats" ? <ThreatList /> : <MetricsPanel />}
      </div>
    </div>
  );
}