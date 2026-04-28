"use client";

import React, { useEffect, useState } from "react";
import { useStore } from "@/lib/store";
import { api } from "@/lib/api";
import { t } from "@/lib/translate";
import type { AffectedNodeDetail } from "@/lib/api";

function fmt(n: number) {
  if (n >= 1e9) return `$${(n / 1e9).toFixed(1)}B`;
  if (n >= 1e6) return `$${(n / 1e6).toFixed(1)}M`;
  if (n >= 1e3) return `$${(n / 1e3).toFixed(0)}K`;
  return `$${n.toFixed(0)}`;
}

function fmtH(h: number) {
  if (h < 1)  return `${Math.round(h * 60)}m`;
  if (h < 24) return `${h.toFixed(1)}h`;
  return `${(h / 24).toFixed(1)}d`;
}

function StatBox({ label, value, color = "text-text-primary" }: {
  label: string; value: string; color?: string;
}) {
  return (
    <div className="glass-strong rounded-lg p-2.5 text-center">
      <p className={`text-base font-bold ${color}`}>{value}</p>
      <p className="text-2xs text-text-muted mt-0.5 leading-tight">{label}</p>
    </div>
  );
}

export default function CascadePanel() {
  const { cascadeResult, selectedDisruption, loading, addNotification, translations } = useStore();
  const [explanation, setExplanation]   = useState<string>("");
  const [loadingExpl, setLoadingExpl]   = useState(false);

  useEffect(() => {
    if (!cascadeResult || !selectedDisruption) return;
    setExplanation("");
    setLoadingExpl(true);
    api
      .explainCascade({ cascade_result: cascadeResult, disruption: selectedDisruption })
      .then((r) => setExplanation(r.explanation))
      .catch(() => { /* silent */ })
      .finally(() => setLoadingExpl(false));
  }, [cascadeResult, selectedDisruption]);

  if (!selectedDisruption) {
    return (
      <div className="flex flex-col items-center justify-center h-full text-center px-4">
        <div className="w-10 h-10 rounded-full bg-surface-3 flex items-center justify-center mb-3">
          <svg className="w-5 h-5 text-text-muted" fill="none" stroke="currentColor" viewBox="0 0 24 24">
            <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={1.5}
              d="M9 17V7m0 10a2 2 0 01-2 2H5a2 2 0 01-2-2V7a2 2 0 012-2h2a2 2 0 012 2m0 10a2 2 0 002 2h2a2 2 0 002-2M9 7a2 2 0 012-2h2a2 2 0 012 2m0 10V7m0 10a2 2 0 002 2h2a2 2 0 002-2V7a2 2 0 00-2-2h-2a2 2 0 00-2 2" />
          </svg>
        </div>
        <p className="text-sm text-text-secondary">{t("Select a disruption", translations)}</p>
        <p className="text-xs text-text-muted mt-1">{t("Click a threat to view cascade impact", translations)}</p>
      </div>
    );
  }

  if (loading.cascade && !cascadeResult) {
    return (
      <div className="p-3 space-y-3">
        {[72, 40, 100, 80].map((w, i) => (
          <div key={i} className={`skeleton h-${i === 2 ? "24" : "10"} rounded-lg`} style={{ height: `${w}px` }} />
        ))}
      </div>
    );
  }

  if (!cascadeResult) {
    return (
      <div className="flex items-center justify-center h-40">
        <p className="text-sm text-text-muted">{t("No cascade data", translations)}</p>
      </div>
    );
  }

  const affectedNodes = Object.entries(cascadeResult.affected_nodes) as [string, AffectedNodeDetail][];
  const sorted = affectedNodes.sort(([, a], [, b]) => b.severity - a.severity);

  return (
    <div className="flex flex-col h-full overflow-y-auto no-scrollbar">
      {/* Disruption header */}
      <div className="px-3 py-2.5 border-b border-border flex-shrink-0">
        <p className="text-xs font-medium text-text-primary truncate">{selectedDisruption.title}</p>
        <p className="text-2xs text-text-muted mt-0.5">
          {t("Severity", translations)} {selectedDisruption.severity.toFixed(1)} · {t(selectedDisruption.type, translations)}
        </p>
      </div>

      <div className="p-3 space-y-4">
        {/* Summary stats */}
        <div className="grid grid-cols-2 gap-2">
          <StatBox
            label={t("Nodes Affected", translations)}
            value={String(Object.keys(cascadeResult.affected_nodes).length)}
            color="text-warning"
          />
          <StatBox
            label={t("Shipments at Risk", translations)}
            value={String(cascadeResult.total_affected_shipments)}
            color={cascadeResult.total_affected_shipments > 50 ? "text-danger" : "text-warning"}
          />
          <StatBox
            label={t("Revenue at Risk", translations)}
            value={fmt(cascadeResult.total_revenue_at_risk)}
            color="text-danger"
          />
          <StatBox
            label={t("Max Delay", translations)}
            value={fmtH(cascadeResult.max_delay_hours)}
            color="text-warning"
          />
        </div>

        {/* Depth */}
        <div className="flex items-center gap-2">
          <span className="text-2xs text-text-muted">{t("Cascade depth", translations)}:</span>
          <div className="flex gap-1">
            {Array.from({ length: Math.min(cascadeResult.cascade_depth, 6) }, (_, i) => (
              <div
                key={i}
                className="w-2 h-2 rounded-full"
                style={{
                  backgroundColor: `rgba(239,68,68,${1 - i * 0.15})`,
                }}
              />
            ))}
          </div>
          <span className="text-2xs text-text-muted">{cascadeResult.cascade_depth} {t("hops", translations)}</span>
        </div>

        {/* AI explanation */}
        {(loadingExpl || explanation) && (
          <div className="glass-strong rounded-lg p-3">
            <p className="section-label mb-2">{t("AI Analysis", translations)}</p>
            {loadingExpl ? (
              <div className="space-y-1.5">
                <div className="skeleton h-3 rounded w-full" />
                <div className="skeleton h-3 rounded w-5/6" />
                <div className="skeleton h-3 rounded w-4/6" />
              </div>
            ) : (
              <p className="text-xs text-text-secondary leading-relaxed italic">
                {explanation}
              </p>
            )}
          </div>
        )}

        {/* Affected nodes timeline */}
        <div>
          <p className="section-label mb-2">{t("Propagation Timeline", translations)}</p>
          <div className="space-y-1.5">
            {sorted.slice(0, 8).map(([nodeId, detail]) => (
              <div key={nodeId} className="flex items-center gap-2.5">
                {/* Depth indicator */}
                <div
                  className="w-1.5 h-1.5 rounded-full flex-shrink-0"
                  style={{
                    backgroundColor: `rgba(239,68,68,${Math.max(0.2, 1 - detail.depth_from_origin * 0.15)})`,
                  }}
                />
                <div className="flex-1 min-w-0">
                  <div className="flex items-center justify-between gap-1">
                    <span className="text-xs text-text-secondary truncate">{detail.node_name}</span>
                    <span className="text-2xs text-text-muted flex-shrink-0">
                      {t("SEV", translations)} {detail.severity.toFixed(1)}
                    </span>
                  </div>
                  <div className="h-0.5 bg-surface-3 rounded-full mt-1 overflow-hidden">
                    <div
                      className="h-full bg-danger/60 rounded-full"
                      style={{ width: `${detail.probability_of_impact * 100}%` }}
                    />
                  </div>
                </div>
                <span className="text-2xs text-text-disabled flex-shrink-0 w-10 text-right">
                  +{fmtH(detail.delay_hours)}
                </span>
              </div>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}