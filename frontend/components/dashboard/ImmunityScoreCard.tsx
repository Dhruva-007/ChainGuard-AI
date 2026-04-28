"use client";

import React, { useMemo } from "react";
import { useStore } from "@/lib/store";
import { t } from "@/lib/translate";

function ScoreRing({ score }: { score: number }) {
  const r = 28;
  const circ = 2 * Math.PI * r;
  const filled = (score / 100) * circ;

  const color =
    score >= 80 ? "#00D4AA" :
    score >= 60 ? "#3B82F6" :
    score >= 40 ? "#FACC15" : "#FF4444";

  return (
    <svg width="64" height="64" className="rotate-[-90deg]">
      <circle cx="32" cy="32" r={r} fill="none" stroke="#1F2937" strokeWidth="4" />
      <circle
        cx="32" cy="32" r={r} fill="none"
        stroke={color} strokeWidth="4"
        strokeDasharray={`${filled} ${circ}`}
        strokeLinecap="round"
        style={{ transition: "stroke-dasharray 0.8s ease" }}
      />
    </svg>
  );
}

export default function ImmunityScoreCard() {
  const { immunityScore, loading, translations } = useStore();

  const score  = immunityScore?.score ?? 0;
  const label  = score >= 80 ? t("IMMUNE", translations) : score >= 60 ? t("HEALTHY", translations) : score >= 40 ? t("VULNERABLE", translations) : t("CRITICAL", translations);
  const color  = score >= 80 ? "text-[#00D4AA]" : score >= 60 ? "text-[#3B82F6]" : score >= 40 ? "text-[#FACC15]" : "text-[#FF4444]";

  const stats = useMemo(() => [
    { label: t("THREATS", translations), value: immunityScore?.active_threats      ?? 0 },
    { label: t("RESOLVED", translations),value: immunityScore?.auto_resolved_today ?? 0 },
    { label: t("PREVENTED", translations),value: immunityScore?.cascades_prevented  ?? 0 },
  ], [immunityScore, translations]);

  if (loading.disruptions && !immunityScore) {
    return (
      <div className="space-y-3 animate-pulse">
        <div className="h-16 w-full rounded-lg bg-[#111827]" />
        <div className="h-12 w-full rounded-lg bg-[#111827]" />
      </div>
    );
  }

  return (
    <div className="space-y-4">
      {/* Main score */}
      <div className="flex items-center gap-4">
        <div className="relative flex-shrink-0">
          <ScoreRing score={score} />
          <div className="absolute inset-0 flex items-center justify-center">
            <span className={`text-sm font-bold ${color} font-mono`}>{Math.round(score)}</span>
          </div>
        </div>
        <div>
          <p className="text-[10px] font-bold text-[#6B7280] uppercase tracking-widest mb-1">{t("Immunity Score", translations)}</p>
          <p className={`text-xs font-black ${color} tracking-widest uppercase`}>{label}</p>
          <p className="text-[9px] text-[#4B5563] mt-1 font-medium">
            {immunityScore
              ? `${t("LAST SYNC", translations)}: ${new Date(immunityScore.last_updated).toLocaleTimeString()}`
              : t("INITIALIZING...", translations)}
          </p>
        </div>
      </div>

      {/* Stats row */}
      <div className="grid grid-cols-3 gap-2">
        {stats.map((s) => (
          <div key={s.label} className="bg-[#111827] border border-[#1F2937] rounded-lg p-2 text-center">
            <p className="text-sm font-black text-white font-mono">{s.value}</p>
            <p className="text-[8px] font-bold text-[#6B7280] uppercase tracking-tighter mt-1">{s.label}</p>
          </div>
        ))}
      </div>
    </div>
  );
}