"use client";

import React, {
  useState,
  useCallback,
  useRef,
  useEffect,
  useMemo,
} from "react";
import { motion, AnimatePresence } from "framer-motion";
import * as Dialog from "@radix-ui/react-dialog";
import clsx from "clsx";
import { formatDistanceToNow } from "date-fns";
import {
  Shield,
  ShieldCheck,
  Plus,
  X,
  Zap,
  Eye,
  FileText,
  CheckCircle2,
  AlertTriangle,
  ChevronDown,
  ChevronUp,
  Loader2,
  ExternalLink,
  DollarSign,
  Clock,
  Truck,
  Ban,
  TrendingUp,
} from "lucide-react";

import { api } from "@/lib/api";
import { useStore } from "@/lib/store";
import { t } from "@/lib/translate";
import type {
  DisruptionEvent,
  ResponseRecommendation,
} from "@/lib/api";

// =========================================================================== //
// Props                                                                        //
// =========================================================================== //

export interface ThreatPanelProps {
  disruptions: DisruptionEvent[];
  onDisruptionSelect: (d: DisruptionEvent) => void;
  onCascadeView: (d: DisruptionEvent) => void;
  isLoading: boolean;
}

// =========================================================================== //
// Constants                                                                    //
// =========================================================================== //

const PULSE_DURATION_MS = 3_000;
const MAX_VISIBLE_REGIONS = 2;

// =========================================================================== //
// Disruption metadata                                                          //
// =========================================================================== //

interface DisruptionMeta {
  icon: string;
  iconLabel: string;
}

const DISRUPTION_META: Record<string, DisruptionMeta> = {
  WEATHER: { icon: "🌪️", iconLabel: "WEATHER" },
  LABOR: { icon: "⚠️", iconLabel: "LABOR" },
  GEOPOLITICAL: { icon: "🏛️", iconLabel: "GEOPOLITICAL" },
  INFRASTRUCTURE: { icon: "🏗️", iconLabel: "INFRASTRUCTURE" },
  REGULATORY: { icon: "📋", iconLabel: "REGULATORY" },
  DEMAND_SPIKE: { icon: "📈", iconLabel: "Demand spike" },
  UNKNOWN: { icon: "❓", iconLabel: "Unclassified" },
};

// =========================================================================== //
// Severity helpers                                                             //
// =========================================================================== //

interface SeverityStyle {
  band: string;
  badgeBg: string;
  badgeText: string;
  borderColor: string;
  ringColor: string;
}

function getSeverityStyle(severity: number, translations: Record<string, string>): SeverityStyle {
  if (severity >= 9) {
    return {
      band: t("CRITICAL", translations),
      badgeBg: "bg-threat-red/15",
      badgeText: "text-threat-red",
      borderColor: "border-l-threat-red",
      ringColor: "ring-threat-red/30",
    };
  }
  if (severity >= 7) {
    return {
      band: t("HIGH", translations),
      badgeBg: "bg-threat-red/10",
      badgeText: "text-threat-red",
      borderColor: "border-l-threat-red",
      ringColor: "ring-threat-red/20",
    };
  }
  if (severity >= 4) {
    return {
      band: t("MEDIUM", translations),
      badgeBg: "bg-warning-orange/15",
      badgeText: "text-warning-orange",
      borderColor: "border-l-warning-orange",
      ringColor: "ring-warning-orange/20",
    };
  }
  return {
    band: t("LOW", translations),
    badgeBg: "bg-yellow-500/15",
    badgeText: "text-yellow-400",
    borderColor: "border-l-yellow-400",
    ringColor: "ring-yellow-400/20",
  };
}

function getStatusBadge(severity: number, translations: Record<string, string>): { label: string; cls: string } {
  if (severity >= 7) return { label: t("ESCALATED", translations), cls: "badge-critical" };
  if (severity >= 4) return { label: t("MONITORING", translations), cls: "badge-warning" };
  return { label: t("AUTO-RESOLVING", translations), cls: "badge-safe" };
}

// =========================================================================== //
// Revenue formatter                                                            //
// =========================================================================== //

function fmtRevenue(v: number | undefined): string {
  if (!v) return "$0";
  if (v >= 1_000_000_000) return `$${(v / 1_000_000_000).toFixed(1)}B`;
  if (v >= 1_000_000) return `$${(v / 1_000_000).toFixed(1)}M`;
  if (v >= 1_000) return `$${(v / 1_000).toFixed(0)}K`;
  return `$${v.toFixed(0)}`;
}

// =========================================================================== //
// Audio ping                                                                   //
// =========================================================================== //

function playAlertPing(): void {
  try {
    const AudioCtxCtor =
      window.AudioContext ??
      (window as unknown as { webkitAudioContext: typeof AudioContext })
        .webkitAudioContext;
    if (!AudioCtxCtor) return;

    const ctx = new AudioCtxCtor();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = "sine";
    osc.frequency.value = 880;
    gain.gain.value = 0.15;
    osc.connect(gain);
    gain.connect(ctx.destination);
    osc.start();
    gain.gain.exponentialRampToValueAtTime(0.001, ctx.currentTime + 0.25);
    osc.stop(ctx.currentTime + 0.3);
    setTimeout(() => ctx.close(), 500);
  } catch {
    // silent
  }
}

// =========================================================================== //
// ThreatCard                                                                   //
// =========================================================================== //

interface ThreatCardProps {
  disruption: DisruptionEvent;
  isNew: boolean;
  onSelect: (d: DisruptionEvent) => void;
  onCascade: (d: DisruptionEvent) => void;
  onRecommendations: (d: DisruptionEvent) => void;
  onResolve: (id: string) => void;
  isResolving: boolean;
}

function ThreatCard({
  disruption,
  isNew,
  onSelect,
  onCascade,
  onRecommendations,
  onResolve,
  isResolving,
}: ThreatCardProps) {
  const { translations } = useStore();
  const severity = getSeverityStyle(disruption.severity, translations);
  const status = getStatusBadge(disruption.severity, translations);
  const meta = DISRUPTION_META[disruption.type] ?? DISRUPTION_META.UNKNOWN!;
  const regions = disruption.affected_regions ?? [];
  const visibleRegions = regions.slice(0, MAX_VISIBLE_REGIONS);
  const hiddenCount = Math.max(0, regions.length - MAX_VISIBLE_REGIONS);

  const timeAgo = useMemo(() => {
    try {
      return formatDistanceToNow(new Date(disruption.timestamp), {
        addSuffix: true,
      });
    } catch {
      return "recently";
    }
  }, [disruption.timestamp]);

  const confidencePct = Math.round((disruption.confidence ?? 0) * 100);

  return (
    <motion.div
      layout
      initial={isNew ? { opacity: 0, x: 60 } : { opacity: 1, x: 0 }}
      animate={{ opacity: 1, x: 0 }}
      exit={{ opacity: 0, x: -40, height: 0, marginBottom: 0 }}
      transition={{ type: "spring", stiffness: 300, damping: 30 }}
      onClick={() => onSelect(disruption)}
      className={clsx(
        "panel border-l-4 p-4 cursor-pointer transition-all duration-200",
        "hover:bg-white/[0.02] hover:border-panel-border/80",
        severity.borderColor,
        isNew && "ring-2",
        isNew && severity.ringColor
      )}
      role="article"
      aria-label={`${severity.band} threat: ${disruption.title}`}
    >
      {/* Row 1: Icon + Title + Severity */}
      <div className="flex items-start justify-between gap-2 mb-2">
        <div className="flex items-start gap-2 min-w-0">
          <span
            className="text-lg flex-shrink-0 mt-0.5"
            role="img"
            aria-label={t(meta.iconLabel, translations)}
          >
            {meta.icon}
          </span>
          <h3 className="text-sm font-semibold text-white truncate leading-tight">
            {disruption.title ?? t("Unnamed disruption", translations)}
          </h3>
        </div>
        <span
          className={clsx(
            "flex-shrink-0 text-xs font-bold px-2 py-0.5 rounded-full whitespace-nowrap",
            severity.badgeBg,
            severity.badgeText
          )}
        >
          {severity.band} {disruption.severity.toFixed(1)}
        </span>
      </div>

      {/* Row 2: Regions */}
      <div className="flex flex-wrap items-center gap-1.5 mb-2">
        {visibleRegions.map((region) => (
          <span
            key={region}
            className="text-2xs bg-panel-border/60 text-text-muted px-1.5 py-0.5 rounded"
          >
            {region}
          </span>
        ))}
        {hiddenCount > 0 && (
          <span className="text-2xs text-text-muted">+{hiddenCount} {t("more", translations)}</span>
        )}
      </div>

      {/* Row 3: Impact metrics */}
      <div className="flex items-center gap-3 text-2xs text-text-muted mb-2">
        <span className="flex items-center gap-1">
          <Truck className="w-3 h-3" />
          {disruption.affected_node_ids?.length ?? 0} {t("nodes", translations)}
        </span>
        <span className="flex items-center gap-1">
          <DollarSign className="w-3 h-3" />
          {fmtRevenue(disruption.estimated_revenue_at_risk_usd)} {t("at risk", translations)}
        </span>
        <span className="flex items-center gap-1">
          <Clock className="w-3 h-3" />
          {timeAgo}
        </span>
      </div>

      {/* Row 4: Confidence bar */}
      <div className="mb-2">
        <div className="flex items-center justify-between text-2xs text-text-muted mb-0.5">
          <span>{t("Confidence", translations)}</span>
          <span className="tabular-nums">{confidencePct}%</span>
        </div>
        <div className="h-1 bg-panel-border rounded-full overflow-hidden">
          <motion.div
            className={clsx(
              "h-full rounded-full",
              confidencePct >= 80
                ? "bg-immune-green"
                : confidencePct >= 50
                  ? "bg-warning-orange"
                  : "bg-threat-red"
            )}
            initial={{ width: 0 }}
            animate={{ width: `${confidencePct}%` }}
            transition={{ duration: 0.8, ease: "easeOut" }}
          />
        </div>
      </div>

      {/* Row 5: Status + Actions */}
      <div className="flex items-center justify-between pt-1">
        <span className={clsx(status.cls, "text-2xs")}>{status.label}</span>

        <div
          className="flex items-center gap-1.5"
          onClick={(e) => e.stopPropagation()}
        >
          <button
            onClick={() => onCascade(disruption)}
            className="btn-ghost !py-1 !px-2 !text-2xs !gap-1"
            title={t("View cascade impact on the map", translations)}
          >
            <Eye className="w-3 h-3" />
            {t("View Cascade", translations)}
          </button>
          <button
            onClick={() => onRecommendations(disruption)}
            className="btn-ghost !py-1 !px-2 !text-2xs !gap-1"
            title={t("Get AI-generated response plan", translations)}
          >
            <FileText className="w-3 h-3" />
            {t("Plan", translations)}
          </button>
          <button
            onClick={() => onResolve(disruption.id)}
            disabled={isResolving}
            className="btn-ghost !py-1 !px-2 !text-2xs !gap-1 hover:!text-immune-green hover:!border-immune-green/30"
            title={t("Mark this threat as resolved", translations)}
          >
            {isResolving ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <CheckCircle2 className="w-3 h-3" />
            )}
            {t("Resolve", translations)}
          </button>
        </div>
      </div>
    </motion.div>
  );
}

// =========================================================================== //
// RecommendationCard                                                           //
// =========================================================================== //

interface RecommendationCardProps {
  rec: ResponseRecommendation;
  index: number;
}

function RecommendationCard({ rec, index }: RecommendationCardProps) {
  const { translations } = useStore();
  const [expanded, setExpanded] = useState(false);
  const confidencePct = Math.round(rec.confidence * 100);
  const canAutoExec = rec.auto_executable && rec.confidence > 0.85;

  const actionTypeIcons: Record<string, React.ReactNode> = {
    REROUTE: <ExternalLink className="w-3.5 h-3.5" />,
    SWITCH_CARRIER: <Truck className="w-3.5 h-3.5" />,
    EXPEDITE: <Zap className="w-3.5 h-3.5" />,
    HOLD: <Ban className="w-3.5 h-3.5" />,
    REDISTRIBUTE_INVENTORY: <TrendingUp className="w-3.5 h-3.5" />,
    SPLIT_SHIPMENT: <FileText className="w-3.5 h-3.5" />,
  };

  return (
    <motion.div
      initial={{ opacity: 0, y: 12 }}
      animate={{ opacity: 1, y: 0 }}
      transition={{ delay: index * 0.1, duration: 0.3 }}
      className="panel p-4"
    >
      {/* Header */}
      <div className="flex items-start justify-between gap-3 mb-3">
        <div className="flex items-center gap-2">
          <span className="flex items-center justify-center w-6 h-6 rounded-full bg-safe-blue/15 text-safe-blue text-xs font-bold">
            {rec.rank}
          </span>
          <span className="badge-warning !text-xs flex items-center gap-1">
            {actionTypeIcons[rec.action_type] ?? (
              <Zap className="w-3.5 h-3.5" />
            )}
            {t(rec.action_type?.replace(/_/g, " "), translations)}
          </span>
        </div>
        <span
          className={clsx(
            "text-xs font-semibold tabular-nums",
            confidencePct >= 85
              ? "text-immune-green"
              : confidencePct >= 60
                ? "text-warning-orange"
                : "text-threat-red"
          )}
        >
          {confidencePct}% {t("confidence", translations)}
        </span>
      </div>

      <p className="text-sm text-gray-300 leading-relaxed mb-3">
        {rec.description}
      </p>

      <div className="flex items-center gap-4 text-xs text-text-muted mb-3">
        <span className="flex items-center gap-1">
          <DollarSign className="w-3 h-3" />
          {t("Cost", translations)}: {fmtRevenue(rec.estimated_cost_usd)}
        </span>
        <span className="flex items-center gap-1">
          <Clock className="w-3 h-3" />
          {t("Saves", translations)}: {rec.estimated_time_savings_hours.toFixed(0)}h
        </span>
      </div>

      <div className="h-1.5 bg-panel-border rounded-full overflow-hidden mb-3">
        <motion.div
          className={clsx(
            "h-full rounded-full",
            confidencePct >= 85
              ? "bg-immune-green"
              : confidencePct >= 60
                ? "bg-warning-orange"
                : "bg-threat-red"
          )}
          initial={{ width: 0 }}
          animate={{ width: `${confidencePct}%` }}
          transition={{
            duration: 0.6,
            ease: "easeOut",
            delay: index * 0.15,
          }}
        />
      </div>

      <button
        onClick={() => setExpanded(!expanded)}
        className="flex items-center gap-1 text-xs text-text-muted hover:text-white transition-colors mb-2"
      >
        {expanded ? (
          <ChevronUp className="w-3 h-3" />
        ) : (
          <ChevronDown className="w-3 h-3" />
        )}
        {expanded ? t("Hide", translations) : t("View", translations)} {t("tradeoffs", translations)}
      </button>

      <AnimatePresence>
        {expanded && (
          <motion.div
            initial={{ height: 0, opacity: 0 }}
            animate={{ height: "auto", opacity: 1 }}
            exit={{ height: 0, opacity: 0 }}
            transition={{ duration: 0.2 }}
            className="overflow-hidden"
          >
            <p className="text-xs text-text-muted bg-panel-border/30 rounded p-2.5 leading-relaxed">
              {rec.tradeoffs || t("No tradeoff information available.", translations)}
            </p>
          </motion.div>
        )}
      </AnimatePresence>

      <div className="flex items-center gap-2 mt-3 pt-3 border-t border-panel-border">
        {canAutoExec && (
          <button className="btn-primary !py-1.5 !px-3 !text-xs">
            <Zap className="w-3 h-3" />
            {t("Auto-Execute", translations)}
          </button>
        )}
        <button className="btn-ghost !py-1.5 !px-3 !text-xs !border-safe-blue/30 !text-safe-blue hover:!bg-safe-blue/10">
          <CheckCircle2 className="w-3 h-3" />
          {t("Approve & Execute", translations)}
        </button>
      </div>
    </motion.div>
  );
}

// =========================================================================== //
// Empty state                                                                  //
// =========================================================================== //

function EmptyState() {
  const { translations } = useStore();
  const now = useMemo(() => new Date().toLocaleTimeString(), []);

  return (
    <div className="flex flex-col items-center justify-center py-12 gap-4">
      <div className="relative">
        <div className="w-16 h-16 rounded-full bg-immune-green/10 flex items-center justify-center">
          <ShieldCheck className="w-8 h-8 text-immune-green" />
        </div>
      </div>
      <div className="text-center">
        <h3 className="text-sm font-semibold text-immune-green mb-1">
          {t("No Active Threats Detected", translations)}
        </h3>
        <p className="text-xs text-text-muted">{t("System Immunity", translations)}: 100%</p>
        <p className="text-2xs text-text-muted mt-1">{t("Last scan", translations)}: {now}</p>
      </div>
    </div>
  );
}

// =========================================================================== //
// LoadingSkeleton                                                              //
// =========================================================================== //

function LoadingSkeleton() {
  return (
    <div className="space-y-3 animate-pulse">
      {[0, 1, 2].map((i) => (
        <div key={i} className="panel p-4 border-l-4 border-l-panel-border">
          <div className="flex items-center justify-between mb-3">
            <div className="flex items-center gap-2">
              <div className="skeleton w-6 h-6 rounded" />
              <div className="skeleton w-40 h-4 rounded" />
            </div>
            <div className="skeleton w-20 h-5 rounded-full" />
          </div>
          <div className="flex gap-1.5 mb-2">
            <div className="skeleton w-16 h-4 rounded" />
            <div className="skeleton w-20 h-4 rounded" />
          </div>
          <div className="skeleton w-full h-1 rounded-full mb-2" />
          <div className="flex justify-between">
            <div className="skeleton w-20 h-5 rounded-full" />
            <div className="flex gap-1">
              <div className="skeleton w-16 h-6 rounded" />
              <div className="skeleton w-12 h-6 rounded" />
              <div className="skeleton w-16 h-6 rounded" />
            </div>
          </div>
        </div>
      ))}
    </div>
  );
}

// =========================================================================== //
// ThreatPanel                                                                  //
// =========================================================================== //

export default function ThreatPanel({
  disruptions,
  onDisruptionSelect,
  onCascadeView,
  isLoading,
}: ThreatPanelProps) {
  const { translations } = useStore();
  const [isInjecting, setIsInjecting] = useState(false);
  const [resolvingId, setResolvingId] = useState<string | null>(null);
  const [selectedForRecs, setSelectedForRecs] =
    useState<DisruptionEvent | null>(null);
  const [recommendations, setRecommendations] = useState<
    ResponseRecommendation[]
  >([]);
  const [showRecsModal, setShowRecsModal] = useState(false);
  const [loadingRecs, setLoadingRecs] = useState(false);

  const prevIdsRef = useRef<Set<string>>(new Set());
  const [newIds, setNewIds] = useState<Set<string>>(new Set());

  // Detect new threats
  useEffect(() => {
    const currentIds = new Set(disruptions.map((d) => d.id));
    const incoming = new Set<string>();

    if (prevIdsRef.current.size > 0) {
      currentIds.forEach((id) => {
        if (!prevIdsRef.current.has(id)) {
          incoming.add(id);
        }
      });
    }

    prevIdsRef.current = currentIds;

    if (incoming.size > 0) {
      setNewIds(incoming);
      playAlertPing();
      const timer = setTimeout(
        () => setNewIds(new Set()),
        PULSE_DURATION_MS
      );
      return () => clearTimeout(timer);
    }
  }, [disruptions]);

  const handleInjectDemo = useCallback(async () => {
    setIsInjecting(true);
    try {
      const res = await api.injectDemoDisruption();
      
      // On SUCCESS: show success toast, refresh disruptions list
      useStore.getState().addNotification({
        type: "success",
        title: t("Demo Threat Injected", translations),
        message: `Successfully injected ${res.disruption.title}`,
      });

      // Refresh disruptions list
      const updatedDisruptions = await api.getDisruptions();
      useStore.getState().setDisruptions(updatedDisruptions.disruptions);

      // Simulate cascade with the new disruption's affected nodes
      const cascadeRes = await api.simulateCascade({
        node_ids: res.disruption.affected_node_ids || [],
        severity: res.disruption.severity,
        disruption_type: res.disruption.type as string,
        duration_hours: (res.disruption.estimated_duration_days || 2) * 24,
      });
      useStore.getState().setCascadeResult(cascadeRes);
      useStore.getState().setIsCascadeActive(true);

    } catch (err) {
      // On FAILURE: show error toast
      console.error("Failed to inject demo disruption:", err);
      useStore.getState().addNotification({
        type: "error",
        title: t("Injection Failed", translations),
        message: t("Failed to inject demo threat.", translations),
      });
    } finally {
      setIsInjecting(false);
    }
  }, [translations]);

  const handleResolve = useCallback(async (id: string) => {
    setResolvingId(id);
    try {
      await api.resolveDisruption(id);
    } catch (err) {
      console.error("Failed to resolve disruption:", err);
    } finally {
      setResolvingId(null);
    }
  }, []);

  const handleRecommendations = useCallback(
    async (d: DisruptionEvent) => {
      setSelectedForRecs(d);
      setShowRecsModal(true);
      setLoadingRecs(true);
      setRecommendations([]);

      try {
        const res = await api.getRecommendations(d.id);
        setRecommendations(res.recommendations);
      } catch (err) {
        console.error("Failed to fetch recommendations:", err);
      } finally {
        setLoadingRecs(false);
      }
    },
    []
  );

  const sorted = useMemo(
    () => [...disruptions].sort((a, b) => b.severity - a.severity),
    [disruptions]
  );

  const activeCount = sorted.length;

  return (
    <>
      <section
        className="panel flex flex-col h-full"
        aria-label="Active threats panel"
      >
        {/* Header */}
        <div className="flex items-center justify-between px-4 py-3 border-b border-panel-border">
          <div className="flex items-center gap-2">
            <Shield className="w-4 h-4 text-threat-red" />
            <h2 className="text-sm font-semibold text-white">{t("Active Threats", translations)}</h2>
            <span
              className={clsx(
                "min-w-[22px] h-[22px] flex items-center justify-center",
                "rounded-full text-2xs font-bold",
                activeCount > 0
                  ? "bg-threat-red/15 text-threat-red"
                  : "bg-immune-green/15 text-immune-green"
              )}
            >
              {activeCount}
            </span>
          </div>

          <button
            onClick={handleInjectDemo}
            disabled={isInjecting}
            className="btn-ghost !py-1 !px-2.5 !text-2xs !gap-1"
            title={t("Inject a demo disruption event", translations)}
          >
            {isInjecting ? (
              <Loader2 className="w-3 h-3 animate-spin" />
            ) : (
              <Plus className="w-3 h-3" />
            )}
            {t("Demo Threat", translations)}
          </button>
        </div>

        {/* List */}
        <div
          className="flex-1 overflow-y-auto p-3 space-y-2.5"
          style={{ maxHeight: "400px" }}
        >
          {isLoading ? (
            <LoadingSkeleton />
          ) : activeCount === 0 ? (
            <EmptyState />
          ) : (
            <AnimatePresence mode="popLayout" initial={false}>
              {sorted.map((d) => (
                <ThreatCard
                  key={d.id}
                  disruption={d}
                  isNew={newIds.has(d.id)}
                  onSelect={onDisruptionSelect}
                  onCascade={onCascadeView}
                  onRecommendations={handleRecommendations}
                  onResolve={handleResolve}
                  isResolving={resolvingId === d.id}
                />
              ))}
            </AnimatePresence>
          )}
        </div>
      </section>

      {/* Recommendations modal */}
      <Dialog.Root
        open={showRecsModal}
        onOpenChange={(open) => {
          setShowRecsModal(open);
          if (!open) {
            setSelectedForRecs(null);
            setRecommendations([]);
          }
        }}
      >
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-50 bg-black/70 backdrop-blur-sm" />
          <Dialog.Content
            className={clsx(
              "fixed z-50 top-1/2 left-1/2 -translate-x-1/2 -translate-y-1/2",
              "w-[90vw] max-w-lg max-h-[85vh] overflow-y-auto",
              "bg-dark-navy border border-panel-border rounded-xl",
              "shadow-panel-lg focus:outline-none"
            )}
            aria-describedby="recs-description"
          >
            <div className="sticky top-0 z-10 bg-dark-navy/95 backdrop-blur-sm border-b border-panel-border px-5 py-4 flex items-center justify-between">
              <div>
                <Dialog.Title className="text-sm font-semibold text-white">
                  {t("Response Plan", translations)}
                </Dialog.Title>
                <p
                  id="recs-description"
                  className="text-xs text-text-muted mt-0.5 truncate max-w-[300px]"
                >
                  {selectedForRecs?.title ??
                    t("Disruption response recommendations", translations)}
                </p>
              </div>
              <Dialog.Close asChild>
                <button
                  className="p-1.5 rounded-md hover:bg-panel-border transition-colors"
                  aria-label={t("Close", translations)}
                >
                  <X className="w-4 h-4 text-text-muted" />
                </button>
              </Dialog.Close>
            </div>

            <div className="p-5 space-y-3">
              {loadingRecs ? (
                <div className="flex flex-col items-center justify-center py-12 gap-3">
                  <Loader2 className="w-8 h-8 text-immune-green animate-spin" />
                  <p className="text-sm text-text-muted">
                    {t("Generating response plan with Gemini AI…", translations)}
                  </p>
                </div>
              ) : recommendations.length === 0 ? (
                <div className="flex flex-col items-center justify-center py-12 gap-3">
                  <AlertTriangle className="w-8 h-8 text-warning-orange" />
                  <p className="text-sm text-text-muted">
                    {t("No recommendations found.", translations)}
                  </p>
                </div>
              ) : (
                recommendations.map((rec, i) => (
                  <RecommendationCard key={i} rec={rec} index={i} />
                ))
              )}
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}