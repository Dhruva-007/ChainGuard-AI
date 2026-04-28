"use client";

/**
 * ChainGuard AI — Conversational Assistant
 * =========================================
 * SpeechRecognition note
 * ----------------------
 * We never reference the bare name `SpeechRecognition` because TypeScript
 * raises ts(2552) when the DOM lib target does not include it.
 * Instead we read the constructor off `window` at runtime:
 *
 *   const Ctor = window.SpeechRecognition ?? window.webkitSpeechRecognition;
 *
 * Both properties are declared as `any` on the `Window` interface in
 * types/global.d.ts, so TypeScript accepts the access without error.
 * The recognition instance is also typed as `any` for the same reason.
 */

import React, {
  useState,
  useRef,
  useEffect,
  useCallback,
  useId,
} from "react";
import { useStore } from "@/lib/store";
import { api } from "@/lib/api";
import type { ChatMessage } from "@/lib/store";

// ─────────────────────────────────────────────────────────────────────────────
// Constants
// ─────────────────────────────────────────────────────────────────────────────

const CLIENT_ID = `chat-${Date.now()}`;

const STATIC_QUESTIONS = [
  "What are the top risks right now?",
  "Show me all delayed shipments",
  "Run a what-if for Shanghai closure",
  "Explain the current cascade impact",
];

// ─────────────────────────────────────────────────────────────────────────────
// Helpers
// ─────────────────────────────────────────────────────────────────────────────

function genId(): string {
  return `${Date.now().toString(36)}-${Math.random().toString(36).slice(2)}`;
}

// ─────────────────────────────────────────────────────────────────────────────
// Voice input hook
// ─────────────────────────────────────────────────────────────────────────────

/**
 * Wraps the Web Speech API without referencing the bare `SpeechRecognition`
 * name.  The constructor is read from `window` at runtime; if unavailable
 * the hook silently disables itself.
 */
function useVoiceInput(onTranscript: (text: string) => void) {
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const recRef      = useRef<any>(null);
  const [on, setOn] = useState(false);

  // Detect support without referencing the bare global name
  const supported =
    typeof window !== "undefined" &&
    !!(window.SpeechRecognition ?? window.webkitSpeechRecognition);

  useEffect(() => {
    if (typeof window === "undefined") return;

    // Read the constructor off window — both declared as `any` in global.d.ts
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const Ctor: any = window.SpeechRecognition ?? window.webkitSpeechRecognition;
    if (!Ctor) return;

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    const rec: any = new Ctor();
    rec.continuous     = false;
    rec.interimResults = false;
    rec.lang           = "en-US";

    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    rec.onresult = (e: any) => {
      const transcript: string = e.results?.[0]?.[0]?.transcript ?? "";
      if (transcript) onTranscript(transcript);
    };

    rec.onend  = () => setOn(false);
    rec.onerror = () => setOn(false);

    recRef.current = rec;

    return () => {
      recRef.current?.abort();
    };
  }, [onTranscript]);

  const toggle = useCallback(() => {
    if (!recRef.current) return;
    if (on) {
      recRef.current.stop();
      setOn(false);
    } else {
      try {
        recRef.current.start();
        setOn(true);
      } catch {
        setOn(false);
      }
    }
  }, [on]);

  return { on, toggle, supported };
}

// ─────────────────────────────────────────────────────────────────────────────
// Typing indicator
// ─────────────────────────────────────────────────────────────────────────────

function TypingDots() {
  return (
    <div className="flex items-center gap-1 px-1 py-0.5">
      <span className="typing-dot" />
      <span className="typing-dot" />
      <span className="typing-dot" />
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Message bubble
// ─────────────────────────────────────────────────────────────────────────────

function Bubble({ msg }: { msg: ChatMessage }) {
  const isUser = msg.role === "user";
  const time = new Date(msg.timestamp).toLocaleTimeString([], {
    hour:   "2-digit",
    minute: "2-digit",
  });

  if (msg.role === "system") {
    return (
      <div className="px-3 py-2 glass rounded-lg border border-warning/20 text-xs text-warning">
        {msg.content}
      </div>
    );
  }

  return (
    <div className={`flex gap-2 ${isUser ? "flex-row-reverse" : ""}`}>
      {/* Bot avatar */}
      {!isUser && (
        <div className="w-6 h-6 rounded-full bg-accent/20 flex items-center justify-center flex-shrink-0 mt-0.5">
          <svg
            className="w-3 h-3 text-accent"
            fill="currentColor"
            viewBox="0 0 24 24"
          >
            <path d="M12 2L3 7v5c0 5.5 3.8 10.7 9 12 5.2-1.3 9-6.5 9-12V7l-9-5z" />
          </svg>
        </div>
      )}

      <div
        className={`max-w-[85%] flex flex-col gap-1 ${
          isUser ? "items-end" : "items-start"
        }`}
      >
        <div
          className={`rounded-xl px-3 py-2 text-xs leading-relaxed ${
            isUser
              ? "bg-accent text-white rounded-br-sm"
              : "glass text-text-primary rounded-bl-sm"
          }`}
        >
          <p className="whitespace-pre-wrap break-words">{msg.content}</p>
        </div>
        <span className="text-2xs text-text-disabled px-1">{time}</span>
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Suggested questions (empty state)
// ─────────────────────────────────────────────────────────────────────────────

function SuggestedQuestions({ onSelect }: { onSelect: (q: string) => void }) {
  return (
    <div className="flex flex-col items-center gap-5 px-4 py-8 text-center">
      {/* Icon */}
      <div className="w-12 h-12 rounded-full bg-accent/10 flex items-center justify-center">
        <svg
          className="w-6 h-6 text-accent"
          fill="currentColor"
          viewBox="0 0 24 24"
        >
          <path d="M12 2L3 7v5c0 5.5 3.8 10.7 9 12 5.2-1.3 9-6.5 9-12V7l-9-5z" />
        </svg>
      </div>

      <div>
        <p className="text-sm font-medium text-text-primary">
          ChainGuard Assistant
        </p>
        <p className="text-xs text-text-muted mt-1">
          Ask me anything about your supply chain
        </p>
      </div>

      {/* Question chips */}
      <div className="w-full space-y-1.5">
        {STATIC_QUESTIONS.map((q) => (
          <button
            key={q}
            onClick={() => onSelect(q)}
            className="w-full text-left text-xs text-text-secondary glass rounded-lg
              px-3 py-2 hover:text-text-primary hover:bg-white/[0.06]
              transition-all duration-150"
          >
            {q}
          </button>
        ))}
      </div>
    </div>
  );
}

// ─────────────────────────────────────────────────────────────────────────────
// Main component
// ─────────────────────────────────────────────────────────────────────────────

export default function AIAssistant() {
  const {
    chatMessages,
    isChatLoading,
    addChatMessage,
    setChatLoading,
    immunityScore,
  } = useStore();

  const [input, setInput] = useState("");
  const endRef             = useRef<HTMLDivElement>(null);
  const textareaRef        = useRef<HTMLTextAreaElement>(null);
  const inputId            = useId();

  // ── Auto-scroll ────────────────────────────────────────────────────────
  useEffect(() => {
    endRef.current?.scrollIntoView({ behavior: "smooth" });
  }, [chatMessages, isChatLoading]);

  // ── Send ────────────────────────────────────────────────────────────────
  const sendMessage = useCallback(
    async (text: string) => {
      const trimmed = text.trim();
      if (!trimmed || isChatLoading) return;

      // Clear input and reset textarea height
      setInput("");
      if (textareaRef.current) {
        textareaRef.current.style.height = "auto";
      }

      // Append user message immediately
      addChatMessage({
        id:        genId(),
        role:      "user",
        content:   trimmed,
        timestamp: new Date().toISOString(),
      });

      setChatLoading(true);

      try {
        const r = await api.chat(CLIENT_ID, trimmed);
        addChatMessage({
          id:        genId(),
          role:      "assistant",
          content:   r.response,
          timestamp: r.timestamp ?? new Date().toISOString(),
        });
      } catch (e) {
        addChatMessage({
          id:        genId(),
          role:      "assistant",
          content:
            e instanceof Error
              ? `Error: ${e.message}`
              : "Something went wrong. Please try again.",
          timestamp: new Date().toISOString(),
        });
      } finally {
        setChatLoading(false);
        // Re-focus input after response
        setTimeout(() => textareaRef.current?.focus(), 50);
      }
    },
    [isChatLoading, addChatMessage, setChatLoading]
  );

  // ── Keyboard handler ───────────────────────────────────────────────────
  const handleKeyDown = useCallback(
    (e: React.KeyboardEvent<HTMLTextAreaElement>) => {
      if (e.key === "Enter" && !e.shiftKey) {
        e.preventDefault();
        sendMessage(input);
      }
    },
    [input, sendMessage]
  );

  // ── Auto-resize textarea ───────────────────────────────────────────────
  const handleInputChange = useCallback(
    (e: React.ChangeEvent<HTMLTextAreaElement>) => {
      setInput(e.target.value);
      const el = e.target;
      el.style.height = "auto";
      el.style.height = `${Math.min(el.scrollHeight, 96)}px`;
    },
    []
  );

  // ── Voice ─────────────────────────────────────────────────────────────
  const handleVoiceTranscript = useCallback((t: string) => {
    setInput((prev) => (prev ? `${prev} ${t}` : t));
  }, []);

  const { on: voiceOn, toggle: toggleVoice, supported: voiceSupported } =
    useVoiceInput(handleVoiceTranscript);

  const hasMessages = chatMessages.length > 0;

  return (
    <div className="flex flex-col h-full">
      {/* ── Context strip ───────────────────────────────────────────── */}
      {immunityScore && (
        <div className="px-3 py-1.5 border-b border-border bg-surface-2 flex items-center gap-2 flex-shrink-0">
          <span className="dot-online" />
          <span className="text-2xs text-text-muted">
            Immunity {Math.round(immunityScore.score)}/100
            {" · "}
            {immunityScore.active_threats} active threat
            {immunityScore.active_threats !== 1 ? "s" : ""}
          </span>
        </div>
      )}

      {/* ── Messages area ───────────────────────────────────────────── */}
      <div
        className="flex-1 overflow-y-auto no-scrollbar p-3 space-y-3"
        role="log"
        aria-live="polite"
        aria-label="Chat messages"
      >
        {!hasMessages ? (
          <SuggestedQuestions onSelect={sendMessage} />
        ) : (
          chatMessages.map((m) => <Bubble key={m.id} msg={m} />)
        )}

        {/* Typing indicator */}
        {isChatLoading && (
          <div className="flex gap-2">
            <div className="w-6 h-6 rounded-full bg-accent/20 flex items-center justify-center flex-shrink-0 mt-0.5">
              <svg
                className="w-3 h-3 text-accent"
                fill="currentColor"
                viewBox="0 0 24 24"
              >
                <path d="M12 2L3 7v5c0 5.5 3.8 10.7 9 12 5.2-1.3 9-6.5 9-12V7l-9-5z" />
              </svg>
            </div>
            <div className="glass rounded-xl rounded-bl-sm px-3 py-2.5">
              <TypingDots />
            </div>
          </div>
        )}

        {/* Scroll anchor */}
        <div ref={endRef} aria-hidden="true" />
      </div>

      {/* ── Input bar ───────────────────────────────────────────────── */}
      <div className="flex-shrink-0 border-t border-border p-3 space-y-2">
        <div className="flex items-end gap-2">
          {/* Textarea */}
          <textarea
            id={inputId}
            ref={textareaRef}
            value={input}
            onChange={handleInputChange}
            onKeyDown={handleKeyDown}
            placeholder="Ask about your supply chain…"
            rows={1}
            disabled={isChatLoading}
            aria-label="Chat input"
            aria-describedby={`${inputId}-hint`}
            className="input resize-none leading-5 py-2"
            style={{ minHeight: "36px", maxHeight: "96px" }}
          />

          {/* Voice button */}
          {voiceSupported && (
            <button
              onClick={toggleVoice}
              aria-label={voiceOn ? "Stop listening" : "Start voice input"}
              aria-pressed={voiceOn}
              className={`flex-shrink-0 p-2 rounded-lg transition-colors duration-150 ${
                voiceOn
                  ? "bg-danger/20 text-danger"
                  : "btn-ghost"
              }`}
            >
              {voiceOn ? (
                /* Mic-off icon */
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                    d="M19 19L5 5M12 18.5V22m0 0H8m4 0h4M6.5 6.5A5 5 0 0012 17a5 5 0 003.536-1.464M9 9v3a3 3 0 004.9 2.31" />
                </svg>
              ) : (
                /* Mic icon */
                <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
                  <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                    d="M19 11a7 7 0 01-7 7m0 0a7 7 0 01-7-7m7 7v4m0 0H8m4 0h4m-4-8a3 3 0 01-3-3V5a3 3 0 116 0v6a3 3 0 01-3 3z" />
                </svg>
              )}
            </button>
          )}

          {/* Send button */}
          <button
            onClick={() => sendMessage(input)}
            disabled={!input.trim() || isChatLoading}
            aria-label="Send message"
            className="flex-shrink-0 btn-primary px-3 py-2"
          >
            <svg className="w-4 h-4" fill="none" stroke="currentColor" viewBox="0 0 24 24">
              <path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2}
                d="M12 19l9 2-9-18-9 18 9-2zm0 0v-8" />
            </svg>
          </button>
        </div>

        <p id={`${inputId}-hint`} className="text-2xs text-text-disabled text-center">
          {voiceOn
            ? "🎤 Listening… click mic to stop"
            : "Enter to send · Shift+Enter for newline"}
        </p>
      </div>
    </div>
  );
}