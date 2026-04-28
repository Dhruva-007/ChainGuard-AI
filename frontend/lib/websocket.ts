"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { useStore } from "./store";
import type { DisruptionEvent, CascadeResult, ImmunityScore } from "./api";

const WS_URL = process.env.NEXT_PUBLIC_WS_URL ?? "ws://localhost:8000";
const MAX_RETRIES = 5;

interface WsMessage {
  type:    string;
  payload?: unknown;
  [k: string]: unknown;
}

export function useWebSocket(clientId: string, enabled = true) {
  const wsRef       = useRef<WebSocket | null>(null);
  const retryRef    = useRef(0);
  const timerRef    = useRef<ReturnType<typeof setTimeout> | null>(null);
  const unmountedRef = useRef(false);

  const [connected, setConnected] = useState(false);
  const [lastMsg,   setLastMsg]   = useState<WsMessage | null>(null);

  const { addDisruption, setCascadeResult, setImmunityScore, addNotification } =
    useStore();

  const dispatch = useCallback((msg: WsMessage) => {
    setLastMsg(msg);
    switch (msg.type) {
      case "NEW_DISRUPTION":
        if (msg.payload) {
          addDisruption(msg.payload as DisruptionEvent);
          addNotification({ type: "warning", title: "New disruption detected" });
        }
        break;
      case "CASCADE_UPDATE":
        if (msg.payload) setCascadeResult(msg.payload as CascadeResult);
        break;
      case "IMMUNITY_UPDATE":
        if (msg.payload) setImmunityScore(msg.payload as ImmunityScore);
        break;
      case "AUTO_RESOLVE": {
        // FIX: Remove resolved disruption from store immediately
        const payload = msg.payload as { id?: string } | undefined;
        if (payload?.id) {
          useStore.getState().removeDisruption(payload.id);
          addNotification({ type: "success", title: "Threat auto-resolved" });
        }
        break;
      }
      case "SYSTEM_MESSAGE":
        // Informational broadcast — show as notification
        if (msg.payload) {
          const sysPayload = msg.payload as { message?: string };
          addNotification({ type: "info", title: sysPayload.message ?? "System update" });
        }
        break;
    }
  }, [addDisruption, setCascadeResult, setImmunityScore, addNotification]);

  const connect = useCallback(() => {
    if (unmountedRef.current || !enabled) return;

    const ws = new WebSocket(`${WS_URL}/ws/${clientId}`);
    wsRef.current = ws;

    ws.onopen = () => {
      if (unmountedRef.current) { ws.close(); return; }
      setConnected(true);
      retryRef.current = 0;
    };

    ws.onmessage = (e: MessageEvent<string>) => {
      try {
        const msg = JSON.parse(e.data) as WsMessage;
        dispatch(msg);
      } catch { /* ignore malformed */ }
    };

    ws.onclose = (e) => {
      setConnected(false);
      if (unmountedRef.current || e.code === 1000) return;
      if (retryRef.current < MAX_RETRIES) {
        const delay = Math.min(1000 * 2 ** retryRef.current, 16_000);
        retryRef.current += 1;
        timerRef.current = setTimeout(connect, delay);
      }
    };

    ws.onerror = () => {
      ws.close();
    };
  }, [clientId, enabled, dispatch]);

  const send = useCallback((msg: Record<string, unknown>) => {
    if (wsRef.current?.readyState === WebSocket.OPEN) {
      wsRef.current.send(JSON.stringify(msg));
    }
  }, []);

  useEffect(() => {
    unmountedRef.current = false;
    if (enabled) connect();
    return () => {
      unmountedRef.current = true;
      if (timerRef.current)     clearTimeout(timerRef.current);
      if (wsRef.current) {
        wsRef.current.onclose = null;
        wsRef.current.close(1000);
      }
    };
  }, [connect, enabled]);

  return { connected, send, lastMsg };
}