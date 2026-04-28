/**
 * ChainGuard AI — Global ambient declarations
 * -------------------------------------------
 * Covers:
 *  • Web Speech API (window.SpeechRecognition / webkitSpeechRecognition)
 *  • deck.gl 8.9.x (no bundled .d.ts)
 *  • CSS / static assets
 *  • react-map-gl/maplibre
 *
 * WHY this file exists
 * --------------------
 * deck.gl 8.9.x ships ES5 bundles without TypeScript declarations.
 * Declaring every export as `any` is the recommended approach for packages
 * that have no @types/* entry on npm and no bundled declarations.
 * `skipLibCheck: true` in tsconfig prevents conflicts with any partial types
 * that may be present inside node_modules.
 *
 * For the Web Speech API we do NOT extend the global `SpeechRecognition`
 * class because some TypeScript lib configurations (especially when
 * lib.dom.d.ts does not include it) raise ts(2552)
 * "Cannot find name 'SpeechRecognition'".
 * Instead we augment the `Window` interface so consumer code reads the
 * constructor off `window` at runtime and types it as `any`.
 */

// ── Web Speech API ────────────────────────────────────────────────────────
// Augmenting the built-in Window interface is the safest way to expose
// the (non-standard, vendor-prefixed) SpeechRecognition API without
// depending on lib.dom.d.ts including it.
// Consumer code must read the constructor as:
//   const Ctor = window.SpeechRecognition ?? window.webkitSpeechRecognition;
// and never reference the bare name `SpeechRecognition` directly.

interface Window {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  SpeechRecognition: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  webkitSpeechRecognition: any;
}

// ── CSS / static assets ───────────────────────────────────────────────────
declare module "*.css"  { const c: Record<string, string>; export default c; }
declare module "*.svg"  { const s: string; export default s; }
declare module "*.png"  { const s: string; export default s; }

// ── maplibre CSS side-effect ──────────────────────────────────────────────
declare module "maplibre-gl/dist/maplibre-gl.css" { /* empty side-effect */ }

// ── deck.gl — no bundled types in 8.9.x ──────────────────────────────────

declare module "@deck.gl/react" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const DeckGL: any;
  export default DeckGL;
}

declare module "@deck.gl/layers" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ScatterplotLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ArcLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const LineLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const IconLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const PathLayer: any;
}

declare module "@deck.gl/aggregation-layers" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const HeatmapLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const HexagonLayer: any;
}

declare module "@deck.gl/core" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const FlyToInterpolator: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const WebMercatorViewport: any;
}

declare module "@deck.gl/geo-layers" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const TripsLayer: any;
}

// ── react-map-gl/maplibre ─────────────────────────────────────────────────
declare module "react-map-gl/maplibre" {
  import type React from "react";
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Map:              React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Source:           React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Layer:            React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const NavigationControl:React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const useMap:           any;
}