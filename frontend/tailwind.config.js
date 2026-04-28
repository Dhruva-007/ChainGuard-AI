/** @type {import('tailwindcss').Config} */
const config = {
  content: [
    "./pages/**/*.{js,ts,jsx,tsx,mdx}",
    "./components/**/*.{js,ts,jsx,tsx,mdx}",
    "./app/**/*.{js,ts,jsx,tsx,mdx}",
  ],
  theme: {
    extend: {
      colors: {
        // Core surfaces
        bg:          "#0b0b0c",
        surface:     "#111113",
        "surface-2": "#18181b",
        "surface-3": "#1c1c1f",
        border:      "#27272a",
        "border-2":  "#3f3f46",

        // Text hierarchy
        "text-primary":   "#fafafa",
        "text-secondary": "#a1a1aa",
        "text-muted":     "#71717a",
        "text-disabled":  "#52525b",

        // Accent — blue
        accent:        "#3b82f6",
        "accent-hover":"#2563eb",
        "accent-muted":"#1d4ed8",

        // Status
        success: "#22c55e",
        warning: "#f59e0b",
        danger:  "#ef4444",
        info:    "#06b6d4",

        // Supply chain semantic
        immune:  "#10b981",
        threat:  "#ef4444",
        cascade: "#f59e0b",
        safe:    "#3b82f6",
      },
      fontFamily: {
        sans: ["Inter", "system-ui", "sans-serif"],
        mono: ["JetBrains Mono", "Fira Code", "monospace"],
      },
      fontSize: {
        "2xs": ["0.625rem", { lineHeight: "0.875rem" }],
      },
      borderRadius: {
        "4xl": "2rem",
      },
      boxShadow: {
        glass:       "0 4px 24px rgba(0,0,0,0.4)",
        "glass-lg":  "0 8px 40px rgba(0,0,0,0.6)",
        "glow-blue": "0 0 20px rgba(59,130,246,0.15)",
        "glow-green":"0 0 20px rgba(16,185,129,0.15)",
        "glow-red":  "0 0 20px rgba(239,68,68,0.15)",
      },
      animation: {
        "fade-in":    "fadeIn 0.2s ease-out",
        "slide-up":   "slideUp 0.25s ease-out",
        "slide-right":"slideRight 0.25s ease-out",
        "pulse-slow": "pulse 3s cubic-bezier(0.4,0,0.6,1) infinite",
        shimmer:      "shimmer 1.5s infinite",
        "dot-bounce": "dotBounce 1.2s infinite",
      },
      keyframes: {
        fadeIn: {
          "0%":   { opacity: "0" },
          "100%": { opacity: "1" },
        },
        slideUp: {
          "0%":   { transform: "translateY(8px)", opacity: "0" },
          "100%": { transform: "translateY(0)",   opacity: "1" },
        },
        slideRight: {
          "0%":   { transform: "translateX(-8px)", opacity: "0" },
          "100%": { transform: "translateX(0)",    opacity: "1" },
        },
        shimmer: {
          "0%":   { backgroundPosition: "-200% 0" },
          "100%": { backgroundPosition:  "200% 0" },
        },
        dotBounce: {
          "0%, 60%, 100%": { transform: "translateY(0)" },
          "30%":           { transform: "translateY(-6px)" },
        },
      },
    },
  },
  plugins: [],
};

module.exports = config;