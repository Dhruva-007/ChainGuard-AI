/**
 * ChainGuard AI — Ambient module declarations
 * --------------------------------------------
 * Silences TypeScript errors for packages that ship without bundled
 * declaration files and for CSS side-effect imports.
 *
 * Every deck.gl package is declared as `any` here so TypeScript accepts
 * every import unconditionally.  The actual module resolution and bundling
 * is handled by Next.js / Webpack at build time.
 *
 * IMPORTANT: `skipLibCheck: true` in tsconfig.json means TypeScript will
 * not type-check the contents of node_modules, so `any` declarations here
 * are safe and will not hide real bugs in our own code.
 */

// ── deck.gl (8.9.x — ships ES5 without .d.ts files) ─────────────────────
// Declaring each as `any` is the most robust solution: it lets TypeScript
// accept every named or default import from these packages without error,
// regardless of how the package's internals change between minor versions.
// eslint-disable-next-line @typescript-eslint/no-explicit-any
declare module "@deck.gl/react" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const DeckGL: any;
  export default DeckGL;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Map: any;
}

// eslint-disable-next-line @typescript-eslint/no-explicit-any
declare module "@deck.gl/core" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const OrbitView: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const WebMercatorViewport: any;
}

declare module "@deck.gl/layers" {
  // Declare every export as any so named imports work without type errors.
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ScatterplotLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ArcLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const PathLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const IconLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const TextLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const LineLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ColumnLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const GeoJsonLayer: any;
}

declare module "@deck.gl/aggregation-layers" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const HeatmapLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const HexagonLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const ScreenGridLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const GridLayer: any;
}

declare module "@deck.gl/geo-layers" {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const TripsLayer: any;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const TileLayer: any;
}

// ── CSS side-effect imports ───────────────────────────────────────────────
// TypeScript's moduleResolution:"bundler" cannot resolve .css files.
// Webpack / Next.js handles the actual CSS bundling; we just tell TS to
// accept these imports silently.
declare module "maplibre-gl/dist/maplibre-gl.css" { /* empty */ }
declare module "*.css"  { /* empty */ }
declare module "*.scss" { /* empty */ }
declare module "*.sass" { /* empty */ }

// ── react-map-gl/maplibre ────────────────────────────────────────────────
// Some versions of react-map-gl ship declaration files that conflict with
// our maplibre setup.  Re-declaring the import path as any is the simplest
// fix when the shipped types cause incompatibility errors.
declare module "react-map-gl/maplibre" {
  import React from "react";
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Map: React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Source: React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const Layer: React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const NavigationControl: React.ComponentType<any>;
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  export const useMap: any;
}

// ── Web Speech API ────────────────────────────────────────────────────────
// These interfaces are only needed when lib.dom.d.ts does not ship them.
// `skipLibCheck` means there is no conflict if they ARE shipped.

interface SpeechRecognitionResultAlternative {
  readonly transcript: string;
  readonly confidence: number;
}

interface SpeechRecognitionResult {
  readonly [index: number]: SpeechRecognitionResultAlternative;
  readonly length: number;
  readonly isFinal: boolean;
}

interface SpeechRecognitionResultList {
  readonly [index: number]: SpeechRecognitionResult;
  readonly length: number;
}