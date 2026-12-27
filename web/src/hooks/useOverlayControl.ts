import { useCallback, useEffect, useRef, useState } from "react";

const STATUS_URL = "/api/overlay/status";
const START_URL = "/api/overlay/start";
const STOP_URL = "/api/overlay/stop";
const CLICK_THROUGH_URL = "/api/overlay/click-through";
const HOTKEY_KEYS_URL = "/api/hotkey/keys";
const OPACITY_URL = "/api/overlay/opacity";
const POLL_MS = 2500;

export interface HotkeyBindingInfo {
  action: string;
  key: string;
  registered: boolean;
  note: string;
}

export interface HotkeyStatus {
  available: boolean;
  backend: string;
  keys: Record<string, string>;
  bindings: HotkeyBindingInfo[];
  notes: string[];
}

export interface OverlayStatus {
  available: boolean;
  running: boolean;
  clickThrough: boolean;
  clickThroughApplied?: boolean;
  opacity?: number;
  monitor: string | null;
  placement?: "hyprland" | "window" | "default" | null;
  error: string | null;
  hotkey?: HotkeyStatus;
}

export interface OverlayControl {
  status: OverlayStatus | null;
  available: boolean;
  busy: boolean;
  error: string | null;
  start: () => Promise<void>;
  stop: () => Promise<void>;
  setClickThrough: (enabled: boolean) => Promise<void>;
  setHotkeys: (keys: Record<string, string>) => Promise<void>;
  setOpacity: (opacity: number) => Promise<void>;
  refresh: () => Promise<void>;
}

async function readError(response: Response): Promise<string> {
  try {
    const data = (await response.json()) as Record<string, unknown>;
    if (typeof data.error === "string" && data.error.trim()) return data.error;
  } catch {
    // Fall through to a generic message.
  }
  return `HTTP ${response.status}`;
}

/**
 * Talks to the desktop shell's overlay API. A plain dev server or a static
 * build has no overlay endpoint, so ``available`` stays false and the control
 * stays hidden.
 */
export function useOverlayControl(): OverlayControl {
  const [status, setStatus] = useState<OverlayStatus | null>(null);
  const [available, setAvailable] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const mounted = useRef(true);
  const requestId = useRef(0);

  const refresh = useCallback(async () => {
    const id = ++requestId.current;
    try {
      const response = await fetch(STATUS_URL, { cache: "no-store" });
      if (!mounted.current || id !== requestId.current) return;
      if (!response.ok) {
        setAvailable(false);
        return;
      }
      const contentType = response.headers.get("content-type") ?? "";
      if (!contentType.includes("application/json")) {
        setAvailable(false);
        return;
      }
      const data = (await response.json()) as OverlayStatus;
      setStatus(data);
      setAvailable(Boolean(data.available));
    } catch {
      if (mounted.current) setAvailable(false);
    }
  }, []);

  const mutate = useCallback(
    async (url: string, body?: Record<string, unknown>) => {
      setBusy(true);
      setError(null);
      try {
        const response = await fetch(url, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(body ?? {}),
        });
        if (!response.ok) setError(await readError(response));
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : String(cause));
      } finally {
        if (mounted.current) {
          setBusy(false);
          void refresh();
        }
      }
    },
    [refresh],
  );

  const start = useCallback(() => mutate(START_URL), [mutate]);
  const stop = useCallback(() => mutate(STOP_URL), [mutate]);
  const setClickThrough = useCallback(
    (enabled: boolean) => mutate(CLICK_THROUGH_URL, { clickThrough: enabled }),
    [mutate],
  );
  const setHotkeys = useCallback(
    (keys: Record<string, string>) => mutate(HOTKEY_KEYS_URL, { keys }),
    [mutate],
  );
  const setOpacity = useCallback(
    (opacity: number) => mutate(OPACITY_URL, { opacity }),
    [mutate],
  );

  useEffect(() => {
    mounted.current = true;
    void refresh();
    const timer = window.setInterval(() => void refresh(), POLL_MS);
    return () => {
      mounted.current = false;
      window.clearInterval(timer);
    };
  }, [refresh]);

  return {
    status,
    available,
    busy,
    error,
    start,
    stop,
    setClickThrough,
    setHotkeys,
    setOpacity,
    refresh,
  };
}
