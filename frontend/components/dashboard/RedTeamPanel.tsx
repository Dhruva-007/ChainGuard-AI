"use client";

import React, { useEffect, useState } from "react";
import { useStore } from "@/lib/store";
import { api } from "@/lib/api";
import { t } from "@/lib/translate";
import type { RedteamScenario } from "@/lib/api";

function ScenarioCard({ s }: { s: RedteamScenario }) {
  const { translations } = useStore();
  const risk = (s.probability_percent / 100) * s.severity_if_occurs;
  const [open, setOpen] = useState(false);

  const riskLabel =
    risk >= 5 ? t("CRITICAL", translations) :
    risk >= 3 ? t("HIGH", translations) :
    risk >= 1.5 ? t("MEDIUM", translations) : t("LOW", translations);

  const riskBadge =
    risk >= 5 ? "badge-danger"   :
    risk >= 3 ? "badge-warning"  :
    risk >= 1.5 ? "badge-info"   : "badge-neutral";

  return (
    <div className="glass rounded-lg p-3 space-y-2 transition-all duration-150 hover:bg-white/[0.06]">
      {/* Header */}
      <div className="flex items-start justify-between gap-2">
        <p className="text-xs font-medium text-text-primary leading-snug flex-1">
          {s.scenario_title}
        </p>
        <span className={`badge ${riskBadge} flex-shrink-0`}>{riskLabel}</span>
      </div>

      {/* Stats */}
      <div className="grid grid-cols-2 gap-2">
        <div className="text-center">
          <p className="text-lg font-bold text-warning">{s.probability_percent.toFixed(0)}%</p>
          <p className="text-2xs text-text-muted">{t("Probability", translations)}</p>
        </div>
        <div className="text-center">
          <p className="text-lg font-bold text-danger">{s.severity_if_occurs.toFixed(1)}</p>
          <p className="text-2xs text-text-muted">{t("Severity", translations)}</p>
        </div>
      </div>

      {/* Description (truncated) */}
      <p className={`text-xs text-text-secondary leading-relaxed ${open ? "" : "truncate-2"}`}>
        {s.scenario_description}
      </p>
      <button
        onClick={() => setOpen((v) => !v)}
        className="text-2xs text-accent hover:underline"
      >
        {open ? t("Show less", translations) : t("Show more", translations)}
      </button>

      {/* Hedge */}
      <div className="glass-strong rounded-md p-2">
        <p className="text-2xs text-text-muted mb-0.5">🛡 {t("Recommended Hedge", translations)}</p>
        <p className="text-xs text-text-secondary">{s.recommended_hedge}</p>
      </div>

      {/* Time horizon */}
      <p className="text-2xs text-text-disabled">
        {t("Risk window", translations)}: {s.time_horizon_days} {t("days", translations)}
      </p>
    </div>
  );
}

export default function RedTeamPanel() {
  const { redteamScenarios, setRedteamScenarios, setLoading, loading, addNotification, translations } = useStore();
  const [lastRun, setLastRun] = useState<string>("");

  async function load(force = false) {
    setLoading("redteam", true);
    try {
      const r = await api.getRedteamAnalysis(force);
      setRedteamScenarios(r.scenarios || []);
      setLastRun(r.timestamp);
    } catch {
      addNotification({ type: "error", title: "Red team analysis failed" });
    } finally {
      setLoading("redteam", false);
    }
  }

  useEffect(() => {
    if (redteamScenarios.length === 0) load(false);
  // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const sorted = [...redteamScenarios].sort(
    (a, b) => (b.probability_percent * b.severity_if_occurs) - (a.probability_percent * a.severity_if_occurs)
  );

  return (
    <div className="flex flex-col h-full">
      {/* Header */}
      <div className="px-3 py-2.5 border-b border-border flex items-center justify-between flex-shrink-0">
        <div>
          <p className="text-xs font-medium text-text-primary">{t("Red Team Analysis", translations)}</p>
          {lastRun && (
            <p className="text-2xs text-text-muted mt-0.5">
              {t("Last run", translations)}: {new Date(lastRun).toLocaleTimeString()}
            </p>
          )}
        </div>
        <button
          onClick={() => load(true)}
          disabled={loading.redteam}
          className="btn-ghost text-xs px-2.5 py-1.5"
        >
          {loading.redteam ? (
            <span className="w-3 h-3 rounded-full border border-text-muted border-t-transparent animate-spin inline-block" />
          ) : `↻ ${t("Re-analyze", translations)}`}
        </button>
      </div>

      {/* Content */}
      <div className="flex-1 overflow-y-auto no-scrollbar p-3 space-y-2">
        {loading.redteam && sorted.length === 0 ? (
          Array.from({ length: 3 }, (_, i) => (
            <div key={i} className="skeleton h-40 rounded-lg" />
          ))
        ) : sorted.length === 0 ? (
          <div className="flex flex-col items-center justify-center h-40 text-center">
            <p className="text-sm text-text-muted">{t("No scenarios yet.", translations)}</p>
            <button onClick={() => load(true)} className="btn-ghost text-xs mt-2">
              {t("Run Analysis", translations)}
            </button>
          </div>
        ) : (
          sorted.map((s, i) => <ScenarioCard key={i} s={s} />)
        )}
      </div>
    </div>
  );
}