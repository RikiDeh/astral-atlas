import { useEffect, useRef } from "react";

export interface DesktopEvent {
  type: string;
  [key: string]: unknown;
}

/**
 * Subscribes to the desktop shell's server-sent events (``/api/events``).
 *
 * Global hotkeys arrive as loopback POSTs to the shell, which fans them out
 * here, so actions work even while the game has keyboard focus. A plain dev
 * server or static build has no endpoint; ``EventSource`` just retries
 * harmlessly in the background.
 */
export function useDesktopEvents(onEvent: (event: DesktopEvent) => void): void {
  const handlerRef = useRef(onEvent);
  handlerRef.current = onEvent;

  useEffect(() => {
    if (typeof window === "undefined" || typeof EventSource === "undefined") return;
    const source = new EventSource("/api/events");
    source.onmessage = (message) => {
      try {
        const data = JSON.parse(message.data) as unknown;
        if (
          data &&
          typeof data === "object" &&
          typeof (data as { type?: unknown }).type === "string"
        ) {
          handlerRef.current(data as DesktopEvent);
        }
      } catch {
        // Ignore malformed events; the stream stays open.
      }
    };
    return () => source.close();
  }, []);
}
