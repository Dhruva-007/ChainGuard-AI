/**
 * Issue 2: Translation Service Logic
 * Handles batch translation of UI strings and dynamic content.
 */
import { api } from "./api";

export async function translateDashboard(
    targetLang: string,
    _apiBaseUrl?: string // Kept for signature compatibility
): Promise<Record<string, string>> {
    if (targetLang === 'en') return {};
    
    const UI_STRINGS = [
        "Active Threats", "Auto Resolved Today", "Cascades Prevented",
        "Revenue Protected", "Supply Chain Immunity", "Inject Demo Threat",
        "View Cascade", "Get Response Plan", "Resolve", "Re-analyze",
        "MONITORING", "ESCALATED", "AUTO-RESOLVING", "LIVE", "OFFLINE",
        "THREATS DETECTED", "Red Team Analysis", "AI Assistant",
        "Cascade Impact", "Fragility Heatmap", "Network Assets",
        "WEATHER", "LABOR", "GEOPOLITICAL", "INFRASTRUCTURE",
        "REGULATORY", "Supply Chain Immune System", "No Active Threats",
        "System Immunity", "Affected Shipments", "Revenue at Risk",
        "Cascade Depth", "Max Delay Hours", "Confidence",
        "Auto-Execute", "Approve", "Dismiss", "Immunity Score",
        "Port", "Warehouse", "Distribution Center", "Carrier",
        "Disrupted", "Node Types", "Live View", "Cascade View",
        "Fragility View", "ChainGuard AI", "Demo Threat", "Injecting...",
        "IMMUNE", "HEALTHY", "VULNERABLE", "CRITICAL", "THREATS", "RESOLVED",
        "PREVENTED", "LAST SYNC", "INITIALIZING...", "Probability", "Severity",
        "Show less", "Show more", "Recommended Hedge", "Risk window", "days",
        "Last run", "No scenarios yet.", "Run Analysis", "more", "nodes", "at risk",
        "View Cascade impact", "Plan", "Response Plan", "Disruption response recommendations",
        "Close", "Generating response plan with Gemini AI…", "No recommendations found.",
        "Select a disruption", "Click a threat to view cascade impact", "No cascade data",
        "Nodes Affected", "Shipments at Risk", "Max Delay", "hops", "AI Analysis",
        "Propagation Timeline", "SEV", "Cost", "Saves", "Hide", "View", "tradeoffs",
        "Approve & Execute", "confidence", "Unnamed disruption"
    ];
    
    try {
        const response = await api.translateBatch(UI_STRINGS, targetLang);
        return response.translations || {};
    } catch (error) {
        console.error('Batch translation failed, falling back to individual calls:', error);
        const results: Record<string, string> = {};
        for (const text of UI_STRINGS) {
            try {
                const r = await api.translateText(text, targetLang);
                results[text] = r.translated || text;
            } catch {
                results[text] = text;
            }
        }
        return results;
    }
}

export function t(
    key: string,
    translations: Record<string, string>
): string {
    if (!key) return "";
    return translations[key] || key;
}
