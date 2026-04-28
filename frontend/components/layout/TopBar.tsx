"use client";

import React, { useState } from "react";
import { useStore, selectActiveDisruptions } from "@/lib/store";
import { api } from "@/lib/api";
import { t } from "@/lib/translate";

interface Props { connected: boolean; }

const LANGUAGES = [
  { code: "en", name: "English" },
  { code: "de", name: "Deutsch" },
  { code: "fr", name: "Français" },
  { code: "es", name: "Español" },
  { code: "zh", name: "中文" },
  { code: "ja", name: "日本語" },
];

export default function TopBar({ connected }: Props) {
  const { language, setLanguage, addNotification, translations } = useStore();
  const activeDisruptions = useStore(selectActiveDisruptions);
  const [injecting, setInjecting] = useState(false);
  const [langOpen, setLangOpen] = useState(false);

  const threatCount = activeDisruptions.length;

  async function injectDemo() {
    setInjecting(true);
    try {
      await api.injectDemoDisruption();
      addNotification({ type: "success", title: "Demo disruption injected" });
    } catch {
      addNotification({ type: "error", title: "Failed to inject demo" });
    } finally {
      setInjecting(false);
    }
  }

  return (
    <div className="flex items-center justify-between w-full h-full">

      {/* LEFT SECTION */}
      <div className="flex items-center gap-4 flex-shrink-0">

        {/* Logo */}
        <div className="flex items-center gap-2">
          <div className="w-7 h-7 rounded-lg bg-[#111827] flex items-center justify-center border border-[#1F2937]">
            <svg viewBox="0 0 24 24" className="w-4 h-4 text-[#00D4AA] fill-current">
              <path d="M12 2L3 7v5c0 5.5 3.8 10.7 9 12 5.2-1.3 9-6.5 9-12V7l-9-5z" />
            </svg>
          </div>
          <span className="text-xs font-bold text-white tracking-[0.15em] uppercase">
            {t("ChainGuard AI", translations)}
          </span>
        </div>

        <div className="w-px h-4 bg-[#1F2937]" />

        {/* LIVE / OFFLINE STATUS */}
        <div className="flex items-center gap-1.5">
          <div
            className={`w-2 h-2 rounded-full ${connected
              ? "bg-green-400 shadow-[0_0_8px_1px_rgba(74,222,128,0.8)]"
              : "bg-red-400 shadow-[0_0_8px_1px_rgba(248,113,113,0.8)]"
              }`}
          />
          <span className="text-[10px] text-gray-400 font-semibold leading-none">
            {connected ? t("LIVE", translations) : t("OFFLINE", translations)}
          </span>
        </div>

        <div className="w-px h-4 bg-[#1F2937]" />

        {/* THREATS DETECTED PILL */}
        {threatCount > 0 && (
          <span className="text-[9px] font-medium text-red-400 border border-red-400/30 bg-red-400/10 px-3 py-[5px] rounded-full leading-none">
            {threatCount} {t("THREATS DETECTED", translations)}
          </span>
        )}

        {/* Issue 6: Bell icon */}
        <div className="relative cursor-pointer group ml-2">
            <svg className="w-5 h-5 text-gray-400 group-hover:text-[#00D4AA] transition-colors" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M15 17h5l-1.405-1.405A2.032 2.032 0 0118 14.158V11a6.002 6.002 0 00-4-5.659V5a2 2 0 10-4 0v.341C7.67 6.165 6 8.388 6 11v3.159c0 .538-.214 1.055-.595 1.436L4 17h5m6 0v1a3 3 0 11-6 0v-1m6 0H9" />
            </svg>
            {threatCount > 0 && (
                <span className="absolute -top-1 -right-1 flex h-3 w-3">
                    <span className="animate-ping absolute inline-flex h-full w-full rounded-full bg-red-400 opacity-75"></span>
                    <span className="relative inline-flex rounded-full h-3 w-3 bg-red-500"></span>
                </span>
            )}
        </div>
      </div>

      {/* RIGHT CONTROLS */}
      <div className="flex items-center gap-3">
        <button
          onClick={injectDemo}
          disabled={injecting}
          className="text-[10px] font-bold text-gray-400 hover:text-white transition-colors uppercase tracking-widest flex items-center gap-1.5"
        >
          <span>⚡</span>
          {injecting ? t("Injecting...", translations) : t("Demo Threat", translations)}
        </button>

        <div className="w-px h-4 bg-[#1F2937]" />

        <div className="relative">
          <button
            onClick={() => setLangOpen((v) => !v)}
            className="text-[10px] font-bold text-gray-400 hover:text-white transition-colors uppercase tracking-widest flex items-center gap-1.5"
          >
            <svg className="w-3.5 h-3.5" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M3 5h12M9 3v2m1.048 9.5A18.022 18.022 0 016.412 9m6.088 9h7M11 21l5-10 5 10M12.751 5C11.783 10.77 8.07 15.61 3 18.129" />
            </svg>
            {LANGUAGES.find((l) => l.code === language)?.name ?? "English"}
          </button>

          {langOpen && (
            <div className="absolute right-0 top-full mt-3 w-36 bg-[#111827] border border-[#1F2937] rounded-lg py-1 z-[60] shadow-2xl">
              {LANGUAGES.map((l) => (
                <button
                  key={l.code}
                  onClick={() => { setLanguage(l.code); setLangOpen(false); }}
                  className={`w-full text-left px-3 py-2 text-[10px] font-bold uppercase tracking-wider transition-colors duration-100 ${language === l.code
                    ? "text-[#00D4AA] bg-[#00D4AA]/5"
                    : "text-gray-400 hover:text-white hover:bg-white/5"
                    }`}
                >
                  {l.name}
                </button>
              ))}
            </div>
          )}
        </div>
      </div>
    </div>
  );
}