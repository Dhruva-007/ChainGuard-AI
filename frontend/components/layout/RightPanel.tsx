"use client";

import React, { Suspense, lazy } from "react";
import { useStore } from "@/lib/store";

const AIAssistant    = lazy(() => import("@/components/chat/AIAssistant"));
const RedTeamPanel   = lazy(() => import("@/components/dashboard/RedTeamPanel"));
const CascadePanel   = lazy(() => import("@/components/cascade/CascadePanel"));

function PanelLoader() {
  return (
    <div className="flex-1 flex items-center justify-center">
      <div className="w-5 h-5 rounded-full border-2 border-[#00D4AA] border-t-transparent animate-spin" />
    </div>
  );
}

export default function RightPanel() {
  const { rightTab, setRightTab } = useStore();

  const tabs = [
    { id: "assistant" as const, label: "Assistant" },
    { id: "redteam"   as const, label: "Red Team"  },
    { id: "cascade"   as const, label: "Cascade"   },
  ];

  return (
    <div className="h-full flex flex-col bg-[#0A0E1A]">
      {/* Tab bar */}
      <div className="flex border-b border-[#1F2937] flex-shrink-0">
        {tabs.map((t) => (
          <button
            key={t.id}
            onClick={() => setRightTab(t.id)}
            className={`flex-1 py-3 text-xs font-medium tracking-wide transition-colors duration-200 ${
              rightTab === t.id 
                ? 'text-[#00D4AA] border-b-2 border-[#00D4AA]' 
                : 'text-[#6B7280] hover:text-white'
            }`}
          >
            {t.label}
          </button>
        ))}
      </div>

      {/* Content area */}
      <div className="flex-1 overflow-y-auto overflow-x-hidden min-h-0">
        <Suspense fallback={<PanelLoader />}>
          {rightTab === "assistant" && <AIAssistant />}
          {rightTab === "redteam"   && <RedTeamPanel />}
          {rightTab === "cascade"   && <CascadePanel />}
        </Suspense>
      </div>
    </div>
  );
}