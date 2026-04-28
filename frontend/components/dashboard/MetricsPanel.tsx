"use client";

import React from "react";
import { useStore } from "@/lib/store";

function Metric({ label, value, sub }: { label: string; value: string | number; sub?: string }) {
  return (
    <div className="glass-strong rounded-lg p-3">
      <p className="text-xl font-bold text-text-primary">{value}</p>
      <p className="text-xs text-text-secondary mt-0.5">{label}</p>
      {sub && <p className="text-2xs text-text-muted mt-0.5">{sub}</p>}
    </div>
  );
}

export default function MetricsPanel() {
  const { immunityScore, disruptions, shipments, fragilities } = useStore();

  const totalRevAtRisk = disruptions
    .filter((d) => d.is_active)
    .reduce((sum, d) => sum + (d.estimated_revenue_at_risk_usd ?? 0), 0);

  const delayedShipments = shipments.filter((s) => s.delay_hours > 0).length;

  function fmt(n: number) {
    if (n >= 1e9) return `$${(n / 1e9).toFixed(1)}B`;
    if (n >= 1e6) return `$${(n / 1e6).toFixed(1)}M`;
    if (n >= 1e3) return `$${(n / 1e3).toFixed(0)}K`;
    return `$${n.toFixed(0)}`;
  }

  return (
    <div className="p-3 space-y-3">
      <p className="section-label">Network Health</p>

      <div className="grid grid-cols-2 gap-2">
        <Metric
          label="Revenue at Risk"
          value={fmt(totalRevAtRisk)}
          sub="active disruptions"
        />
        <Metric
          label="Delayed Shipments"
          value={delayedShipments}
          sub={`of ${shipments.length} total`}
        />
        <Metric
          label="Immunity Score"
          value={`${Math.round(immunityScore?.score ?? 0)}%`}
          sub="network resilience"
        />
        <Metric
          label="Fragility Nodes"
          value={fragilities.length}
          sub="high-risk nodes"
        />
      </div>

      {fragilities.length > 0 && (
        <>
          <p className="section-label mt-2">Top Fragile Nodes</p>
          <div className="space-y-1.5">
            {fragilities.slice(0, 5).map((f) => (
              <div key={f.node_id} className="flex items-center gap-2">
                <div className="flex-1 min-w-0">
                  <div className="flex justify-between items-center mb-0.5">
                    <span className="text-xs text-text-secondary truncate">{f.node_name}</span>
                    <span className="text-2xs text-text-muted ml-1">{f.fragility_score.toFixed(0)}</span>
                  </div>
                  <div className="h-0.5 bg-surface-3 rounded-full overflow-hidden">
                    <div
                      className="h-full bg-danger/60 rounded-full"
                      style={{
                        width: `${Math.min(100, (f.fragility_score / (fragilities[0]?.fragility_score ?? 1)) * 100)}%`,
                      }}
                    />
                  </div>
                </div>
              </div>
            ))}
          </div>
        </>
      )}
    </div>
  );
}