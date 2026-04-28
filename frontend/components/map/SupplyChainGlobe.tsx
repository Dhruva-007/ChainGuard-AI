'use client';

import React, { useState, useMemo } from 'react';
import DeckGL from '@deck.gl/react';
import { ArcLayer, ScatterplotLayer } from '@deck.gl/layers';
import { Map } from 'react-map-gl/maplibre';
import 'maplibre-gl/dist/maplibre-gl.css';
import { useStore } from "@/lib/store";
import { t } from "@/lib/translate";

// ─────────────────────────────────────────────────────────────────────────────
// Types
// ─────────────────────────────────────────────────────────────────────────────

interface SupplyChainGlobeProps {
  nodes: Array<{
    id: string;
    name: string;
    type: string;
    lat: number;
    lng: number;
    reliability_score: number;
    current_congestion: number;
    country: string;
    region: string;
  }>;
  edges: Array<{
    id: string;
    source_node_id: string;
    target_node_id: string;
    mode: string;
    reliability_weight: number;
    capacity_utilization: number;
    is_active: boolean;
  }>;
  shipments: Array<{
    id: string;
    current_node_id: string;
    destination_node_id: string;
    status: string;
    revenue_value: number;
    delay_hours: number;
  }>;
  disruptions: Array<{
    id: string;
    affected_node_ids: string[];
    severity: number;
    type: string;
  }>;
  cascadeResult: {
    affected_nodes: Record<string, {
      severity: number;
      delay_hours: number;
      probability_of_impact: number;
    }>;
  } | null;
  selectedMode: 'live' | 'cascade' | 'fragility';
  onNodeSelect: (node: any) => void;
  isCascadeAnimating: boolean;
  fragilityScores: Array<{
    node_id: string;
    fragility_score: number;
  }>;
}

// ─────────────────────────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────────────────────────

const MAP_BOUNDS: [number, number, number, number] = [-180, -85, 180, 85];

const INITIAL_VIEW_STATE = {
  longitude: 20,
  latitude: 20,
  zoom: 1.8,
  pitch: 30,
  bearing: 0,
  minZoom: 1.2,
  maxZoom: 8,
};

const MAP_STYLE = "https://basemaps.cartocdn.com/gl/dark-matter-gl-style/style.json";

// ─────────────────────────────────────────────────────────────────────────────
// FIX 1: Legend — bottom-right, glassmorphism style (matches image reference)
// ─────────────────────────────────────────────────────────────────────────────

const NodeLegend = () => {
  const { translations } = useStore();
  return (
    <div className="absolute bottom-4 right-4 z-30 bg-white/5 backdrop-blur-md border border-white/10 rounded-xl shadow-lg px-4 py-3 text-sm text-white">
      <p className="text-[10px] font-semibold text-gray-400 uppercase tracking-widest mb-2">{t("Node Types", translations)}</p>
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-[#00D4AA]" />
          <span className="text-xs text-white">{t("Port", translations)}</span>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-[#6366F1]" />
          <span className="text-xs text-white">{t("Warehouse", translations)}</span>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-[#A855F7]" />
          <span className="text-xs text-white">{t("Distribution Center", translations)}</span>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-[#EAB308]" />
          <span className="text-xs text-white">{t("Carrier", translations)}</span>
        </div>
        <div className="flex items-center gap-2">
          <div className="w-2.5 h-2.5 rounded-full bg-[#EF4444]" />
          <span className="text-xs text-white">{t("Disrupted", translations)}</span>
        </div>
      </div>
    </div>
  );
};

// ─────────────────────────────────────────────────────────────────────────────
// FIX 2: Fragility color helper
// ─────────────────────────────────────────────────────────────────────────────

function getFragilityColor(score: number): [number, number, number, number] {
  if (score >= 1800) return [239, 68, 68, 255];    // Red
  if (score >= 1200) return [249, 115, 22, 255];   // Orange
  if (score >= 500) return [234, 179, 8, 255];    // Yellow
  return [34, 197, 94, 255];                        // Green
}

function getFragilityGlowColor(score: number): [number, number, number, number] {
  if (score >= 1800) return [239, 68, 68, 80];
  if (score >= 1200) return [249, 115, 22, 70];
  if (score >= 500) return [234, 179, 8, 60];
  return [34, 197, 94, 50];
}

// ─────────────────────────────────────────────────────────────────────────────
// Main Component
// ─────────────────────────────────────────────────────────────────────────────

const SupplyChainGlobe = ({
  nodes,
  edges,
  disruptions,
  cascadeResult,
  selectedMode,
  onNodeSelect,
  fragilityScores
}: SupplyChainGlobeProps) => {
  const { translations } = useStore();
  const [hoveredNode, setHoveredNode] = useState<any>(null);
  const [tooltipPos, setTooltipPos] = useState({ x: 0, y: 0 });

  // Memoized Data Structures
  const nodeMap = useMemo(
    () => Object.fromEntries(nodes.map(n => [n.id, n])),
    [nodes]
  );

  const affectedNodeIds = useMemo(
    () => new Set(disruptions.flatMap(d => d.affected_node_ids || [])),
    [disruptions]
  );

  const cascadeAffectedIds = useMemo(
    () => new Set(cascadeResult ? Object.keys(cascadeResult.affected_nodes) : []),
    [cascadeResult]
  );

  const fragilityMap = useMemo(
    () => Object.fromEntries(fragilityScores.map(f => [f.node_id, f.fragility_score])),
    [fragilityScores]
  );

  // Layer Implementation
  const layers = useMemo(() => {
    if (!nodes.length) return [];

    const arcLayer = new ArcLayer({
      id: 'supply-chain-arcs',
      data: edges,
      getSourcePosition: (d: any) => {
        const s = nodeMap[d.source_node_id];
        return s ? [s.lng, s.lat] : [0, 0];
      },
      getTargetPosition: (d: any) => {
        const t = nodeMap[d.target_node_id];
        return t ? [t.lng, t.lat] : [0, 0];
      },
      getSourceColor: (d: any) => {
        if (selectedMode === 'fragility') return [31, 41, 55, 30];
        const isAffected = affectedNodeIds.has(d.source_node_id) || (selectedMode === 'cascade' && cascadeAffectedIds.has(d.source_node_id));
        return isAffected ? [255, 140, 0, 180] : [0, 102, 255, 80];
      },
      getTargetColor: (d: any) => {
        if (selectedMode === 'fragility') return [31, 41, 55, 30];
        const isAffected = affectedNodeIds.has(d.target_node_id) || (selectedMode === 'cascade' && cascadeAffectedIds.has(d.target_node_id));
        return isAffected ? [255, 68, 68, 180] : [0, 212, 170, 80];
      },
      getWidth: (d: any) => {
        if (selectedMode === 'fragility') return 0.5;
        const isAffected =
          affectedNodeIds.has(d.source_node_id) ||
          affectedNodeIds.has(d.target_node_id) ||
          (selectedMode === 'cascade' && (cascadeAffectedIds.has(d.source_node_id) || cascadeAffectedIds.has(d.target_node_id)));
        return isAffected ? 3 : 1;
      },
      greatCircle: true,
      numSegments: 100,
      pickable: true,
      updateTriggers: {
        getSourceColor: [selectedMode, affectedNodeIds, cascadeAffectedIds],
        getTargetColor: [selectedMode, affectedNodeIds, cascadeAffectedIds],
        getWidth: [selectedMode, affectedNodeIds, cascadeAffectedIds],
      }
    });

    // FIX 2: Fragility glow — outer soft halo layer (only active in fragility mode)
    const fragilityGlowLayer = selectedMode === 'fragility' ? new ScatterplotLayer({
      id: 'fragility-glow',
      data: nodes,
      getPosition: (d: any) => [d.lng, d.lat],
      getRadius: (d: any) => {
        const score = fragilityMap[d.id] || 0;
        // Glow radius scales with score
        if (score >= 1800) return 600000;
        if (score >= 1200) return 500000;
        if (score >= 500) return 400000;
        return 280000;
      },
      getFillColor: (d: any) => getFragilityGlowColor(fragilityMap[d.id] || 0),
      getLineColor: [0, 0, 0, 0],
      radiusUnits: 'meters',
      radiusMinPixels: 8,
      radiusMaxPixels: 60,
      pickable: false,
      updateTriggers: {
        getRadius: [fragilityMap],
        getFillColor: [fragilityMap],
      }
    }) : null;

    // Main node layer
    const nodeLayer = new ScatterplotLayer({
      id: 'supply-chain-nodes',
      data: nodes,
      getPosition: (d: any) => [d.lng, d.lat],
      getRadius: (d: any) => {
        if (selectedMode === 'fragility') {
          const score = fragilityMap[d.id] || 0;
          if (score >= 1800) return 280000;
          if (score >= 1200) return 240000;
          if (score >= 500) return 200000;
          return 160000;
        }
        if (selectedMode === 'cascade' && cascadeAffectedIds.has(d.id)) return 350000;
        if (affectedNodeIds.has(d.id)) return 300000;
        return d.type === 'PORT' ? 220000 : 180000;
      },
      getFillColor: (d: any) => {
        // Fragility Mode
        if (selectedMode === 'fragility') {
          return getFragilityColor(fragilityMap[d.id] || 0);
        }
        // Cascade Mode
        if (selectedMode === 'cascade') {
          if (cascadeAffectedIds.has(d.id)) return [239, 68, 68, 255];
          if (affectedNodeIds.has(d.id)) return [239, 68, 68, 150];
          return [31, 41, 55, 100];
        }
        // Live Mode
        if (affectedNodeIds.has(d.id)) return [239, 68, 68, 255];
        if (d.type === 'PORT') return [0, 212, 170, 220];
        if (d.type === 'WAREHOUSE') return [99, 102, 241, 220];
        if (d.type === 'DISTRIBUTION_CENTER') return [168, 85, 247, 220];
        return [234, 179, 8, 220];
      },
      getLineColor: (d: any) => {
        if (selectedMode === 'fragility') return [255, 255, 255, 40];
        if (selectedMode === 'cascade' && !cascadeAffectedIds.has(d.id) && !affectedNodeIds.has(d.id)) return [0, 0, 0, 0];
        return [255, 255, 255, 80];
      },
      lineWidthMinPixels: 1,
      radiusUnits: 'meters',
      radiusMinPixels: 4,
      radiusMaxPixels: 20,
      pickable: true,
      autoHighlight: true,
      highlightColor: [255, 255, 255, 150],
      onHover: (info: any) => {
        setHoveredNode(info.object || null);
        setTooltipPos({ x: info.x, y: info.y });
      },
      onClick: (info: any) => {
        if (info.object) onNodeSelect(info.object);
      },
      updateTriggers: {
        getRadius: [selectedMode, affectedNodeIds, cascadeAffectedIds, fragilityMap],
        getFillColor: [selectedMode, affectedNodeIds, cascadeAffectedIds, fragilityMap],
        getLineColor: [selectedMode, cascadeAffectedIds, affectedNodeIds],
      }
    });

    const result: any[] = [arcLayer];
    if (fragilityGlowLayer) result.push(fragilityGlowLayer);
    result.push(nodeLayer);
    return result;
  }, [nodes, edges, nodeMap, affectedNodeIds, cascadeAffectedIds, fragilityMap, selectedMode, onNodeSelect]);

  return (
    <div
      className="relative w-full h-full overflow-hidden"
      style={{ position: 'relative', width: '100%', height: '100%', isolation: 'isolate' }}
    >
      <DeckGL
        initialViewState={INITIAL_VIEW_STATE}
        // FIX 3: Disable rotate and keyboard; dragPan only
        controller={{
          dragRotate: false,
          touchRotate: false,
          keyboard: false,
          doubleClickZoom: true,
          scrollZoom: true,
          dragPan: true,
        }}
        layers={layers}
        style={{ position: 'absolute', top: 0, left: 0, right: 0, bottom: 0, zIndex: 10 }}
        // FIX 3: Manual clamping on all sides
        onViewStateChange={({ viewState: vs }: { viewState: any }) => {
          vs.longitude = Math.max(-180, Math.min(180, vs.longitude));
          vs.latitude = Math.max(-85, Math.min(85, vs.latitude));
          return vs;
        }}
      >
        {/* FIX 3: maxBounds, attributionControl=false, renderWorldCopies=false */}
        <Map
          mapStyle={MAP_STYLE}
          reuseMaps
          renderWorldCopies={false}
          maxBounds={MAP_BOUNDS}
          attributionControl={false}
          minZoom={1.2}
          maxZoom={8}
        />
      </DeckGL>

      {/* FIX 1: Legend — bottom-right glassmorphism */}
      <NodeLegend />

      {/* Tooltip */}
      {hoveredNode && (
        <div
          className="absolute z-30 pointer-events-none bg-[#111827] border border-[#374151] rounded-lg p-3 shadow-xl text-xs text-white min-w-[180px]"
          style={{ left: tooltipPos.x + 12, top: tooltipPos.y - 10 }}
        >
          <div className="font-semibold text-[#00D4AA] mb-1">{hoveredNode.name}</div>
          <div className="text-gray-400">{t(hoveredNode.type, translations)}</div>

          {selectedMode === 'fragility' && (
            <div className="mt-2 pt-2 border-t border-[#1F2937]">
              <div className="flex justify-between">
                <span className="text-gray-400">{t("Fragility Score", translations)}</span>
                <span className="text-yellow-400 font-bold">{fragilityMap[hoveredNode.id] || 0}</span>
              </div>
            </div>
          )}

          <div className="mt-2 flex justify-between">
            <span className="text-gray-400">{t("Reliability", translations)}</span>
            <span className="text-white">{((hoveredNode.reliability_score || 0) * 100).toFixed(0)}%</span>
          </div>
          <div className="flex justify-between">
            <span className="text-gray-400">{t("Congestion", translations)}</span>
            <span className={(hoveredNode.current_congestion || 0) > 0.7 ? 'text-[#FF4444]' : 'text-[#00D4AA]'}>
              {((hoveredNode.current_congestion || 0) * 100).toFixed(0)}%
            </span>
          </div>
        </div>
      )}
    </div>
  );
};

export default React.memo(SupplyChainGlobe);